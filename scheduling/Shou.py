import simpy
import re
import json
import sys
import os
import pymysql
import argparse
from datetime import datetime
from itertools import product

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from farm_inputs.farm_resources_config import ZD_OPERATION_CONFIG as _ZD_CFG
from scheduling.agronomy_report import (
    build_condition_summary,
    build_maturity_summary,
    build_conclusion,
)


plot_count = _ZD_CFG['plot_config']['plot_count']
plot_areas = _ZD_CFG['plot_config']['plot_areas']


_thresholds_cfg = _ZD_CFG['thresholds']
thresholds = [
    _thresholds_cfg['ph'],
    _thresholds_cfg['soil_temp'],
    _thresholds_cfg['soil_moisture'],
    _thresholds_cfg['soil_hardness'],
    _thresholds_cfg['nitrogen'],
    _thresholds_cfg['phosphorus'],
    _thresholds_cfg['potassium'],
    _thresholds_cfg['rainfall'],
    _thresholds_cfg['temperature'],
    _thresholds_cfg['humidity'],
    _thresholds_cfg['wind_speed'],
    _thresholds_cfg['light'],
    _thresholds_cfg['leaf_yellowing'],
    _thresholds_cfg['root_expansion'],
]


def ZD(plot_idx=None):
    env_options_all = _ZD_CFG['environment_options']
    all_combinations = []

    if plot_idx is not None:
        if plot_idx not in env_options_all:
            raise ValueError(f"地块 {plot_idx} 的环境参数配置不存在")
        env_options = env_options_all[plot_idx]
        combinations = list(product(
            env_options['soil_ph'], env_options['soil_temp'], env_options['soil_moisture'],
            env_options['soil_hardness'], env_options['nitrogen_content'],
            env_options['phosphorus_content'], env_options['potassium_content'],
            env_options['rainfall'], env_options['temperature'], env_options['humidity'],
            env_options['wind_speed'], env_options['light_intensity'],
            env_options['leaf_yellowing_levels'], env_options['root_expansion_levels'],
        ))
        return combinations
    else:
        for current_plot_idx in sorted(env_options_all.keys()):
            env_options = env_options_all[current_plot_idx]
            plot_combinations = list(product(
                env_options['soil_ph'], env_options['soil_temp'], env_options['soil_moisture'],
                env_options['soil_hardness'], env_options['nitrogen_content'],
                env_options['phosphorus_content'], env_options['potassium_content'],
                env_options['rainfall'], env_options['temperature'], env_options['humidity'],
                env_options['wind_speed'], env_options['light_intensity'],
                env_options['leaf_yellowing_levels'], env_options['root_expansion_levels'],
            ))
            all_combinations.extend(plot_combinations)
        return all_combinations

from farm_inputs.farm_resources_config import get_harvest_status, set_harvest_status, sync_environment_options_with_plot_count
from machine_materials.M_h import harvester_setup
from machine_materials.M_h_n import harvester_n_setup
from machine_materials.M_yun import yun_setup
from farm_inputs.llm_config import get_db_config
from machine_materials.warehouse import save_initial_inventory, get_warehouse


class DatabaseLogger:
    def __init__(self, db_config=None, custom_session_id=None, planning_datetime=None):
        if db_config is None:
            self.db_config = get_db_config()
        else:
            self.db_config = db_config

        self.session_id = None
        self.custom_session_id = custom_session_id
        self.planning_datetime = planning_datetime
        self.original_stdout = sys.stdout
        self.original_stderr = sys.stderr
        self._pending_db_line_buffer = ""
        self.init_database()

    def get_current_time(self):
        if self.planning_datetime:
            return self.planning_datetime
        return datetime.now()

    def get_connection(self, create_db=False, debug=False):
        connection_config = {
            "host": self.db_config.get("host", "localhost"),
            "user": self.db_config.get("user", "root"),
            "password": self.db_config.get("password", ""),
            "port": self.db_config.get("port", 3306),
            "charset": self.db_config.get("charset", "utf8mb4")
        }

        if debug:
            pass

        if not create_db:
            connection_config["database"] = self.db_config.get("database", "farming_logs")

        return pymysql.connect(**connection_config)

    def ensure_database_exists(self):
        try:
            conn = self.get_connection(create_db=False, debug=True)
            conn.close()
        except pymysql.Error as err:
            if err.args[0] == 1049:
                print(f"数据库 '{self.db_config.get('database', 'farming_logs')}' 不存在，正在创建...")

                conn = self.get_connection(create_db=True, debug=True)
                cursor = conn.cursor()

                database_name = self.db_config.get("database", "farming_logs")
                cursor.execute(f"CREATE DATABASE {database_name} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")

                conn.commit()
                conn.close()
            else:
                print(f"数据库连接错误: {err}")
                raise

    def init_database(self):
        try:
            self.ensure_database_exists()

            conn = self.get_connection(create_db=False)
            cursor = conn.cursor()

            cursor.execute('''
                CREATE TABLE IF NOT EXISTS sessions_S (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    start_time DATETIME NOT NULL,
                    end_time DATETIME NULL,
                    status VARCHAR(20) DEFAULT 'running',
                    INDEX idx_start_time (start_time)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            cursor.execute('''
                CREATE TABLE IF NOT EXISTS logs_S (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    session_id INT,
                    timestamp DATETIME(3) NOT NULL,
                    content TEXT NOT NULL,
                    INDEX idx_session_id (session_id),
                    INDEX idx_timestamp (timestamp),
                    FOREIGN KEY (session_id) REFERENCES sessions_S (id) ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            conn.commit()
            conn.close()
        except Exception as e:
            print(f"MySQL数据库初始化错误: {e}")
            print("请确保MySQL服务正在运行，并且数据库配置正确")
            raise

    def create_session(self):
        conn = self.get_connection()
        cursor = conn.cursor()
        start_time = self.get_current_time()

        if self.custom_session_id:
            cursor.execute('SELECT id FROM sessions_S WHERE id = %s', (self.custom_session_id,))
            if cursor.fetchone():
                print(f"会话ID {self.custom_session_id} 已存在，将覆盖原有记录")

                cursor.execute('DELETE FROM logs_S WHERE session_id = %s', (self.custom_session_id,))

                cursor.execute('UPDATE sessions_S SET start_time = %s, end_time = NULL, status = %s WHERE id = %s',
                               (start_time, 'running', self.custom_session_id))
                self.session_id = self.custom_session_id
            else:
                cursor.execute('INSERT INTO sessions_S (id, start_time) VALUES (%s, %s)',
                               (self.custom_session_id, start_time))
                self.session_id = self.custom_session_id
        else:
            cursor.execute('INSERT INTO sessions_S (start_time) VALUES (%s)', (start_time,))
            self.session_id = cursor.lastrowid

        conn.commit()
        conn.close()

    def end_session(self, end_time=None):
        if self.session_id:
            conn = self.get_connection()
            cursor = conn.cursor()

            if end_time is None:
                end_time = self.get_current_time()

            cursor.execute('UPDATE sessions_S SET end_time = %s, status = %s WHERE id = %s',
                           (end_time, 'completed', self.session_id))

            conn.commit()
            conn.close()

    def _write_visible_text(self, text):
        if not text:
            return

        self.original_stdout.write(text)
        self.original_stdout.flush()

        self._append_visible_text_to_db(text)

    def _insert_log_entries(self, entries):
        if not self.session_id or not entries:
            return

        conn = self.get_connection()
        cursor = conn.cursor()
        timestamp = self.get_current_time()
        payload = [(self.session_id, timestamp, entry) for entry in entries]

        cursor.executemany(
            'INSERT INTO logs_S (session_id, timestamp, content) VALUES (%s, %s, %s)',
            payload
        )

        conn.commit()
        conn.close()

    def _append_visible_text_to_db(self, text):
        if not text:
            return

        self._pending_db_line_buffer += text
        self._flush_pending_db_line_buffer(final=False)

    def _flush_pending_db_line_buffer(self, final=False):
        if not self._pending_db_line_buffer:
            return

        buffer = self._pending_db_line_buffer
        parts = buffer.split('\n')

        if final:
            if buffer.endswith('\n'):
                parts.pop()
            entries = parts
            self._pending_db_line_buffer = ""
        else:
            self._pending_db_line_buffer = parts.pop()
            entries = parts

        normalized_entries = [entry.rstrip('\r') for entry in entries]
        if normalized_entries:
            self._insert_log_entries(normalized_entries)

    def write(self, text):
        self._write_visible_text(text)

    def flush(self):
        self.original_stdout.flush()

    def start_logging(self):
        self.create_session()
        sys.stdout = self
        print(f"\n=== 农机决策系统运行开始 ===")
        current_time = self.get_current_time()
        print(f"运行时间: {current_time.strftime('%Y-%m-%d %H:%M:%S')}")
        if self.planning_datetime:
            print(f"作业时间: {self.planning_datetime.strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"会话ID: {self.session_id}")
        print("=" * 50)

    def stop_logging(self, end_time=None):
        print("=" * 50)
        print(f"=== 农机决策系统运行结束 ===")

        if end_time is None:
            display_time = self.get_current_time()
        else:
            display_time = end_time

        print(f"结束时间: {display_time.strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"会话ID: {self.session_id}")
        self._flush_pending_db_line_buffer(final=True)
        sys.stdout = self.original_stdout
        self.end_session(end_time)

    @staticmethod
    def query_sessions(db_config=None):
        db_config = db_config or {
            "host": "localhost",
            "user": "root",
            "password": "",
            "database": "farming_logs",
            "port": 3306
        }

        conn = pymysql.connect(
            host=db_config.get("host", "localhost"),
            user=db_config.get("user", "root"),
            password=db_config.get("password", ""),
            database=db_config.get("database", "farming_logs"),
            port=db_config.get("port", 3306),
            charset="utf8mb4"
        )

        cursor = conn.cursor()
        cursor.execute('SELECT id, start_time, end_time, status FROM sessions_S ORDER BY start_time DESC')
        sessions = cursor.fetchall()

        conn.close()
        return sessions

    @staticmethod
    def query_logs(session_id, db_config=None):
        db_config = db_config or {
            "host": "localhost",
            "user": "root",
            "password": "",
            "database": "farming_logs",
            "port": 3306
        }

        conn = pymysql.connect(
            host=db_config.get("host", "localhost"),
            user=db_config.get("user", "root"),
            password=db_config.get("password", ""),
            database=db_config.get("database", "farming_logs"),
            port=db_config.get("port", 3306),
            charset="utf8mb4"
        )

        cursor = conn.cursor()
        cursor.execute('SELECT timestamp, content FROM logs_S WHERE session_id = %s ORDER BY timestamp',
                       (session_id,))
        logs = cursor.fetchall()

        conn.close()
        return logs

def create_logger(db_config=None, custom_session_id=None, planning_datetime=None):
    return DatabaseLogger(db_config=db_config, custom_session_id=custom_session_id,
                          planning_datetime=planning_datetime)



MACHINE_STATUS_IDLE = '空闲'
MACHINE_STATUS_ALLOCATED_WAITING = '已分配等待'
MACHINE_STATUS_WORKING = '作业中'
MACHINE_STATUS_REFUELING = '加油中'
MACHINE_STATUS_WAITING_ON_PLOT = '原地等待'

def log_machine_status_change(machine, old_status, new_status, reason, env_time):
    if old_status == new_status:
        return
    print(f"[时间 {env_time:.2f}] [状态转换] {machine.name1}: {old_status} → {new_status} (原因: {reason})")

missing_materials_info = {}

actual_allocated_machines = {}

incomplete_tasks_summary = {}

task_cancellation_stats = {
    'material_shortage': {},
    'machinery_shortage': {},
    'plot_details': {}
}


plot_completion_status = {}


WAREHOUSE_POSITION = (65.18, 507.34)


waiting_to_start_plots = set()



def calculate_distance(pos1, pos2):
    import math
    if pos1 is None or pos2 is None:
        return 0.0
    dx = pos1[0] - pos2[0]
    dy = pos1[1] - pos2[1]
    distance_px = math.sqrt(dx * dx + dy * dy)

    pixels_per_meter = 0.982
    distance_m = distance_px / pixels_per_meter
    return distance_m

def init_plot_completion_status(plot_count, plot_areas, plot_task_requirements=None):
    global plot_completion_status
    plot_completion_status = {}

    for i in range(1, plot_count + 1):
        plot_area = plot_areas[i - 1]

        if plot_task_requirements and i in plot_task_requirements:
            requirements = plot_task_requirements[i]

            plot_completion_status[i] = {

                'plot_area': plot_area,
                'tasks': {
                    'harvest': {
                        'required': requirements.get('harvest', False),
                        'assigned': False,
                        'in_progress': False,
                        'completed': False,
                        'machine_materials': None,
                        'completed_area': 0.0,
                        'remaining_area': plot_area if requirements.get('harvest', False) else 0.0,
                        'start_time': None,
                        'end_time': None,
                        'worked_time': 0.0,
                        'process_started': False,
                    }
                },
                'overall_completed': False,

                'completion_percentage': 0.0,
                'remaining_area': plot_area,
                'consumed_materials': {},
                'worked_time': 0.0,
                'last_machine': None,
                'status': 'pending'
            }
        else:
            plot_completion_status[i] = {
                'completion_percentage': 0.0,
                'remaining_area': plot_area,
                'consumed_materials': {},
                'worked_time': 0.0,
                'last_machine': None,
                'status': 'pending'
            }

def get_machine_task_type(machine):
    if '收获机' in machine.name1 or '运输车' in machine.name1:
        return 'harvest'
    return None

def get_task_type_for_machine_type(machine_type):
    if '收获机' in machine_type or '运输车' in machine_type:
        return 'harvest'
    return None

def check_plot_completion(plot_idx):
    global plot_completion_status
    if plot_idx not in plot_completion_status:
        return False

    status = plot_completion_status[plot_idx]

    if 'tasks' in status:
        for task_name, task_info in status['tasks'].items():
            if task_info.get('required', False) and not task_info.get('completed', False):
                return False
        status['overall_completed'] = True
        return True
    else:
        return status.get('status') == 'completed'

def get_missing_task_types(plot_idx):
    global plot_completion_status
    if plot_idx not in plot_completion_status:
        return []

    status = plot_completion_status[plot_idx]

    if 'tasks' not in status:
        return []

    missing = []
    for task_name, task_info in status['tasks'].items():
        if task_info.get('required', False) and not task_info.get('completed', False):
            if not task_info.get('in_progress', False):
                missing.append(task_name)

    return missing

def update_task_completion(plot_idx, task_type, completed_area, machine_name=None):
    global plot_completion_status
    if plot_idx not in plot_completion_status:
        return

    status = plot_completion_status[plot_idx]

    if 'tasks' not in status:
        return

    task_status = status['tasks'].get(task_type)
    if task_status:
        task_status['completed_area'] += completed_area
        task_status['remaining_area'] = max(0, task_status['remaining_area'] - completed_area)

        if task_status['remaining_area'] <= 0.01:
            task_status['completed'] = True
            task_status['in_progress'] = False

class FarmingAgent_first:
    def __init__(self, env, name, index, priority, threshold_idx=None):
        self.env = env
        self.name = name
        self.index = index
        self.priority = priority
        self.threshold_idx = threshold_idx

    def get_threshold(self):
        if self.threshold_idx is None:
            return float('inf')
        min_value, max_value = thresholds[self.threshold_idx]
        return min_value, max_value

class FarmingAgent:
    def __init__(self, env, name1, name2, index, priority, resource=None, machinery=None, time_needed=None,
                 threshold_idx=None):
        self.env = env
        self.name1 = name1
        self.name2 = name2
        self.index = index
        self.priority = priority
        self.resource = resource
        self.machinery = machinery
        self.time_needed = time_needed
        self.threshold_idx = threshold_idx

    def get_threshold(self):
        if self.threshold_idx is None:
            return float('inf')
        min_value, max_value = thresholds[self.threshold_idx]
        return min_value, max_value

def initialize_machines(env):
    harvester_machines, available_machines_harvester, harvester_numbers, harvester_machine = harvester_setup(env)
    harvester_n_machines, available_machines_harvester_n, harvester_n_numbers, harvester_n_machine = harvester_n_setup(env)
    yun_machines, available_machines_yun, yun_numbers, yun_machine = yun_setup(env)
    return {
        'harvester': (harvester_machines, available_machines_harvester, harvester_numbers, harvester_machine),
        'harvester_n': (harvester_n_machines, available_machines_harvester_n, harvester_n_numbers, harvester_n_machine),
        'yun': (yun_machines, available_machines_yun, yun_numbers, yun_machine)
    }

def check_conditions(env, combo):
    precipitation_task = FarmingAgent_first(env, '降水量', priority=1, index=7, threshold_idx=7)
    temperature_task = FarmingAgent_first(env, '环境温度', priority=1, index=8, threshold_idx=8)
    wind_speed_task = FarmingAgent_first(env, '风速', priority=1, index=10, threshold_idx=10)
    humidity_task = FarmingAgent_first(env, '环境湿度', priority=1, index=9, threshold_idx=9)

    _metrics = []

    def check_single_condition_1(agent, combo):
        min_v, max_v = agent.get_threshold()
        val = combo[agent.index]
        passed = min_v <= val <= max_v
        _metrics.append({'name': agent.name, 'val': val, 'min': min_v,
                         'max': max_v, 'passed': passed, 'mode': 'range'})
        return passed

    conditions_ok = (check_single_condition_1(precipitation_task, combo) and
                     check_single_condition_1(temperature_task, combo) and
                     check_single_condition_1(humidity_task, combo) and
                     check_single_condition_1(wind_speed_task, combo))

    print(build_condition_summary("天气适宜性评估", _metrics))

    if not conditions_ok:
        print(build_conclusion(False, ["天气状态未满足采收作业条件"]))
        return False
    return True

def generate_tasks(env, combo, plot_area, plot_idx):
    tasks_to_execute = []

    harvest_status = get_harvest_status(plot_idx)

    if harvest_status == 1:
        print(f"地块 {plot_idx} 采收状态为已采收，跳过收获任务")
        print(f"地块 {plot_idx} 生成任务列表: []")
        print(f"地块 {plot_idx} 最终任务列表: []")
        return tasks_to_execute

    leaf_yellowing = combo[12]
    root_expansion = combo[13]

    ready = leaf_yellowing >= 2 and root_expansion >= 2

    if ready:
        harvest_task = FarmingAgent(env, name1='收获', name2='收获', priority=0, machinery='收获机',
                                  time_needed=20, index=None, threshold_idx=None)
        tasks_to_execute.append(harvest_task)

    print(build_maturity_summary(leaf_yellowing, root_expansion, ready))

    print(f"地块 {plot_idx} 生成任务列表: [" + ", ".join(task.name1 for task in tasks_to_execute) + "]")

    if not ready:
        print(build_conclusion(False, ["作物成熟度未达到采收触发条件"]))
        print(f"地块 {plot_idx} 最终任务列表: [" + ", ".join(task.name1 for task in tasks_to_execute) + "]")

    return tasks_to_execute


def print_machine_info(machines):
    for machine in machines:
        remaining_time_str = f"{machine.remaining_time}小时" if machine.status not in ['空闲', '维修中'] else "无"
        print(f"{machine.name1}状态：{machine.status}，剩余油量：{machine.oil_left}，当前任务：{machine.name2}，"
              f"剩余时间：{remaining_time_str}，特种装备：{machine.special_equipment}，作业速度：{machine.work_speed}亩/小时"
              )

def print_all_machines_status(machine_lists, all_machine_lists):
    print(f"\n农机具库所有农机具及其状态：")
    for machine_name, all_machine_list in all_machine_lists.items():
        available_count = len(machine_lists.get(machine_name, []))
        total_count = len(all_machine_list)
        print(f"{machine_name} 总数：{total_count}，可用数：{available_count}")
        print_machine_info(all_machine_list)

def merge_machine_lists(machine_lists_dict):
    merged_dict = {}
    for machine_type, machine_list in machine_lists_dict.items():
        if machine_type not in merged_dict:
            merged_dict[machine_type] = []
        merged_dict[machine_type].extend(machine_list)
    return merged_dict

def record_task_cancellation(plot_idx, cancellation_type, task_type, reason, details=None):
    global task_cancellation_stats

    if plot_idx not in task_cancellation_stats['plot_details']:
        task_cancellation_stats['plot_details'][plot_idx] = []

    cancellation_info = {
        'task_type': task_type,
        'reason': reason,
        'details': details
    }
    task_cancellation_stats['plot_details'][plot_idx].append(cancellation_info)

    if cancellation_type not in task_cancellation_stats:
        task_cancellation_stats[cancellation_type] = {}

    if reason not in task_cancellation_stats[cancellation_type]:
        task_cancellation_stats[cancellation_type][reason] = []

    task_cancellation_stats[cancellation_type][reason].append({
        'plot_idx': plot_idx,
        'task_type': task_type,
        'details': details
    })

def print_task_cancellation_summary():
    global task_cancellation_stats

    has_cancellations = any(task_cancellation_stats['plot_details'].values())

    if not has_cancellations:
        print("\n=== 任务取消统计汇总 ===")
        print("所有地块的任务都成功完成，无任务被取消。")
        return

    print("\n=== 任务取消统计汇总 ===")

    total_cancellations = 0
    material_shortage_count = sum(len(plots) for plots in task_cancellation_stats.get('material_shortage', {}).values())
    machinery_shortage_count = sum(len(plots) for plots in task_cancellation_stats.get('machinery_shortage', {}).values())

    total_cancellations = material_shortage_count + machinery_shortage_count

    print(f"任务取消总数: {total_cancellations}")
    print(f"  - 物料不足导致: {material_shortage_count}")
    print(f"  - 农机具不足导致: {machinery_shortage_count}")

    if task_cancellation_stats.get('material_shortage'):
        print(f"\n=== 物料不足导致的任务取消详情 ===")
        for reason, plots in task_cancellation_stats['material_shortage'].items():
            print(f"{reason}:")
            for plot_info in plots:
                plot_idx = plot_info['plot_idx']
                task_type = plot_info['task_type']
                details = plot_info.get('details', '')
                if details:
                    print(f"  地块 {plot_idx} {task_type}任务: {details}")
                else:
                    print(f"  地块 {plot_idx} {task_type}任务")

    if task_cancellation_stats.get('machinery_shortage'):
        print(f"\n=== 农机具不足导致的任务取消详情 ===")
        for reason, plots in task_cancellation_stats['machinery_shortage'].items():
            print(f"{reason}:")
            for plot_info in plots:
                plot_idx = plot_info['plot_idx']
                task_type = plot_info['task_type']
                details = plot_info.get('details', '')
                if details:
                    print(f"  地块 {plot_idx} {task_type}任务: {details}")
                else:
                    print(f"  地块 {plot_idx} {task_type}任务")

    print(f"\n=== 各地块任务取消详情 ===")
    for plot_idx in sorted(task_cancellation_stats['plot_details'].keys()):
        cancellations = task_cancellation_stats['plot_details'][plot_idx]
        if cancellations:
            print(f"地块 {plot_idx}:")
            for cancellation in cancellations:
                task_type = cancellation['task_type']
                reason = cancellation['reason']
                details = cancellation.get('details', '')
                if details and details != reason:
                    print(f"  - {task_type}任务取消: {reason} ({details})")
                else:
                    print(f"  - {task_type}任务取消: {reason}")

def print_plot_summary(all_machinery_options, plot_areas, plot_material_requirements):
    print("\n=== 地块作业完成总结 ===")

    plot_areas_dict = {idx + 1: area for idx, area in enumerate(plot_areas)}

    completed_harvest_plots = []

    incomplete_harvest_plots = []

    for plot_idx, options in all_machinery_options:
        plot_area = plot_areas_dict.get(plot_idx, 0)
        harvest_status = get_harvest_status(plot_idx)

        has_harvest_need = options and any(option for option in options)

        used_machinery = []
        if plot_idx in actual_allocated_machines:
            used_machinery = [f"{machine.name1}（型号：{machine.ID}）" for machine in actual_allocated_machines[plot_idx]]

        if harvest_status == 1 and has_harvest_need:
            completed_harvest_plots.append({
                'plot_idx': plot_idx,
                'plot_area': plot_area,
                'machinery_str': ", ".join(used_machinery) if used_machinery else "无"
            })
        elif has_harvest_need and harvest_status == 0:
            incomplete_harvest_plots.append({
                'plot_idx': plot_idx,
                'plot_area': plot_area,
                'reason': "未分配收获机" if not used_machinery else "采收作业未完成",
                'machinery_str': ", ".join(used_machinery) if used_machinery else "无"
            })

    if completed_harvest_plots:
        print("\n=== 完成作业的地块 ===")
        for plot_info in completed_harvest_plots:
            plot_idx = plot_info['plot_idx']
            plot_area = plot_info['plot_area']
            machinery_str = plot_info['machinery_str']
            print(f"地块 {plot_idx}: 面积 {plot_area:.2f}亩, 使用农机具: {machinery_str}")

def setup(env, request=None):
    from scheduling.route_distance import field_centers
    from scheduling.scenario import plan_scenario
    from scheduling.shou_algorithm import get_shou_allocation_result, SHOU_TASK_NAME_MAP

    sync_environment_options_with_plot_count(template_idx=1, verbose=False)
    machines = initialize_machines(env)
    groups = {'带存储装置收获机': 'harvester', '收获机': 'harvester_n', '运输车': 'yun'}
    observations = [next(iter(ZD(plot)), None) for plot in range(1, len(plot_areas) + 1)]
    env.allocation = plan_scenario(env, request, plot_areas, observations, machines, groups,
                  check_conditions, generate_tasks, get_shou_allocation_result, SHOU_TASK_NAME_MAP,
                  field_centers(), print_all_machines_status, "harvest")
    yield env.timeout(0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='农机决策系统 - MySQL日志存储')
    parser.add_argument('--session-id', type=int, help='自定义会话ID（可选）')
    parser.add_argument('--db-config', help='数据库配置文件路径（JSON格式）')
    parser.add_argument('--mysql-host', default='localhost', help='MySQL主机地址')
    parser.add_argument('--mysql-port', type=int, default=3306, help='MySQL端口')
    parser.add_argument('--mysql-user', default='root', help='MySQL用户名')
    parser.add_argument('--mysql-password', default='', help='MySQL密码')
    parser.add_argument('--mysql-database', default='farming_logs', help='MySQL数据库名')
    parser.add_argument('--planning-date', help='作业日期时间（格式：YYYY-MM-DD HH:MM:SS）')
    parser.add_argument('--operation-scenario', default='routine',
                        choices=['routine', 'urgent'],
                        help='作业场景：routine（常规）或 urgent（紧急），由 master agent 自主判断传入')
    parser.add_argument('--shared-state-request', dest='shared_state_request',
                        default=None, help=argparse.SUPPRESS)
    parser.add_argument('--shared-state-result', dest='shared_state_result',
                        default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.db_config:
        try:
            print(f"正在读取配置文件: {args.db_config}")
            with open(args.db_config, 'r', encoding='utf-8') as f:
                db_config = json.load(f)
            print(f"配置文件读取成功: {dict((k, '***' if k == 'password' and v else v) for k, v in db_config.items())}")
        except Exception as e:
            print(f"读取配置文件失败: {e}")
            sys.exit(1)
    else:
        db_config = get_db_config()

    planning_datetime = None
    if args.planning_date:
        try:
            planning_datetime = datetime.strptime(args.planning_date, '%Y-%m-%d %H:%M:%S')
            print(f"使用作业日期时间: {planning_datetime.strftime('%Y-%m-%d %H:%M:%S')}")
        except ValueError as e:
            print(f"作业日期时间格式错误: {e}")
            print("请使用格式: YYYY-MM-DD HH:MM:SS (例如: 2025-09-11 14:30:00)")
            sys.exit(1)

    if args.session_id:
        current_logger = create_logger(db_config=db_config, custom_session_id=args.session_id,
                                       planning_datetime=planning_datetime)
    else:
        current_logger = create_logger(db_config=db_config, planning_datetime=planning_datetime)

    try:
        current_logger.start_logging()

        _alns_request = None
        _alns_gate_open = True
        try:
            if getattr(args, "shared_state_request", None) or getattr(args, "shared_state_result", None):
                from scheduling.alns_channel import (
                    read_alns_request, request_gate_open, record_request_mr_snapshot,
                )
                _alns_request = read_alns_request(getattr(args, "shared_state_request", None))
                record_request_mr_snapshot(_alns_request)
                _alns_gate_open = request_gate_open(_alns_request)
        except Exception:
            _alns_request = None
            try:
                from scheduling.alns_channel import request_gate_open as _rgo
                _alns_gate_open = _rgo(None)
            except Exception:
                _alns_gate_open = False

        env = simpy.Environment()
        if _alns_gate_open:
            env.process(setup(env, _alns_request))
            env.run()
        calculated_end_time = current_logger.get_current_time()

    except Exception as e:
        print(f"\n程序运行过程中发生错误: {e}")
        import traceback

        traceback.print_exc()
        calculated_end_time = None
    finally:
        if 'calculated_end_time' in locals():
            current_logger.stop_logging(calculated_end_time)
        else:
            current_logger.stop_logging()
        print("==================================================")

    try:
        if getattr(args, "shared_state_result", None):
            from scheduling.alns_channel import write_alns_result
            write_alns_result(
                args.shared_state_result,
                _alns_request,
                [getattr(env, "allocation", {})] if "env" in locals() else [],
                session_id=getattr(args, "session_id", None),
                horizon_fields=getattr(env, "horizon_fields", {}) if "env" in locals() else {},
                success=("env" in locals() and hasattr(env, "allocation") and calculated_end_time is not None),
            )
    except Exception:
        pass
