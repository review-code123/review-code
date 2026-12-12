import re
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass, field


@dataclass
class FieldInfo:
    field_id: int
    area: float
    tasks: List[str]
    materials: Dict[str, float]

@dataclass
class MachineInfo:
    machine_id: str
    machine_type: str
    model: str
    status: str
    fuel: float
    current_task: str
    remaining_time: float

@dataclass
class AllocationEvent:
    time: float
    field_id: int
    machines: List[str]
    estimated_time: float
    event_type: str
    status: str = ""

@dataclass
class CompletionEvent:
    time: float
    field_id: int

@dataclass
class ReallocationDecision:
    time: float
    waiting_fields: List[int]
    allocated_fields: List[int]
    available_machines: Dict[str, List[str]]
    decisions: List[Dict]

@dataclass
class PathInfo:
    machine_id: str
    from_position: Tuple[float, float]
    to_position: Tuple[float, float]
    path_points: List[Tuple[float, float]]
    distance: float
    estimated_time: float
    path_type: str = "straight"

@dataclass
class RefuelEvent:
    time: float
    machine_id: str
    field_id: Optional[int] = None
    fuel_before: float = 0.0
    fuel_after: float = 0.0
    travel_to_warehouse_time: float = 0.0
    refuel_duration: float = 0.0
    total_time: float = 0.0

@dataclass
class ScheduleData:
    fields: Dict[int, FieldInfo]
    initial_machines: Dict[str, MachineInfo]
    initial_allocation: List[AllocationEvent]
    timeline_events: List[Tuple[float, str, Dict]]
    warehouse_initial: Dict[str, Dict[str, float]]
    warehouse_final: Dict[str, Dict[str, float]]

    path_data: Dict[str, List[PathInfo]] = field(default_factory=dict)
    refuel_events: List[RefuelEvent] = field(default_factory=list)

class ScheduleParser:
    def __init__(self):
        self.data = None

    def parse_file(self, file_path: str) -> ScheduleData:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()

        return self.parse_content(content)

    def parse_content(self, content: str) -> ScheduleData:
        lines = content.split('\n')

        fields = self._parse_fields(lines)
        initial_machines = self._parse_initial_machines(lines)
        initial_allocation = self._parse_initial_allocation(lines)
        timeline_events = self._parse_timeline_events(lines)
        warehouse_initial = self._parse_warehouse_initial(lines)
        warehouse_final = self._parse_warehouse_final(lines)

        path_data = self._parse_path_data(lines)
        refuel_events = self._parse_refuel_events(lines)

        self.data = ScheduleData(
            fields=fields,
            initial_machines=initial_machines,
            initial_allocation=initial_allocation,
            timeline_events=timeline_events,
            warehouse_initial=warehouse_initial,
            warehouse_final=warehouse_final,
            path_data=path_data,
            refuel_events=refuel_events
        )

        return self.data

    def _parse_fields(self, lines: List[str]) -> Dict[int, FieldInfo]:
        fields = {}

        field_tasks = {}
        for line in lines:
            line = line.strip()

            tasks_match = re.search(r'地块\s+(\d+)\s+最终任务列表:\s*\[(.*?)\]', line)
            if tasks_match:
                field_id = int(tasks_match.group(1))
                tasks_str = tasks_match.group(2)
                if tasks_str.strip():
                    tasks = [t.strip() for t in tasks_str.split(',')]
                else:
                    tasks = []
                field_tasks[field_id] = tasks

        in_summary = False
        for i, line in enumerate(lines):
            if "所有地块的农机具组合与物料需求汇总" in line:
                in_summary = True
                continue

            if in_summary:
                match = re.search(r'地块\s+(\d+).*?面积:\s*([\d.]+)', line)
                if match:
                    field_id = int(match.group(1))
                    area = float(match.group(2))

                    tasks = field_tasks.get(field_id, [])

                    materials = {}
                    if i + 1 < len(lines):
                        next_line = lines[i + 1]
                        if "物料需求" in next_line:
                            mat_match = re.findall(r'(\w+):\s*([\d.]+)公斤', next_line)
                            for mat_name, mat_amount in mat_match:
                                materials[mat_name] = float(mat_amount)

                            mat_match = re.findall(r'(\w+):\s*([\d.]+)瓶', next_line)
                            for mat_name, mat_amount in mat_match:
                                materials[mat_name] = float(mat_amount)

                            mat_match = re.findall(r'(\w+):\s*([\d.]+)克', next_line)
                            for mat_name, mat_amount in mat_match:
                                materials[mat_name] = float(mat_amount)

                    fields[field_id] = FieldInfo(
                        field_id=field_id,
                        area=area,
                        tasks=tasks,
                        materials=materials
                    )

                if "仓库初始储量" in line:
                    break

        return fields

    def _parse_initial_machines(self, lines: List[str]) -> Dict[str, MachineInfo]:
        machines = {}

        in_machine_section = False
        for line in lines:
            if "农机具库所有农机具及其状态" in line:
                in_machine_section = True
                continue

            if in_machine_section:
                if not line.strip() or line.strip().startswith('---'):
                    continue

                machine_info = self._parse_machine_line(line)
                if machine_info:
                    machine_id = machine_info['machine_id']
                    machine_type = re.sub(r'\d+$', '', machine_id)

                    machines[machine_id] = MachineInfo(
                        machine_id=machine_id,
                        machine_type=machine_type,
                        model=machine_info['model'],
                        status=machine_info['status'],
                        fuel=machine_info['fuel'],
                        current_task=machine_info['current_task'],
                        remaining_time=machine_info['remaining_time']
                    )

                if "农机具统一分配结果" in line:
                    break

        return machines

    def _parse_machine_line(self, line: str) -> Dict:
        status_separator = None
        separator_index = -1

        separators = [
            '状态:',
            '状态：',
            '状态，',
            '状态、'
            '状态：'
            '状态:'
        ]

        for sep in separators:
            idx = line.find(sep)
            if idx != -1:
                status_separator = sep
                separator_index = idx
                break

        if status_separator is None:
            return None

        parts = line.split(status_separator, 1)
        if len(parts) != 2:
            return None

        name_part = parts[0].strip()
        status_part = parts[1].strip()

        machine_id = ""
        model = ""
        if '(' in name_part and ')' in name_part:
            before_paren = name_part.split('(')[0].strip()
            paren_content = name_part.split('(')[1]
            if ')' in paren_content:
                model_content = paren_content.split(')')[0].strip()
                machine_id = before_paren

                if '型号:' in model_content:
                    model = model_content.split('型号:')[1].strip()
                elif '型号：' in model_content:
                    model = model_content.split('型号：')[1].strip()
                else:
                    model = model_content
        else:
            machine_id = name_part.strip()

        status = ""
        fuel = 0.0
        current_task = "无"
        remaining_time = 0.0

        status_separators = ['，', '、', '；', ',', ';']
        status_fields = []

        for sep in status_separators:
            if sep in status_part:
                status_fields = status_part.split(sep)
                break
        else:
            status_fields = [status_part]

        for i, field in enumerate(status_fields):
            field = field.strip()

            if i == 0 and field and field not in ['无', '']:
                status = field
            elif '剩余油量:' in field or '剩余油量：' in field:
                try:
                    if '剩余油量:' in field:
                        fuel_str = field.split('剩余油量:')[1].strip()
                    else:
                        fuel_str = field.split('剩余油量：')[1].strip()
                    fuel = float(fuel_str)
                except:
                    fuel = 0.0
            elif '当前任务:' in field or '当前任务：' in field:
                if '当前任务:' in field:
                    current_task = field.split('当前任务:')[1].strip()
                else:
                    current_task = field.split('当前任务：')[1].strip()
            elif '剩余时间:' in field or '剩余时间：' in field:
                if '剩余时间:' in field:
                    time_str = field.split('剩余时间:')[1].strip()
                else:
                    time_str = field.split('剩余时间：')[1].strip()
                if time_str and time_str != '无':
                    import re
                    time_match = re.search(r'([\d.]+)', time_str)
                    if time_match:
                        remaining_time = float(time_match.group(1))
                    else:
                        remaining_time = 0.0
                else:
                    remaining_time = 0.0
            elif field and not status and i == 0:
                status = field

        if not machine_id and name_part.strip():
            name_parts = name_part.strip().split()
            if name_parts:
                machine_id = name_parts[0]

                if len(name_parts) > 1 and '型号:' in ' '.join(name_parts[1:]):
                    model = ' '.join(name_parts[1:]).replace('型号:', '').strip()

        result = {
            'machine_id': machine_id,
            'model': model,
            'status': status,
            'fuel': fuel,
            'current_task': current_task,
            'remaining_time': remaining_time
        }

        return result

    def _parse_initial_allocation(self, lines: List[str]) -> List[AllocationEvent]:
        allocations = []

        in_allocation = False
        for line in lines:
            if "农机具统一分配结果" in line:
                in_allocation = True
                continue

            if in_allocation:
                match = re.search(
                    r'地块\s+(\d+)\s+分配农机具[：:]\s*\[(.*?)\][，,]预计工作时间[：:]([\d.]+)小时',
                    line
                )
                if match:
                    field_id = int(match.group(1))
                    machines_str = match.group(2)
                    estimated_time = float(match.group(3))

                    machines = []

                    machine_matches = re.findall(r'([\u4e00-\u9fff]+\d+)', machines_str)
                    machines = machine_matches

                    allocations.append(AllocationEvent(
                        time=0.0,
                        field_id=field_id,
                        machines=machines,
                        estimated_time=estimated_time,
                        event_type='initial',
                        status='作业中'
                    ))
                else:
                    waiting_match = re.search(r'地块\s+(\d+)\s+等待分配', line)
                    if waiting_match:
                        field_id = int(waiting_match.group(1))
                        allocations.append(AllocationEvent(
                            time=0.0,
                            field_id=field_id,
                            machines=[],
                            estimated_time=0.0,
                            event_type='waiting_allocation',
                            status='等待'
                        ))
                    else:
                        no_task_match = re.search(r'地块\s+(\d+)\s+无任务', line)
                        if no_task_match:
                            field_id = int(no_task_match.group(1))
                            allocations.append(AllocationEvent(
                                time=0.0,
                                field_id=field_id,
                                machines=[],
                                estimated_time=0.0,
                                event_type='no_task',
                                status='无任务'
                            ))

                if "开始监控农机具状态" in line:
                    break

        return allocations

    def _parse_timeline_events(self, lines: List[str]) -> List[Tuple[float, str, Dict]]:
        events = []

        in_monitoring = False
        current_time = 0.0
        current_reallocation = None

        for i, line in enumerate(lines):
            if "开始监控农机具状态" in line:
                in_monitoring = True
                continue

            if not in_monitoring:
                continue

            if "检测到" in line and "台农机具完成作业" in line:
                match = re.search(r'检测到\s+(\d+)\s+台农机具完成作业', line)
                if match:
                    count = int(match.group(1))
                    events.append((current_time, 'machines_completed', {'count': count}))

            if "当前可用农机具情况" in line:
                available_machines = {}
                j = i + 1
                while j < len(lines) and lines[j].strip().startswith('  '):
                    avail_line = lines[j]

                    avail_match = re.search(r'(\w+):\s*(\d+)台可用:(.*)', avail_line)
                    if avail_match:
                        machine_type = avail_match.group(1)
                        machine_list_str = avail_match.group(3)

                        machine_ids = re.findall(r'(\w+\d+)', machine_list_str)
                        available_machines[machine_type] = machine_ids
                    j += 1

                if available_machines:
                    events.append((current_time, 'available_machines', available_machines))

            time_match = re.search(r'\[时间\s+([\d.]+)\]', line)
            if time_match:
                current_time = float(time_match.group(1))

            if "开始尝试为等待中的地块重新分配农机具" in line:
                current_reallocation = {
                    'time': current_time,
                    'waiting_fields': [],
                    'allocated_fields': [],
                    'decisions': []
                }

            if current_reallocation and "等待分配的地块" in line:
                match = re.search(r'等待分配的地块:\s*\[(.*?)\]', line)
                if match:
                    fields_str = match.group(1)
                    current_reallocation['waiting_fields'] = [
                        int(f.strip()) for f in fields_str.split(',') if f.strip()
                    ]

            if current_reallocation and "已分配过的地块" in line:
                match = re.search(r'已分配过的地块:\s*\[(.*?)\]', line)
                if match:
                    fields_str = match.group(1)
                    current_reallocation['allocated_fields'] = [
                        int(f.strip()) for f in fields_str.split(',') if f.strip()
                    ]

            if current_reallocation and "尝试分配地块" in line:
                match = re.search(r'尝试分配地块\s+(\d+)', line)
                if match:
                    field_id = int(match.group(1))
                    decision = {'field_id': field_id, 'attempts': []}

                    j = i + 1
                    while j < len(lines):
                        attempt_line = lines[j]

                        if "尝试方案" in attempt_line:
                            scheme_match = re.search(r'尝试方案\s+\d+:\s*\[(.*?)\]', attempt_line)
                            if scheme_match:
                                scheme = scheme_match.group(1)
                                decision['attempts'].append({'scheme': scheme, 'details': []})

                        if "选择" in attempt_line and "(" in attempt_line:
                            if decision['attempts']:
                                decision['attempts'][-1]['details'].append(attempt_line.strip())

                        if "无可用农机" in attempt_line:
                            if decision['attempts']:
                                decision['attempts'][-1]['details'].append(attempt_line.strip())

                        if "分配成功" in attempt_line:
                            success_match = re.search(
                                r'地块\s+(\d+)\s+分配成功[：:]\s*\[(.*?)\][，,]预计工作时间[：:]([\d.]+)小时',
                                attempt_line
                            )
                            if success_match:
                                machines_str = success_match.group(2)
                                estimated_time = float(success_match.group(3))

                                machine_ids = re.findall(r'([\u4e00-\u9fff]+\d+)', machines_str)

                                decision['result'] = 'success'
                                decision['machines'] = machine_ids
                                decision['estimated_time'] = estimated_time

                                events.append((current_time, 'allocation', {
                                    'field_id': field_id,
                                    'machines': machine_ids,
                                    'estimated_time': estimated_time
                                }))
                            else:
                                alt_match = re.search(r'地块\s+(\d+)\s+分配成功', attempt_line)
                                if alt_match:
                                    machines_match = re.search(r'\[(.*?)\]', attempt_line)
                                    time_match = re.search(r'([\d.]+)小时', attempt_line)

                                    if machines_match and time_match:
                                        machines_str = machines_match.group(1)
                                        estimated_time = float(time_match.group(1))
                                        machine_ids = re.findall(r'([\u4e00-\u9fff]+\d+)', machines_str)

                                        decision['result'] = 'success'
                                        decision['machines'] = machine_ids
                                        decision['estimated_time'] = estimated_time

                                        events.append((current_time, 'allocation', {
                                            'field_id': field_id,
                                            'machines': machine_ids,
                                            'estimated_time': estimated_time
                                        }))
                            break

                        if "暂时无法分配" in attempt_line:
                            decision['result'] = 'failed'
                            break

                        if "尝试分配地块" in attempt_line or "[时间" in attempt_line:
                            break

                        j += 1

                    current_reallocation['decisions'].append(decision)

            if "地块" in line and "任务已完成" in line:
                match = re.search(r'\[时间\s+([\d.]+)\]\s+地块\s+(\d+)\s+任务已完成', line)
                if match:
                    time = float(match.group(1))
                    field_id = int(match.group(2))
                    events.append((time, 'field_completed', {'field_id': field_id}))

            if current_reallocation and (
                "检测到" in line and "台农机具完成作业" in line or
                "地块" in line and "任务已完成" in line or
                "所有任务已完成" in line
            ):
                if current_reallocation['decisions']:
                    events.append((
                        current_reallocation['time'],
                        'reallocation_decision',
                        current_reallocation
                    ))
                current_reallocation = None

            if "所有任务已完成,停止监控" in line:
                events.append((current_time, 'all_completed', {}))
                break

        events.sort(key=lambda x: x[0])

        return events

    def _parse_warehouse_initial(self, lines: List[str]) -> Dict[str, Dict[str, float]]:
        warehouse = {
            'fertilizers': {},
            'pesticides': {},
            'seeds': {}
        }

        in_warehouse = False
        current_category = None

        for line in lines:
            if "仓库初始储量" in line:
                in_warehouse = True
                continue

            if in_warehouse:
                if "肥料库存" in line:
                    current_category = 'fertilizers'
                elif "种子库存" in line:
                    current_category = 'seeds'
                elif "农机具库所有农机具及其状态" in line:
                    break
                elif current_category:
                    match = re.search(r'(\w+):\s*([\d.]+)', line)
                    if match:
                        item_name = match.group(1)
                        amount = float(match.group(2))
                        warehouse[current_category][item_name] = amount

        return warehouse

    def _parse_warehouse_final(self, lines: List[str]) -> Dict[str, Dict[str, float]]:
        warehouse = {
            'fertilizers': {},
            'pesticides': {},
            'seeds': {}
        }

        in_warehouse = False
        current_category = None

        for line in lines:
            if "任务完成后的仓库状态" in line:
                in_warehouse = True
                continue

            if in_warehouse:
                if "肥料库存" in line:
                    current_category = 'fertilizers'
                elif "种子库存" in line:
                    current_category = 'seeds'
                elif "任务取消统计汇总" in line:
                    break
                elif current_category:
                    match = re.search(r'(\w+):\s*([\d.]+)', line)
                    if match:
                        item_name = match.group(1)
                        amount = float(match.group(2))
                        warehouse[current_category][item_name] = amount

        return warehouse

    def get_total_duration(self) -> float:
        if not self.data or not self.data.timeline_events:
            return 0.0

        return max(event[0] for event in self.data.timeline_events)

    def get_events_at_time(self, time: float, tolerance: float = 0.01) -> List[Tuple[str, Dict]]:
        if not self.data:
            return []

        events = []
        for event_time, event_type, event_data in self.data.timeline_events:
            if abs(event_time - time) <= tolerance:
                events.append((event_type, event_data))

        return events

    def get_field_allocation_time(self, field_id: int) -> Optional[float]:
        if not self.data:
            return None

        for alloc in self.data.initial_allocation:
            if alloc.field_id == field_id:
                return 0.0

        for event_time, event_type, event_data in self.data.timeline_events:
            if event_type == 'allocation' and event_data.get('field_id') == field_id:
                return event_time

        return None

    def get_field_completion_time(self, field_id: int) -> Optional[float]:
        if not self.data:
            return None

        for event_time, event_type, event_data in self.data.timeline_events:
            if event_type == 'field_completed' and event_data.get('field_id') == field_id:
                return event_time

    def _parse_path_data(self, lines: List[str]) -> Dict[str, List[PathInfo]]:
        path_data = {}

        for line in lines:
            path_match = re.search(
                r'\[路径规划\]\s+农机(.+?):\s*\(([\d.]+),\s*([\d.]+)\)\s*->\s*地块(\d+)[入口入口]*\(([\d.]+),\s*([\d.]+)\),\s*距离:\s*([\d.]+)米,\s*预估:\s*([\d.]+)分钟',
                line
            )

            if path_match:
                machine_id = path_match.group(1).strip()
                from_x = float(path_match.group(2))
                from_y = float(path_match.group(3))
                to_field_id = int(path_match.group(4))
                to_x = float(path_match.group(5))
                to_y = float(path_match.group(6))
                distance = float(path_match.group(7))
                estimated_minutes = float(path_match.group(8))

                path_info = PathInfo(
                    machine_id=machine_id,
                    from_position=(from_x, from_y),
                    to_position=(to_x, to_y),
                    path_points=[(from_x, from_y), (to_x, to_y)],
                    distance=distance,
                    estimated_time=estimated_minutes / 60.0,
                    path_type="straight"
                )

                if machine_id not in path_data:
                    path_data[machine_id] = []
                path_data[machine_id].append(path_info)

        return path_data

    def _parse_refuel_events(self, lines: List[str]) -> List[RefuelEvent]:
        refuel_events = []

        refuel_starts = {}

        for line in lines:
            start_match = re.search(
                r'\[加油事件\]\s+时间([\d.]+)h:\s+(.+?)\s+返回仓库加油，剩余油量:\s*([\d.]+)升(?:，地块(\d+))?',
                line
            )

            if start_match:
                time = float(start_match.group(1))
                machine_id = start_match.group(2).strip()
                fuel_before = float(start_match.group(3))
                field_id = int(start_match.group(4)) if start_match.group(4) else None

                refuel_starts[machine_id] = (time, fuel_before, field_id)
                continue

            complete_match = re.search(
                r'\[加油完成\]\s+时间([\d.]+)h:\s+(.+?)\s+加油完成，油量:\s*([\d.]+)\s*->\s*([\d.]+)升',
                line
            )

            if complete_match:
                time = float(complete_match.group(1))
                machine_id = complete_match.group(2).strip()
                fuel_before = float(complete_match.group(3))
                fuel_after = float(complete_match.group(4))

                if machine_id in refuel_starts:
                    start_time, _, field_id = refuel_starts[machine_id]
                    travel_time = 0.0
                    refuel_duration = time - start_time - travel_time
                    total_time = time - start_time

                    refuel_event = RefuelEvent(
                        time=time,
                        machine_id=machine_id,
                        field_id=field_id,
                        fuel_before=fuel_before,
                        fuel_after=fuel_after,
                        travel_to_warehouse_time=travel_time,
                        refuel_duration=refuel_duration,
                        total_time=total_time
                    )

                    refuel_events.append(refuel_event)
                    del refuel_starts[machine_id]

        return refuel_events

    def get_machine_paths(self, machine_id: str) -> List[PathInfo]:
        if not self.data:
            return []

        return self.data.path_data.get(machine_id, [])

    def get_refuel_events_for_machine(self, machine_id: str) -> List[RefuelEvent]:
        if not self.data:
            return []

        return [event for event in self.data.refuel_events if event.machine_id == machine_id]
