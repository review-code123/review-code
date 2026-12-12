from machine_materials import configured_machine_parameters
import simpy
from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG


class MachineStatus:
    def __init__(self, name1, name2, ID, oil_left, status='空闲', special_equipment=None, remaining_time=0,
                 work_speed=0, work_area=0, work_Fuel=0, last_update_time=0,
                 road_fuel=8.0, road_speed=25.0, oil_capacity=100, refuel_time=0.5, safe_oil_threshold=20,
                 current_position=None, assigned_plot=None):
        self.name1 = name1
        self.ID = ID
        self.oil_left = oil_left
        self.status = status
        self.remaining_time = remaining_time
        self.work_speed = work_speed
        self.work_area = work_area
        self.work_Fuel = work_Fuel
        self.road_fuel = road_fuel
        self.road_speed = road_speed
        self.oil_capacity = oil_capacity
        self.refuel_time = refuel_time
        self.safe_oil_threshold = safe_oil_threshold
        self.last_update_time = last_update_time
        self.current_position = current_position
        self.assigned_plot = assigned_plot

        if status in ['空闲']:
            self.name2 = '无'
            self.special_equipment = '无'
        else:
            self.name2 = name2
            self.special_equipment = special_equipment

def harvester_n_setup(env):
    config = MACHINE_CAPACITY_CONFIG.get('harvester_n_machine')
    if not config:
        return [], [], 0, None

    harvester_n_machines = [
        MachineStatus(
            name1=f'{config["name"]}{i + 1}',
            name2=config['work_type'],
            ID=config['ID'],
            **configured_machine_parameters(config),
            special_equipment=config['special_equipment'],
            work_Fuel=config['work_fuel'],
            road_fuel=config['road_fuel'],
            last_update_time=0
        )
        for i in range(int(config.get('capacity') or 0))
    ]

    (available_machines_harvester_n) = [m for m in harvester_n_machines if m.status == '空闲' and m.oil_left > m.safe_oil_threshold]
    harvester_n_numbers = len(available_machines_harvester_n)

    if harvester_n_numbers > 0:
        harvester_n_machine = simpy.Resource(env, capacity=harvester_n_numbers)
    else:
        harvester_n_machine = None

    return harvester_n_machines, available_machines_harvester_n, harvester_n_numbers, harvester_n_machine
