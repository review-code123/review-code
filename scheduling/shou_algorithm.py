import math
import re
from typing import Dict, List, Tuple, Optional, Any
from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG

from scheduling.horizon import schedule_fields

MACHINE_STATUS_IDLE = '空闲'
MACHINE_STATUS_WORKING = '作业中'
MACHINE_STATUS_REFUELING = '加油中'
MACHINE_STATUS_PAUSED_WAITING = '暂停等待'


SHOU_MACHINE_CAPABILITIES = {
    '带存储装置收获机': {
        'harvest': True,
        'is_composite': False,
        'capability_count': 1
    },
    '收获机': {
        'harvest': True,
        'is_composite': False,
        'capability_count': 1
    },
    '运输车': {
        'harvest': True,
        'is_composite': False,
        'capability_count': 1
    },
}


SHOU_TASK_NAME_MAP = {
    'harvest': '收获',
}


SHOU_MACHINE_NAME_TO_CONFIG_KEY = {
    '带存储装置收获机': 'harvester_machine',
    '收获机': 'harvester_n_machine',
    '运输车': 'yun_machine',
}


def get_machine_params(machine) -> Dict[str, float]:
    machine_name = getattr(machine, 'name1', '')
    for key in SHOU_MACHINE_NAME_TO_CONFIG_KEY.keys():
        if machine_name.startswith(key):
            machine_name = key
            break

    config_key = SHOU_MACHINE_NAME_TO_CONFIG_KEY.get(machine_name)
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

def get_shou_machine_capabilities(machine) -> Dict[str, bool]:
    machine_name = getattr(machine, 'name1', '')
    for key in SHOU_MACHINE_CAPABILITIES.keys():
        if machine_name.startswith(key):
            return SHOU_MACHINE_CAPABILITIES[key].copy()

    capabilities = {
        'harvest': '收获' in machine_name or '运输' in machine_name,
        'is_composite': False,
        'capability_count': 0
    }
    capabilities['capability_count'] = int(capabilities['harvest'])
    return capabilities

def get_all_task_types_for_shou_machine_type(machine_type: str) -> List[str]:
    if machine_type in SHOU_MACHINE_CAPABILITIES:
        capabilities = SHOU_MACHINE_CAPABILITIES[machine_type]
        task_types = []
        if capabilities.get('harvest'):
            task_types.append('harvest')
        return task_types

    task_types = []
    if '收获' in machine_type or '运输' in machine_type:
        task_types.append('harvest')
    return task_types

def select_harvest_machinery(available_machines: Dict[str, List]) -> List[List[str]]:
    machinery_options = []

    total_harvesters_with_storage = len(available_machines.get('带存储装置收获机', []))
    total_harvesters_without_storage = len(available_machines.get('收获机', []))
    total_transport = len(available_machines.get('运输车', []))

    if total_harvesters_with_storage > 0:
        machinery_options.append(['带存储装置收获机'])

    if total_harvesters_without_storage > 0 and total_transport > 0:
        machinery_options.append(['收获机', '运输车'])

    return machinery_options


def get_missing_shou_task_types(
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
        if task_type != 'harvest':
            continue
        required = task_info.get('required', False)
        completed = task_info.get('completed', False)
        in_progress = task_info.get('in_progress', False)
        assigned = task_info.get('assigned', False)

        if required and not completed and not in_progress and not assigned:
            missing_tasks.append(task_type)

    return missing_tasks

def cancel_previous_shou_allocation(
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
            print(f"[取消分配] 农机{machine_name}状态恢复为空闲")

    if plot_idx in plot_completion_status:
        for task_type, task_info in plot_completion_status[plot_idx]['tasks'].items():
            if not task_info.get('in_progress', False):
                task_info['machine_materials'] = None
                task_info['assigned'] = False
                task_info['start_time'] = None
                task_info['end_time'] = None

def get_shou_allocation_result(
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
    *, inventory=None, admitted=None, iterations=25_000,
) -> Dict[int, Dict[str, Dict]]:
    def tasks_for(plot, area):
        return ["harvest"], {}

    def material_for(task, materials, plot, area):
        return {}

    plots = set(waiting_plots)
    if enable_reallocation:
        plots.update(waiting_to_start_plots or [])
    return schedule_fields(available_machines, plots, plot_areas, current_time,
                             plot_positions, plot_completion_status, tasks_for,
                             get_all_task_types_for_shou_machine_type, get_machine_params,
                             calculate_distance, SHOU_TASK_NAME_MAP, material_for,
                             inventory=inventory, admitted=admitted, iterations=iterations)
