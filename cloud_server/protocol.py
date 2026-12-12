from enum import Enum
from typing import Dict, Any, Optional
from datetime import datetime
import json


class MessageType(Enum):
    MACHINE_REGISTER = "machine_register"
    MACHINE_STATUS_UPDATE = "machine_status_update"
    MACHINE_HEARTBEAT = "machine_heartbeat"
    MACHINE_TASK_COMPLETE = "machine_task_complete"
    MACHINE_ERROR_REPORT = "machine_error_report"
    MACHINE_FUEL_LOW = "machine_fuel_low"
    MACHINE_REFUEL_COMPLETE = "machine_refuel_complete"
    MACHINE_PROGRESS_UPDATE = "machine_progress_update"

    COMMAND_GOTO_PLOT = "command_goto_plot"
    COMMAND_RETURN_REFUEL = "command_return_refuel"
    COMMAND_PAUSE = "command_pause"
    COMMAND_RESUME = "command_resume"
    COMMAND_SHUTDOWN = "command_shutdown"

    ACK = "ack"
    ERROR = "error"

class MachineStatus(Enum):
    IDLE = "空闲"
    ALLOCATED_WAITING = "已分配等待"
    WORKING = "作业中"
    REFUELING = "加油中"
    MOVING = "移动中"
    PAUSED = "暂停"
    ERROR = "故障"
    OFFLINE = "离线"

class Message:
    def __init__(self, msg_type: MessageType, data: Dict[str, Any],
                 msg_id: Optional[str] = None, timestamp: Optional[float] = None):
        self.msg_type = msg_type
        self.data = data
        self.msg_id = msg_id or self._generate_msg_id()

        self.timestamp = timestamp or int(datetime.now().timestamp())

    @staticmethod
    def _generate_msg_id() -> str:
        from uuid import uuid4
        return str(uuid4())

    def to_json(self) -> str:
        return json.dumps({
            "msg_type": self.msg_type.value,
            "msg_id": self.msg_id,
            "timestamp": self.timestamp,
            "data": self.data
        }, ensure_ascii=False)

    @classmethod
    def from_json(cls, json_str: str) -> 'Message':
        obj = json.loads(json_str)
        return cls(
            msg_type=MessageType(obj["msg_type"]),
            data=obj["data"],
            msg_id=obj.get("msg_id"),
            timestamp=obj.get("timestamp")
        )

class MachineStatusMessage(Message):
    def __init__(self, machine_id: str, machine_type: str,
                 status: MachineStatus, position: tuple,
                 fuel_level: float, current_task: Optional[Dict] = None):
        data = {
            "machine_id": machine_id,
            "machine_type": machine_type,
            "status": status.value,
            "position": {"x": position[0], "y": position[1]},
            "fuel_level": fuel_level,
            "current_task": current_task
        }
        super().__init__(MessageType.MACHINE_STATUS_UPDATE, data)

class CommandMessage(Message):
    def __init__(self, msg_type: MessageType, machine_id: str,
                 command_data: Dict[str, Any]):
        data = {
            "machine_id": machine_id,
            **command_data
        }
        super().__init__(msg_type, data)

class GotoPlotCommand(CommandMessage):
    def __init__(self, machine_id: str, plot_id: int, task_type,
                 plot_position_gps: dict, plot_area: float,
                 path_points_gps: Optional[list] = None,
                 task_id: Optional[str] = None,
                 machine_params: Optional[dict] = None,
                 road_segment_count: Optional[int] = None,
                 work_segment_count: Optional[int] = None,
                 initial_completed_progress: Optional[float] = None):

        if task_id is None:
            import time
            task_id = f"task_{plot_id}_{machine_id}_{int(time.time())}"

        command_data = {
            "task_id": task_id,
            "plot_id": plot_id,
            "task_type": task_type,
            "plot_position_gps": plot_position_gps,
            "plot_area": plot_area,
            "path_points_gps": path_points_gps if path_points_gps else [],
            "coordinate_system": "WGS84"
        }

        if road_segment_count is not None:
            command_data["road_segment_count"] = int(max(road_segment_count, 0))
        if work_segment_count is not None:
            command_data["work_segment_count"] = int(max(work_segment_count, 0))
        if initial_completed_progress is not None:
            command_data["initial_completed_progress"] = max(0.0, min(float(initial_completed_progress), 100.0))

        if machine_params:
            command_data["machine_params"] = machine_params

        super().__init__(MessageType.COMMAND_GOTO_PLOT, machine_id, command_data)

class ReturnRefuelCommand(CommandMessage):
    def __init__(self, machine_id: str, depot_position: tuple, return_path: list = None):
        command_data = {
            "depot_position": {"x": depot_position[0], "y": depot_position[1]},
            "return_path": return_path
        }
        super().__init__(MessageType.COMMAND_RETURN_REFUEL, machine_id, command_data)

class AckMessage(Message):
    def __init__(self, original_msg_id: str, success: bool, message: str = ""):
        data = {
            "original_msg_id": original_msg_id,
            "success": success,
            "message": message
        }
        super().__init__(MessageType.ACK, data)

PROTOCOL_VERSION = "1.0.0"


def execution_mode():
    import os
    return os.environ.get("D_MADE_EXECUTION_MODE", "device_tracking").strip()


def accepts_execution_mode(payload):
    expected = execution_mode()
    if not isinstance(payload, dict) or expected not in ("device_tracking", "route_playback"):
        return False
    nested = payload.get("task_complete")
    origin = payload.get("execution_mode", "device_tracking")
    return origin == expected and (not isinstance(nested, dict)
                                   or nested.get("execution_mode", origin) == expected)


def fuel_litres(payload, capacity):
    """Convert one telemetry reading at the protocol boundary."""
    from math import isfinite
    raw = payload.get("fuel_level")
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError("Invalid fuel level")
    level = float(raw)
    unit = payload.get("fuel_unit", "L")
    tank = float(capacity) if capacity is not None else None
    if tank is not None and (not isfinite(tank) or tank <= 0):
        raise ValueError("Invalid tank capacity")
    if unit == "percent":
        if tank is None or not 0 <= level <= 100:
            raise ValueError("A percentage requires a known tank capacity")
        level = level / 100 * tank
    elif unit != "L":
        raise ValueError("Unknown fuel unit")
    if not isfinite(level) or level < 0 or (tank is not None and level > tank):
        raise ValueError("Fuel outside tank range")
    return level
