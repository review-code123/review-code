import asyncio
import websockets
import json
import logging
from typing import Dict, Set, Optional, Any
from datetime import datetime

import pymysql.err

from cloud_server.protocol import Message, MessageType, AckMessage, MachineStatus
from cloud_server.protocol import accepts_execution_mode, execution_mode, fuel_litres
from cloud_server.data_bridge import get_db_bridge
from cloud_server.event_notifier import EventNotifier


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def _ws_bypass_sync_feedback(feedback_dict: dict) -> Optional[str]:
    feedback_dict.setdefault("execution_mode", execution_mode())
    if not accepts_execution_mode(feedback_dict):
        return None
    try:
        from shared_state.manager import get_current_manager, SharedStateManager
        manager = get_current_manager()
        if manager is None:
            from shared_state.persistence import SharedStatePersistence
            manager = SharedStateManager(initial_master_state={}, state_id="",
                                         persistence=SharedStatePersistence(), owns_state=False)
        outcome = manager.record_feedback_with_context(feedback_dict)
        if outcome == "duplicate":
            return "duplicate"
        if outcome != "applied":
            return None
        completion = feedback_dict.get("task_complete")
        if completion and completion["task_id"] not in manager.shared_state.H.raw.get("completed_visits", {}):
            return "partial"
        _request_async_replan_for_feedback(feedback_dict, manager._persistence)
        return "applied"
    except Exception:
        logger.exception("Failed to persist machine feedback")
        return None


def _request_async_replan_for_feedback(feedback_dict: dict, persistence: Any) -> None:
    try:
        from shared_state.async_replan_bridge import (
            resolve_state_id_strict, request_async_replan,
        )
        _sid = resolve_state_id_strict(persistence, feedback_dict)
        if _sid:
            request_async_replan(_sid, reason="ws_feedback")
    except Exception:
        pass


class WebSocketServer:
    def __init__(self, host: str = "0.0.0.0", port: int = 80):
        self.host = host
        self.port = port
        self.clients: Dict[str, websockets.WebSocketServerProtocol] = {}
        self.machine_info: Dict[str, Dict] = {}
        self.message_handlers: Dict[MessageType, callable] = {}
        self.heartbeat_timeout = 300
        self.last_heartbeat: Dict[str, float] = {}

        self.data_bridge = get_db_bridge()
        self.event_notifier = EventNotifier(self.data_bridge)
        self._db_error_count = 0

        self._register_default_handlers()

    def _register_default_handlers(self):
        self.register_handler(MessageType.MACHINE_REGISTER, self._handle_register)
        self.register_handler(MessageType.MACHINE_STATUS_UPDATE, self._handle_status_update)
        self.register_handler(MessageType.MACHINE_HEARTBEAT, self._handle_heartbeat)
        self.register_handler(MessageType.MACHINE_TASK_COMPLETE, self._handle_task_complete)
        self.register_handler(MessageType.MACHINE_ERROR_REPORT, self._handle_error_report)
        self.register_handler(MessageType.MACHINE_FUEL_LOW, self._handle_fuel_low)
        self.register_handler(MessageType.MACHINE_REFUEL_COMPLETE, self._handle_refuel_complete)
        self.register_handler(MessageType.MACHINE_PROGRESS_UPDATE, self._handle_progress_update)

    def _build_completion_event_data(self,
                                     raw_data: Optional[Dict[str, Any]],
                                     machine_status: Optional[Dict[str, Any]],
                                     machine_id: Optional[str]) -> Dict[str, Any]:

        payload = dict(raw_data or {})
        db_status = dict(machine_status or {})
        task_info = payload.get("task_info") if isinstance(payload.get("task_info"), dict) else {}
        current_task = payload.get("current_task") if isinstance(payload.get("current_task"), dict) else {}

        task_id = (
            payload.get("task_id")
            or task_info.get("task_id")
            or current_task.get("task_id")
            or db_status.get("current_task_id")
        )
        plot_id = (
            payload.get("plot_id")
            or payload.get("field_id")
            or payload.get("current_plot_id")
            or task_info.get("plot_id")
            or task_info.get("field_id")
            or current_task.get("plot_id")
            or current_task.get("field_id")
            or db_status.get("current_plot_id")
        )
        task_type = (
            payload.get("task_type")
            or task_info.get("task_type")
            or current_task.get("task_type")
            or db_status.get("task_type")
        )

        progress = payload.get("progress")
        if progress is None:
            progress = task_info.get("progress")
        if progress is None:
            progress = current_task.get("progress")
        if progress is None:
            progress = db_status.get("progress")

        event_data = dict(payload)
        event_data.update({
            "machine_id": machine_id or payload.get("machine_id"),
            "task_id": task_id,
            "plot_id": plot_id,
            "field_id": plot_id,
            "task_type": task_type,
            "progress": progress,
        })
        return event_data

    def _is_completion_event_valid(self, event_data: Dict[str, Any]) -> bool:
        plot_id = event_data.get("plot_id")
        task_type = event_data.get("task_type")
        progress = event_data.get("progress")

        if plot_id is None:
            return False

        if isinstance(task_type, (list, tuple, set)):
            if not any(str(item or "").strip() for item in task_type):
                return False
        elif not str(task_type or "").strip():
            return False

        try:
            return float(progress) == 100.0
        except (TypeError, ValueError):
            return False

    def _normalize_status_value(self, status: Any) -> str:
        return str(status or "").strip().lower()

    def _has_effective_task_type(self, task_type: Any) -> bool:
        if isinstance(task_type, (list, tuple, set)):
            return any(str(item or "").strip() for item in task_type)
        return bool(str(task_type or "").strip())

    def _should_persist_work_progress(self,
                                      status: Any,
                                      current_plot_id: Any,
                                      task_type: Any) -> bool:
        normalized_status = self._normalize_status_value(status)
        if normalized_status not in {"作业中", "working"}:
            return False

        if not self._has_effective_task_type(task_type):
            return False

        if current_plot_id is None:
            return False

        try:
            return int(current_plot_id) > 0
        except (TypeError, ValueError):
            return bool(str(current_plot_id).strip())

    def register_handler(self, msg_type: MessageType, handler: callable):
        self.message_handlers[msg_type] = handler
        logger.info(f"注册消息处理器: {msg_type.value}")

    async def start(self):
        global _server_loop
        _server_loop = asyncio.get_running_loop()
        logger.info(f"启动WebSocket服务器: {self.host}:{self.port}")

        self._start_async_replan_bridge()

        async with websockets.serve(self._handle_client, self.host, self.port):
            asyncio.create_task(self._heartbeat_monitor())

            asyncio.create_task(self._command_polling_task())
            await asyncio.Future()

    def _start_async_replan_bridge(self) -> None:
        self._async_replan_listener = None
        self._async_runner_registered = False
        self._async_listener_started = False
        try:
            from Agents.master_agent import register_async_replan_runner
            self._async_runner_registered = bool(register_async_replan_runner())
            if not self._async_runner_registered:
                logger.warning("注册异步重规划 runner 失败（返回 False，Runner 未注册）")
        except Exception as e:
            logger.warning(f"注册异步重规划 runner 失败（忽略）: {e}")
        try:
            from shared_state.async_replan_bridge import AsyncReplanListener
            from shared_state.persistence import SharedStatePersistence
            self._async_replan_listener = AsyncReplanListener(
                persistence=SharedStatePersistence(),
                interval_seconds=5.0,
            )
            if self._async_replan_listener.start():
                self._async_listener_started = True
                logger.info("异步重规划监听器已启动（未关联反馈周期性重放）")
        except Exception as e:
            logger.warning(f"启动异步重规划监听器失败（忽略）: {e}")

        try:
            from scheduling.alns_channel import _strict_gate_enabled
            if _strict_gate_enabled() and not (
                self._async_runner_registered and self._async_listener_started
            ):
                self._record_async_loop_unavailable(
                    runner_registered=self._async_runner_registered,
                    listener_started=self._async_listener_started,
                )
        except Exception:
            pass

    def _record_async_loop_unavailable(self,
                                       runner_registered: bool,
                                       listener_started: bool) -> None:
        import os as _os
        import json as _json
        try:
            logger.warning(
                "[P0-06][降级] 异步重规划闭环不可用: runner_registered=%s, "
                "listener_started=%s（反馈可写入状态，但 Master 退出后无法被唤醒驱动"
                "重规划）。",
                runner_registered, listener_started,
            )
            _record = {
                "source": "websocket_server._start_async_replan_bridge",
                "status": "async_replan_loop_unavailable",
                "runner_registered": bool(runner_registered),
                "listener_started": bool(listener_started),
                "recorded_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            _out = _os.path.join(
                _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                "Agents",
                "async_replan_loop_unavailable.json",
            )
            with open(_out, "w", encoding="utf-8") as _f:
                _json.dump(_record, _f, ensure_ascii=False, indent=2)
        except Exception:
            try:
                logger.warning("[P0-06][降级] 异步闭环不可用审计写入失败")
            except Exception:
                pass

    async def _handle_client(self, websocket):
        client_id = f"{websocket.remote_address[0]}:{websocket.remote_address[1]}"
        logger.info(f"新客户端连接: {client_id}")

        machine_id = None
        try:
            async for message in websocket:
                try:
                    msg = Message.from_json(message)

                    if not accepts_execution_mode(msg.data):
                        await websocket.send(AckMessage(msg.msg_id, False, "Execution mode mismatch").to_json())
                        continue
                    sender = msg.data.get("machine_id")
                    registering = msg.msg_type == MessageType.MACHINE_REGISTER
                    if (not sender or (registering and machine_id and sender != machine_id)
                            or (not registering and (sender != machine_id or self.clients.get(sender) is not websocket))):
                        await websocket.send(AckMessage(msg.msg_id, False, "Machine registration required").to_json())
                        continue
                    if not registering and msg.data.get("fuel_level") is not None:
                        try:
                            msg.data["fuel_level"] = fuel_litres(msg.data, self.machine_info[sender].get("oil_capacity"))
                            msg.data["fuel_unit"] = "L"
                        except (TypeError, ValueError, OverflowError):
                            await websocket.send(AckMessage(msg.msg_id, False, "Invalid fuel reading or capacity").to_json())
                            continue
                    if not registering:
                        self.last_heartbeat[sender] = datetime.now().timestamp()
                    if msg.msg_type in self.message_handlers:
                        result = await self.message_handlers[msg.msg_type](msg, websocket)

                        if msg.msg_type == MessageType.MACHINE_REGISTER and result:
                            machine_id = msg.data.get("machine_id")
                            self.clients[machine_id] = websocket
                            logger.info(f"农机注册成功: {machine_id}")

                        ack = AckMessage(msg.msg_id, bool(result), "处理成功" if result else "Report rejected")
                        await websocket.send(ack.to_json())
                    else:
                        logger.warning(f"未知消息类型: {msg.msg_type.value}")
                        ack = AckMessage(msg.msg_id, False, "未知消息类型")
                        await websocket.send(ack.to_json())

                except json.JSONDecodeError as e:
                    logger.error(f"JSON解析错误: {e}")

                    try:
                        error_msg = {
                            "msg_type": "error",
                            "msg_id": "error",
                            "timestamp": int(datetime.now().timestamp()),
                            "data": {"error": "JSON解析错误", "details": str(e)}
                        }
                        await websocket.send(json.dumps(error_msg))
                    except:
                        pass
                except ValueError as e:
                    logger.error(f"无效的消息类型: {e}")
                    try:
                        error_msg = {
                            "msg_type": "error",
                            "msg_id": "error",
                            "timestamp": int(datetime.now().timestamp()),
                            "data": {"error": "无效的消息类型", "details": str(e)}
                        }
                        await websocket.send(json.dumps(error_msg))
                    except:
                        pass
                except Exception as e:
                    logger.error(f"消息处理错误: {e}", exc_info=True)

                    try:
                        error_msg = {
                            "msg_type": "error",
                            "msg_id": "error",
                            "timestamp": int(datetime.now().timestamp()),
                            "data": {"error": "消息处理错误", "details": str(e)}
                        }
                        await websocket.send(json.dumps(error_msg))
                    except:
                        pass

        except websockets.exceptions.ConnectionClosed:
            logger.info(f"客户端断开连接: {client_id}")
        finally:
            if machine_id and self.clients.get(machine_id) is websocket:
                del self.clients[machine_id]
                if machine_id in self.last_heartbeat:
                    del self.last_heartbeat[machine_id]
                logger.info(f"清理农机连接: {machine_id}")

                try:
                    machine_info = self.machine_info.get(machine_id, {})
                    position = machine_info.get("position", {})

                    if position and isinstance(position, dict):
                        position_x = position.get("x") or position.get("longitude")
                        position_y = position.get("y") or position.get("latitude")
                    else:
                        position_x = None
                        position_y = None

                    self.data_bridge.update_machine_status({
                        "machine_id": machine_id,
                        "status": MachineStatus.OFFLINE.value,
                        "position_x": position_x,
                        "position_y": position_y,
                        **({"fuel_level": machine_info["fuel_level"]} if machine_info.get("fuel_level") is not None else {}),
                        "current_task_id": None,
                        "current_plot_id": None,
                        "task_type": None,
                        "progress": 0.0,
                        "total_path_points": 0,
                        "current_path_point": 0,
                    })
                    logger.info(f"农机离线状态已写入数据库: {machine_id}")
                except Exception as e:
                    logger.error(f"更新农机离线状态失败: {machine_id}, 错误: {e}")

                _ws_bypass_sync_feedback({
                    'machine_id': machine_id,
                    'status': MachineStatus.OFFLINE.value,
                    'event_type': 'offline',
                })

    async def _handle_heartbeat(self, msg: Message, websocket: websockets.WebSocketServerProtocol) -> bool:
        machine_id = msg.data.get("machine_id")
        if machine_id:
            self.last_heartbeat[machine_id] = datetime.now().timestamp()
            logger.debug(f"收到心跳: {machine_id}")
        return True

    async def _handle_register(self, msg: Message, websocket: websockets.WebSocketServerProtocol) -> bool:
        machine_id = msg.data.get("machine_id")
        machine_type = msg.data.get("machine_type")
        position = msg.data.get("position")

        if not machine_id or not machine_type or not accepts_execution_mode(msg.data):
            logger.error("注册信息不完整")
            return False

        existing_status = self.data_bridge.get_machine_status(machine_id) or {}
        profile = self.data_bridge.get_machine_info(machine_id) or {}
        if not profile:
            return False
        capacity = profile.get("oil_capacity")
        try:
            reading = fuel_litres(msg.data, capacity)
        except (TypeError, ValueError, OverflowError):
            return False
        fuel = {"fuel_level": reading} if reading is not None else {}
        machine_type = profile.get("machine_type") or machine_type
        if existing_status.get("status") == "作业中":
            initial_status = "作业中"
            initial_task_id = existing_status.get("current_task_id")
            initial_plot_id = existing_status.get("current_plot_id")
            initial_task_type = existing_status.get("task_type")
            logger.info(f"农机{machine_id}重连，保留作业中状态: 任务={initial_task_id}, 地块={initial_plot_id}")
        else:
            initial_status = MachineStatus.IDLE.value
            initial_task_id = None
            initial_plot_id = None
            initial_task_type = None

        self.machine_info[machine_id] = {
            "machine_id": machine_id,
            "machine_type": machine_type,
            "position": position,
            "status": initial_status,
            **fuel,
            "oil_capacity": capacity,
            "register_time": datetime.now().isoformat()
        }

        self.last_heartbeat[machine_id] = datetime.now().timestamp()
        logger.info(f"农机注册: {machine_id} ({machine_type}), 初始状态: {initial_status}")

        try:
            if position and isinstance(position, dict):
                position_x = position.get("x") or position.get("longitude")
                position_y = position.get("y") or position.get("latitude")
            else:
                position_x = None
                position_y = None

            self.data_bridge.update_machine_status({
                "machine_id": machine_id,
                "status": initial_status,
                "position_x": position_x,
                "position_y": position_y,
                **fuel,
                "current_task_id": initial_task_id,
                "current_plot_id": initial_plot_id,
                "task_type": initial_task_type,
            })
            logger.info(f"农机注册成功并写入数据库: {machine_id}")
        except Exception as e:
            logger.error(f"农机注册写入数据库失败: {machine_id}, 错误: {e}")
            self.machine_info.pop(machine_id, None)
            self.last_heartbeat.pop(machine_id, None)
            return False

        _ws_bypass_sync_feedback({
            'machine_id': machine_id,
            **fuel,
            'position': position,
            'current_task_id': initial_task_id,
            'machine_type': machine_type,
            'status': initial_status,
            'event_type': 'register',
        })
        return True

    def _augment_feedback_with_task_context(self,
                                            machine_id: Optional[str],
                                            feedback_dict: dict,
                                            payload: Optional[Dict[str, Any]] = None) -> dict:
        try:
            from scheduling.alns_channel import _strict_gate_enabled
            if not _strict_gate_enabled():
                return feedback_dict
        except Exception:
            return feedback_dict

        try:
            payload = payload if isinstance(payload, dict) else {}
            db_status = {}
            try:
                db_status = self.data_bridge.get_machine_status(machine_id) or {}
            except Exception:
                db_status = {}

            task_id = (
                payload.get("task_id")
                or payload.get("current_task_id")
                or db_status.get("current_task_id")
            )
            plot_id = (
                payload.get("plot_id")
                or payload.get("field_id")
                or payload.get("current_plot_id")
                or db_status.get("current_plot_id")
            )
            task_type = (
                payload.get("task_type")
                or db_status.get("task_type")
            )
            progress = payload.get("progress")
            if progress is None:
                progress = db_status.get("progress")

            if task_id is not None:
                feedback_dict.setdefault("current_task_id", task_id)
                feedback_dict.setdefault("task_id", task_id)
            if plot_id is not None:
                feedback_dict.setdefault("current_plot_id", plot_id)
                feedback_dict.setdefault("plot_id", plot_id)
            if task_type is not None:
                feedback_dict.setdefault("task_type", task_type)
            if progress is not None:
                feedback_dict.setdefault("progress", progress)
        except Exception:
            return feedback_dict
        return feedback_dict

    async def _handle_error_report(self, msg: Message, websocket: websockets.WebSocketServerProtocol) -> bool:
        machine_id = msg.data.get("machine_id")
        error_info = msg.data.get("error_info")
        logger.error(f"农机错误报告: {machine_id} - {error_info}")

        if error_info:
            self.event_notifier.notify_error(
                machine_id,
                error_info.get("error_type", "unknown"),
                error_info.get("error_message", "")
            )
        _err_feedback = self._augment_feedback_with_task_context(
            machine_id,
            {
                'machine_id': machine_id,
                'error_report': error_info,
                'status': '故障',
            },
            payload=msg.data if isinstance(msg.data, dict) else None,
        )
        _ws_bypass_sync_feedback(_err_feedback)
        return True

    async def _handle_fuel_low(self, msg: Message, websocket: websockets.WebSocketServerProtocol) -> bool:
        machine_id = msg.data.get("machine_id")
        fuel_level = msg.data.get("fuel_level")
        if fuel_level is None:
            return False
        self.machine_info[machine_id]["fuel_level"] = fuel_level
        logger.warning(f"油量不足: {machine_id} - {fuel_level}L")

        self.event_notifier.notify_fuel_low(machine_id, fuel_level, msg.data)
        _fuel_feedback = self._augment_feedback_with_task_context(
            machine_id,
            {
                'machine_id': machine_id,
                'fuel_low': True,
                'fuel_level': fuel_level,
                'status': '低油量',
            },
            payload=msg.data if isinstance(msg.data, dict) else None,
        )
        _ws_bypass_sync_feedback(_fuel_feedback)
        return True

    async def _handle_refuel_complete(self, msg: Message, websocket: websockets.WebSocketServerProtocol) -> bool:
        machine_id = msg.data.get("machine_id")
        fuel_level = msg.data.get("fuel_level")
        if fuel_level is None:
            return False
        self.machine_info[machine_id]["fuel_level"] = fuel_level
        last_work_position = msg.data.get("last_work_position")

        logger.info(f"加油完成: {machine_id} - {fuel_level}L")
        if last_work_position:
            logger.info(f"最后作业位置: ({last_work_position['x']:.2f}, {last_work_position['y']:.2f})")

        self.event_notifier.notify_refuel_complete(machine_id, fuel_level, last_work_position)
        _ws_bypass_sync_feedback({
            'machine_id': machine_id,
            'refuel_complete': True,
            'fuel_level': fuel_level,
            'status': '加油完成',
        })
        return True

    async def _handle_progress_update(self, msg: Message, websocket: websockets.WebSocketServerProtocol) -> bool:
        machine_id = msg.data.get("machine_id")
        progress = msg.data.get("progress", 0.0)
        current_path_point = msg.data.get("current_path_point", 0)
        total_path_points = msg.data.get("total_path_points", 0)
        current_task_id = msg.data.get("current_task_id")
        current_plot_id = msg.data.get("current_plot_id")
        task_type = msg.data.get("task_type")
        status = msg.data.get("status", MachineStatus.WORKING.value)

        logger.info(f"进度更新: {machine_id} - {progress:.1f}% ({current_path_point}/{total_path_points}), 状态: {status}")

        existing_status = self.data_bridge.get_machine_status(machine_id) or {}
        if (not current_task_id or not 0 <= float(progress) <= 100
                or existing_status.get("current_task_id") not in (None, current_task_id)
                or existing_status.get("current_plot_id") not in (None, current_plot_id)):
            return False
        status_data = {
            'machine_id': machine_id,
            'status': status,
            'current_path_point': current_path_point,
            'total_path_points': total_path_points,
        }

        if current_task_id:
            status_data['current_task_id'] = current_task_id
        if current_plot_id not in (None, ''):
            status_data['current_plot_id'] = current_plot_id
        if self._has_effective_task_type(task_type):
            status_data['task_type'] = task_type

        if self._should_persist_work_progress(status, current_plot_id, task_type):
            try:
                progress_value = float(progress or 0.0)
            except (TypeError, ValueError):
                progress_value = 0.0

            try:
                existing_progress = float(existing_status.get("progress") or 0.0)
            except (TypeError, ValueError):
                existing_progress = 0.0

            if progress_value >= 100.0 or progress_value > existing_progress:
                status_data['progress'] = progress_value
            else:
                logger.info(
                    f"跳过非递增进度落库: machine_id={machine_id}, "
                    f"existing={existing_progress:.1f}, new={progress_value:.1f}, status={status}"
                )
        else:
            logger.info(
                f"跳过非作业阶段进度落库: machine_id={machine_id}, "
                f"status={status}, current_plot_id={current_plot_id}, task_type={task_type}"
            )

        self.data_bridge.update_machine_status(status_data)
        _ws_bypass_sync_feedback({
            'machine_id': machine_id,
            'status': status,
            'progress': progress,
            'current_task_id': current_task_id,
            'current_plot_id': current_plot_id,
            'task_type': task_type,
            'current_path_point': current_path_point,
            'total_path_points': total_path_points,
            'feedback_type': 'progress_update',
        })
        return True

    async def _handle_status_update(self, msg: Message, websocket: websockets.WebSocketServerProtocol) -> bool:
        logger.debug(f"[状态更新] 原始数据: {msg.data}")

        machine_id = msg.data.get("machine_id")
        new_status = msg.data.get("status")
        position = msg.data.get("position", {})

        if not machine_id or not new_status:
            logger.warning(f"[状态更新] 缺少必要字段: {msg.data}")
            return False

        if position and isinstance(position, dict):
            position_x = position.get("x") or position.get("longitude")
            position_y = position.get("y") or position.get("latitude")
        else:
            position_x = None
            position_y = None

        current_task = msg.data.get("current_task", {})
        task_id = current_task.get("task_id") if isinstance(current_task, dict) else None
        plot_id = current_task.get("plot_id") if isinstance(current_task, dict) else None
        task_type = current_task.get("task_type") if isinstance(current_task, dict) else None

        existing_status = self.data_bridge.get_machine_status(machine_id) or {}

        if machine_id not in self.machine_info:
            return False

        old_status = self.machine_info[machine_id].get("status") or existing_status.get("status")
        fuel = {"fuel_level": msg.data["fuel_level"]} if msg.data.get("fuel_level") is not None else {}
        try:
            update_data = {
                "machine_id": machine_id,
                "status": new_status,
                "position_x": position_x,
                "position_y": position_y,
                **fuel,
            }

            if new_status == MachineStatus.IDLE.value:
                update_data["current_task_id"] = None
                update_data["current_plot_id"] = None
                update_data["task_type"] = None
                update_data["progress"] = 0.0
                update_data["total_path_points"] = 0
                update_data["current_path_point"] = 0
            else:
                if task_id is not None:
                    update_data["current_task_id"] = task_id
                if plot_id is not None:
                    update_data["current_plot_id"] = plot_id
                if task_type is not None:
                    update_data["task_type"] = task_type

            self.data_bridge.update_machine_status(update_data)
            logger.debug(f"[状态更新] 数据库已更新: machine_id={machine_id}, status={new_status}")
        except Exception as e:
            logger.error(f"[状态更新] 数据库更新失败: {e}", exc_info=True)
            return False

        self.machine_info[machine_id].update({
            "status": new_status,
            "position": msg.data.get("position"),
            **fuel,
            "current_task": msg.data.get("current_task"),
            "update_time": datetime.now().isoformat()
        })
        if old_status != new_status:
            self.event_notifier.notify_status_change(machine_id, old_status, new_status, msg.data)

        _ws_bypass_sync_feedback({
            'machine_id': machine_id,
            'status': new_status,
            'current_task_id': task_id if new_status != MachineStatus.IDLE.value else None,
            **fuel,
            'position': msg.data.get("position"),
            'feedback_type': 'status_update',
        })

        return True

    async def _handle_task_complete(self, msg: Message, websocket: websockets.WebSocketServerProtocol) -> bool:
        machine_id = msg.data.get("machine_id")
        if not machine_id or not accepts_execution_mode(msg.data):
            return False
        event = self._build_completion_event_data(msg.data, {}, machine_id)
        if not event.get("task_id") or not self._is_completion_event_valid(event):
            return False
        existing_status = self.data_bridge.get_machine_status(machine_id) or {}
        for previous, supplied in (("current_task_id", "task_id"), ("current_plot_id", "plot_id")):
            if existing_status.get(previous) is not None and str(existing_status[previous]) != str(event[supplied]):
                return False

        def tasks(value):
            return set(value) if isinstance(value, (tuple, list)) else {value}
        if existing_status.get("task_type") and tasks(existing_status["task_type"]) != tasks(event["task_type"]):
            return False
        outcome = _ws_bypass_sync_feedback({
                "machine_id": machine_id, "task_complete": event, "status": MachineStatus.IDLE.value,
                "feedback_type": "task_complete", "execution_mode": execution_mode()})
        if outcome == "duplicate":
            return True
        if not outcome:
            return False

        try:
            self.data_bridge.update_machine_status({
                "machine_id": machine_id,
                "status": MachineStatus.IDLE.value,
                "current_task_id": None,
                "current_plot_id": None,
                "task_type": None,
                "progress": 0.0,
                "total_path_points": 0,
                "current_path_point": 0,
            })

            if machine_id in self.machine_info:
                self.machine_info[machine_id].update({
                    "status": MachineStatus.IDLE.value,
                    "current_task": None,
                    "update_time": datetime.now().isoformat()
                })

            logger.info(f"[任务完成] 状态已更新为空闲: {machine_id}")
        except Exception as e:
            logger.error(f"[任务完成] 数据库更新失败: {e}", exc_info=True)
            return False

        if outcome == "applied":
            self.event_notifier.notify_task_complete(machine_id, event)
        return True

    async def _heartbeat_monitor(self):
        while True:
            await asyncio.sleep(10)
            current_time = datetime.now().timestamp()

            for machine_id, last_time in list(self.last_heartbeat.items()):
                if current_time - last_time > self.heartbeat_timeout:
                    logger.warning(f"农机心跳超时: {machine_id}")

                    if machine_id in self.machine_info:
                        self.machine_info[machine_id]["status"] = MachineStatus.OFFLINE.value

    async def _command_polling_task(self):
        poll_count = 0
        while True:
            try:
                poll_count += 1
                await asyncio.sleep(1)

                pending_commands = self.data_bridge.get_pending_commands()

                if pending_commands:
                    for cmd in pending_commands:
                        command_id = cmd['command_id']
                        machine_id = cmd['machine_id']
                        command_type = cmd['command_type']
                        command_data = cmd['command_data']

                        if machine_id not in self.clients:
                            logger.warning(f"农机 {machine_id} 未在线,跳过指令 {command_id}")
                            continue

                        try:
                            if command_type == MessageType.COMMAND_GOTO_PLOT.value:
                                from cloud_server.protocol import GotoPlotCommand
                                task_id = command_data.get('task_id')
                                plot_id = command_data.get('plot_id')
                                task_type = command_data.get('task_type')
                                plot_position_gps = command_data.get('plot_position_gps', {})
                                plot_area = command_data.get('plot_area', 0.0)
                                path_points_gps = command_data.get('path_points_gps')
                                road_segment_count = command_data.get('road_segment_count')
                                work_segment_count = command_data.get('work_segment_count')
                                initial_completed_progress = command_data.get('initial_completed_progress')

                                machine_params = None
                                machine_info = None
                                try:
                                    machine_info = self.data_bridge.get_machine_info(machine_id)
                                    if machine_info:
                                        machine_params = {
                                            "machine_type": machine_info.get("machine_type"),
                                            "oil_capacity": machine_info.get("oil_capacity"),
                                            "work_speed": machine_info.get("work_speed"),
                                            "work_fuel": machine_info.get("work_fuel"),
                                            "road_speed": machine_info.get("road_speed"),
                                            "road_fuel": machine_info.get("road_fuel"),
                                            "safe_oil_threshold": machine_info.get("safe_oil_threshold"),
                                            "line_count": machine_info.get("line_count"),
                                            "line_spacing": machine_info.get("line_spacing"),
                                            "furrow_width": machine_info.get("furrow_width"),
                                            "plant_spacing": machine_info.get("plant_spacing"),
                                            "sowing_depth": machine_info.get("sowing_depth"),
                                            "work_capacity": machine_info.get("work_capacity"),
                                            "pesticide_application_rate": machine_info.get("pesticide_application_rate"),
                                            "flight_altitude": machine_info.get("flight_altitude")
                                        }

                                        machine_params = {k: v for k, v in machine_params.items() if v is not None}
                                        logger.info(f"查询到农机 {machine_id} 的作业参数: {machine_params}")
                                except Exception as e:
                                    logger.warning(f"查询农机参数失败: {machine_id}, 错误: {e}")

                                command_msg = GotoPlotCommand(
                                    machine_id=machine_id,
                                    plot_id=plot_id,
                                    task_type=task_type,
                                    plot_position_gps=plot_position_gps,
                                    plot_area=plot_area,
                                    path_points_gps=path_points_gps,
                                    task_id=task_id,
                                    machine_params=machine_params,
                                    road_segment_count=road_segment_count,
                                    work_segment_count=work_segment_count,
                                    initial_completed_progress=initial_completed_progress
                                )

                                from scheduling.submission import current_command_status
                                terminal = self.machine_info.get(machine_id, {})
                                if (not machine_info or terminal.get("status") not in ("空闲", "idle")
                                        or terminal.get("fuel_level") is None):
                                    continue
                                if terminal.get("oil_capacity") != machine_info.get("oil_capacity"):
                                    self.data_bridge.update_command_status(command_id, "failed", "Tank capacity changed")
                                    continue
                                gate = current_command_status(machine_id, command_data, release=True,
                                                              terminal_fuel=terminal["fuel_level"], profile=machine_info)
                                if gate == "wait":
                                    continue
                                if gate != "ready":
                                    self.data_bridge.update_command_status(command_id, "failed", "D-MADE: stale assignment")
                                    continue
                                success = await self.send_command(machine_id, command_msg)

                                if success:
                                    self.data_bridge.update_command_status(command_id, 'sent')
                                    logger.info(f"指令 {command_id} 发送成功: {machine_id} -> 地块{plot_id}, task_id: {task_id}, GPS路径点数: {len(path_points_gps) if path_points_gps else 0}")
                                else:
                                    self.data_bridge.update_command_status(command_id, 'failed', '发送失败')
                                    logger.error(f"指令 {command_id} 发送失败: {machine_id}")

                            elif command_type == MessageType.COMMAND_RETURN_REFUEL.value:
                                from cloud_server.protocol import ReturnRefuelCommand
                                depot_position = command_data.get('depot_position', {})
                                return_path = command_data.get('return_path')

                                command_msg = ReturnRefuelCommand(
                                    machine_id=machine_id,
                                    depot_position=(depot_position.get('x', 0.0), depot_position.get('y', 0.0)),
                                    return_path=return_path
                                )

                                success = await self.send_command(machine_id, command_msg)

                                if success:
                                    self.data_bridge.update_command_status(command_id, 'sent')
                                    path_info = f", 路径点数: {len(return_path)}" if return_path else ""
                                    logger.info(f"指令 {command_id} 发送成功: {machine_id} -> 返回加油{path_info}")
                                else:
                                    self.data_bridge.update_command_status(command_id, 'failed', '发送失败')
                                    logger.error(f"指令 {command_id} 发送失败: {machine_id}")

                            else:
                                logger.warning(f"未知指令类型: {command_type}, 指令ID: {command_id}")

                        except Exception as e:
                            logger.error(f"处理指令失败: {command_id}, 错误: {e}", exc_info=True)

                            self.data_bridge.update_command_status(command_id, 'failed', f'处理失败: {str(e)}')

            except pymysql.err.OperationalError as e:
                self._db_error_count += 1
                if self._db_error_count == 1 or self._db_error_count % 30 == 0:
                    logger.warning(
                        f"数据库连接失败（第 {self._db_error_count} 次），跳过本次指令轮询。"
                        f"请在系统设置中配置正确的数据库密码。错误: {e}"
                    )
                await asyncio.sleep(5)
            except Exception as e:
                logger.error(f"指令轮询任务错误: {e}", exc_info=True)
                await asyncio.sleep(5)

    async def send_command(self, machine_id: str, command: Message) -> bool:
        if machine_id not in self.clients:
            logger.error(f"农机未连接: {machine_id}")
            return False

        try:
            websocket = self.clients[machine_id]
            json_msg = command.to_json()

            await websocket.send(json_msg)
            logger.info(f"WebSocket消息发送成功")
            return True
        except Exception as e:
            logger.error(f"发送指令失败: {e}")
            import traceback
            traceback.print_exc()
            return False

    def get_machine_status(self, machine_id: str) -> Optional[Dict]:
        return self.machine_info.get(machine_id)

    def get_all_machines(self) -> Dict[str, Dict]:
        return self.machine_info.copy()

    def get_online_machines(self) -> Dict[str, Dict]:
        return {
            mid: info for mid, info in self.machine_info.items()
            if info.get("status") != MachineStatus.OFFLINE.value
        }

_server_instance: Optional[WebSocketServer] = None


_server_loop: Optional[asyncio.AbstractEventLoop] = None


def stop_server():
    global _server_loop
    if _server_loop and _server_loop.is_running():
        _server_loop.call_soon_threadsafe(_server_loop.stop)
        logger.info("云服务器停止指令已发送")
    else:
        logger.warning("云服务器事件循环未运行，无法停止")

def get_server() -> WebSocketServer:
    global _server_instance
    if _server_instance is None:
        _server_instance = WebSocketServer()
    return _server_instance

async def main():
    server = get_server()
    await server.start()

if __name__ == "__main__":
    asyncio.run(main())
