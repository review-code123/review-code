import json
import logging
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


class EventNotifier:
    EVENT_MACHINE_IDLE = 'machine_idle'
    EVENT_MACHINE_FUEL_LOW = 'machine_fuel_low'
    EVENT_MACHINE_TASK_COMPLETE = 'machine_task_complete'
    EVENT_MACHINE_REFUEL_COMPLETE = 'machine_refuel_complete'
    EVENT_MACHINE_ERROR = 'machine_error'

    def __init__(self, data_bridge):
        self.data_bridge = data_bridge

    def notify_status_change(self,
                             machine_id: str,
                             old_status: str,
                             new_status: str,
                             state_data: Optional[Dict[str, Any]] = None):

        if new_status not in {'空闲', 'idle'}:
            return

        # A status transition alone cannot establish task completion.
        self._create_event(
            self.EVENT_MACHINE_IDLE,
            machine_id,
            state_data or {},
            priority=3
        )

    def notify_fuel_low(self,
                        machine_id: str,
                        fuel_level: float,
                        state_data: Optional[Dict[str, Any]] = None):

        event_data = dict(state_data or {})
        event_data['fuel_level'] = fuel_level

        self._create_event(
            self.EVENT_MACHINE_FUEL_LOW,
            machine_id,
            event_data,
            priority=10
        )

    def notify_task_complete(self, machine_id: str, task_data: Dict[str, Any]):
        self._create_event(
            self.EVENT_MACHINE_TASK_COMPLETE,
            machine_id,
            task_data,
            priority=5
        )

    def notify_refuel_complete(self,
                               machine_id: str,
                               fuel_level: float,
                               last_work_position: dict = None):

        event_data = {
            'fuel_level': fuel_level,
            'last_work_position': last_work_position
        }

        self._create_event(
            self.EVENT_MACHINE_REFUEL_COMPLETE,
            machine_id,
            event_data,
            priority=5
        )

    def notify_error(self, machine_id: str, error_type: str, error_message: str):
        event_data = {
            'error_type': error_type,
            'error_message': error_message
        }

        self._create_event(
            self.EVENT_MACHINE_ERROR,
            machine_id,
            event_data,
            priority=15
        )

    def _create_event(self,
                      event_type: str,
                      machine_id: str,
                      event_data: Dict[str, Any],
                      priority: int = 0):

        try:
            event_data_json = json.dumps(event_data, ensure_ascii=False)

            query = """
                INSERT INTO system_events
                (event_type, machine_id, event_data, status, priority, created_at)
                VALUES (%s, %s, %s, 'pending', %s, NOW())
            """
            params = (event_type, machine_id, event_data_json, priority)

            self.data_bridge.execute_query(query, params)
            logger.debug(f"创建系统事件: {event_type}, 农机{machine_id}, 优先级={priority}")

        except Exception as e:
            logger.error(f"创建系统事件失败: {e}")
            import traceback
            traceback.print_exc()
