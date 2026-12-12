import simpy
import re
import sys
import os
import json
import math
import pymysql
import argparse
from datetime import datetime
import itertools

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from farm_inputs.farm_resources_config import ZD_OPERATION_CONFIG as _ZD_CFG
from scheduling.agronomy_report import (
    build_condition_summary,
    build_nutrient_summary,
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
        combinations = list(itertools.product(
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
            plot_combinations = list(itertools.product(
                env_options['soil_ph'], env_options['soil_temp'], env_options['soil_moisture'],
                env_options['soil_hardness'], env_options['nitrogen_content'],
                env_options['phosphorus_content'], env_options['potassium_content'],
                env_options['rainfall'], env_options['temperature'], env_options['humidity'],
                env_options['wind_speed'], env_options['light_intensity'],
                env_options['leaf_yellowing_levels'], env_options['root_expansion_levels'],
            ))
            all_combinations.extend(plot_combinations)
        return all_combinations

from machine_materials.M_fertilizer import fertilizer_setup
from machine_materials.M_cultivator import cultivator_setup
from machine_materials.M_cf import cf_setup
from machine_materials.M_cfs import cfs_setup
from machine_materials.M_fs import fs_setup
from machine_materials.M_seeder import seeder_setup
from machine_materials.warehouse import get_warehouse, calculate_fertilizer_consumption, calculate_seed_consumption, \
    save_initial_inventory, print_initial_inventory
from farm_inputs.farm_resources_config import (
    get_seeding_status,
    get_rotary_tillage_bedding_status,
    sync_environment_options_with_plot_count,
)
from farm_inputs.llm_config import get_db_config


def initialize_plot_completion_status(plot_idx, required_tasks, plot_area):
    global plot_completion_status

    plot_completion_status[plot_idx] = {
        'tasks': {},
        'active_machines': {},
        'plot_area': plot_area,
        'all_tasks_completed': False
    }

    for task_type in ['tillage', 'fertilization', 'sowing']:
        plot_completion_status[plot_idx]['tasks'][task_type] = {
            'required': task_type in required_tasks,
            'completed': False,
            'in_progress': False,
            'process_started': False,
            'remaining_area': plot_area if task_type in required_tasks else 0,
            'completed_area': 0.0,
            'machine_materials': None,
            'start_time': None,
            'end_time': None,
            'worked_time': 0.0,
            'dependencies_met': task_type == 'tillage'
        }

    print(f"[初始化] 地块{plot_idx}完成状态已初始化，需要的任务：{[TASK_NAME_MAP[t] for t in required_tasks]}")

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
                print(f"数据库 '{database_name}' 创建成功")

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
                CREATE TABLE IF NOT EXISTS sessions (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    start_time DATETIME NOT NULL,
                    end_time DATETIME NULL,
                    status VARCHAR(20) DEFAULT 'running',
                    INDEX idx_start_time (start_time)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            cursor.execute('''
                CREATE TABLE IF NOT EXISTS logs (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    session_id INT,
                    timestamp DATETIME(3) NOT NULL,
                    content TEXT NOT NULL,
                    INDEX idx_session_id (session_id),
                    INDEX idx_timestamp (timestamp),
                    FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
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
            cursor.execute('SELECT id FROM sessions WHERE id = %s', (self.custom_session_id,))
            if cursor.fetchone():
                print(f"会话ID {self.custom_session_id} 已存在，将覆盖原有记录")

                cursor.execute('DELETE FROM logs WHERE session_id = %s', (self.custom_session_id,))

                cursor.execute('UPDATE sessions SET start_time = %s, end_time = NULL, status = %s WHERE id = %s',
                               (start_time, 'running', self.custom_session_id))
                self.session_id = self.custom_session_id
            else:
                cursor.execute('INSERT INTO sessions (id, start_time) VALUES (%s, %s)',
                               (self.custom_session_id, start_time))
                self.session_id = self.custom_session_id
        else:
            cursor.execute('INSERT INTO sessions (start_time) VALUES (%s)', (start_time,))
            self.session_id = cursor.lastrowid

        conn.commit()
        conn.close()

    def end_session(self, end_time=None):
        if self.session_id:
            conn = self.get_connection()
            cursor = conn.cursor()

            if end_time is None:
                end_time = self.get_current_time()

            cursor.execute('UPDATE sessions SET end_time = %s, status = %s WHERE id = %s',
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
            'INSERT INTO logs (session_id, timestamp, content) VALUES (%s, %s, %s)',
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
        db_config = get_db_config()

        conn = pymysql.connect(
            host=db_config.get("host", "localhost"),
            user=db_config.get("user", "root"),
            password=db_config.get("password", ""),
            database=db_config.get("database", "farming_logs"),
            port=db_config.get("port", 3306),
            charset="utf8mb4"
        )

        cursor = conn.cursor()
        cursor.execute('SELECT id, start_time, end_time, status FROM sessions ORDER BY start_time DESC')
        sessions = cursor.fetchall()

        conn.close()
        return sessions

    @staticmethod
    def query_logs(session_id, db_config=None):
        db_config = get_db_config()

        conn = pymysql.connect(
            host=db_config.get("host", "localhost"),
            user=db_config.get("user", "root"),
            password=db_config.get("password", ""),
            database=db_config.get("database", "farming_logs"),
            port=db_config.get("port", 3306),
            charset="utf8mb4"
        )

        cursor = conn.cursor()
        cursor.execute('SELECT timestamp, content FROM logs WHERE session_id = %s ORDER BY timestamp, id',
                       (session_id,))
        logs = cursor.fetchall()

        conn.close()
        return logs

def create_logger(db_config=None, custom_session_id=None, planning_datetime=None):
    return DatabaseLogger(db_config=db_config, custom_session_id=custom_session_id,
                          planning_datetime=planning_datetime)



plot_completion_status = {}

missing_materials_info = {}

actual_allocated_machines = {}

task_cancellation_stats = {
    'material_shortage': {},
    'prerequisite_failure': {},
    'machinery_shortage': {},
    'plot_details': {}
}

global_all_machinery_options = None
global_plot_areas = None
global_plot_material_requirements = {}


TASK_NAME_MAP = {
    'tillage': '旋耕起垄',
    'fertilization': '施肥',
    'sowing': '播种',
    'pest_control': '植保'
}



def calculate_distance(pos1, pos2):
    if pos1 is None or pos2 is None:
        return 0.0
    dx = pos1[0] - pos2[0]
    dy = pos1[1] - pos2[1]
    distance_px = math.sqrt(dx * dx + dy * dy)

    pixels_per_meter = 0.982
    distance_m = distance_px / pixels_per_meter
    return distance_m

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

def print_plot_summary(all_machinery_options, plot_areas, plot_material_requirements, allocation_result=None):
    print("\n=== 地块作业完成总结 ===")

    warehouse = get_warehouse()

    plot_areas_dict = {idx + 1: area for idx, area in enumerate(plot_areas)}

    plot_needs_machinery = {}
    for plot_idx, options in all_machinery_options:
        plot_needs_machinery[plot_idx] = bool(options and any(option for option in options))

    incomplete_plots_material = []
    incomplete_plots_machinery = []

    completed_plots_info = []

    for plot_idx, options in all_machinery_options:
        plot_area = plot_areas_dict.get(plot_idx, 0)

        material_requirements = plot_material_requirements.get(plot_idx, {})

        used_materials = []
        has_material_needs = False

        if 'fertilizer' in material_requirements and material_requirements[
            'fertilizer'] != "肥料库存不足，任务已取消" and material_requirements[
            'fertilizer'] != "旋耕起垄任务未成功，施肥任务被取消" and material_requirements[
            'fertilizer'] != "土壤营养充足，无需施肥" and not material_requirements['fertilizer'].startswith(
            "施肥任务取消："):
            used_materials.append(f"肥料({material_requirements['fertilizer']})")
            has_material_needs = True
        elif 'fertilizer' in material_requirements and material_requirements['fertilizer'] == "土壤营养充足，无需施肥":
            pass
        elif 'fertilizer' in material_requirements and (
                material_requirements['fertilizer'].startswith("施肥任务取消：") or material_requirements[
            'fertilizer'] == "肥料库存不足，任务已取消"):
            has_material_needs = True

        if 'seeds' in material_requirements and material_requirements['seeds'] != "种子库存不足，任务已取消" and \
                material_requirements['seeds'] != "施肥任务未成功，播种任务被取消" and \
                material_requirements['seeds'] != "已播种，跳过播种任务" and not material_requirements[
            'seeds'].startswith("播种任务取消："):
            used_materials.append(f"种子({material_requirements['seeds']})")
            has_material_needs = True
        elif 'seeds' in material_requirements and (
                material_requirements['seeds'].startswith("播种任务取消：") or material_requirements[
            'seeds'] == "种子库存不足，任务已取消"):
            has_material_needs = True

        used_machinery = []
        if plot_idx in actual_allocated_machines:
            used_machinery = [f"{machine.name1}（型号：{machine.ID}）" for machine in actual_allocated_machines[plot_idx]]
        elif options:
            used_machinery = [machine for option in options for machine in option]

        if has_material_needs and not used_machinery:
            needs_machinery = plot_needs_machinery.get(plot_idx, False)

            if not needs_machinery:
                continue

            is_material_shortage = False
            is_machinery_shortage = False

            if 'fertilizer' in material_requirements:
                fertilizer_info = material_requirements['fertilizer']
                if (fertilizer_info == "肥料库存不足，任务已取消" or
                        fertilizer_info == "旋耕起垄任务未成功，施肥任务被取消"):
                    is_material_shortage = True
                elif fertilizer_info.startswith("施肥任务取消："):
                    is_machinery_shortage = True
                elif (not fertilizer_info.startswith("施肥任务取消：") and
                      fertilizer_info != "肥料库存不足，任务已取消" and
                      fertilizer_info != "土壤营养充足，无需施肥" and
                      fertilizer_info != "旋耕起垄任务未成功，施肥任务被取消"):

                    is_machinery_shortage = True

                    fertilizer_matches = re.findall(r'([^:,]+):\s*([\d.]+)公斤', fertilizer_info)
                    for fertilizer_type, amount_str in fertilizer_matches:
                        amount = float(amount_str)
                        warehouse.restore_fertilizer(fertilizer_type.strip(), amount)

            if 'seeds' in material_requirements:
                seeds_info = material_requirements['seeds']
                if (seeds_info == "种子库存不足，任务已取消" or
                        seeds_info == "施肥任务未成功，播种任务被取消"):
                    is_material_shortage = True
                elif seeds_info.startswith("播种任务取消："):
                    is_machinery_shortage = True
                elif (not seeds_info.startswith("播种任务取消：") and
                      seeds_info != "种子库存不足，任务已取消" and
                      seeds_info != "施肥任务未成功，播种任务被取消"):

                    is_machinery_shortage = True

                    seeds_match = re.search(r'([\d.]+)克', seeds_info)
                    if seeds_match:
                        amount = float(seeds_match.group(1))
                        warehouse.restore_seeds(amount)

            missing_machinery_info = []
            if 'fertilizer' in material_requirements and material_requirements['fertilizer'].startswith(
                    "施肥任务取消："):
                missing_machinery_info.append("施肥机")
            if 'seeds' in material_requirements and material_requirements['seeds'].startswith("播种任务取消："):
                missing_machinery_info.append("播种机")

            if not missing_machinery_info and is_machinery_shortage:
                if 'fertilizer' in material_requirements and material_requirements[
                    'fertilizer'] != "土壤营养充足，无需施肥":
                    missing_machinery_info.append("施肥机")
                if 'seeds' in material_requirements:
                    missing_machinery_info.append("播种机")

            if is_material_shortage:
                incomplete_plots_material.append({
                    'plot_idx': plot_idx,
                    'plot_area': plot_area,
                    'material_requirements': material_requirements
                })
            elif is_machinery_shortage:
                incomplete_plots_machinery.append({
                    'plot_idx': plot_idx,
                    'plot_area': plot_area,
                    'missing_machinery': missing_machinery_info,
                    'material_requirements': material_requirements
                })
            else:
                incomplete_plots_machinery.append({
                    'plot_idx': plot_idx,
                    'plot_area': plot_area,
                    'missing_machinery': missing_machinery_info,
                    'material_requirements': material_requirements
                })

        elif used_materials or used_machinery:
            materials_str = ", ".join(used_materials) if used_materials else "无"
            machinery_str = ", ".join(used_machinery) if used_machinery else "无"
            completed_plots_info.append({
                'plot_idx': plot_idx,
                'plot_area': plot_area,
                'materials_str': materials_str,
                'machinery_str': machinery_str
            })

    if completed_plots_info:
        print("\n=== 完成作业的地块 ===")
        for plot_info in completed_plots_info:
            plot_idx = plot_info['plot_idx']
            plot_area = plot_info['plot_area']
            materials_str = plot_info['materials_str']
            machinery_str = plot_info['machinery_str']
            print(f"地块 {plot_idx}: 面积 {plot_area:.2f}亩, 使用物料: {materials_str}, 使用农机具: {machinery_str}")

    if incomplete_plots_material:
        print("\n=== 因缺少物料导致的未完成作业地块 ===")
        for plot_info in incomplete_plots_material:
            plot_idx = plot_info['plot_idx']
            plot_area = plot_info['plot_area']
            material_requirements = plot_info['material_requirements']

            material_needs = []
            if 'fertilizer' in material_requirements and material_requirements['fertilizer'] != "土壤营养充足，无需施肥":
                fertilizer_info = material_requirements['fertilizer']
                if fertilizer_info == "肥料库存不足，任务已取消":
                    material_needs.append("肥料(库存不足)")
                elif fertilizer_info == "旋耕起垄任务未成功，施肥任务被取消":
                    material_needs.append("肥料(前置任务失败)")
                else:
                    material_needs.append(f"肥料({fertilizer_info})")

            if 'seeds' in material_requirements:
                seeds_info = material_requirements['seeds']
                if seeds_info == "种子库存不足，任务已取消":
                    material_needs.append("种子(库存不足)")
                elif seeds_info == "施肥任务未成功，播种任务被取消":
                    material_needs.append("种子(前置任务失败)")
                else:
                    material_needs.append(f"种子({seeds_info})")

            material_needs_str = ", ".join(material_needs) if material_needs else "无"
            print(f"地块 {plot_idx}: 面积 {plot_area:.2f}亩, 需要物料: {material_needs_str}")

    if incomplete_plots_machinery:
        print("\n=== 因缺少农机具导致的未完成作业地块 ===")
        for plot_info in incomplete_plots_machinery:
            plot_idx = plot_info['plot_idx']
            plot_area = plot_info['plot_area']
            missing_machinery = plot_info['missing_machinery']
            material_requirements = plot_info['material_requirements']

            material_needs = []
            if 'fertilizer' in material_requirements and material_requirements['fertilizer'] != "土壤营养充足，无需施肥":
                fertilizer_info = material_requirements['fertilizer']
                if fertilizer_info.startswith("施肥任务取消："):
                    material_needs.append("肥料(农机具不足导致取消)")
                else:
                    material_needs.append(f"肥料({fertilizer_info})")

            if 'seeds' in material_requirements:
                seeds_info = material_requirements['seeds']
                if seeds_info.startswith("播种任务取消："):
                    material_needs.append("种子(农机具不足导致取消)")
                else:
                    material_needs.append(f"种子({seeds_info})")

            material_needs_str = ", ".join(material_needs) if material_needs else "无"
            missing_machinery_str = ", ".join(missing_machinery) if missing_machinery else "未知"

            print(f"地块 {plot_idx}: 面积 {plot_area:.2f}亩, 缺少农机具: {missing_machinery_str}")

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

            machinery_shortage_tasks = []
            material_shortage_tasks = []

            for cancellation in cancellations:
                task_type = cancellation['task_type']
                reason = cancellation['reason']
                details = cancellation.get('details', '')

                if '库存不足' in reason:
                    material_shortage_tasks.append((task_type, reason, details))
                elif '无可用的' in reason:
                    machinery_shortage_tasks.append((task_type, reason, details))
                else:
                    if details:
                        print(f"  - {task_type}任务取消: {reason} ({details})")
                    else:
                        print(f"  - {task_type}任务取消: {reason}")

            for task_type, reason, details in machinery_shortage_tasks:
                if details:
                    print(f"  - {task_type}任务取消: {reason} ({details})")
                else:
                    print(f"  - {task_type}任务取消: {reason}")

            for task_type, reason, details in material_shortage_tasks:
                if details:
                    print(f"  - {task_type}任务取消: {reason} ({details})")
                else:
                    print(f"  - {task_type}任务取消: {reason}")

def print_missing_materials():
    global missing_materials_info
    if missing_materials_info:
        print("\n缺少的物料汇总：")
        print("由于以下物料库存不足或农机具不可用，导致部分任务无法执行：")
        warehouse = get_warehouse()

        material_shortages = {}
        machinery_shortages = {}

        for material_name, shortage_amount in missing_materials_info.items():
            if material_name.endswith('相关农机具'):
                machinery_shortages[material_name] = shortage_amount
            elif material_name in ['旋耕起垄机', '施肥机', '播种机', '施肥播种一体机', '旋耕起垄施肥一体机', '旋耕起垄播种一体机',
                                   '旋耕起垄施肥播种一体机']:

                machinery_shortages[material_name] = shortage_amount
            else:
                material_shortages[material_name] = shortage_amount

        if machinery_shortages:
            print("缺少的农机具:")
            for machinery_name, shortage_info in machinery_shortages.items():
                if machinery_name.endswith('相关农机具'):
                    print(f"  {machinery_name}: {shortage_info}")
                else:
                    print(f"  {machinery_name}: {shortage_info}")

        if material_shortages:
            if machinery_shortages:
                print("缺少的物料:")
            for material_name, shortage_amount in material_shortages.items():
                if material_name in ['氮肥', '磷肥', '钾肥']:
                    current_stock = warehouse.get_fertilizer_stock(material_name)
                    actual_shortage = max(0, shortage_amount - current_stock)
                    print(
                        f"  {material_name}: 缺少 {actual_shortage:.2f} 公斤 (需求 {shortage_amount:.2f} 公斤，剩余库存 {current_stock:.2f} 公斤)")
                elif material_name == '种子':
                    current_stock = warehouse.get_seed_stock()
                    actual_shortage = max(0, shortage_amount - current_stock)
                    print(
                        f"  {material_name}: 缺少 {actual_shortage:.2f} 克 (需求 {shortage_amount:.2f} 克，剩余库存 {current_stock:.2f} 克)")
                else:
                    print(f"  {material_name}: 缺少 {int(shortage_amount)} 瓶")
    else:
        pass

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
    cfs_machines, available_machines_cfs, cfs_numbers, cfs_machine = cfs_setup(env)
    cf_machines, available_machines_cf, cf_numbers, cf_machine = cf_setup(env)
    fs_machines, available_machines_fs, fs_numbers, fs_machine = fs_setup(env)
    cultivator_machines, available_machines_cult, cultivator_numbers, cultivator_machine = cultivator_setup(env)
    fertilizer_machines, available_machines_fert, fertilizer_numbers, fertilizer_machine = fertilizer_setup(env)
    seeder_machines, available_machines_seed, seeder_numbers, seeder_machine = seeder_setup(env)

    return {
        'cfs': (cfs_machines, available_machines_cfs, cfs_numbers, cfs_machine),
        'cf': (cf_machines, available_machines_cf, cf_numbers, cf_machine),
        'fs': (fs_machines, available_machines_fs, fs_numbers, fs_machine),
        'cult': (cultivator_machines, available_machines_cult, cultivator_numbers, cultivator_machine),
        'fert': (fertilizer_machines, available_machines_fert, fertilizer_numbers, fertilizer_machine),
        'seed': (seeder_machines, available_machines_seed, seeder_numbers, seeder_machine),
    }

def check_conditions(env, combo):
    precipitation_task = FarmingAgent_first(env, '降水量', priority=1, index=7, threshold_idx=7)
    temperature_task = FarmingAgent_first(env, '环境温度', priority=1, index=8, threshold_idx=8)
    wind_speed_task = FarmingAgent_first(env, '风速', priority=1, index=10, threshold_idx=10)
    humidity_task = FarmingAgent_first(env, '环境湿度', priority=1, index=9, threshold_idx=9)
    S_PH_task = FarmingAgent_first(env, '土壤PH值', priority=1, index=0, threshold_idx=0)
    S_temperature_task = FarmingAgent_first(env, '土壤温度', priority=1, index=1, threshold_idx=1)
    S_humidity_task = FarmingAgent_first(env, '土壤湿度', priority=1, index=2, threshold_idx=2)

    _metrics = []

    def check_single_condition_1(agent, combo):
        min_v, max_v = agent.get_threshold()
        val = combo[agent.index]
        passed = min_v <= val <= max_v
        _metrics.append({'name': agent.name, 'val': val, 'min': min_v,
                         'max': max_v, 'passed': passed, 'mode': 'range'})
        return passed

    def check_single_condition_2(agent, combo):
        min_v, max_v = agent.get_threshold()
        val = combo[agent.index]
        exceed = max_v <= val
        _metrics.append({'name': agent.name, 'val': val, 'min': min_v,
                         'max': max_v, 'passed': not exceed, 'mode': 'below_max'})
        return exceed

    conditions_ok = (check_single_condition_1(precipitation_task, combo) and
                     check_single_condition_1(temperature_task, combo) and
                     check_single_condition_1(humidity_task, combo) and
                     check_single_condition_1(wind_speed_task, combo) and
                     check_single_condition_1(S_temperature_task, combo) and
                     check_single_condition_1(S_PH_task, combo))
    humidity_exceed = check_single_condition_2(S_humidity_task, combo)

    print(build_condition_summary("天气与土壤适宜性评估", _metrics))

    if not conditions_ok or humidity_exceed:
        print(build_conclusion(False, ["天气或土壤状态未满足作业条件"]))
        return False
    return True

def check_task_priority_dependencies(tasks_to_execute):
    tasks_by_priority = {}
    for task in tasks_to_execute:
        priority = task.priority
        if priority not in tasks_by_priority:
            tasks_by_priority[priority] = []
        tasks_by_priority[priority].append(task)

    valid_tasks = tasks_to_execute

    return valid_tasks

def generate_tasks(env, combo, plot_area, plot_idx, machines=None):
    global missing_materials_info
    tasks_to_execute = []
    material_requirements = {}
    task_execution_status = {}

    soil_humidity_task = FarmingAgent(env, name1='灌溉', name2='土壤湿度', priority=0, machinery='灌溉系统',
                                      time_needed=150, index=2, threshold_idx=2)
    min_v, max_v = soil_humidity_task.get_threshold()
    val = combo[soil_humidity_task.index]
    if val <= min_v:
        tasks_to_execute.append(soil_humidity_task)
        task_execution_status['irrigation'] = True
    else:
        task_execution_status['irrigation'] = True

    rotary_tillage_bedding_status = get_rotary_tillage_bedding_status(plot_idx)
    seeding_status = get_seeding_status(plot_idx)

    soil_hardness_task = FarmingAgent(env, name1='旋耕起垄', name2='土壤硬度', priority=1, machinery='旋耕起垄机',
                                      time_needed=50, index=3, threshold_idx=3)
    min_v, max_v = soil_hardness_task.get_threshold()
    val = combo[soil_hardness_task.index]

    if rotary_tillage_bedding_status == 1:
        print(f"地块 {plot_idx} 已完成旋耕起垄，跳过旋耕起垄任务")
        task_execution_status['tillage'] = True
    elif seeding_status == 1:
        print(f"地块 {plot_idx} 播种状态为已播种，跳过旋耕起垄任务")
        task_execution_status['tillage'] = True
    else:
        need_tillage = val <= min_v
        if need_tillage:
            tasks_to_execute.append(soil_hardness_task)
            task_execution_status['tillage'] = True
        else:
            task_execution_status['tillage'] = True
    print(build_condition_summary("土壤耕作适宜性评估", [
        {'name': soil_hardness_task.name2, 'val': val, 'min': min_v,
         'max': max_v, 'passed': not (val <= min_v), 'mode': 'range'}
    ]))

    nitrogen_task = FarmingAgent(env, name1='施肥', name2='氮含量', priority=2, resource='氮肥', machinery='施肥机',
                                 time_needed=10, index=4, threshold_idx=4)
    phosphorus_task = FarmingAgent(env, name1='施肥', name2='磷含量', priority=2, resource='磷肥', machinery='施肥机',
                                   time_needed=10, index=5, threshold_idx=5)
    potassium_task = FarmingAgent(env, name1='施肥', name2='钾含量', priority=2, resource='钾肥', machinery='施肥机',
                                  time_needed=10, index=6, threshold_idx=6)

    min_n, max_n = nitrogen_task.get_threshold()
    val_n = combo[nitrogen_task.index]
    min_p, max_p = phosphorus_task.get_threshold()
    val_p = combo[phosphorus_task.index]
    min_k, max_k = potassium_task.get_threshold()
    val_k = combo[potassium_task.index]

    lacking_fertilizers = []
    if val_n <= min_n:
        lacking_fertilizers.append('氮肥')
    if val_p <= min_p:
        lacking_fertilizers.append('磷肥')
    if val_k <= min_k:
        lacking_fertilizers.append('钾肥')

    if not task_execution_status.get('tillage', False):
        print(f"施肥任务取消：前置旋耕起垄任务未成功")
        record_task_cancellation(plot_idx, 'prerequisite_failure', '施肥', '前置旋耕起垄任务未成功')
        task_execution_status['fertilization'] = False
        material_requirements['fertilizer'] = "旋耕起垄任务未成功，施肥任务被取消"
    else:
        if lacking_fertilizers:
            fertilizer_consumption = calculate_fertilizer_consumption(plot_area, lacking_fertilizers, plot_idx)

            fertilizer_names = '，'.join(lacking_fertilizers)
            fertilizer_task = FarmingAgent(env, name1=f'施肥（{fertilizer_names}）', name2='施肥', priority=2,
                                           machinery='施肥机', time_needed=10, index=None, threshold_idx=None)
            fertilizer_task.fertilizer_consumption = fertilizer_consumption
            tasks_to_execute.append(fertilizer_task)
            formatted_str = ", ".join(f"{k}: {float(v):.2f}公斤" for k, v in fertilizer_consumption.items())

            task_execution_status['fertilization'] = True
            material_requirements['fertilizer'] = formatted_str
            material_requirements['fertilizer_consumption'] = fertilizer_consumption
        else:
            task_execution_status['fertilization'] = True
            material_requirements['fertilizer'] = "土壤营养充足，无需施肥"

    print(build_nutrient_summary([
        ('氮含量', val_n, min_n, max_n, val_n <= min_n),
        ('磷含量', val_p, min_p, max_p, val_p <= min_p),
        ('钾含量', val_k, min_k, max_k, val_k <= min_k),
    ]))

    seeding_status = get_seeding_status(plot_idx)

    if seeding_status == 1:
        print(f"地块 {plot_idx} 播种状态为已播种，跳过播种任务")
        material_requirements['seeds'] = "已播种，跳过播种任务"
    elif not task_execution_status.get('fertilization', False):
        print(f"播种任务取消：前置施肥任务未成功")
        record_task_cancellation(plot_idx, 'prerequisite_failure', '播种', '前置施肥任务未成功')
        material_requirements['seeds'] = "施肥任务未成功，播种任务被取消"
    else:
        seed_consumption = calculate_seed_consumption(plot_area)

        sowing_task = FarmingAgent(env, name1='播种', name2='播种', priority=3, machinery='播种机', time_needed=100,
                                   index=None, threshold_idx=None)
        sowing_task.seed_consumption = seed_consumption
        tasks_to_execute.append(sowing_task)

        material_requirements['seeds'] = f"{seed_consumption:.2f}克"
        material_requirements['seed_consumption'] = seed_consumption

    print("生成任务列表: [" + ", ".join(task.name1 for task in tasks_to_execute) + "]")
    if not tasks_to_execute:
        print(build_conclusion(False, ["土壤墒情、硬度与养分均处于目标区间，未触发田间管理任务"]))

    validated_tasks = check_task_priority_dependencies(tasks_to_execute)

    if len(validated_tasks) != len(tasks_to_execute):
        removed_tasks = [task.name1 for task in tasks_to_execute if task not in validated_tasks]
        print(f"由于优先级依赖关系，已取消以下任务: [" + ", ".join(removed_tasks) + "]")
        print("最终任务列表: [" + ", ".join(task.name1 for task in validated_tasks) + "]")

    return validated_tasks, material_requirements


def get_machine_type_key(machine_type):
    machine_key_map = {
        '旋耕起垄施肥播种一体机': 'cfs',
        '旋耕起垄施肥一体机': 'cf',
        '施肥播种一体机': 'fs',
        '施肥机': 'fert',
        '播种机': 'seed',
        '旋耕起垄机': 'cult',
    }
    return machine_key_map.get(machine_type)

def print_machine_info(machines):
    for machine in machines:
        remaining_time_str = f"{machine.remaining_time}小时" if machine.status not in ['空闲', '维修中'] else "无"
        base_info = (f"{machine.name1}(型号：{machine.ID})状态：{machine.status}，剩余油量：{machine.oil_left}，当前任务：{machine.name2}，"
              f"剩余时间：{remaining_time_str}，建议作业效率：{machine.work_speed}亩/小时")

        if "播种机" in machine.name1:
            Sowing_depth = getattr(machine, 'Sowing_depth')
            line_count = getattr(machine, 'line_count')
            line_spacing = getattr(machine, 'line_spacing')
            plant_spacing = getattr(machine, 'plant_spacing')
            specific_info = f"，建议播种深度：{Sowing_depth}，建议行数：{line_count}，建议行距：{line_spacing}，建议株距：{plant_spacing}"
            print(base_info + specific_info)

        elif "施肥播种一体机" in machine.name1:
            Sowing_depth = getattr(machine, 'Sowing_depth')
            line_count = getattr(machine, 'line_count')
            line_spacing = getattr(machine, 'line_spacing')
            plant_spacing = getattr(machine, 'plant_spacing')
            specific_info = f"，建议播种深度：{Sowing_depth}，建议行数：{line_count}，建议行距：{line_spacing}，建议株距：{plant_spacing}"
            print(base_info + specific_info)

        elif "施肥机" in machine.name1:
            line_count = getattr(machine, 'line_count')
            line_spacing = getattr(machine, 'line_spacing')
            specific_info = f"，建议行数：{line_count}，建议行距：{line_spacing}"
            print(base_info + specific_info)

        elif "旋耕起垄机" in machine.name1:
            line_count = getattr(machine, 'line_count')
            line_spacing = getattr(machine, 'line_spacing')
            furrow_width = getattr(machine, 'furrow_width')
            specific_info = f"，建议垄数：{line_count}，建议垄距：{line_spacing}，建议垄宽：{furrow_width}"
            print(base_info + specific_info)

        elif "旋耕起垄施肥播种一体机" in machine.name1:
            Sowing_depth = getattr(machine, 'Sowing_depth')
            line_count = getattr(machine, 'line_count')
            line_spacing = getattr(machine, 'line_spacing')
            plant_spacing = getattr(machine, 'plant_spacing')
            furrow_width = getattr(machine, 'furrow_width')
            specific_info = f"，建议播种深度：{Sowing_depth}，建议行数：{line_count}，建议行距：{line_spacing}，建议垄宽：{furrow_width}，建议株距：{plant_spacing}"
            print(base_info + specific_info)

        elif "旋耕起垄施肥一体机" in machine.name1:
            line_count = getattr(machine, 'line_count')
            line_spacing = getattr(machine, 'line_spacing')
            furrow_width = getattr(machine, 'furrow_width')
            specific_info = f"，建议垄数：{line_count}，建议垄距：{line_spacing}，建议垄宽：{furrow_width}"
            print(base_info + specific_info)

        else:
            print(base_info)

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

def setup(env, request=None):
    from scheduling.route_distance import field_centers
    from scheduling.scenario import plan_scenario
    from scheduling.tillage_algorithm import get_tillage_allocation_result, TASK_NAME_MAP

    sync_environment_options_with_plot_count(template_idx=1, verbose=False)
    machines = initialize_machines(env)
    groups = {'旋耕起垄施肥播种一体机': 'cfs', '旋耕起垄施肥一体机': 'cf', '施肥播种一体机': 'fs', '施肥机': 'fert', '播种机': 'seed', '旋耕起垄机': 'cult'}
    observations = [next(iter(ZD(plot)), None) for plot in range(1, len(plot_areas) + 1)]
    env.allocation = plan_scenario(env, request, plot_areas, observations, machines, groups,
                  check_conditions, generate_tasks, get_tillage_allocation_result, TASK_NAME_MAP,
                  field_centers(), print_all_machines_status, "tillage")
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
