from machine_materials import configured_machine_parameters
import simpy
from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG


class MachineStatus:
    def __init__(self, name1, name2, ID, oil_left, status='空闲', special_equipment=None, remaining_time=0,
                 work_speed=0, work_area=0, work_Fuel=0, last_update_time=0, Sowing_depth=0, line_count=0,
                 line_spacing=0, plant_spacing=0, road_fuel=8.0, road_speed=25.0, oil_capacity=100,
                 refuel_time=0.5, safe_oil_threshold=20, current_position=None, assigned_plot=None,
                 waiting_plot_idx=None, waiting_for_machine_types=None):
        self.name1 = name1
        self.ID = ID
        self.oil_left = oil_left
        self.status = status
        self.remaining_time = remaining_time
        self.work_speed = work_speed
        self.work_area = work_area
        self.work_Fuel = work_Fuel
        self.last_update_time = last_update_time
        self.Sowing_depth = Sowing_depth
        self.line_count = line_count
        self.line_spacing = line_spacing
        self.plant_spacing = plant_spacing

        self.road_fuel = road_fuel
        self.road_speed = road_speed
        self.oil_capacity = oil_capacity
        self.refuel_time = refuel_time
        self.safe_oil_threshold = safe_oil_threshold
        self.current_position = current_position
        self.assigned_plot = assigned_plot
        self.waiting_plot_idx = waiting_plot_idx
        self.waiting_for_machine_types = waiting_for_machine_types or []

        if status in ['空闲']:
            self.name2 = '无'
            self.special_equipment = '无'
        else:
            self.name2 = name2
            self.special_equipment = special_equipment

def seeder_setup(env):
    config = MACHINE_CAPACITY_CONFIG.get('seeder_machine')
    if not config:
        return [], [], 0, None

    seeder_machines = [
        MachineStatus(
            name1=f'{config["name"]}{i + 1}',
            name2=config['work_type'],
            ID=config['ID'],
            **configured_machine_parameters(config),
            special_equipment=config['special_equipment'],
            work_Fuel=config['work_fuel'],
            road_fuel=config['road_fuel'],
            last_update_time=0,
            Sowing_depth=config['Sowing_depth'],
            line_count=config['line_count'],
            line_spacing=config['line_spacing'],
            plant_spacing=config['plant_spacing'],

        )
        for i in range(int(config.get('capacity') or 0))
    ]

    available_machines_seed = [m for m in seeder_machines if m.status == '空闲' and m.oil_left > m.safe_oil_threshold]
    seeder_numbers = len(available_machines_seed)

    if seeder_numbers > 0:
        seeder_machine = simpy.Resource(env, capacity=seeder_numbers)
    else:
        seeder_machine = None

    return seeder_machines, available_machines_seed, seeder_numbers, seeder_machine
