import requests
import logging
from typing import Dict, List, Optional, Any
from datetime import datetime
import time

import pymysql.err

from cloud_server.data_bridge import get_db_bridge
from cloud_server.protocol import (
    MessageType, GotoPlotCommand, ReturnRefuelCommand,
    CommandMessage, MachineStatus
)

logger = logging.getLogger(__name__)


class CloudClient:
    def __init__(self, poll_interval: float = 2.0):
        self.db_bridge = get_db_bridge()
        self.poll_interval = poll_interval
        self.last_poll_time = 0
        self.command_callbacks = {}
        self.event_callbacks = {}
        self._db_error_count = 0
        self._recent_event_keys: Dict[tuple, float] = {}
        self._dedup_event_types = {
            'machine_refuel_complete',
            'machine_task_complete',
            'machine_idle',
        }
        self._dedup_window_seconds = 30.0

    def _log_db_error(self, e: Exception, context: str):
        if isinstance(e, pymysql.err.OperationalError):
            self._db_error_count += 1
            if self._db_error_count == 1 or self._db_error_count % 60 == 0:
                logger.warning(
                    f"{context}（数据库连接失败，第 {self._db_error_count} 次）"
                    f"，请检查数据库连接参数 DB_PASSWORD。错误: {e}"
                )
        else:
            logger.error(f"{context}: {e}")

    def register_command_callback(self, command_type: str, callback: callable):
        self.command_callbacks[command_type] = callback
        logger.info(f"注册指令回调: {command_type}")

    def register_event_callback(self, event_type: str, callback: callable):
        self.event_callbacks[event_type] = callback
        logger.info(f"注册事件回调: {event_type}")

    def get_machine_status(self, machine_id: str) -> Optional[Dict]:
        try:
            status = self.db_bridge.get_machine_status(machine_id)
            if status:
                return {
                    "machine_id": status["machine_id"],
                    "status": status["status"],
                    "position": (status["position_x"], status["position_y"]),
                    "fuel_level": status["fuel_level"],
                    "current_task": {
                        "task_id": status.get("current_task_id"),
                        "plot_id": status.get("current_plot_id"),
                        "task_type": status.get("task_type")
                    } if status.get("current_plot_id") else None,
                    "update_time": status["update_time"]
                }
            return None
        except Exception as e:
            self._log_db_error(e, "获取农机状态失败")
            return None

    def get_all_machine_status(self) -> Dict[str, Dict]:
        try:
            status_list = self.db_bridge.get_all_machine_status()
            result = {}
            for status in status_list:
                machine_id = status["machine_id"]


                has_plot_id = status.get("current_plot_id") is not None

                result[machine_id] = {
                    "machine_id": machine_id,
                    "status": status["status"],
                    "position": (status["position_x"], status["position_y"]),
                    "fuel_level": status["fuel_level"],
                    "machine_type": status.get("machine_type"),
                    "machine_name": status.get("machine_name"),
                    "machine_model": status.get("machine_model"),
                    "current_task": {
                        "task_id": status.get("current_task_id"),
                        "plot_id": status.get("current_plot_id"),
                        "task_type": status.get("task_type")
                    } if status.get("current_plot_id") is not None else None,
                    "update_time": status["update_time"],

                    "progress": status.get("progress", 0.0),
                    "current_plot_id": status.get("current_plot_id"),
                    "task_type": status.get("task_type"),
                    "current_path_point": status.get("current_path_point", 0),
                    "total_path_points": status.get("total_path_points", 0)
                }

            return result
        except Exception as e:
            self._log_db_error(e, "获取所有农机状态失败")
            return {}

    def get_online_machines(self) -> List[str]:
        all_status = self.get_all_machine_status()
        return [
            machine_id for machine_id, status in all_status.items()
            if status["status"] != MachineStatus.OFFLINE.value
        ]

    def send_goto_plot_command(self, machine_id: str, plot_id: int,
                              task_type: str, plot_position_gps: Dict,
                              plot_area: float, priority: int = 0,
                              path_points_gps: Optional[List[List[float]]] = None,
                              distance: Optional[float] = None,
                              road_segment_count: Optional[int] = None,
                              work_segment_count: Optional[int] = None,
                              initial_completed_progress: Optional[float] = None,
                              task_id: Optional[str] = None,
                              operation_type: Optional[str] = None,
                              shared_state_id: Optional[str] = None) -> bool:

        try:
            if task_id is None:
                import time
                task_id = f"task_{plot_id}_{machine_id}_{int(time.time())}"

            logger.info(f"[GPS] send_goto_plot_command 被调用")
            logger.info(f"[GPS]   - machine_id: {machine_id}")
            logger.info(f"[GPS]   - plot_id: {plot_id}")
            logger.info(f"[GPS]   - task_id: {task_id}")
            logger.info(f"[GPS]   - task_type: {task_type}")
            logger.info(f"[GPS]   - plot_position_gps: {plot_position_gps}")
            logger.info(f"[GPS]   - path_points_gps 参数: {len(path_points_gps) if path_points_gps else 'None'}")
            logger.info(f"[GPS]   - distance 参数: {distance if distance else 'None'}")
            logger.info(f"[GPS]   - road_segment_count 参数: {road_segment_count if road_segment_count is not None else 'None'}")
            logger.info(f"[GPS]   - work_segment_count 参数: {work_segment_count if work_segment_count is not None else 'None'}")
            logger.info(f"[GPS]   - initial_completed_progress 参数: {initial_completed_progress if initial_completed_progress is not None else 'None'}")

            cmd_data = {
                "task_id": task_id,
                "plot_id": plot_id,
                "task_type": task_type,
                "plot_position_gps": plot_position_gps,
                "plot_area": plot_area,
                "coordinate_system": "WGS84"
            }

            if operation_type is not None:
                cmd_data["operation_type"] = operation_type

            if path_points_gps:
                cmd_data["path_points_gps"] = path_points_gps
                logger.info(f"[GPS] path_points_gps 已添加到 cmd_data")
                logger.info(f"[GPS]   - cmd_data['path_points_gps'] 长度: {len(cmd_data['path_points_gps'])}")

                if len(path_points_gps) == 1:
                    logger.warning(f"[GPS] 检测到单点路径，可能已降级!")
            else:
                logger.warning("[GPS] path_points_gps 为空，未添加到 cmd_data!")

            if distance is not None:
                cmd_data["distance"] = distance
                logger.info(f"[GPS] distance 已添加到 cmd_data: {distance:.1f}m")

            if road_segment_count is not None:
                cmd_data["road_segment_count"] = int(max(road_segment_count, 0))
                logger.info(f"[GPS] road_segment_count 已添加到 cmd_data: {cmd_data['road_segment_count']}")

            if work_segment_count is not None:
                cmd_data["work_segment_count"] = int(max(work_segment_count, 0))
                logger.info(f"[GPS] work_segment_count 已添加到 cmd_data: {cmd_data['work_segment_count']}")

            if initial_completed_progress is not None:
                cmd_data["initial_completed_progress"] = max(0.0, min(float(initial_completed_progress), 100.0))
                logger.info(
                    f"[GPS] initial_completed_progress 已添加到 cmd_data: "
                    f"{cmd_data['initial_completed_progress']:.1f}%"
                )

            from scheduling.submission import current_command_status
            cmd_data["shared_state_id"] = shared_state_id
            if current_command_status(machine_id, cmd_data) != "ready":
                logger.warning("D-MADE 提交检查未通过：%s", task_id)
                return False

            command_data = {
                "machine_id": machine_id,
                "command_type": MessageType.COMMAND_GOTO_PLOT.value,
                "command_data": cmd_data,
                "priority": priority
            }
            command_id = self.db_bridge.create_command(command_data)
            logger.info(f"创建前往地块指令: {machine_id} -> 地块{plot_id}, 指令ID: {command_id}")
            logger.info(f"[GPS] 指令ID {command_id} 已存储到数据库,包含GPS路径: {'path_points_gps' in cmd_data}, 包含distance: {'distance' in cmd_data}")
            return bool(command_id)
        except Exception as e:
            logger.error(f"发送前往地块指令失败: {e}")
            return False

    def send_return_refuel_command(self, machine_id: str,
                                  depot_position: tuple,
                                  return_path: list = None,
                                  priority: int = 10) -> bool:

        try:
            command_data = {
                "machine_id": machine_id,
                "command_type": MessageType.COMMAND_RETURN_REFUEL.value,
                "command_data": {
                    "depot_position": {"x": depot_position[0], "y": depot_position[1]},
                    "return_path": return_path
                },
                "priority": priority
            }
            command_id = self.db_bridge.create_command(command_data)
            logger.info(f"创建返回加油指令: {machine_id}, 指令ID: {command_id}, 路径点数: {len(return_path) if return_path else 0}")
            return True
        except Exception as e:
            logger.error(f"发送返回加油指令失败: {e}")
            return False

    def send_pause_command(self, machine_id: str, priority: int = 5) -> bool:
        try:
            command_data = {
                "machine_id": machine_id,
                "command_type": MessageType.COMMAND_PAUSE.value,
                "command_data": {},
                "priority": priority
            }
            command_id = self.db_bridge.create_command(command_data)
            logger.info(f"创建暂停指令: {machine_id}, 指令ID: {command_id}")
            return True
        except Exception as e:
            logger.error(f"发送暂停指令失败: {e}")
            return False

    def send_resume_command(self, machine_id: str, priority: int = 5) -> bool:
        try:
            command_data = {
                "machine_id": machine_id,
                "command_type": MessageType.COMMAND_RESUME.value,
                "command_data": {},
                "priority": priority
            }
            command_id = self.db_bridge.create_command(command_data)
            logger.info(f"创建恢复指令: {machine_id}, 指令ID: {command_id}")
            return True
        except Exception as e:
            logger.error(f"发送恢复指令失败: {e}")
            return False

    def poll_and_process_commands(self) -> int:
        current_time = time.time()
        if current_time - self.last_poll_time < self.poll_interval:
            return 0

        self.last_poll_time = current_time

        try:
            pending_commands = self.db_bridge.get_pending_commands()

            processed_count = 0
            for command in pending_commands:
                command_id = command["command_id"]
                machine_id = command["machine_id"]
                command_type = command["command_type"]
                command_data = command["command_data"]

                if command_type in self.command_callbacks:
                    try:
                        callback = self.command_callbacks[command_type]
                        success = callback(machine_id, command_data)

                        if success:
                            self.db_bridge.update_command_status(command_id, 'sent')
                            processed_count += 1
                            logger.info(f"指令已处理: {command_id} - {command_type}")
                        else:
                            self.db_bridge.update_command_status(
                                command_id, 'failed', '回调函数返回失败'
                            )
                    except Exception as e:
                        logger.error(f"处理指令失败: {command_id}, 错误: {e}")
                        self.db_bridge.update_command_status(
                            command_id, 'failed', str(e)
                        )
                else:
                    logger.warning(f"未注册的指令类型: {command_type}")
                    self.db_bridge.update_command_status(
                        command_id, 'failed', '未注册的指令类型'
                    )

            return processed_count

        except Exception as e:
            self._log_db_error(e, "轮询指令失败")
            return 0

    def _prune_recent_event_keys(self) -> None:
        try:
            cutoff = time.monotonic() - self._dedup_window_seconds
            stale = [k for k, ts in self._recent_event_keys.items() if ts < cutoff]
            for k in stale:
                self._recent_event_keys.pop(k, None)
        except Exception:
            pass

    def poll_and_process_events(self, limit: int = 100) -> int:
        try:
            events = self.db_bridge.get_pending_events(limit)

            if not events:
                return 0

            processed_count = 0

            for event in events:
                event_id = event['event_id']
                event_type = event['event_type']
                machine_id = event['machine_id']
                event_data = event.get('event_data', {})

                logger.info(f"处理事件: {event_id} - {event_type} - 农机{machine_id}")

                if event_type in self._dedup_event_types and machine_id:
                    _dedup_key = (str(machine_id), str(event_type))
                    _now = time.monotonic()
                    _last = self._recent_event_keys.get(_dedup_key)
                    if _last is not None and (_now - _last) <= self._dedup_window_seconds:
                        logger.info(
                            f"跳过重复事件: {event_id} - {event_type} - "
                            f"农机{machine_id}（{self._dedup_window_seconds}s 内已处理）"
                        )
                        try:
                            self.db_bridge.update_event_status(
                                event_id, 'processed', 'CloudClient', '重复事件已忽略'
                            )
                        except Exception as _e:
                            logger.error(f"标记重复事件失败: {event_id}, 错误: {_e}")
                        continue

                self.db_bridge.update_event_status(event_id, 'processing', 'CloudClient')

                if event_type in self.event_callbacks:
                    try:
                        callback = self.event_callbacks[event_type]
                        result = callback(event_id, machine_id, event_data)

                        if result:
                            self.db_bridge.update_event_status(
                                event_id, 'processed', 'CloudClient', '处理成功'
                            )
                            processed_count += 1
                            if event_type in self._dedup_event_types and machine_id:
                                self._recent_event_keys[(str(machine_id), str(event_type))] = time.monotonic()
                                self._prune_recent_event_keys()
                        else:
                            self.db_bridge.update_event_status(
                                event_id, 'failed', 'CloudClient', '回调函数返回失败'
                            )
                    except Exception as e:
                        logger.error(f"处理事件失败: {event_id}, 错误: {e}")
                        self.db_bridge.update_event_status(
                            event_id, 'failed', 'CloudClient', str(e)
                        )
                else:
                    logger.warning(f"未注册的事件类型: {event_type}")
                    self.db_bridge.update_event_status(
                        event_id, 'failed', 'CloudClient', '未注册的事件类型'
                    )

            return processed_count

        except Exception as e:
            self._log_db_error(e, "轮询事件失败")
            return 0

    def discard_pending_events(self,
                               event_types: List[str],
                               machine_ids: Optional[List[str]] = None,
                               note: str = 'discarded_by_cloud_client') -> int:

        normalized_event_types = [
            str(event_type or '').strip()
            for event_type in event_types
            if str(event_type or '').strip()
        ]
        if not normalized_event_types:
            return 0

        normalized_machine_ids = None
        if machine_ids is not None:
            normalized_machine_ids = [
                str(machine_id or '').strip()
                for machine_id in machine_ids
                if str(machine_id or '').strip()
            ] or None

        try:
            discarded_count = self.db_bridge.discard_pending_events(
                event_types=normalized_event_types,
                machine_ids=normalized_machine_ids,
                processor='CloudClient',
                notes=note
            )
            if discarded_count > 0:
                logger.info(
                    "discarded pending events: count=%s, event_types=%s, machine_ids=%s, note=%s",
                    discarded_count,
                    normalized_event_types,
                    normalized_machine_ids,
                    note
                )
            return discarded_count
        except Exception as e:
            logger.error(f"discard pending events failed: {e}")
            return 0

    def record_work_completion(self, machine_id: str, plot_id: int,
                              task_type: str, start_time: datetime,
                              end_time: datetime, start_position: tuple,
                              end_position: tuple, start_fuel: float,
                              end_fuel: float, area_worked: float) -> bool:

        try:
            work_duration = (end_time - start_time).total_seconds() / 3600
            fuel_consumed = start_fuel - end_fuel

            history_data = {
                "machine_id": machine_id,
                "plot_id": plot_id,
                "task_type": task_type,
                "start_time": start_time.strftime("%Y-%m-%d %H:%M:%S"),
                "end_time": end_time.strftime("%Y-%m-%d %H:%M:%S"),
                "start_position_x": start_position[0],
                "start_position_y": start_position[1],
                "end_position_x": end_position[0],
                "end_position_y": end_position[1],
                "start_fuel": start_fuel,
                "end_fuel": end_fuel,
                "fuel_consumed": fuel_consumed,
                "area_worked": area_worked,
                "work_duration": work_duration,
                "status": "completed",
                "notes": None
            }

            history_id = self.db_bridge.create_work_history(history_data)
            logger.info(f"记录作业完成: {machine_id} - 地块{plot_id}, 历史ID: {history_id}")
            return True

        except Exception as e:
            logger.error(f"记录作业完成失败: {e}")
            return False

    def get_work_statistics(self, machine_id: str) -> Dict:
        try:
            stats = self.db_bridge.get_work_statistics(machine_id)
            return stats or {}
        except Exception as e:
            logger.error(f"获取作业统计失败: {e}")
            return {}

_cloud_client_instance: Optional[CloudClient] = None


def get_cloud_client() -> CloudClient:
    global _cloud_client_instance
    if _cloud_client_instance is None:
        _cloud_client_instance = CloudClient()
    return _cloud_client_instance
