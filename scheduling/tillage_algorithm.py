import math
from typing import Dict, List, Tuple, Optional, Any
from dataclasses import dataclass
from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG

from scheduling.horizon import schedule_fields

MACHINE_STATUS_IDLE = '空闲'
MACHINE_STATUS_WORKING = '作业中'
MACHINE_STATUS_REFUELING = '加油中'
MACHINE_STATUS_PAUSED_WAITING = '暂停等待'


def _task_scoped_material_requirements(
    plot_mreq: Optional[Dict[str, Any]],
    task_type: str,
) -> Dict[str, Any]:
    try:
        if not isinstance(plot_mreq, dict) or not plot_mreq:
            return {}
        scoped: Dict[str, Any] = {}
        if task_type == 'fertilization':
            fc = plot_mreq.get('fertilizer_consumption')
            if isinstance(fc, dict) and fc:
                scoped['fertilizer_consumption'] = dict(fc)
        elif task_type == 'sowing':
            sc = plot_mreq.get('seed_consumption')
            if sc is not None:
                scoped['seed_consumption'] = sc
        return scoped
    except Exception:
        return {}


MACHINE_CAPABILITIES = {
    '旋耕起垄施肥播种一体机': {
        'tillage': True,
        'fertilization': True,
        'sowing': True,
        'is_composite': True,
        'capability_count': 3
    },
    '旋耕起垄施肥一体机': {
        'tillage': True,
        'fertilization': True,
        'sowing': False,
        'is_composite': True,
        'capability_count': 2
    },
    '施肥播种一体机': {
        'tillage': False,
        'fertilization': True,
        'sowing': True,
        'is_composite': True,
        'capability_count': 2
    },
    '旋耕起垄机': {
        'tillage': True,
        'fertilization': False,
        'sowing': False,
        'is_composite': False,
        'capability_count': 1
    },
    '施肥机': {
        'tillage': False,
        'fertilization': True,
        'sowing': False,
        'is_composite': False,
        'capability_count': 1
    },
    '播种机': {
        'tillage': False,
        'fertilization': False,
        'sowing': True,
        'is_composite': False,
        'capability_count': 1
    }
}


TASK_DEPENDENCIES = {
    'fertilization': ['tillage'],
    'sowing': ['tillage', 'fertilization']
}


TASK_NAME_MAP = {
    'tillage': '旋耕起垄',
    'fertilization': '施肥',
    'sowing': '播种'
}


MACHINE_NAME_TO_CONFIG_KEY = {
    '旋耕起垄施肥播种一体机': 'cfs_machine',
    '旋耕起垄施肥一体机': 'cf_machine',
    '施肥播种一体机': 'fs_machine',
    '旋耕起垄机': 'cultivator_machine',
    '施肥机': 'fertilizer_machine',
    '播种机': 'seeder_machine',
    '植保机': 'zb_machine',
    '无人机': 'wrj_machine',
    '收获机': 'harvester_n_machine',
    '带存储装置收获机': 'harvester_machine',
    '运输车': 'yun_machine',
    '移栽机': 'yz_machine'
}


def get_machine_params(machine) -> Dict[str, float]:
    machine_name = getattr(machine, 'name1', '')

    for key in MACHINE_NAME_TO_CONFIG_KEY.keys():
        if machine_name.startswith(key):
            machine_name = key
            break

    config_key = MACHINE_NAME_TO_CONFIG_KEY.get(machine_name)

    config = MACHINE_CAPACITY_CONFIG.get(config_key, {})

    from scheduling.resource_constraints import operating_rates
    return operating_rates(machine, config)


def calculate_distance(pos1: Optional[Tuple[float, float]],
                      pos2: Optional[Tuple[float, float]]) -> float:

    if pos1 is None or pos2 is None:
        return 0.0

    dx = pos1[0] - pos2[0]
    dy = pos1[1] - pos2[1]
    distance_px = math.sqrt(dx * dx + dy * dy)

    pixels_per_meter = 0.982
    distance_m = distance_px / pixels_per_meter
    return distance_m


def load_plot_positions(json_path: str) -> Dict[int, Tuple[float, float]]:
    import json
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return {int(k): tuple(v) for k, v in data.items()}
    except FileNotFoundError:
        print(f"警告：地块位置文件 {json_path} 未找到，将使用默认位置")
        return {}
    except Exception as e:
        print(f"错误：加载地块位置文件失败 - {e}")
        return {}

def get_machine_capabilities(machine) -> Dict[str, bool]:
    machine_type = machine.ID if hasattr(machine, 'ID') else str(machine)

    if machine_type in MACHINE_CAPABILITIES:
        return MACHINE_CAPABILITIES[machine_type].copy()

    capabilities = {
        'tillage': '旋耕' in machine_type,
        'fertilization': '施肥' in machine_type,
        'sowing': '播种' in machine_type,
        'pest_control': '无人机' in machine_type or '植保' in machine_type,
        'is_composite': False,
        'capability_count': 0
    }

    capabilities['capability_count'] = sum([
        capabilities['tillage'],
        capabilities['fertilization'],
        capabilities['sowing'],
        capabilities['pest_control']
    ])

    capabilities['is_composite'] = capabilities['capability_count'] > 1

    return capabilities

def get_all_task_types_for_machine(machine) -> List[str]:
    capabilities = get_machine_capabilities(machine)

    task_types = []
    for task_type in ['tillage', 'fertilization', 'sowing', 'pest_control']:
        if capabilities.get(task_type, False):
            task_types.append(task_type)

    return task_types

def get_all_task_types_for_machine_type(machine_type: str) -> List[str]:
    if machine_type in MACHINE_CAPABILITIES:
        capabilities = MACHINE_CAPABILITIES[machine_type]
        task_types = []
        for task_type in ['tillage', 'fertilization', 'sowing', 'pest_control']:
            if capabilities.get(task_type, False):
                task_types.append(task_type)
        return task_types

    if machine_type in MACHINE_CAPACITY_CONFIG:
        config = MACHINE_CAPACITY_CONFIG[machine_type]
        machine_name = config.get('name', '')

        if machine_name in MACHINE_CAPABILITIES:
            capabilities = MACHINE_CAPABILITIES[machine_name]
            task_types = []
            for task_type in ['tillage', 'fertilization', 'sowing', 'pest_control']:
                if capabilities.get(task_type, False):
                    task_types.append(task_type)
            return task_types

    task_types = []
    if '旋耕' in machine_type:
        task_types.append('tillage')
    if '施肥' in machine_type:
        task_types.append('fertilization')
    if '播种' in machine_type:
        task_types.append('sowing')
    if '无人机' in machine_type or '植保' in machine_type:
        task_types.append('pest_control')

    return task_types

def get_machine_task_type(machine) -> Optional[str]:
    capabilities = get_machine_capabilities(machine)

    if capabilities.get('tillage', False):
        return 'tillage'
    elif capabilities.get('fertilization', False):
        return 'fertilization'
    elif capabilities.get('sowing', False):
        return 'sowing'
    elif capabilities.get('pest_control', False):
        return 'pest_control'

    return None

def get_task_type_for_machine_type(machine_type: str) -> Optional[str]:
    if machine_type in MACHINE_CAPABILITIES:
        capabilities = MACHINE_CAPABILITIES[machine_type]

        if capabilities.get('tillage', False):
            return 'tillage'
        elif capabilities.get('fertilization', False):
            return 'fertilization'
        elif capabilities.get('sowing', False):
            return 'sowing'
        elif capabilities.get('pest_control', False):
            return 'pest_control'

    if '旋耕' in machine_type:
        return 'tillage'
    elif '施肥' in machine_type:
        return 'fertilization'
    elif '播种' in machine_type:
        return 'sowing'
    elif '无人机' in machine_type or '植保' in machine_type:
        return 'pest_control'

    return None

def is_composite_machine(machine) -> bool:
    capabilities = get_machine_capabilities(machine)
    return capabilities.get('is_composite', False)

def calculate_machine_available_time(machine, current_time: float) -> float:
    status = machine.status

    if status == MACHINE_STATUS_IDLE:
        return current_time

    if status == MACHINE_STATUS_WORKING:
        remaining_time = None

        if hasattr(machine, 'remaining_time') and machine.remaining_time is not None:
            remaining_time = machine.remaining_time

        elif hasattr(machine, 'current_tasks') and machine.current_tasks:
            for task_type, task_info in machine.current_tasks.items():
                if 'completion_time' in task_info:
                    remaining_time = task_info['completion_time']
                    break

                elif 'start_time' in task_info and 'work_time' in task_info:
                    remaining_time = task_info['start_time'] + task_info['work_time']
                    break

        if remaining_time is not None:
            if remaining_time > current_time:
                return remaining_time
            else:
                return current_time
        else:
            return current_time + 1.0

    if status == MACHINE_STATUS_REFUELING:
        if hasattr(machine, 'refuel_complete_time') and machine.refuel_complete_time is not None:
            refuel_complete_time = machine.refuel_complete_time
            if refuel_complete_time > current_time:
                return refuel_complete_time
            else:
                return current_time

        elif hasattr(machine, 'remaining_time') and machine.remaining_time is not None:
            remaining_time = machine.remaining_time
            if remaining_time > current_time:
                return remaining_time
            else:
                return current_time
        else:
            return current_time + 1.0

    if status == MACHINE_STATUS_PAUSED_WAITING:
        return current_time + 1.0

    return current_time

def get_machine_detailed_availability(machine, current_time: float) -> Dict[str, Any]:
    available_time = calculate_machine_available_time(machine, current_time)
    wait_time = max(0, available_time - current_time)

    current_plot = None
    currently_working_plot = None

    if hasattr(machine, 'current_plot') and machine.current_plot is not None:
        current_plot = machine.current_plot

        if machine.status == MACHINE_STATUS_WORKING:
            currently_working_plot = machine.current_plot
    elif hasattr(machine, 'current_tasks'):
        for task_type, task_info in machine.current_tasks.items():
            if 'plot_idx' in task_info:
                if current_plot is None:
                    current_plot = task_info['plot_idx']

                if machine.status == MACHINE_STATUS_WORKING and currently_working_plot is None:
                    currently_working_plot = task_info['plot_idx']

    return {
        'available_time': available_time,
        'wait_time': wait_time,
        'current_status': machine.status,
        'current_plot': current_plot,
        'currently_working_plot': currently_working_plot,
        'machine_name': getattr(machine, 'name1', '未知农机')
    }

def check_reallocation_trigger(
    all_machines_dict: Dict,
    waiting_plots: List[int],
    waiting_to_start_plots: Optional[List[int]] = None,
    current_time: Optional[float] = None
) -> Tuple[bool, str]:
    idle_machines = []
    for machine_type, machines_list in all_machines_dict.items():
        idle_machines.extend([m for m in machines_list if m.status == MACHINE_STATUS_IDLE])

    has_waiting = bool(waiting_plots or (waiting_to_start_plots and len(waiting_to_start_plots) > 0))

    if idle_machines and has_waiting:
        time_str = f"{current_time:.2f}" if current_time is not None else "未知"
        reason = f"检测到{len(idle_machines)}台空闲农机和{len(waiting_plots)}个等待地块（时间: {time_str}）"
        return True, reason

    return False, "不满足重新分配条件"

def cancel_previous_allocation(
    plot_idx: int,
    machines: List[Any],
    plot_completion_status: Dict,
    current_time: float,
    verbose: bool = False,
    all_machines_dict: Optional[Dict] = None
) -> None:
    for machine_input in machines:
        if machine_input is None:
            if verbose:
                print(f"[WARNING] cancel_previous_allocation: 跳过 None 值农机（地块{plot_idx}）")
            continue

        machine = machine_input
        if isinstance(machine_input, str):
            if not all_machines_dict:
                if verbose:
                    print(f"[ERROR] cancel_previous_allocation: 收到农机ID字符串'{machine_input}'但未提供all_machines_dict参数")
                continue

            machine_obj = None
            for machine_type, machine_list in all_machines_dict.items():
                for m in machine_list:
                    machine_id = getattr(m, 'name1', None) or getattr(m, 'name', None) or getattr(m, 'id', None)
                    if machine_id == machine_input:
                        machine_obj = m
                        break
                if machine_obj:
                    break

            if not machine_obj:
                if verbose:
                    print(f"[WARNING] cancel_previous_allocation: 未找到ID为'{machine_input}'的农机对象")
                continue

            machine = machine_obj

        if machine is None:
            if verbose:
                print(f"[ERROR] cancel_previous_allocation: machine_materials 解析后仍为 None，跳过（地块{plot_idx}）")
            continue

        machine_name = getattr(machine, 'name1', '未知农机')

        machine_has_other_tasks = False
        other_tasks_info = []
        tasks_to_clear = []

        if hasattr(machine, 'current_tasks') and machine.current_tasks:
            for task_type, task_info in machine.current_tasks.items():
                if not task_type or task_type not in TASK_NAME_MAP:
                    if verbose:
                        print(f"[WARNING] {machine_name}: 发现无效任务类型'{task_type}'，已跳过")
                    continue

                if not isinstance(task_info, dict) or 'plot_idx' not in task_info:
                    if verbose:
                        print(f"[WARNING] {machine_name}: 任务'{task_type}'的信息无效，已跳过")
                    continue

                if task_info.get('plot_idx') == plot_idx:
                    tasks_to_clear.append(task_type)
                else:
                    other_plot = task_info.get('plot_idx', '?')

                    if other_plot is None:
                        if verbose:
                            task_name_cn = TASK_NAME_MAP.get(task_type, task_type)
                            print(f"[WARNING] {machine_name}: 任务'{task_name_cn}'的plot_idx为None，已跳过")
                        continue

                    machine_has_other_tasks = True
                    task_name_cn = TASK_NAME_MAP.get(task_type, task_type)
                    other_tasks_info.append(f"{task_name_cn}(地块{other_plot})")

        prev_status = getattr(machine, 'status_before_allocated', MACHINE_STATUS_IDLE)

        if machine_has_other_tasks:
            if prev_status == MACHINE_STATUS_WORKING:
                machine.status = MACHINE_STATUS_WORKING
                prev_remaining_time = getattr(machine, 'remaining_time_before_allocated', None)
                if prev_remaining_time is not None:
                    machine.remaining_time = prev_remaining_time

                if verbose:
                    print(f"[取消分配] {machine_name}: 恢复为作业中（还有其他任务：{', '.join(other_tasks_info)}）")
            else:
                machine.status = MACHINE_STATUS_WORKING

                if verbose:
                    print(f"[取消分配] {machine_name}: 恢复为作业中（还有其他任务：{', '.join(other_tasks_info)}）")
        else:
            if prev_status == MACHINE_STATUS_WORKING:
                prev_remaining_time = getattr(machine, 'remaining_time_before_allocated', None)
                if prev_remaining_time and current_time < prev_remaining_time:
                    machine.status = MACHINE_STATUS_WORKING
                    if prev_remaining_time is not None:
                        machine.remaining_time = prev_remaining_time

                    if verbose:
                        print(f"[取消分配] {machine_name}: 恢复为作业中（作业未完成）")
                else:
                    machine.status = MACHINE_STATUS_IDLE
                    machine.remaining_time = current_time

                    if verbose:
                        print(f"[取消分配] {machine_name}: 作业已完成，恢复为空闲")
            else:
                machine.status = MACHINE_STATUS_IDLE
                machine.remaining_time = current_time

                if verbose:
                    print(f"[取消分配] {machine_name}: 恢复为空闲")

        for task_type_to_clear in tasks_to_clear:
            if hasattr(machine, 'current_tasks') and task_type_to_clear in machine.current_tasks:
                task_info = machine.current_tasks[task_type_to_clear]
                if verbose:
                    print(f"[取消分配] {machine_name}: 移除任务 {task_type_to_clear}（地块{task_info.get('plot_idx')}）")
                machine.current_tasks.pop(task_type_to_clear, None)

        if hasattr(machine, 'status_before_allocated'):
            delattr(machine, 'status_before_allocated')
        if hasattr(machine, 'remaining_time_before_allocated'):
            delattr(machine, 'remaining_time_before_allocated')

        if plot_idx in plot_completion_status and 'tasks' in plot_completion_status[plot_idx]:
            task_type = get_machine_task_type(machine)
            if task_type and task_type in plot_completion_status[plot_idx]['tasks']:
                task_status = plot_completion_status[plot_idx]['tasks'][task_type]

                task_status['assigned'] = False
                task_status['in_progress'] = False
                task_status['process_started'] = False
                task_status['machine_materials'] = None

                if verbose:
                    task_name_cn = TASK_NAME_MAP.get(task_type, task_type)
                    print(f"[取消分配] 地块{plot_idx} {task_name_cn}任务: 重置进程标志")

                if hasattr(machine, 'current_task_cancellation_token'):
                    machine.current_task_cancellation_token += 1
                else:
                    machine.current_task_cancellation_token = 1

                if verbose:
                    print(f"[取消分配] {machine_name}: 递增取消令牌为 {machine.current_task_cancellation_token}")

def print_machinery_availability(
    all_machines_dict: Dict,
    current_time: float,
    plot_completion_status: Optional[Dict] = None
) -> None:
    print("可用农机具情况（含预计空闲时间）：")

    for machine_type, machines in all_machines_dict.items():
        if not machines:
            continue

        idle_machines_info = []
        working_machines_info = []
        refueling_machines_info = []

        for machine in machines:
            machine_name = getattr(machine, 'name1', '未知农机')
            oil_left = getattr(machine, 'oil_left', 0.0)

            if machine.status == MACHINE_STATUS_IDLE:
                idle_machines_info.append(f"{machine_name}（油量{oil_left:.1f}升）")

            elif machine.status == MACHINE_STATUS_WORKING:
                working_plot = None
                if hasattr(machine, 'current_tasks'):
                    for task_info in machine.current_tasks.values():
                        if 'plot_idx' in task_info:
                            working_plot = task_info['plot_idx']
                            break

                wait_time = 0.0
                available_time = current_time
                if hasattr(machine, 'remaining_time') and machine.remaining_time > 0:
                    wait_time = machine.remaining_time
                    available_time = current_time + wait_time

                plot_info = f"地块{working_plot}" if working_plot is not None else "未知任务"
                working_machines_info.append(
                    f"{machine_name}(状态:作业中, {plot_info}, "
                    f"预计{wait_time:.2f}h后空闲[时间{available_time:.2f}])"
                )

            elif machine.status == MACHINE_STATUS_REFUELING:
                wait_time = 0.5
                available_time = current_time + wait_time
                refueling_machines_info.append(
                    f"{machine_name}(加油中, 预计{wait_time:.2f}h后可用[时间{available_time:.2f}])"
                )

        if idle_machines_info:
            print(f"  {machine_type}: {len(idle_machines_info)}台立即可用 - {', '.join(idle_machines_info)}")

        if working_machines_info:
            print(f"  {machine_type}: {'; '.join(working_machines_info)}")

        if refueling_machines_info:
            print(f"  {machine_type}: {'; '.join(refueling_machines_info)}")

def get_missing_task_types(plot_idx: int,
                          plot_completion_status: Optional[Dict] = None,
                          verbose: bool = False) -> List[str]:

    if plot_completion_status is None or plot_idx not in plot_completion_status:
        if verbose:
            print(f"[get_missing_task_types] 地块{plot_idx}: plot_completion_status为None或地块不存在，返回默认任务列表")
        return ['tillage', 'fertilization', 'sowing']

    status = plot_completion_status[plot_idx]
    missing_tasks = []

    if 'tasks' in status:
        for task_type in ['tillage', 'fertilization', 'sowing']:
            task_status = status['tasks'].get(task_type, {})

            if task_status.get('required', False) and not task_status.get('completed', False):
                if task_status.get('paused', False):
                    missing_tasks.append(task_type)
                    if verbose:
                        print(f"  → {task_type}被识别为缺失任务（暂停状态）")
                    continue

                if not task_status.get('in_progress', False):
                    missing_tasks.append(task_type)
                    if verbose:
                        print(f"  → {task_type}被识别为缺失任务")
    else:
        if verbose:
            print(f"[get_missing_task_types] 地块{plot_idx}: 使用旧格式（无tasks字典），返回默认任务列表")
        return ['tillage', 'fertilization', 'sowing']

    if not missing_tasks and verbose:
        has_any_required = any(
            status['tasks'].get(t, {}).get('required', False)
            for t in ['tillage', 'fertilization', 'sowing']
        )
        if has_any_required:
            print(f"[get_missing_task_types] 地块{plot_idx}: 未发现缺失任务，但地块有必需任务，可能所有任务都在执行中")

    if verbose:
        print(f"[get_missing_task_types] 地块{plot_idx}最终缺失任务: {missing_tasks}")

    return missing_tasks

def check_plot_completion(plot_idx: int,
                         plot_completion_status: Optional[Dict] = None) -> bool:

    if plot_completion_status is None or plot_idx not in plot_completion_status:
        return False

    status = plot_completion_status[plot_idx]

    if 'tasks' in status:
        for task_name, task_info in status['tasks'].items():
            if task_info.get('required', False) and not task_info.get('completed', False):
                return False

    return True



def get_tillage_allocation_result(
    available_machines: Dict[str, List[Any]],
    waiting_plots: List[int],
    plot_areas: List[float],
    current_time: float,
    plot_positions: Optional[Dict[int, Tuple[float, float]]] = None,
    plot_completion_status: Optional[Dict] = None,
    verbose: bool = False,
    enable_reallocation: bool = False,
    waiting_to_start_plots: Optional[List[int]] = None,
    all_machines_dict: Optional[Dict] = None,
    operation_scenario: str = 'routine',
    plot_material_requirements: Optional[Dict[int, Dict]] = None,
    *, inventory=None, admitted=None, iterations=25_000,
) -> Dict[int, Dict[str, Dict]]:
    def tasks_for(plot, area):
        return ["tillage", "fertilization", "sowing"], (plot_material_requirements or {}).get(plot, {})

    def material_for(task, materials, plot, area):
        req = _task_scoped_material_requirements(materials, task)
        if task == "sowing" and not req:
            from machine_materials.warehouse import calculate_seed_consumption
            req["seed_consumption"] = calculate_seed_consumption(area)
        if task == "fertilization" and not req:
            return None
        return req

    plots = set(waiting_plots)
    if enable_reallocation:
        plots.update(waiting_to_start_plots or [])
    return schedule_fields(available_machines, plots, plot_areas, current_time,
                             plot_positions, plot_completion_status, tasks_for,
                             get_all_task_types_for_machine_type, get_machine_params,
                             calculate_distance, TASK_NAME_MAP, material_for,
                             inventory=inventory, admitted=admitted, iterations=iterations)
