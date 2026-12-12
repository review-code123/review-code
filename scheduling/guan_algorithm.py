import math
import re
from typing import Dict, List, Tuple, Optional, Any
from dataclasses import dataclass
from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG

from scheduling.horizon import schedule_fields

from scheduling.agronomy_report import build_nutrient_summary

MACHINE_STATUS_IDLE = '空闲'
MACHINE_STATUS_WORKING = '作业中'
MACHINE_STATUS_REFUELING = '加油中'
MACHINE_STATUS_PAUSED_WAITING = '暂停等待'


def _guan_task_scoped_material_requirements(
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
        elif task_type == 'pest_control':
            pc = plot_mreq.get('pesticide_consumption')
            if isinstance(pc, dict) and pc:
                scoped['pesticide_consumption'] = dict(pc)
        return scoped
    except Exception:
        return {}


GUAN_MACHINE_CAPABILITIES = {
    '施肥机': {
        'fertilization': True,
        'pest_control': False,
        'is_composite': False,
        'capability_count': 1
    },
    '植保机': {
        'fertilization': False,
        'pest_control': True,
        'is_composite': False,
        'capability_count': 1
    },
    '无人机': {
        'fertilization': False,
        'pest_control': True,
        'is_composite': False,
        'capability_count': 1
    },
}


GUAN_TASK_NAME_MAP = {
    'fertilization': '施肥',
    'pest_control': '植保',
}


GUAN_MACHINE_NAME_TO_CONFIG_KEY = {
    '施肥机': 'fertilizer_machine',
    '植保机': 'zb_machine',
    '无人机': 'wrj_machine',
}


def get_machine_params(machine) -> Dict[str, float]:
    machine_name = getattr(machine, 'name1', '')

    for key in GUAN_MACHINE_NAME_TO_CONFIG_KEY.keys():
        if machine_name.startswith(key):
            machine_name = key
            break

    config_key = GUAN_MACHINE_NAME_TO_CONFIG_KEY.get(machine_name)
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

    if machine.status == MACHINE_STATUS_WORKING and hasattr(machine, 'current_tasks') and machine.current_tasks:
        for task_type, task_info in machine.current_tasks.items():
            if 'plot_idx' in task_info:
                currently_working_plot = task_info['plot_idx']
                break

    return {
        'available_time': available_time,
        'wait_time': wait_time,
        'current_status': machine.status,
        'current_plot': current_plot,
        'currently_working_plot': currently_working_plot
    }

def get_guan_machine_capabilities(machine) -> Dict[str, bool]:
    machine_name = getattr(machine, 'name1', '')

    for key in GUAN_MACHINE_CAPABILITIES.keys():
        if machine_name.startswith(key):
            return GUAN_MACHINE_CAPABILITIES[key].copy()

    capabilities = {
        'fertilization': '施肥' in machine_name,
        'pest_control': '无人机' in machine_name or '植保' in machine_name,
        'is_composite': False,
        'capability_count': 0
    }
    capabilities['capability_count'] = sum([
        capabilities['fertilization'],
        capabilities['pest_control']
    ])
    return capabilities

def get_all_task_types_for_guan_machine_type(machine_type: str) -> List[str]:
    if machine_type in GUAN_MACHINE_CAPABILITIES:
        capabilities = GUAN_MACHINE_CAPABILITIES[machine_type]
        task_types = []
        for task_type in ['fertilization', 'pest_control']:
            if capabilities.get(task_type, False):
                task_types.append(task_type)
        return task_types

    task_types = []
    if '施肥' in machine_type:
        task_types.append('fertilization')
    if '无人机' in machine_type or '植保' in machine_type:
        task_types.append('pest_control')
    return task_types

def check_field_conditions(combo: List, thresholds_data: List) -> bool:
    if not thresholds_data or len(combo) < 11:
        return True

    def get_threshold(idx):
        if idx < len(thresholds_data):
            return thresholds_data[idx]
        return (float('-inf'), float('inf'))

    def check_in_range(val, idx):
        if val == '无数据':
            return True
        min_v, max_v = get_threshold(idx)
        return min_v <= float(val) <= max_v

    def check_exceeds(val, idx):
        if val == '无数据':
            return False
        min_v, max_v = get_threshold(idx)
        return float(val) > max_v

    conditions_ok = (
        check_in_range(combo[7], 7) and
        check_in_range(combo[8], 8) and
        check_in_range(combo[9], 9) and
        check_in_range(combo[10], 10) and
        check_in_range(combo[1], 1) and
        check_in_range(combo[0], 0)
    )

    soil_humidity_ok = not check_exceeds(combo[2], 2)

    if not conditions_ok or not soil_humidity_ok:
        print("环境条件不满足，任务结束。")
        return False
    return True

def generate_field_tasks(
    combo: List,
    plot_area: float,
    plot_idx: int,
    thresholds_data: List,
    zd_operation_config: Optional[Dict] = None
) -> Tuple[List[str], Dict]:
    task_types = []
    material_requirements = {}

    def get_threshold(idx):
        if thresholds_data and idx < len(thresholds_data):
            return thresholds_data[idx]
        return (float('-inf'), float('inf'))

    min_n, max_n = get_threshold(4)
    min_p, max_p = get_threshold(5)
    min_k, max_k = get_threshold(6)

    val_n = combo[4] if combo[4] != '无数据' else (min_n + max_n) / 2
    val_p = combo[5] if combo[5] != '无数据' else (min_p + max_p) / 2
    val_k = combo[6] if combo[6] != '无数据' else (min_k + max_k) / 2

    lacking_fertilizers = []
    if float(val_n) <= min_n:
        lacking_fertilizers.append('氮肥')
    if float(val_p) <= min_p:
        lacking_fertilizers.append('磷肥')
    if float(val_k) <= min_k:
        lacking_fertilizers.append('钾肥')

    print(build_nutrient_summary([
        ('氮含量', float(val_n), min_n, max_n, float(val_n) <= min_n),
        ('磷含量', float(val_p), min_p, max_p, float(val_p) <= min_p),
        ('钾含量', float(val_k), min_k, max_k, float(val_k) <= min_k),
    ]))

    if lacking_fertilizers:
        try:
            from machine_materials.warehouse import calculate_fertilizer_consumption
            fertilizer_consumption = calculate_fertilizer_consumption(plot_area, lacking_fertilizers, plot_idx)
        except ImportError:
            fertilizer_consumption = {f: plot_area * 0.5 for f in lacking_fertilizers}

        fertilizer_names = '，'.join(lacking_fertilizers)
        formatted_str = ", ".join(f"{k}: {float(v):.2f}公斤" for k, v in fertilizer_consumption.items())
        print(f"施肥任务：需要肥料 {formatted_str}")

        task_types.append('fertilization')
        material_requirements['fertilizer'] = formatted_str
        material_requirements['fertilizer_consumption'] = fertilizer_consumption
    else:
        material_requirements['fertilizer'] = "土壤营养充足，无需施肥"

    has_disease = False
    disease = None

    if plot_idx is not None and zd_operation_config is not None:
        env_options = zd_operation_config.get('environment_options', {})
        plot_config = env_options.get(plot_idx, {})
        disease_config = plot_config.get('disease_config', {})

        has_disease = disease_config.get('has_disease', False)
        disease = disease_config.get('disease_type', None)

        if len(combo) > 13:
            print(f"叶片黄化程度：{combo[12]},根部膨大程度：{combo[13]}")

        print(f"地块 {plot_idx} 病害配置：{'有病害' if has_disease else '无病害'}" +
              (f"，病害类型：{disease}" if has_disease and disease else ""))

    if has_disease and disease:
        try:
            from machine_materials.warehouse import calculate_pesticide_consumption
            pesticide_consumption = calculate_pesticide_consumption(plot_area, disease)
        except ImportError:
            pesticide_consumption = {disease: plot_area * 0.3}

        if pesticide_consumption:
            formatted_str = ", ".join(f"{k}: {float(v):.2f}瓶" for k, v in pesticide_consumption.items())
            print(f"植保任务：防治{disease}，需要农药：{formatted_str}")

            task_types.append('pest_control')
            material_requirements['pesticide'] = formatted_str
            material_requirements['pesticide_consumption'] = pesticide_consumption
            material_requirements['disease_type'] = disease
    else:
        material_requirements['pesticide'] = "无病害发生，无需植保"

    print("生成任务列表: [" + ", ".join(GUAN_TASK_NAME_MAP.get(t, t) for t in task_types) + "]")
    return task_types, material_requirements

def select_field_machinery(task_types: List[str]) -> List[List[str]]:
    machinery_options = []

    has_fertilization = 'fertilization' in task_types
    has_pest_control = 'pest_control' in task_types

    if has_fertilization and has_pest_control:
        machinery_options.append(['施肥机', '无人机'])

        machinery_options.append(['施肥机', '植保机'])
    else:
        if has_fertilization:
            machinery_options.append(['施肥机'])

        if has_pest_control:
            machinery_options.append(['无人机'])
            machinery_options.append(['植保机'])

    return machinery_options


def get_missing_guan_task_types(
    plot_idx: int,
    plot_completion_status: Dict,
    verbose: bool = False
) -> List[str]:
    if plot_idx not in plot_completion_status:
        return []

    status = plot_completion_status[plot_idx]

    if 'tasks' not in status:
        return []

    missing_tasks = []
    for task_type, task_info in status['tasks'].items():
        if task_type not in ('fertilization', 'pest_control'):
            continue
        required = task_info.get('required', False)
        completed = task_info.get('completed', False)
        in_progress = task_info.get('in_progress', False)
        assigned = task_info.get('assigned', False)

        if required and not completed and not in_progress and not assigned:
            missing_tasks.append(task_type)

    return missing_tasks

def cancel_previous_guan_allocation(
    plot_idx: int,
    machines_to_cancel: List,
    plot_completion_status: Dict,
    current_time: float,
    verbose: bool = False,
    all_machines_dict: Optional[Dict] = None
):
    for machine in machines_to_cancel:
        if machine is None:
            continue

        machine.status = MACHINE_STATUS_IDLE
        if hasattr(machine, 'current_tasks'):
            machine.current_tasks = {}
        if hasattr(machine, 'remaining_time'):
            machine.remaining_time = current_time

        machine_name = getattr(machine, 'name1', '未知')
        if verbose:
            print(f"[取消分配] 农机{machine_name} 状态恢复为空闲")

        if all_machines_dict is not None:
            for mtype, mlist in all_machines_dict.items():
                if machine_name.startswith(mtype) or mtype in machine_name:
                    if machine not in mlist:
                        mlist.append(machine)
                    break

def get_guan_allocation_result(
    available_machines: Dict[str, List[Any]],
    waiting_plots: List[int],
    plot_areas: List[float],
    current_time: float,
    plot_soil_conditions: Optional[Dict] = None,
    plot_positions: Optional[Dict[int, Tuple[float, float]]] = None,
    plot_completion_status: Optional[Dict] = None,
    verbose: bool = False,
    enable_reallocation: bool = False,
    waiting_to_start_plots: Optional[List[int]] = None,
    all_machines_dict: Optional[Dict] = None,
    operation_scenario: str = 'routine',
    *, inventory=None, admitted=None, iterations=25_000,
) -> Dict[int, Dict[str, Dict]]:
    def tasks_for(plot, area):
        data = (plot_soil_conditions or {}).get(plot, {})
        if data.get("combo"):
            tasks, req = generate_field_tasks(data["combo"], area, plot, data.get("thresholds", []),
                                             data.get("zd_operation_config"))
            return tasks, data.get("material_requirements") or req
        return list(GUAN_TASK_NAME_MAP), data.get("material_requirements", {})

    def material_for(task, materials, plot, area):
        return _guan_task_scoped_material_requirements(materials, task) or None

    plots = set(waiting_plots)
    if enable_reallocation:
        plots.update(waiting_to_start_plots or [])
    return schedule_fields(available_machines, plots, plot_areas, current_time,
                             plot_positions, plot_completion_status, tasks_for,
                             get_all_task_types_for_guan_machine_type, get_machine_params,
                             calculate_distance, GUAN_TASK_NAME_MAP, material_for,
                             inventory=inventory, admitted=admitted, iterations=iterations)
