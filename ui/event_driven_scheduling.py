import logging
logger = logging.getLogger(__name__)

TASK_NAME_TO_TYPE = {
    '旋耕起垄': 'tillage',
    '施肥': 'fertilization',
    '播种': 'sowing',
}


def _build_task_progress_metadata(road_segment_count: int,
                                  work_segment_count: int,
                                  initial_completed_progress: float = 0.0) -> dict:

    return {
        'road_segment_count': max(int(road_segment_count or 0), 0),
        'work_segment_count': max(int(work_segment_count or 0), 0),
        'initial_completed_progress': max(0.0, min(float(initial_completed_progress or 0.0), 100.0))
    }

def plan_ui_horizon(allocator, **kwargs):
    """Preview unbound UI configurations locally, and validate associated missions."""
    from scheduling.replanning import _load_master_run_context, replan_horizon
    if not _load_master_run_context().get("shared_state_id"):
        return allocator(**kwargs)
    return replan_horizon(allocator, **kwargs)


def _get_field_initial_completed_progress(window, field_id: int) -> float:
    if hasattr(window, 'field_states') and field_id in window.field_states:
        field_state = window.field_states[field_id] or {}
        completed_progress = field_state.get('completed_progress', 0.0) or 0.0
        return max(0.0, min(float(completed_progress) * 100.0, 100.0))
    return 0.0

def _normalize_path_points(path_points):
    from PyQt5.QtCore import QPointF

    normalized_points = []
    for point in path_points or []:
        if isinstance(point, QPointF):
            normalized_points.append(QPointF(point.x(), point.y()))
        elif hasattr(point, 'x') and hasattr(point, 'y'):
            normalized_points.append(QPointF(float(point.x()), float(point.y())))
        elif isinstance(point, (list, tuple)) and len(point) >= 2:
            normalized_points.append(QPointF(float(point[0]), float(point[1])))

    return normalized_points

def _extract_field_path_points(path_info: dict):
    if not path_info:
        return []

    field_path_points = path_info.get('field_path_points') or []
    if field_path_points:
        return field_path_points

    path_points = path_info.get('path_points') or []
    if not path_points:
        return []

    road_point_count = max(int(path_info.get('road_segment_count') or 0), 0)
    field_start_index = min(road_point_count + 1, len(path_points))
    return path_points[field_start_index:]

def _get_task_completed_progress(window, field_id: int, task_type: str) -> float:
    progress = 0.0

    if hasattr(window, 'plot_completion_status') and field_id in window.plot_completion_status:
        plot_status = window.plot_completion_status[field_id] or {}
        task_status = plot_status.get('tasks', {}).get(task_type, {}) if task_type else {}
        remaining_area = task_status.get('remaining_area')
        plot_area = plot_status.get('plot_area', 0.0) or 0.0

        if remaining_area is not None and plot_area > 0:
            progress = (1.0 - (remaining_area / plot_area)) * 100.0

    if progress <= 0.0:
        progress = _get_field_initial_completed_progress(window, field_id)

    return max(0.0, min(float(progress or 0.0), 100.0))

def _normalize_machine_status(status) -> str:
    return str(status or '').strip().lower()

def _has_effective_task_type(task_value) -> bool:
    if isinstance(task_value, (list, tuple, set)):
        return any(str(item or '').strip() for item in task_value)
    return bool(str(task_value or '').strip())

def _clear_machine_active_task_state(machine_state: dict):
    if not isinstance(machine_state, dict):
        return

    machine_state['current_task'] = None
    machine_state['current_field'] = None
    machine_state['field_id'] = None
    machine_state['current_task_id'] = None
    machine_state['progress'] = 0.0
    machine_state['current_path_point'] = 0
    machine_state['total_path_points'] = 0
    machine_state['remaining_time'] = None

    if 'task_type' in machine_state:
        machine_state['task_type'] = None

def _mark_task_waiting_for_redispatch(task_status: dict):
    if not isinstance(task_status, dict):
        return

    task_status['in_progress'] = False
    task_status['paused'] = True
    task_status['assigned'] = False
    task_status['machine_materials'] = None

def _is_active_field_work_phase(window, machine_id: str, cloud_status=None) -> bool:
    cloud_status = cloud_status or {}
    machine_state = getattr(window, 'machine_states', {}).get(machine_id, {})
    status = _normalize_machine_status(cloud_status.get('status') or machine_state.get('status'))
    if status not in {'作业中', 'working'}:
        return False

    completion_context = window._resolve_machine_task_context(
        machine_id,
        cloud_status=cloud_status
    )
    field_id = completion_context.get('field_id')
    task_types = completion_context.get('task_types') or completion_context.get('bound_task_types') or []
    if field_id is None or not _has_effective_task_type(task_types):
        return False

    if getattr(window, 'client_driven_mode', False):
        next_path = machine_state.get('next_path') or {}
        if not next_path:
            return False

        try:
            road_segment_count = max(int(next_path.get('road_segment_count') or 0), 0)
            current_path_point = int(
                cloud_status.get('current_path_point', machine_state.get('current_path_point', 0)) or 0
            )
        except (TypeError, ValueError):
            return False

        return current_path_point > road_segment_count

    return True

def _get_resume_work_context(window, machine_id: str, field_id: int) -> dict:
    machine_state = window.machine_states.get(machine_id, {}) if hasattr(window, 'machine_states') else {}
    if not machine_state:
        return {}

    refuel_context = machine_state.get('_refuel_context') or {}
    if refuel_context.get('field_id') == field_id:
        field_path_points = (
            refuel_context.get('work_path_points')
            or refuel_context.get('field_path_points')
            or refuel_context.get('work_path')
            or []
        )
        if field_path_points:
            return {
                'field_path_points': field_path_points,
                'current_segment_index': refuel_context.get('current_segment_index')
            }

    next_path = machine_state.get('next_path') or {}
    if next_path.get('field_id') != field_id:
        return {}

    field_path_points = _extract_field_path_points(next_path)
    if not field_path_points:
        return {}

    current_segment_index = None
    current_path_point = machine_state.get('current_path_point')
    if current_path_point is not None:
        try:
            road_point_count = max(int(next_path.get('road_segment_count') or 0), 0)
            field_start_index = road_point_count + 1
            current_segment_index = max(int(current_path_point) - field_start_index, 0)
        except (TypeError, ValueError):
            current_segment_index = None

    return {
        'field_path_points': field_path_points,
        'current_segment_index': current_segment_index
    }

def _build_field_work_path_for_assignment(window, machine_id: str, field_id: int,
                                          start_progress: float = 0.0,
                                          last_work_position: tuple = None,
                                          work_width: float = 10.0):

    if not hasattr(window, 'visualization_widget') or not window.visualization_widget:
        return []

    resume_context = _get_resume_work_context(window, machine_id, field_id)
    saved_work_path = resume_context.get('field_path_points') or []
    current_segment_index = resume_context.get('current_segment_index')

    if last_work_position:
        work_path = window.visualization_widget.generate_field_work_path_from_progress(
            field_id,
            start_progress=start_progress,
            work_width=work_width,
            last_work_position=last_work_position,
            saved_work_path=saved_work_path,
            current_segment_index=current_segment_index
        )
        if work_path:
            return work_path

    if saved_work_path:
        normalized_path = _normalize_path_points(saved_work_path)
        if normalized_path:
            return normalized_path

    return window.visualization_widget.generate_field_work_path(field_id, work_width=work_width)

def init_event_driven_scheduling(self):
    try:
        from cloud_server.cloud_client import get_cloud_client

        self.cloud_client = get_cloud_client()

        self.cloud_client.register_event_callback('machine_idle', self.handle_machine_idle_event)
        self.cloud_client.register_event_callback('machine_fuel_low', self.handle_fuel_low_event)
        self.cloud_client.register_event_callback('machine_task_complete', self.handle_task_complete_event)
        self.cloud_client.register_event_callback('machine_refuel_complete', self.handle_refuel_complete_event)
        self.cloud_client.register_event_callback('machine_error', self.handle_machine_error_event)

        logger.debug("[INFO] 事件驱动调度初始化完成")

        if hasattr(self, 'cloud_server_toggle'):
            self.cloud_server_toggle.stateChanged.connect(self.on_cloud_server_toggle)

            if self.cloud_server_toggle.isChecked():
                self.start_cloud_server_background()
            else:
                self.update_cloud_connection_status(None)
        else:
            self.start_cloud_server_background()

    except Exception as e:
        logger.debug(f"[ERROR] 初始化事件驱动调度失败: {e}")
        import traceback
        traceback.print_exc()
        self.update_cloud_connection_status('error')

def poll_system_events(self):
    try:
        if not hasattr(self, 'cloud_client'):
            return

        if not getattr(self, '_event_polling_enabled', True):
            return

        if getattr(self, '_dispatch_completion_handled', False):
            return

        if not getattr(self, 'dispatch_active', False):
            return

        if not getattr(self, 'realtime_mode', False):
            return

        processed_count = self.cloud_client.poll_and_process_events(limit=50)

        if processed_count > 0:
            logger.debug(f"处理了{processed_count}个系统事件")

        self.sync_machine_status_from_cloud()

    except Exception as e:
        logger.debug(f"[ERROR] 轮询系统事件失败: {e}")

def handle_machine_idle_event(self, event_id: int, machine_id: str, event_data: dict) -> bool:
    try:
        logger.debug(f"[EVENT] 农机{machine_id}变为空闲状态")

        if machine_id in self.machine_states:
            self.machine_states[machine_id]['status'] = '空闲'
            self.machine_states[machine_id]['current_task'] = None

        self.trigger_rescheduling(f"农机{machine_id}空闲")

        return True

    except Exception as e:
        logger.debug(f"[ERROR] 处理农机空闲事件失败: {e}")
        return False

def handle_fuel_low_event(self, event_id: int, machine_id: str, event_data: dict) -> bool:
    try:
        fuel_level = event_data.get('fuel_level', 0)
        logger.debug(f"[EVENT] 农机{machine_id}油量不足: {fuel_level:.1f}L")

        if machine_id in self.machine_states:
            machine_state = self.machine_states[machine_id]
            machine_state['oil_left'] = fuel_level

            current_field = machine_state.get('current_field')
            if current_field:
                refuel_context = {
                    'field_id': current_field,
                    'task_type': machine_state.get('current_task'),
                    'work_position': machine_state.get('last_work_position') or machine_state.get('position'),
                    'current_path_point': machine_state.get('current_path_point')
                }

                next_path = machine_state.get('next_path') or {}
                if next_path.get('field_id') == current_field:
                    field_path_points = _extract_field_path_points(next_path)
                    if field_path_points:
                        refuel_context['field_path_points'] = field_path_points

                    current_path_point = machine_state.get('current_path_point')
                    if current_path_point is not None:
                        try:
                            road_point_count = max(int(next_path.get('road_segment_count') or 0), 0)
                            field_start_index = road_point_count + 1
                            current_segment_index = max(int(current_path_point) - field_start_index, 0)
                            refuel_context['current_segment_index'] = current_segment_index
                        except (TypeError, ValueError):
                            pass

                machine_state['_refuel_context'] = refuel_context
                logger.debug(f"已保存农机{machine_id}的加油续作上下文: field={current_field}, segment={refuel_context.get('current_segment_index')}")

            if current_field and hasattr(self, 'plot_completion_status') and current_field in self.plot_completion_status:
                status = self.plot_completion_status[current_field]
                if 'tasks' in status:
                    for task_type, task_status in status['tasks'].items():
                        if task_status.get('in_progress', False) and task_status.get('machine_materials') == machine_id:
                            _mark_task_waiting_for_redispatch(task_status)
                            logger.debug(f"[油量不足] 标记地块{current_field}的{task_type}任务为暂停状态（paused=True）")

        if machine_id in self.machine_states:
            machine_state = self.machine_states[machine_id]
            machine_state['status'] = '鍔犳补涓?'
            _clear_machine_active_task_state(machine_state)

        self.send_refuel_command(machine_id)

        return True

    except Exception as e:
        logger.debug(f"[ERROR] 处理油量不足事件失败: {e}")
        return False

def handle_task_complete_event(self, event_id: int, machine_id: str, event_data: dict) -> bool:
    try:
        task_id = event_data.get('task_id', '')
        logger.debug(f"[EVENT] 农机{machine_id}完成任务: {task_id}")

        current_field = event_data.get('plot_id') or event_data.get('field_id')

        machine_type = event_data.get('machine_type', '')
        if not machine_type and machine_id in self.machine_states:
            machine_type = self.machine_states[machine_id].get('type', '')

        if not current_field and machine_id in self.machine_states:
            current_field = self.machine_states[machine_id].get('current_field')

        if not current_field and hasattr(self, 'plot_completion_status'):
            for field_id, status in self.plot_completion_status.items():
                if 'active_machines' in status and machine_id in status['active_machines']:
                    current_field = field_id
                    break

        if current_field and hasattr(self, 'plot_completion_status') and current_field in self.plot_completion_status:
            from scheduling.tillage_algorithm import get_all_task_types_for_machine_type

            status = self.plot_completion_status[current_field]
            if 'tasks' not in status:
                logger.warning(f"地块{current_field}的 plot_completion_status 中没有 tasks 字段")
            else:
                updated_tasks = []

                task_type_cn = event_data.get('task_type', '')

                if isinstance(task_type_cn, list):
                    for single_task in task_type_cn:
                        if single_task in TASK_NAME_TO_TYPE:
                            task_type_en = TASK_NAME_TO_TYPE[single_task]
                        elif single_task in ['tillage', 'fertilization', 'sowing', 'pest_control']:
                            task_type_en = single_task
                        else:
                            logger.warning(f"无法识别的任务类型: {single_task}")
                            continue

                        if task_type_en and task_type_en in status['tasks']:
                            task_status = status['tasks'][task_type_en]

                            if task_status.get('completed', False):
                                logger.debug(f"[防重复] 地块{current_field}的{task_type_en}任务已经完成，跳过重复处理")
                                continue

                            task_status['completed'] = True
                            task_status['in_progress'] = False
                            task_status['process_started'] = False
                            task_status['assigned'] = False
                            task_status['machine_materials'] = None
                            updated_tasks.append(task_type_en)
                            logger.debug(f"[状态更新] 根据 event_data 精确更新: {single_task} -> {task_type_en}")
                elif task_type_cn:
                    task_type_en = TASK_NAME_TO_TYPE.get(task_type_cn, '')

                    if not task_type_en and task_type_cn in ['tillage', 'fertilization', 'sowing', 'pest_control']:
                        task_type_en = task_type_cn

                    if task_type_en and task_type_en in status['tasks']:
                        task_status = status['tasks'][task_type_en]

                        if task_status.get('completed', False):
                            logger.debug(f"[防重复] 地块{current_field}的{task_type_en}任务已经完成，跳过重复处理")
                        else:
                            task_status['completed'] = True
                            task_status['in_progress'] = False
                            task_status['process_started'] = False
                            task_status['assigned'] = False
                            task_status['machine_materials'] = None
                            updated_tasks.append(task_type_en)
                            logger.debug(f"[状态更新] 根据 event_data 精确更新: {task_type_cn} -> {task_type_en}")

                if machine_type:
                    all_task_types = get_all_task_types_for_machine_type(machine_type)

                    for task_type in all_task_types:
                        if task_type in status['tasks'] and task_type not in updated_tasks:
                            task_status = status['tasks'][task_type]

                            if task_status.get('completed', False):
                                logger.debug(f"[防重复] 地块{current_field}的{task_type}任务已经完成，跳过重复处理")
                                continue

                            task_status['completed'] = True
                            task_status['in_progress'] = False
                            task_status['process_started'] = False
                            task_status['assigned'] = False
                            task_status['machine_materials'] = None
                            updated_tasks.append(task_type)
                else:
                    logger.warning(f"machine_type 为空，无法批量更新任务")

                if updated_tasks:
                    logger.debug(f"[状态更新] 地块{current_field}已完成任务: {updated_tasks}")
        else:
            logger.warning(f"无法更新 plot_completion_status:")
            logger.debug(f"  current_field={current_field}")
            logger.debug(f"  hasattr(self, 'plot_completion_status')={hasattr(self, 'plot_completion_status')}")
            if hasattr(self, 'plot_completion_status') and current_field:
                logger.debug(f"  current_field in plot_completion_status={current_field in self.plot_completion_status}")

        if machine_id in self.machine_states:
            self.machine_states[machine_id]['status'] = '空闲'
            self.machine_states[machine_id]['current_task'] = None
            self.machine_states[machine_id]['current_field'] = None

        self.trigger_rescheduling(f"农机{machine_id}完成任务")

        return True

    except Exception as e:
        logger.debug(f"[ERROR] 处理任务完成事件失败: {e}")
        import traceback
        traceback.print_exc()
        return False

def handle_refuel_complete_event(self, event_id: int, machine_id: str, event_data: dict) -> bool:
    try:
        fuel_level = event_data.get('fuel_level', 100.0)
        last_work_position = event_data.get('last_work_position')

        logger.debug(f"[EVENT] 农机{machine_id}加油完成: {fuel_level:.1f}L")
        if last_work_position:
            logger.debug(f"[EVENT] 最后作业位置: ({last_work_position['x']:.2f}, {last_work_position['y']:.2f})")

        if machine_id in self.machine_states:
            machine_state = self.machine_states[machine_id]
            machine_state['status'] = '空闲'
            machine_state['oil_left'] = fuel_level
            _clear_machine_active_task_state(machine_state)

            if last_work_position:
                if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                    transformer = self.field_marking_widget.get_coordinate_transformer()
                    if transformer and transformer.is_calibrated:
                        try:
                            pixel_x, pixel_y = transformer.gps_to_pixel(
                                last_work_position['x'],
                                last_work_position['y']
                            )

                            machine_state['last_work_position'] = (pixel_x, pixel_y)

                            logger.debug(f"GPS坐标 ({last_work_position['x']:.6f}, {last_work_position['y']:.6f}) 转换为像素坐标 ({pixel_x:.2f}, {pixel_y:.2f})")
                            logger.debug(f"保存最后作业位置用于断点续作: ({pixel_x:.2f}, {pixel_y:.2f})")
                        except Exception as e:
                            logger.debug(f"[ERROR] GPS坐标转换失败: {e}")
                            import traceback
                            traceback.print_exc()
                    else:
                        logger.debug(f"[ERROR] 坐标转换器未标定，无法转换GPS坐标")
                else:
                    logger.debug(f"[ERROR] 无法获取坐标转换器")

        self.trigger_rescheduling(f"农机{machine_id}加油完成")

        return True

    except Exception as e:
        logger.debug(f"[ERROR] 处理加油完成事件失败: {e}")
        import traceback
        traceback.print_exc()
        return False

def handle_machine_error_event(self, event_id: int, machine_id: str, event_data: dict) -> bool:
    try:
        error_type = event_data.get('error_type', 'unknown')
        error_message = event_data.get('error_message', '')
        logger.debug(f"[EVENT] 农机{machine_id}故障: {error_type} - {error_message}")

        if machine_id in self.machine_states:
            self.machine_states[machine_id]['status'] = '故障'

        self.trigger_rescheduling(f"农机{machine_id}故障")

        return True

    except Exception as e:
        logger.debug(f"[ERROR] 处理农机故障事件失败: {e}")
        return False

def trigger_rescheduling(self, reason: str):
    try:
        if not getattr(self, 'realtime_mode', False):
            logger.debug(f"实时调度已结束，跳过重新调度: {reason}")
            return

        if not getattr(self, 'dispatch_active', False):
            logger.debug(f"调度未启动，跳过重新调度: {reason}")
            return

        logger.debug(f"触发重新调度: {reason}")

        if hasattr(self, 'info_panel'):
            self.info_panel.append_log(f"[调度] {reason}，触发重新调度")

        if not hasattr(self, 'cloud_client'):
            logger.debug("[WARN] cloud_client未初始化，无法触发重新调度")
            return

        logger.debug("[INFO] 步骤1：处理所有待处理事件...")
        pending_events_count = self.cloud_client.poll_and_process_events(limit=100)
        if pending_events_count > 0:
            logger.debug(f"已处理 {pending_events_count} 个待处理事件")

        logger.debug("[INFO] 步骤2：同步最新状态...")
        self.sync_machine_status_from_cloud()

        all_machine_status = self.cloud_client.get_all_machine_status()

        idle_machines = []
        for machine_id, status in all_machine_status.items():
            if status['status'] == '空闲' or status['status'] == 'idle':
                idle_machines.append(machine_id)

        if not idle_machines:
            logger.debug("[INFO] 没有空闲农机，无需重新调度")
            return

        logger.debug(f"发现{len(idle_machines)}台空闲农机: {idle_machines}")

        waiting_plots = self._get_waiting_plots()
        if self._finalize_realtime_dispatch_if_complete(
            waiting_plots=waiting_plots,
            machine_statuses=all_machine_status,
            reason=reason
        ):
            return

        self._allocate_tasks_using_alns(
            idle_machines,
            all_machine_status,
            waiting_plots=waiting_plots
        )

    except Exception as e:
        logger.debug(f"[ERROR] 触发重新调度失败: {e}")
        import traceback
        traceback.print_exc()

def _allocate_tasks_using_alns(self,
                                       idle_machines: list,
                                       all_machine_status: dict,
                                       waiting_plots: list = None):

    try:
        import time
        from scheduling.tillage_algorithm import get_tillage_allocation_result

        logger.debug(f"开始使用ALNS算法为{len(idle_machines)}台空闲农机分配任务")

        available_machines = self._prepare_available_machines(idle_machines)

        if not available_machines:
            logger.debug("[WARN] 没有可用的农机，退出分配")
            return

        if waiting_plots is None:
            waiting_plots = self._get_waiting_plots()

        if not waiting_plots:
            if self._finalize_realtime_dispatch_if_complete(
                waiting_plots=waiting_plots,
                machine_statuses=all_machine_status,
                reason="事件驱动调度无待作业地块"
            ):
                return
            logger.debug("[INFO] 没有待作业地块，退出分配")
            return

        logger.debug(f"发现{len(waiting_plots)}个待作业地块: {waiting_plots}")

        plot_areas = self._get_plot_areas(waiting_plots)

        plot_positions = self._get_plot_positions(waiting_plots)

        current_time = time.time()
        logger.debug(f"调用ALNS算法进行分配...")

        import os, json as _json
        _ma_state_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "Agents",
            "master_agent_state.json"
        )
        _operation_scenario = 'routine'
        try:
            if os.path.exists(_ma_state_file):
                with open(_ma_state_file, 'r', encoding='utf-8') as _f:
                    _ma_state = _json.load(_f)
                _operation_scenario = _ma_state.get('operation_scenario', 'routine')
        except Exception:
            pass
        logger.debug(f"事件驱动调度：使用作业场景 '{_operation_scenario}'（来自 master agent 自主判断）")

        current_phase = getattr(self, 'current_dispatch_phase', 'tillage_sowing')
        if current_phase == 'field_management':
            from scheduling.guan_algorithm import get_guan_allocation_result
            logger.debug("[INFO] 事件驱动调度：当前为田间管理阶段，使用 guan_algorithm")
            allocation_result = plan_ui_horizon(get_guan_allocation_result,
                available_machines=available_machines,
                waiting_plots=waiting_plots,
                plot_areas=plot_areas,
                current_time=current_time,
                plot_positions=plot_positions,
                plot_completion_status=getattr(self, 'plot_completion_status', None),
                verbose=True,
                enable_reallocation=False,
                operation_scenario=_operation_scenario
            )
        else:
            from scheduling.shou_algorithm import get_shou_allocation_result
            allocator = get_shou_allocation_result if current_phase == "harvest" else get_tillage_allocation_result
            allocation_result = plan_ui_horizon(allocator,
                available_machines=available_machines,
                waiting_plots=waiting_plots,
                plot_areas=plot_areas,
                current_time=current_time,
                plot_positions=plot_positions,
                plot_completion_status=getattr(self, 'plot_completion_status', None),
                verbose=True,
                enable_reallocation=False,
                operation_scenario=_operation_scenario
            )

        if not allocation_result:
            logger.debug("[WARN] 调度算法未返回分配结果")
            return

        logger.debug(f"调度算法返回分配结果: {len(allocation_result)}个地块")

        self._send_allocation_commands(allocation_result)

    except Exception as e:
        logger.debug(f"[ERROR] 使用ALNS算法分配任务失败: {e}")
        import traceback
        traceback.print_exc()

def _prepare_available_machines(self, idle_machines: list) -> dict:
    try:
        available_machines = {}
        main_window_self = self

        def get_default_work_speed(machine_type):
            try:
                from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG
                type_to_config_key = {
                    '旋耕起垄施肥播种一体机': 'cfs_machine',
                    '旋耕起垄施肥一体机': 'cf_machine',
                    '施肥播种一体机': 'fs_machine',
                    '旋耕起垄机': 'cultivator_machine',
                    '施肥机': 'fertilizer_machine',
                    '播种机': 'seeder_machine',
                    '无人机': 'wrj_machine',
                    '植保机': 'zb_machine',
                    '带存储装置收获机': 'harvester_machine',
                    '收获机': 'harvester_n_machine'
                }
                config_key = type_to_config_key.get(machine_type)
                if config_key and config_key in MACHINE_CAPACITY_CONFIG:
                    config = MACHINE_CAPACITY_CONFIG[config_key]
                    work_speed_range = config.get('work_speed_range', [5.0])
                    return work_speed_range[0]
            except:
                pass
            return 5.0

        class SimpleMachine:
            def __init__(self, machine_id, machine_name, machine_type, machine_state):
                self.machine_id = machine_id
                self.name1 = machine_name
                self.ID = machine_type
                self.status = '空闲'
                self.work_speed = machine_state.get('work_speed', get_default_work_speed(machine_type))
                self.road_speed = machine_state.get('road_speed', 20)
                self.oil_left = machine_state.get('oil_left')
                self.oil_max = machine_state.get('oil_max', 20.0)
                self.current_position = machine_state.get('position')

        for machine_id in idle_machines:
            if machine_id not in self.machine_states:
                continue

            machine_state = self.machine_states[machine_id]
            machine_name = machine_state.get('name', machine_id)

            from scheduling.resource_constraints import MACHINE_KINDS
            machine_type = machine_state.get("type") or machine_state.get("machine_type")
            machine_type = MACHINE_KINDS.get(machine_type, machine_type)
            if not machine_type:
                if '旋耕起垄施肥播种一体机' in machine_name:
                    machine_type = '旋耕起垄施肥播种一体机'
                elif '旋耕起垄施肥一体机' in machine_name:
                    machine_type = '旋耕起垄施肥一体机'
                elif '施肥播种一体机' in machine_name:
                    machine_type = '施肥播种一体机'
                elif '旋耕起垄机' in machine_name:
                    machine_type = '旋耕起垄机'
                elif '施肥机' in machine_name:
                    machine_type = '施肥机'
                elif '播种机' in machine_name:
                    machine_type = '播种机'
                elif '无人机' in machine_name:
                    machine_type = '无人机'
                elif '植保机' in machine_name:
                    machine_type = '植保机'
                elif '带存储装置收获机' in machine_name:
                    machine_type = '带存储装置收获机'
                elif '收获机' in machine_name:
                    machine_type = '收获机'
                elif '运输车' in machine_name:
                    machine_type = '运输车'
                else:
                    logger.debug(f"[WARN] 未知农机类型: {machine_name}")
                    continue

            machine_obj = SimpleMachine(machine_id, machine_name, machine_type, machine_state)

            if machine_type not in available_machines:
                available_machines[machine_type] = []
            available_machines[machine_type].append(machine_obj)

        return available_machines

    except Exception as e:
        logger.debug(f"[ERROR] 准备可用农机数据失败: {e}")
        import traceback
        traceback.print_exc()
        return {}

def _get_missing_tasks_for_phase(self, field_id, verbose: bool = False) -> list:
    current_phase = getattr(self, 'current_dispatch_phase', 'tillage_sowing')
    if current_phase == "harvest":
        from scheduling.shou_algorithm import get_missing_shou_task_types
        return get_missing_shou_task_types(field_id, self.plot_completion_status, verbose=verbose)
    if current_phase == 'field_management':
        from scheduling.guan_algorithm import get_missing_guan_task_types
        return get_missing_guan_task_types(
            field_id,
            self.plot_completion_status,
            verbose=verbose
        )
    else:
        from scheduling.tillage_algorithm import get_missing_task_types
        return get_missing_task_types(
            field_id,
            self.plot_completion_status,
            verbose=verbose
        )

def _get_waiting_plots(self) -> list:
    try:
        waiting_plots = []

        if hasattr(self, 'plot_completion_status') and self.plot_completion_status:
            for field_id, status in self.plot_completion_status.items():
                missing_tasks = self._get_missing_tasks_for_phase(
                    field_id,
                    verbose=False
                )

                if missing_tasks:
                    waiting_plots.append(field_id)

        return waiting_plots

    except Exception as e:
        logger.debug(f"[ERROR] 获取等待地块列表失败: {e}")
        return []

def _get_plot_areas(self, waiting_plots: list) -> list:
    try:
        max_field_id = max(waiting_plots) if waiting_plots else 0

        plot_areas = [0.0] * (max_field_id + 1)

        for field_id in waiting_plots:
            if hasattr(self, 'plot_completion_status') and field_id in self.plot_completion_status:
                status = self.plot_completion_status[field_id]

                if 'tasks' in status:
                    missing_tasks = self._get_missing_tasks_for_phase(field_id)

                    if missing_tasks:
                        remaining_areas = []
                        for task_type in missing_tasks:
                            if task_type in status['tasks']:
                                task_info = status['tasks'][task_type]
                                remaining_area = task_info.get('remaining_area')
                                if remaining_area is not None:
                                    remaining_areas.append(remaining_area)

                        if remaining_areas:
                            max_remaining = max(remaining_areas)
                            plot_areas[field_id] = max_remaining
                            logger.debug(f"[面积计算] 地块{field_id}使用剩余面积: {max_remaining:.2f}亩 (缺失任务: {missing_tasks})")
                            continue

                area = status.get('plot_area', 32.0)
                plot_areas[field_id] = area
            else:
                plot_areas[field_id] = 32.0

        return plot_areas

    except Exception as e:
        logger.debug(f"[ERROR] 获取地块面积失败: {e}")

        max_field_id = max(waiting_plots) if waiting_plots else 0
        return [32.0] * (max_field_id + 1)

def _get_plot_positions(self, waiting_plots: list) -> dict:
    try:
        plot_positions = {}

        for field_id in waiting_plots:
            position = self.get_field_position(field_id)
            plot_positions[field_id] = position

        return plot_positions

    except Exception as e:
        logger.debug(f"[ERROR] 获取地块位置失败: {e}")
        return {}

def _send_allocation_commands(self, allocation_result: dict):
    _dispatched: dict = {}
    try:
        logger.debug(f"开始发送分配指令...")

        self._register_dispatch_machines_from_allocation(allocation_result)

        for plot_idx, allocation_info in allocation_result.items():
            logger.debug(f"处理地块{plot_idx}的分配...")

            members = ((task, row, mid) for task, row in allocation_info.items()
                       if task == row["visit_tasks"][0]
                       for mid in (row["machine_id"], *row.get("support_machine_ids", [])))
            for task_type, task_info, machine_id in members:
                logger.debug("任务 %s 分配给农机 %s", task_type, machine_id)
                plot_position = self.get_field_position(plot_idx)
                fields = getattr(self, "plot_completion_status", {}) or {}
                plot_area = fields.get(plot_idx, {}).get("plot_area") or task_info["area"]

                path_points_list = None
                field_path_points_list = None
                start_progress = _get_task_completed_progress(self, plot_idx, task_type)
                path_progress_meta = _build_task_progress_metadata(
                    0,
                    0,
                    start_progress
                )
                total_distance_m = 100.0

                try:
                    if hasattr(self, 'visualization_widget') and self.visualization_widget:
                        from PyQt5.QtCore import QPointF
                        from scheduling.road_planning import ScaleCalculator, GraphNode, GraphEdge
                        import uuid

                        machine_state = self.machine_states.get(machine_id, {})
                        machine_pos = machine_state.get('position')
                        last_work_pos = machine_state.get('last_work_position')
                        is_partial_completion = start_progress > 0.0 and last_work_pos is not None

                        if machine_pos:
                            logger.debug(f"使用当前位置作为道路规划起点: ({machine_pos[0]:.2f}, {machine_pos[1]:.2f})")
                        elif last_work_pos:
                            machine_pos = last_work_pos
                            logger.debug(f"缺少当前位置，回退为最后作业位置: ({machine_pos[0]:.2f}, {machine_pos[1]:.2f})")

                        if start_progress > 0.0:
                            logger.debug(f"地块{plot_idx}存在已完成进度: {start_progress:.1f}%")
                        if last_work_pos:
                            logger.debug(f"获取到最后作业位置: ({last_work_pos[0]:.2f}, {last_work_pos[1]:.2f})")

                        field_work_path_qpoints = _build_field_work_path_for_assignment(
                            self,
                            machine_id,
                            plot_idx,
                            start_progress=start_progress,
                            last_work_position=last_work_pos,
                            work_width=10.0
                        )
                        if not field_work_path_qpoints:
                            raise Exception(f"无法生成地块{plot_idx}的作业路径")

                        field_path_points_list = [[p.x(), p.y()] for p in field_work_path_qpoints]

                        if not machine_pos:
                            logger.debug(f"[WARN] 无法获取农机{machine_id}的当前位置，使用简化路径")
                            path_points_list = field_path_points_list
                            if path_points_list:
                                path_progress_meta = _build_task_progress_metadata(
                                    0,
                                    len(field_work_path_qpoints),
                                    start_progress
                                )
                        else:
                            logger.debug(f"为农机{machine_id}规划到地块{plot_idx}的完整路径")

                            if not hasattr(self, 'field_marking_widget') or not self.field_marking_widget:
                                raise Exception("field_marking_widget不可用")

                            field_entry_manager = self.field_marking_widget.get_field_entry_manager()
                            path_planner = self.field_marking_widget.get_path_planner()
                            road_graph = self.field_marking_widget.get_road_graph()

                            if not all([field_entry_manager, path_planner, road_graph]):
                                raise Exception("路径规划组件不完整")

                            route_start_pos = machine_pos
                            if is_partial_completion:
                                warehouse = self.field_marking_widget.get_warehouse()
                                if warehouse:
                                    route_start_pos = (warehouse.point.x(), warehouse.point.y())
                                    logger.debug(f"断点续作从仓库重新规划道路段: ({route_start_pos[0]:.2f}, {route_start_pos[1]:.2f})")

                            entry_result = field_entry_manager.get_or_compute_entry(
                                plot_idx,
                                QPointF(route_start_pos[0], route_start_pos[1]),
                                self.visualization_widget,
                                work_start_point=field_work_path_qpoints[0]
                            )

                            if not entry_result:
                                raise Exception(f"无法计算地块{plot_idx}的入口点")

                            entry_point, road_point, work_start_point, segment_info = entry_result

                            start_node_id = field_entry_manager._find_closest_road_node(
                                QPointF(route_start_pos[0], route_start_pos[1])
                            )
                            if not start_node_id:
                                raise Exception(f"无法找到农机{machine_id}附近的道路节点")

                            temp_road_node_id = f"temp_entry_{uuid.uuid4().hex[:8]}"
                            temp_node = GraphNode(temp_road_node_id, road_point, "temp_entry")
                            road_graph.add_node(temp_node)

                            pixels_per_meter = self.field_marking_widget.get_scale_config().get('pixels_per_meter', 1.0)

                            endpoint_node_1, endpoint_node_2 = field_entry_manager.get_segment_endpoint_nodes(
                                segment_info, road_graph
                            )

                            if endpoint_node_1:
                                point_1 = road_graph.nodes[endpoint_node_1].position
                                dist = field_entry_manager._distance(road_point, point_1)
                                meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, pixels_per_meter)
                                edge_1 = GraphEdge(temp_road_node_id, endpoint_node_1, meter_dist, [road_point, point_1])
                                road_graph.add_edge(edge_1)

                            if endpoint_node_2:
                                point_2 = road_graph.nodes[endpoint_node_2].position
                                dist = field_entry_manager._distance(road_point, point_2)
                                meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, pixels_per_meter)
                                edge_2 = GraphEdge(temp_road_node_id, endpoint_node_2, meter_dist, [road_point, point_2])
                                road_graph.add_edge(edge_2)

                            path_to_road_point = path_planner.find_shortest_path(start_node_id, temp_road_node_id)
                            road_graph.remove_node(temp_road_node_id)

                            if not path_to_road_point:
                                raise Exception(f"无法计算从{start_node_id}到地块入口的道路路径")

                            full_path_points = []
                            for point in path_to_road_point['path_points']:
                                if hasattr(point, 'x') and hasattr(point, 'y'):
                                    full_path_points.append([point.x(), point.y()])
                                else:
                                    full_path_points.append(point)

                            full_path_points.append([entry_point.x(), entry_point.y()])

                            for qpoint in field_work_path_qpoints:
                                full_path_points.append([qpoint.x(), qpoint.y()])

                            extra_dist_px = field_entry_manager._distance(road_point, entry_point)
                            extra_dist_m = ScaleCalculator.pixel_distance_to_meters(extra_dist_px, pixels_per_meter)

                            field_work_dist_px = 0.0
                            for i in range(len(field_work_path_qpoints) - 1):
                                p1 = field_work_path_qpoints[i]
                                p2 = field_work_path_qpoints[i + 1]
                                field_work_dist_px += field_entry_manager._distance(p1, p2)
                            field_work_dist_m = ScaleCalculator.pixel_distance_to_meters(field_work_dist_px, pixels_per_meter)

                            total_distance_m = path_to_road_point['distance'] + extra_dist_m + field_work_dist_m

                            path_points_list = full_path_points
                            path_progress_meta = _build_task_progress_metadata(
                                len(path_to_road_point['path_points']),
                                len(field_work_path_qpoints),
                                start_progress
                            )

                            logger.debug(f"完整路径规划成功:")
                            logger.debug(f"  - 道路路径: {path_to_road_point['distance']:.1f}m ({len(path_to_road_point['path_points'])}个点)")
                            logger.debug(f"  - 到入口点: {extra_dist_m:.1f}m")
                            logger.debug(f"  - 地块内作业: {field_work_dist_m:.1f}m ({len(field_work_path_qpoints)}个点)")
                            logger.debug(f"  - 总距离: {total_distance_m:.1f}m，总路径点数: {len(full_path_points)}个")

                except Exception as e:
                    logger.debug(f"[WARN] 完整路径规划失败，使用简化路径: {e}")
                    try:
                        if hasattr(self, 'visualization_widget') and self.visualization_widget:
                            machine_state = self.machine_states.get(machine_id, {})
                            last_work_pos = machine_state.get('last_work_position')
                            path_qpoints = _build_field_work_path_for_assignment(
                                self,
                                machine_id,
                                plot_idx,
                                start_progress=start_progress,
                                last_work_position=last_work_pos,
                                work_width=10.0
                            )
                            if path_qpoints and len(path_qpoints) > 0:
                                path_points_list = [[p.x(), p.y()] for p in path_qpoints]
                                field_path_points_list = path_points_list
                                path_progress_meta = _build_task_progress_metadata(
                                    0,
                                    len(path_qpoints),
                                    start_progress
                                )
                    except Exception as e2:
                        logger.debug(f"[ERROR] 简化路径规划也失败: {e2}")

                if path_points_list and machine_id in self.machine_states:
                    self.machine_states[machine_id]['next_path'] = {
                        'path_points': path_points_list,
                        'field_path_points': field_path_points_list or path_points_list,
                        'distance': total_distance_m,
                        'field_id': plot_idx,
                        'road_segment_count': path_progress_meta['road_segment_count'],
                        'work_segment_count': path_progress_meta['work_segment_count'],
                        'initial_completed_progress': path_progress_meta['initial_completed_progress']
                    }

                task_types_to_send = task_info["visit_tasks"]

                plot_position_gps = None
                path_points_gps = None

                if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                    transformer = self.field_marking_widget.get_coordinate_transformer()
                    if transformer and transformer.is_calibrated:
                        try:
                            lon, lat = transformer.pixel_to_gps(plot_position[0], plot_position[1])
                            plot_position_gps = {'lon': lon, 'lat': lat}

                            if path_points_list:
                                path_points_gps = []
                                for point in path_points_list:
                                    lon, lat = transformer.pixel_to_gps(point[0], point[1])
                                    path_points_gps.append([lon, lat])

                            logger.debug(f"已将坐标转换为GPS格式: 地块位置={plot_position_gps}, 路径点数={len(path_points_gps) if path_points_gps else 0}")
                        except Exception as e:
                            logger.debug(f"[ERROR] GPS坐标转换失败: {e}")
                            import traceback
                            traceback.print_exc()

                            continue
                    else:
                        logger.debug(f"[ERROR] 坐标转换器未标定，无法发送GPS坐标")

                        continue
                else:
                    logger.debug(f"[ERROR] 无法获取坐标转换器，无法发送GPS坐标")

                    continue

                _alns_task_id = task_info.get('task_id')
                _op_type_for_task = (
                    task_info.get('operation_type')
                    or task_info.get('task_operation_type')
                    or getattr(self, 'captured_operation_type', '')
                    or ''
                )

                success = self.cloud_client.send_goto_plot_command(
                    machine_id=machine_id,
                    plot_id=plot_idx,
                    task_type=task_types_to_send,
                    road_segment_count=path_progress_meta['road_segment_count'],
                    work_segment_count=path_progress_meta['work_segment_count'],
                    initial_completed_progress=path_progress_meta['initial_completed_progress'],
                    plot_position_gps=plot_position_gps,
                    plot_area=plot_area,
                    priority=0,
                    path_points_gps=path_points_gps,
                    distance=total_distance_m,
                    task_id=_alns_task_id,
                    shared_state_id=task_info.get("shared_state_id"),
                    operation_type=_op_type_for_task
                )

                if success:
                    logger.debug(f"✓ 已发送指令: {machine_id} → 地块{plot_idx} ({task_type})")

                    _dispatched.setdefault(plot_idx, {})[task_type] = task_info

                    if machine_id in self.machine_states:
                        self.machine_states[machine_id]['current_field'] = plot_idx
                        self.machine_states[machine_id]['current_task'] = task_type
                        self.machine_states[machine_id]['status'] = '移动中'

                    if hasattr(self, 'info_panel'):
                        self.info_panel.append_log(f"[调度] {machine_id} → 地块{plot_idx}")
                else:
                    logger.debug(f"[ERROR] ✗ 发送指令失败: {machine_id}")

        logger.debug(f"分配指令发送完成")

    except Exception as e:
        logger.debug(f"[ERROR] 发送分配指令失败: {e}")
        import traceback
        traceback.print_exc()

    return _dispatched

def send_refuel_command(self, machine_id: str):
    try:
        if not hasattr(self, 'cloud_client'):
            return

        machine_position = None
        if hasattr(self, 'visualization_widget') and self.visualization_widget:
            if hasattr(self.visualization_widget, 'machine_items') and machine_id in self.visualization_widget.machine_items:
                machine_item = self.visualization_widget.machine_items[machine_id]
                machine_position = (machine_item.pos().x(), machine_item.pos().y())
            else:
                logger.warning(f"无法从 visualization_widget 获取农机{machine_id}的位置")
        else:
            logger.warning(f"visualization_widget 不可用")

        depot_position = (0, 0)
        if hasattr(self, 'warehouse_position') and self.warehouse_position:
            depot_position = self.warehouse_position
        elif hasattr(self, 'field_marking_widget') and self.field_marking_widget:
            warehouse = self.field_marking_widget.get_warehouse()
            if warehouse:
                depot_position = (warehouse.point.x(), warehouse.point.y())
        else:
            logger.warning(f"仓库位置未设置，使用默认位置 (0, 0)")

        return_path = None
        if machine_position and depot_position:
            if hasattr(self, 'plan_path_for_machine'):
                try:
                    path_info = self.plan_path_for_machine(machine_id, machine_position, depot_position)
                    if path_info and path_info.get('path_points'):
                        return_path = path_info['path_points']
                        distance = path_info.get('distance', 0)
                        logger.debug(f"为农机{machine_id}规划返回路径成功: {len(return_path)}个路径点, 距离{distance:.2f}米")
                    else:
                        logger.warning(f"农机{machine_id}路径规划返回空结果")
                except Exception as e:
                    logger.debug(f"[ERROR] 农机{machine_id}路径规划失败: {e}")
                    import traceback
                    traceback.print_exc()
            else:
                logger.debug(f"[ERROR] plan_path_for_machine 方法不可用，无法规划路径")
        else:
            if not machine_position:
                logger.debug(f"[ERROR] 无法获取农机{machine_id}的位置，无法规划路径")
            if not depot_position:
                logger.debug(f"[ERROR] 无法获取仓库位置，无法规划路径")

        depot_position_gps = None
        return_path_gps = None

        if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
            transformer = self.field_marking_widget.get_coordinate_transformer()
            if transformer and transformer.is_calibrated:
                try:
                    if depot_position:
                        lon, lat = transformer.pixel_to_gps(depot_position[0], depot_position[1])
                        depot_position_gps = (lon, lat)
                        logger.debug(f"仓库位置转换为GPS: ({depot_position[0]:.2f}, {depot_position[1]:.2f}) -> ({lon:.6f}, {lat:.6f})")

                    if return_path:
                        return_path_gps = []
                        for point in return_path:
                            lon, lat = transformer.pixel_to_gps(point[0], point[1])
                            return_path_gps.append([lon, lat])
                        logger.debug(f"返回路径已转换为GPS坐标: {len(return_path_gps)}个路径点")
                except Exception as e:
                    logger.debug(f"[ERROR] GPS坐标转换失败: {e}")
                    import traceback
                    traceback.print_exc()

                    logger.debug(f"[ERROR] 坐标转换失败，无法发送返回加油指令")
                    return
            else:
                logger.debug(f"[ERROR] 坐标转换器未标定，无法发送GPS坐标")
                return
        else:
            logger.debug(f"[ERROR] 无法获取坐标转换器，无法发送GPS坐标")
            return

        if depot_position_gps:
            self.cloud_client.send_return_refuel_command(machine_id, depot_position_gps, return_path_gps)

            if return_path_gps:
                logger.debug(f"已发送返回加油指令给农机{machine_id}，包含{len(return_path_gps)}个GPS路径点")
            else:
                logger.debug(f"已发送返回加油指令给农机{machine_id}（无路径数据，将使用简单路径）")
        else:
            logger.debug(f"[ERROR] 仓库位置GPS坐标转换失败，无法发送指令")

    except Exception as e:
        logger.debug(f"[ERROR] 发送返回加油指令失败: {e}")
        import traceback
        traceback.print_exc()

def allocate_tasks_to_idle_machines(self, idle_machines: list, all_machine_status: dict):
    return self._allocate_tasks_using_alns(idle_machines, all_machine_status)

def get_pending_plots(self) -> list:
    try:
        from scheduling.tillage_algorithm import get_missing_task_types

        pending_plots = []

        if hasattr(self, 'plot_completion_status') and self.plot_completion_status:
            for field_id, status in self.plot_completion_status.items():
                missing_tasks = get_missing_task_types(
                    field_id,
                    self.plot_completion_status,
                    verbose=False
                )

                if missing_tasks:
                    position = self.get_field_position(field_id)
                    plot_area = status.get('plot_area', 32.0)
                    task_type = missing_tasks[0]

                    plot_info = {
                        'plot_id': field_id,
                        'task_type': task_type,
                        'position': position,
                        'area': plot_area
                    }

                    pending_plots.append(plot_info)

        elif hasattr(self, 'field_states'):
            for field_id, field_state in self.field_states.items():
                status = field_state.get('status', '')
                if status in ['待作业', '等待分配', 'pending']:
                    plot_info = self.get_plot_info(field_id)
                    if plot_info:
                        pending_plots.append(plot_info)

        return pending_plots

    except Exception as e:
        logger.debug(f"[ERROR] 获取待作业地块失败: {e}")
        import traceback
        traceback.print_exc()
        return []

def get_plot_info(self, field_id: int) -> dict:
    try:
        if hasattr(self, 'schedule_data') and self.schedule_data:
            fields = self.schedule_data.fields
            if field_id in fields:
                field_info = fields[field_id]

                position = self.get_field_position(field_id)

                task_type = field_info.tasks[0] if field_info.tasks else 'tillage'

                return {
                    'plot_id': field_id,
                    'task_type': task_type,
                    'position': position,
                    'area': field_info.area
                }

        return None

    except Exception as e:
        logger.debug(f"[ERROR] 获取地块信息失败: {e}")
        return None

def get_field_position(self, field_id: int) -> tuple:
    try:
        if hasattr(self, 'visualization_widget') and self.visualization_widget:
            if hasattr(self.visualization_widget, 'field_marking_widget'):
                field_marking_widget = self.visualization_widget.field_marking_widget
                if field_marking_widget and hasattr(field_marking_widget, 'fields'):
                    for field in field_marking_widget.fields:
                        if isinstance(field, int):
                            continue

                        if hasattr(field, 'field_id') and field.field_id == field_id:
                            points = field.points
                            if points and len(points) > 0:
                                center_x = sum(p.x() for p in points) / len(points)
                                center_y = sum(p.y() for p in points) / len(points)
                                return (center_x, center_y)

        if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
            for field in self.field_marking_widget.fields:
                if isinstance(field, int):
                    continue

                if hasattr(field, 'field_id') and field.field_id == field_id:
                    points = field.points
                    if points and len(points) > 0:
                        center_x = sum(p.x() for p in points) / len(points)
                        center_y = sum(p.y() for p in points) / len(points)
                        return (center_x, center_y)

        if hasattr(self, 'schedule_data') and self.schedule_data:
            fields = self.schedule_data.fields
            if field_id in fields:
                field = fields[field_id]
                if hasattr(field, 'position') and field.position:
                    x, y = field.position
                    return field.position

        logger.warning(f"无法获取地块{field_id}的位置，使用默认值(0, 0)")
        return (0, 0)

    except Exception as e:
        logger.debug(f"[ERROR] 获取地块位置失败: {e}")
        import traceback
        traceback.print_exc()
        return (0, 0)

def get_machine_type(self, machine_id: str) -> str:
    try:
        if hasattr(self, 'machine_states') and machine_id in self.machine_states:
            return self.machine_states[machine_id].get('machine_type', '')

        if hasattr(self, 'schedule_data') and self.schedule_data:
            initial_machines = self.schedule_data.initial_machines
            if machine_id in initial_machines:
                return initial_machines[machine_id].machine_type

        return ''

    except Exception as e:
        logger.debug(f"[ERROR] 获取农机类型失败: {e}")
        return ''

def sync_machine_status_from_cloud(self):
    try:
        if not hasattr(self, 'cloud_client'):
            return

        all_machine_status = self.cloud_client.get_all_machine_status()

        if not all_machine_status:
            return

        for machine_id, cloud_status in all_machine_status.items():
            if machine_id not in self.machine_states:
                self.machine_states[machine_id] = {}

            old_last_work_position = self.machine_states[machine_id].get('last_work_position')

            self.machine_states[machine_id].update({
                'status': cloud_status['status'],
                'position': cloud_status['position'],
                'oil_left': cloud_status['fuel_level'],
                'current_task': cloud_status.get('current_task'),
                'machine_type': cloud_status.get('machine_type'),
                'name': cloud_status.get('machine_name', machine_id),
                'progress': cloud_status.get('progress', 0.0),
                'current_path_point': cloud_status.get('current_path_point', 0),
                'total_path_points': cloud_status.get('total_path_points', 0),
            })

            if old_last_work_position:
                self.machine_states[machine_id]['last_work_position'] = old_last_work_position

            progress = cloud_status.get('progress', 0.0)
            current_plot_id = cloud_status.get('current_plot_id')
            task_type = cloud_status.get('task_type', [])

            if cloud_status['status'] in ['空闲', 'idle'] and hasattr(self, 'plot_completion_status'):
                for plot_id, plot_status in self.plot_completion_status.items():
                    if 'tasks' in plot_status:
                        for task_type_key, task_status in plot_status['tasks'].items():
                            if (task_status.get('machine_materials') == machine_id and
                                task_status.get('in_progress', False) and
                                not task_status.get('completed', False)):

                                task_status['paused'] = True
                                task_status['assigned'] = False

            if current_plot_id and task_type:
                if hasattr(self, 'plot_completion_status') and current_plot_id in self.plot_completion_status:
                    if not isinstance(task_type, list):
                        task_type = [task_type]

                    status = self.plot_completion_status[current_plot_id]
                    if 'tasks' in status:
                        for single_task in task_type:
                            if single_task in TASK_NAME_TO_TYPE:
                                task_type_en = TASK_NAME_TO_TYPE[single_task]
                            elif single_task in ['tillage', 'fertilization', 'sowing', 'pest_control']:
                                task_type_en = single_task
                            else:
                                continue

                            if task_type_en in status['tasks']:
                                task_status = status['tasks'][task_type_en]

                                if progress >= 100.0:
                                    if not task_status.get('completed', False):
                                        task_status['completed'] = True
                                        task_status['in_progress'] = False
                                        task_status['assigned'] = False
                                        task_status['machine_materials'] = None

                                elif progress > 0.0:
                                    if not task_status.get('completed', False):
                                        task_status['in_progress'] = True
                                        task_status['paused'] = False
                                        task_status['assigned'] = True
                                        task_status['machine_materials'] = machine_id

                                        plot_area = status.get('plot_area', 32.0)
                                        field_progress_percent = None
                                        if hasattr(self, '_get_machine_field_work_progress_percent'):
                                            field_progress_percent = self._get_machine_field_work_progress_percent(
                                                machine_id,
                                                current_plot_id,
                                                status_data=cloud_status,
                                                prefer_visualization=False
                                            )
                                        if field_progress_percent is None:
                                            continue
                                        completed_ratio = max(0.0, min(float(field_progress_percent) / 100.0, 1.0))
                                        remaining_area = plot_area * (1.0 - completed_ratio)
                                        task_status['remaining_area'] = remaining_area

        self.update_machine_cards_display()

    except Exception as e:
        logger.debug(f"[ERROR] 同步农机状态失败: {e}")
        import traceback
        traceback.print_exc()

def update_machine_cards_display(self):
    try:
        if not hasattr(self, 'machine_cards_container'):
            return

        for machine_id, machine_state in self.machine_states.items():
            card = self.find_machine_card(machine_id)
            if card:
                card.update_status(
                    status=machine_state.get('status', '未知'),
                    fuel_level=machine_state.get('oil_left', 0),
                    position=machine_state.get('position', (0, 0)),
                    current_task=machine_state.get('current_task')
                )

    except Exception as e:
        logger.debug(f"[ERROR] 更新农机卡片显示失败: {e}")

def find_machine_card(self, machine_id: str):
    try:
        if not hasattr(self, 'machine_cards_container'):
            return None

        for i in range(self.machine_cards_container.count()):
            widget = self.machine_cards_container.itemAt(i).widget()
            if hasattr(widget, 'machine_id') and widget.machine_id == machine_id:
                return widget

        return None

    except Exception as e:
        logger.debug(f"[ERROR] 查找农机卡片失败: {e}")
        return None

def start_cloud_server_background(self):
    import threading

    existing_thread = getattr(self, '_cloud_server_thread', None)
    if existing_thread and existing_thread.is_alive():
        logger.debug("[INFO] 云服务器线程已在运行，跳过启动")
        self.update_cloud_connection_status('running')
        return

    self.update_cloud_connection_status('starting')
    self._server_was_running = False
    logger.debug("[INFO] 正在后台启动云服务器...")

    def run_server():
        import asyncio
        import sys
        import os

        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if project_root not in sys.path:
            sys.path.insert(0, project_root)

        try:
            from cloud_server.websocket_server import main as server_main
            from cloud_server.config_file_watcher import start_config_watcher

            watcher_thread = threading.Thread(
                target=lambda: start_config_watcher(background=False),
                daemon=True
            )
            watcher_thread.start()
            logger.debug("[INFO] 配置文件监控已启动")

            asyncio.run(server_main())
        except RuntimeError as e:
            if "Event loop stopped before Future completed" in str(e):
                logger.debug("[INFO] 云服务器已正常停止（事件循环已关闭）")
            else:
                logger.debug(f"[ERROR] 云服务器启动失败: {e}")
                import traceback
                traceback.print_exc()
        except Exception as e:
            logger.debug(f"[ERROR] 云服务器启动失败: {e}")
            import traceback
            traceback.print_exc()

    self._cloud_server_thread = threading.Thread(target=run_server, daemon=True, name="CloudServerThread")
    self._cloud_server_thread.start()
    logger.debug("[INFO] 云服务器后台线程已启动")

    self.start_cloud_status_checker()

def start_cloud_status_checker(self):
    try:
        from PyQt5.QtCore import QTimer
        self._cloud_status_check_count = 0

        old_timer = getattr(self, '_cloud_status_timer', None)
        if old_timer:
            old_timer.stop()
        self._cloud_status_timer = QTimer()
        self._cloud_status_timer.timeout.connect(lambda: self.check_cloud_server_status())
        self._cloud_status_timer.start(2000)
    except Exception as e:
        logger.debug(f"[ERROR] 启动状态检测定时器失败: {e}")

def check_cloud_server_status(self):
    try:
        thread = getattr(self, '_cloud_server_thread', None)
        was_running = getattr(self, '_server_was_running', False)

        if thread is None:
            self.update_cloud_connection_status(None)
            return

        if thread.is_alive():
            if not was_running:
                self._server_was_running = True
                self._cloud_status_check_count = 0
                timer = getattr(self, '_cloud_status_timer', None)
                if timer:
                    timer.start(5000)
                logger.debug("[INFO] 云服务器已成功启动，切换为持续监控模式（每5秒）")
            self.update_cloud_connection_status('running')
        else:
            if was_running:
                logger.debug("[ERROR] 云服务器线程意外退出！")
                self.update_cloud_connection_status('error')
            else:
                self._cloud_status_check_count = getattr(self, '_cloud_status_check_count', 0) + 1
                if self._cloud_status_check_count > 30:
                    timer = getattr(self, '_cloud_status_timer', None)
                    if timer:
                        timer.stop()
                    self.update_cloud_connection_status('error')
                    logger.debug("[ERROR] 云服务器启动超时（60秒内线程未存活）")
                else:
                    self.update_cloud_connection_status('starting')

    except Exception as e:
        logger.debug(f"[ERROR] 检测云服务器状态失败: {e}")

def stop_cloud_server(self):
    try:
        from cloud_server.websocket_server import stop_server
        stop_server()
        logger.debug("[INFO] 云服务器停止指令已发送")
    except Exception as e:
        logger.debug(f"[ERROR] 发送停止指令失败: {e}")

    self._server_was_running = False

    timer = getattr(self, '_cloud_status_timer', None)
    if timer:
        timer.stop()

    self.update_cloud_connection_status(None)
    logger.debug("[INFO] 云服务器已关闭")

def on_cloud_server_toggle(self, state):
    from PyQt5.QtCore import Qt
    checked = (state == Qt.Checked) if hasattr(state, '__class__') and state.__class__.__name__ == 'CheckState' else bool(state)
    if checked:
        logger.debug("[INFO] 用户开启云服务器")
        self.start_cloud_server_background()
    else:
        logger.debug("[INFO] 用户关闭云服务器")
        self.stop_cloud_server()

def update_cloud_connection_status(self, status):
    try:
        if not hasattr(self, 'cloud_status_indicator'):
            return

        if status is True:
            status = 'running'
        elif status is False:
            status = 'error'

        if status == 'running':
            self.cloud_status_indicator.setStyleSheet("""
                QLabel {
                    background-color: #4CAF50;
                    border-radius: 8px;
                    border: 2px solid #388E3C;
                }
            """)
            self.cloud_status_label.setText("Running")
            self.cloud_status_label.setStyleSheet("""
                QLabel {
                    font-family: "微软雅黑";
                    font-size: 14px;
                    font-weight: bold;
                    margin-left: 5px;
                    margin-right: 15px;
                    color: #388E3C;
                }
            """)
        elif status == 'starting':
            self.cloud_status_indicator.setStyleSheet("""
                QLabel {
                    background-color: #FFC107;
                    border-radius: 8px;
                    border: 2px solid #F9A825;
                }
            """)
            self.cloud_status_label.setText("Starting")
            self.cloud_status_label.setStyleSheet("""
                QLabel {
                    font-family: "微软雅黑";
                    font-size: 14px;
                    font-weight: bold;
                    margin-left: 5px;
                    margin-right: 15px;
                    color: #F57F17;
                }
            """)
        elif status == 'error':
            self.cloud_status_indicator.setStyleSheet("""
                QLabel {
                    background-color: #F44336;
                    border-radius: 8px;
                    border: 2px solid #C62828;
                }
            """)
            self.cloud_status_label.setText("Not running")
            self.cloud_status_label.setStyleSheet("""
                QLabel {
                    font-family: "微软雅黑";
                    font-size: 14px;
                    font-weight: bold;
                    margin-left: 5px;
                    margin-right: 15px;
                    color: #C62828;
                }
            """)
        else:
            self.cloud_status_indicator.setStyleSheet("""
                QLabel {
                    background-color: #9E9E9E;
                    border-radius: 8px;
                    border: 2px solid #757575;
                }
            """)
            self.cloud_status_label.setText("Disconnected")
            self.cloud_status_label.setStyleSheet("""
                QLabel {
                    font-family: "微软雅黑";
                    font-size: 14px;
                    font-weight: bold;
                    margin-left: 5px;
                    margin-right: 15px;
                    color: #757575;
                }
            """)

    except Exception as e:
        logger.debug(f"[ERROR] 更新云服务器连接状态失败: {e}")

def handle_machine_idle_event(self, event_id: int, machine_id: str, event_data: dict) -> bool:
    try:
        if getattr(self, '_dispatch_completion_handled', False):
            if machine_id in self.machine_states:
                machine_state = self.machine_states[machine_id]
                machine_state['status'] = '空闲'
                _clear_machine_active_task_state(machine_state)
            return True

        idle_context = self._resolve_machine_task_context(machine_id, event_data=event_data)
        has_unfinished_bound_task = self._machine_has_unfinished_bound_task(machine_id)
        completion_confirmed = self._is_task_completion_confirmed(machine_id, idle_context)

        if has_unfinished_bound_task and not completion_confirmed:
            previous_pending = self._get_pending_task_completion(machine_id) or {}
            previous_signature = previous_pending.get('_completion_signature')
            current_signature = self._remember_pending_task_completion(machine_id, idle_context)
            if machine_id in self.machine_states:
                self.machine_states[machine_id]['status'] = '空闲'
            if previous_signature != current_signature:
                info_msg = (
                    f"[INFO] 农机{machine_id}已空闲，等待任务完成确认，"
                    f"context={idle_context}"
                )
                logger.debug("农机%s已空闲，等待任务完成确认，context=%s", machine_id, idle_context)
                if hasattr(self, 'info_panel'):
                    self.info_panel.append_log(info_msg)
            return True

        logger.debug(f"[EVENT] 农机{machine_id}变为空闲状态")

        if machine_id in self.machine_states:
            machine_state = self.machine_states[machine_id]
            machine_state['status'] = '空闲'
            _clear_machine_active_task_state(machine_state)
            self._clear_pending_task_completion(machine_id)
            if completion_confirmed:
                machine_state.pop('_refuel_context', None)

        if self._finalize_realtime_dispatch_if_complete(reason=f"农机{machine_id}空闲"):
            return True

        self.trigger_rescheduling(f"农机{machine_id}空闲")
        return True

    except Exception as e:
        logger.debug(f"[ERROR] 处理农机空闲事件失败: {e}")
        return False

def handle_task_complete_event(self, event_id: int, machine_id: str, event_data: dict) -> bool:
    try:
        if getattr(self, '_dispatch_completion_handled', False):
            return True

        task_event_data = {}
        if isinstance(event_data, dict):
            nested_task_info = event_data.get('task_info')
            if isinstance(nested_task_info, dict):
                task_event_data.update(nested_task_info)
            task_event_data.update(event_data)

        task_id = task_event_data.get('task_id', '')
        logger.debug(f"[EVENT] 农机{machine_id}完成任务: {task_id}")

        completion_context = self._resolve_machine_task_context(
            machine_id,
            event_data=task_event_data
        )
        if self._is_task_completion_processed(machine_id, completion_context):
            self._clear_pending_task_completion(machine_id)
            return True

        if not self._is_task_completion_confirmed(machine_id, completion_context):
            warning_msg = (
                f"[WARNING] 忽略农机{machine_id}的完成事件："
                f"任务未达到100%或任务上下文不完整，context={completion_context}"
            )
            logger.debug("%s", warning_msg)
            if hasattr(self, 'info_panel'):
                self.info_panel.append_log(warning_msg)
            return True

        updated_tasks = self._mark_task_context_completed(machine_id, completion_context)
        if updated_tasks:
            logger.debug(f"[状态更新] 地块{completion_context.get('field_id')}已完成任务: {updated_tasks}")

        self._clear_pending_task_completion(machine_id)
        self._mark_task_completion_processed(machine_id, completion_context)
        if machine_id in self.machine_states:
            machine_state = self.machine_states[machine_id]
            machine_state['status'] = '空闲'
            self._clear_machine_task_runtime_state(machine_id, clear_refuel_context=True)

        if self._finalize_realtime_dispatch_if_complete(
            reason=f"农机{machine_id}完成任务"
        ):
            return True

        self.trigger_rescheduling(f"农机{machine_id}完成任务")
        return True

    except Exception as e:
        logger.debug(f"[ERROR] 处理任务完成事件失败: {e}")
        import traceback
        traceback.print_exc()
        return False

def trigger_rescheduling(self, reason: str):
    try:
        if not getattr(self, 'realtime_mode', False):
            logger.debug(f"实时调度已结束，跳过重新调度: {reason}")
            return

        if not getattr(self, 'dispatch_active', False):
            logger.debug(f"调度未启动，跳过重新调度: {reason}")
            return

        logger.debug(f"触发重新调度: {reason}")

        if hasattr(self, 'info_panel'):
            self.info_panel.append_log(f"[调度] {reason}，触发重新调度")

        if not hasattr(self, 'cloud_client'):
            logger.debug("[WARN] cloud_client未初始化，无法触发重新调度")
            return

        logger.debug("[INFO] 步骤1：处理所有待处理事件...")
        pending_events_count = self.cloud_client.poll_and_process_events(limit=100)
        if pending_events_count > 0:
            logger.debug(f"已处理 {pending_events_count} 个待处理事件")

        logger.debug("[INFO] 步骤2：同步最新状态...")
        self.sync_machine_status_from_cloud()

        logger.debug("[INFO] 步骤3：获取最新的农机状态...")
        all_machine_status = self.cloud_client.get_all_machine_status()

        idle_machines = []
        effective_machine_statuses = {}
        for machine_id, status in all_machine_status.items():
            cloud_status = status or {}
            effective_status = dict(cloud_status)
            machine_status = str(cloud_status.get('status', '')).strip()

            completion_context = self._resolve_machine_task_context(
                machine_id,
                cloud_status=cloud_status
            )
            completion_confirmed = self._is_task_completion_confirmed(
                machine_id,
                completion_context
            )
            has_unfinished_bound_task = self._machine_has_unfinished_bound_task(machine_id)
            cloud_has_task_context = self._cloud_status_has_task_context(cloud_status)

            if machine_status in {'空闲', 'idle'}:
                if has_unfinished_bound_task or (cloud_has_task_context and not completion_confirmed):
                    warning_msg = (
                        f"[WARNING] 调度忽略农机{machine_id}的空闲状态："
                        f"仍存在未完成绑定任务，cloud_status={cloud_status}"
                    )
                    logger.debug("%s", warning_msg)
                    if hasattr(self, 'info_panel'):
                        self.info_panel.append_log(warning_msg)
                    effective_status['status'] = '作业中'
                else:
                    idle_machines.append(machine_id)

            effective_machine_statuses[machine_id] = effective_status

        waiting_plots = self._get_waiting_plots()
        if self._finalize_realtime_dispatch_if_complete(
            waiting_plots=waiting_plots,
            machine_statuses=effective_machine_statuses,
            reason=reason
        ):
            return

        if not idle_machines:
            logger.debug("[INFO] 没有真正空闲的农机，无需重新调度")
            return

        logger.debug(f"发现{len(idle_machines)}台真正空闲农机: {idle_machines}")

        self._allocate_tasks_using_alns(
            idle_machines,
            all_machine_status,
            waiting_plots=waiting_plots
        )

    except Exception as e:
        logger.debug(f"[ERROR] 触发重新调度失败: {e}")
        import traceback
        traceback.print_exc()

def sync_machine_status_from_cloud(self):
    try:
        if not hasattr(self, 'cloud_client'):
            return

        all_machine_status = self.cloud_client.get_all_machine_status()
        if not all_machine_status:
            return

        for machine_id, cloud_status in all_machine_status.items():
            if machine_id not in self.machine_states:
                self.machine_states[machine_id] = {}

            machine_state = self.machine_states[machine_id]
            old_last_work_position = machine_state.get('last_work_position')
            old_current_field = machine_state.get('current_field')
            old_current_task = machine_state.get('current_task')
            pending_completion_context = self._get_pending_task_completion(machine_id) or {}
            explicit_idle_without_task_context = (
                str(cloud_status.get('status') or '').strip() in {'空闲', 'idle'}
                and not self._cloud_status_has_task_context(cloud_status)
            )
            preserve_pending_completion_context = (
                explicit_idle_without_task_context and bool(pending_completion_context)
            )

            current_task_value = cloud_status.get('current_task')
            if current_task_value is None and cloud_status.get('task_type') is not None:
                current_task_value = cloud_status.get('task_type')
            if current_task_value is None and not explicit_idle_without_task_context:
                current_task_value = old_current_task
            if current_task_value is None and preserve_pending_completion_context:
                current_task_value = (
                    pending_completion_context.get('task_types')
                    or pending_completion_context.get('bound_task_types')
                    or old_current_task
                )

            current_field_value = cloud_status.get('current_plot_id')
            if current_field_value is None and not explicit_idle_without_task_context:
                current_field_value = old_current_field
            if current_field_value is None and preserve_pending_completion_context:
                current_field_value = pending_completion_context.get('field_id') or old_current_field

            current_task_id_value = cloud_status.get('current_task_id')
            if current_task_id_value is None and isinstance(cloud_status.get('current_task'), dict):
                current_task_id_value = cloud_status.get('current_task', {}).get('task_id')
            if current_task_id_value is None and preserve_pending_completion_context:
                current_task_id_value = (
                    pending_completion_context.get('task_id')
                    or machine_state.get('current_task_id')
                )

            task_type_value = cloud_status.get('task_type')
            if task_type_value is None and isinstance(cloud_status.get('current_task'), dict):
                task_type_value = cloud_status.get('current_task', {}).get('task_type')
            if task_type_value is None and preserve_pending_completion_context:
                task_type_value = (
                    pending_completion_context.get('task_types')
                    or pending_completion_context.get('bound_task_types')
                )

            pending_progress_value = pending_completion_context.get('progress')
            if pending_progress_value is None:
                pending_progress_value = machine_state.get('progress', 0.0)
            pending_current_path_point = (
                machine_state.get('current_path_point')
                if preserve_pending_completion_context
                else cloud_status.get('current_path_point', 0)
            )
            pending_total_path_points = (
                machine_state.get('total_path_points')
                if preserve_pending_completion_context
                else cloud_status.get('total_path_points', 0)
            )

            machine_state.update({
                'status': cloud_status.get('status'),
                'position': cloud_status.get('position'),
                'oil_left': cloud_status.get('fuel_level'),
                'current_task': current_task_value,
                'current_field': current_field_value,
                'field_id': current_field_value,
                'current_task_id': None if explicit_idle_without_task_context and not preserve_pending_completion_context else current_task_id_value,
                'task_type': None if explicit_idle_without_task_context and not preserve_pending_completion_context else task_type_value,
                'machine_type': cloud_status.get('machine_type'),
                'name': cloud_status.get('machine_name', machine_id),
                'progress': pending_progress_value if preserve_pending_completion_context else (
                    0.0 if explicit_idle_without_task_context else cloud_status.get('progress', 0.0)
                ),
                'current_path_point': pending_current_path_point if preserve_pending_completion_context else (
                    0 if explicit_idle_without_task_context else cloud_status.get('current_path_point', 0)
                ),
                'total_path_points': pending_total_path_points if preserve_pending_completion_context else (
                    0 if explicit_idle_without_task_context else cloud_status.get('total_path_points', 0)
                ),
            })

            if explicit_idle_without_task_context and not preserve_pending_completion_context:
                _clear_machine_active_task_state(machine_state)

            if old_last_work_position:
                machine_state['last_work_position'] = old_last_work_position

            try:
                progress = float(cloud_status.get('progress', 0.0) or 0.0)
            except (TypeError, ValueError):
                progress = 0.0

            completion_context = self._resolve_machine_task_context(
                machine_id,
                cloud_status=cloud_status
            )
            field_id = completion_context.get('field_id')
            task_types = completion_context.get('task_types') or completion_context.get('bound_task_types') or []

            if cloud_status.get('status') in {'空闲', 'idle'} and hasattr(self, 'plot_completion_status'):
                if machine_state.get('_refuel_context'):
                    for plot_id, plot_status in self.plot_completion_status.items():
                        for task_type_key, task_status in plot_status.get('tasks', {}).items():
                            if (
                                task_status.get('machine_materials') == machine_id
                                and task_status.get('in_progress', False)
                                and not task_status.get('completed', False)
                            ):
                                _mark_task_waiting_for_redispatch(task_status)

            if (
                field_id is None
                or not task_types
                or not hasattr(self, 'plot_completion_status')
                or field_id not in self.plot_completion_status
            ):
                continue

            plot_status = self.plot_completion_status[field_id]
            tasks = plot_status.get('tasks', {})

            if progress >= 100.0:
                updated_tasks = self._mark_task_context_completed(machine_id, completion_context)
                if updated_tasks:
                    machine_state.pop('_refuel_context', None)
            elif 0.0 < progress < 100.0:
                if not _is_active_field_work_phase(self, machine_id, cloud_status=cloud_status):
                    continue

                field_progress_percent = None
                if hasattr(self, '_get_machine_field_work_progress_percent'):
                    field_progress_percent = self._get_machine_field_work_progress_percent(
                        machine_id,
                        field_id,
                        status_data=cloud_status,
                        prefer_visualization=False
                    )
                if field_progress_percent is None:
                    continue

                completed_ratio = max(0.0, min(float(field_progress_percent) / 100.0, 1.0))

                plot_area = float(plot_status.get('plot_area', 32.0) or 0.0)
                remaining_area = plot_area * (1.0 - completed_ratio)
                completed_area = max(0.0, plot_area - remaining_area)

                for task_type in task_types:
                    if task_type not in tasks:
                        continue

                    task_status = tasks[task_type]
                    if task_status.get('completed', False):
                        continue

                    task_status['completed'] = False
                    task_status['in_progress'] = True
                    task_status['paused'] = False
                    task_status['assigned'] = True
                    task_status['machine_materials'] = machine_id
                    task_status['remaining_area'] = remaining_area
                    task_status['completed_area'] = completed_area

                if hasattr(self, 'field_states') and field_id in self.field_states:
                    field_state = self.field_states[field_id]
                    field_state['status'] = '作业中'
                    field_state['paused'] = False
                    field_state['paused_machine_id'] = None
                    field_state['progress'] = completed_ratio
                    field_state['completed_progress'] = completed_ratio

        self.update_machine_cards_display()

    except Exception as e:
        logger.debug(f"[ERROR] 同步农机状态失败: {e}")
        import traceback
        traceback.print_exc()

def trigger_rescheduling(self, reason: str):
    if getattr(self, '_dispatch_completion_handled', False):
        logger.debug(f"当天任务已完成，跳过重新调度: {reason}")
        return

    if getattr(self, '_rescheduling_in_progress', False):
        self._rescheduling_requested_while_running = True
        logger.debug(f"重调度进行中，合并新的触发请求: {reason}")
        return

    self._rescheduling_in_progress = True
    current_reason = reason
    rerun_count = 0

    try:
        while True:
            self._rescheduling_requested_while_running = False

            if getattr(self, '_dispatch_completion_handled', False):
                return

            if not getattr(self, 'realtime_mode', False):
                logger.debug(f"实时调度已结束，跳过重新调度: {current_reason}")
                return

            if not getattr(self, 'dispatch_active', False):
                logger.debug(f"调度未启动，跳过重新调度: {current_reason}")
                return

            logger.debug(f"触发重新调度: {current_reason}")

            if hasattr(self, 'info_panel'):
                self.info_panel.append_log(f"[调度] {current_reason}，触发重新调度")

            if not hasattr(self, 'cloud_client'):
                logger.debug("[WARN] cloud_client未初始化，无法触发重新调度")
                return

            logger.debug("[INFO] 步骤1：处理所有待处理事件...")
            pending_events_count = self.cloud_client.poll_and_process_events(limit=100)
            if pending_events_count > 0:
                logger.debug(f"已处理{pending_events_count} 个待处理事件")

            logger.debug("[INFO] 步骤2：同步最新状态...")
            self.sync_machine_status_from_cloud()

            logger.debug("[INFO] 步骤3：获取最新的农机状态...")
            all_machine_status = self.cloud_client.get_all_machine_status()

            idle_machines = []
            effective_machine_statuses = {}
            for machine_id, status in all_machine_status.items():
                cloud_status = status or {}
                effective_status = dict(cloud_status)
                machine_status = str(cloud_status.get('status', '')).strip()

                completion_context = self._resolve_machine_task_context(
                    machine_id,
                    cloud_status=cloud_status
                )
                completion_confirmed = self._is_task_completion_confirmed(
                    machine_id,
                    completion_context
                )
                has_unfinished_bound_task = self._machine_has_unfinished_bound_task(machine_id)
                cloud_has_task_context = self._cloud_status_has_task_context(cloud_status)
                waiting_for_completion = self._is_waiting_for_task_completion(machine_id)

                if machine_status in {'空闲', 'idle'}:
                    if waiting_for_completion:
                        effective_status['status'] = '作业中'
                    elif has_unfinished_bound_task or (cloud_has_task_context and not completion_confirmed):
                        effective_status['status'] = '作业中'
                    else:
                        idle_machines.append(machine_id)

                effective_machine_statuses[machine_id] = effective_status

            waiting_plots = self._get_waiting_plots()
            if self._finalize_realtime_dispatch_if_complete(
                waiting_plots=waiting_plots,
                machine_statuses=effective_machine_statuses,
                reason=current_reason
            ):
                return

            if not idle_machines:
                logger.debug("[INFO] 没有真正空闲的农机，无需重新调度")
            else:
                logger.debug(f"发现{len(idle_machines)}台真正空闲农机: {idle_machines}")
                self._allocate_tasks_using_alns(
                    idle_machines,
                    all_machine_status,
                    waiting_plots=waiting_plots
                )

            if getattr(self, '_dispatch_completion_handled', False):
                return

            if not getattr(self, '_rescheduling_requested_while_running', False):
                return

            rerun_count += 1
            if rerun_count >= 3:
                logger.warning("重调度合并重试次数已达上限，停止继续重入")
                return

            current_reason = f"{reason}（合并后续触发）"
            logger.debug(f"重调度期间收到新的触发请求，准备第{rerun_count + 1}轮合并调度")

    except Exception as e:
        logger.debug(f"[ERROR] 触发重新调度失败: {e}")
        import traceback
        traceback.print_exc()
    finally:
        self._rescheduling_in_progress = False
        self._rescheduling_requested_while_running = False

def add_event_driven_methods_to_mainwindow(MainWindow):
    MainWindow.init_event_driven_scheduling = init_event_driven_scheduling
    MainWindow.poll_system_events = poll_system_events
    MainWindow.handle_machine_idle_event = handle_machine_idle_event
    MainWindow.handle_fuel_low_event = handle_fuel_low_event
    MainWindow.handle_task_complete_event = handle_task_complete_event
    MainWindow.handle_refuel_complete_event = handle_refuel_complete_event
    MainWindow.handle_machine_error_event = handle_machine_error_event
    MainWindow.trigger_rescheduling = trigger_rescheduling
    MainWindow.send_refuel_command = send_refuel_command
    MainWindow.allocate_tasks_to_idle_machines = allocate_tasks_to_idle_machines
    MainWindow.get_pending_plots = get_pending_plots
    MainWindow.get_plot_info = get_plot_info
    MainWindow.get_field_position = get_field_position
    MainWindow.get_machine_type = get_machine_type
    MainWindow.sync_machine_status_from_cloud = sync_machine_status_from_cloud
    MainWindow.update_machine_cards_display = update_machine_cards_display
    MainWindow.find_machine_card = find_machine_card
    MainWindow.update_cloud_connection_status = update_cloud_connection_status

    MainWindow.start_cloud_server_background = start_cloud_server_background
    MainWindow.start_cloud_status_checker = start_cloud_status_checker
    MainWindow.check_cloud_server_status = check_cloud_server_status
    MainWindow.stop_cloud_server = stop_cloud_server
    MainWindow.on_cloud_server_toggle = on_cloud_server_toggle

def on_client_status_changed(self, machine_id: str, status_data: dict):
    try:
        logger.debug(f"[CLIENT] 农机{machine_id}状态更新: {status_data['status']}")

        if machine_id in self.machine_states:
            self.machine_states[machine_id]['status'] = status_data['status']
            self.machine_states[machine_id]['oil_left'] = status_data['fuel_level']
            self.machine_states[machine_id]['current_position'] = status_data['position']

            if status_data.get('current_task'):
                self.machine_states[machine_id]['current_task'] = status_data['current_task']

            if hasattr(self, 'info_panel'):
                self.info_panel.update_machine_status(self.machine_states)

    except Exception as e:
        logger.debug(f"[ERROR] 处理客户端状态变化失败: {e}")
        import traceback
        traceback.print_exc()

def on_client_fuel_low(self, machine_id: str, fuel_level: float):
    try:
        logger.debug(f"[CLIENT] 农机{machine_id}油量不足: {fuel_level:.1f}%")

        if hasattr(self, 'info_panel'):
            self.info_panel.append_log(f"[警告] 农机{machine_id}油量不足: {fuel_level:.1f}%")

    except Exception as e:
        logger.debug(f"[ERROR] 处理客户端油量不足事件失败: {e}")

def on_client_task_completed(self, machine_id: str, task_id: str):
    try:
        logger.debug(f"[CLIENT] 农机{machine_id}完成任务: {task_id}")

        if hasattr(self, 'info_panel'):
            self.info_panel.append_log(f"[完成] 农机{machine_id}完成任务: {task_id}")

    except Exception as e:
        logger.debug(f"[ERROR] 处理客户端任务完成事件失败: {e}")

def on_all_clients_connected(self):
    try:
        logger.debug("[CLIENT] 所有农机客户端都已连接到云服务器")

        if hasattr(self, 'info_panel'):
            self.info_panel.append_log("[INFO] 所有农机客户端已连接")

        if hasattr(self, 'set_client_driven_mode'):
            self.set_client_driven_mode(True)
            logger.debug("[INFO] 已自动启用客户端驱动模式")

    except Exception as e:
        logger.debug(f"[ERROR] 处理所有客户端连接事件失败: {e}")

def add_event_driven_methods_to_mainwindow(MainWindow):
    MainWindow.init_event_driven_scheduling = init_event_driven_scheduling
    MainWindow.poll_system_events = poll_system_events
    MainWindow.handle_machine_idle_event = handle_machine_idle_event
    MainWindow.handle_fuel_low_event = handle_fuel_low_event
    MainWindow.handle_task_complete_event = handle_task_complete_event
    MainWindow.handle_refuel_complete_event = handle_refuel_complete_event
    MainWindow.handle_machine_error_event = handle_machine_error_event
    MainWindow.trigger_rescheduling = trigger_rescheduling
    MainWindow.send_refuel_command = send_refuel_command
    MainWindow.allocate_tasks_to_idle_machines = allocate_tasks_to_idle_machines
    MainWindow.get_pending_plots = get_pending_plots
    MainWindow.get_plot_info = get_plot_info
    MainWindow.get_field_position = get_field_position
    MainWindow.get_machine_type = get_machine_type
    MainWindow.sync_machine_status_from_cloud = sync_machine_status_from_cloud
    MainWindow.update_machine_cards_display = update_machine_cards_display
    MainWindow.find_machine_card = find_machine_card
    MainWindow.update_cloud_connection_status = update_cloud_connection_status

    MainWindow.start_cloud_server_background = start_cloud_server_background
    MainWindow.start_cloud_status_checker = start_cloud_status_checker
    MainWindow.check_cloud_server_status = check_cloud_server_status
    MainWindow.stop_cloud_server = stop_cloud_server
    MainWindow.on_cloud_server_toggle = on_cloud_server_toggle

    MainWindow.on_client_status_changed = on_client_status_changed
    MainWindow.on_client_fuel_low = on_client_fuel_low
    MainWindow.on_client_task_completed = on_client_task_completed
    MainWindow.on_all_clients_connected = on_all_clients_connected

    MainWindow.sync_client_positions = sync_client_positions

    MainWindow._allocate_tasks_using_alns = _allocate_tasks_using_alns
    MainWindow._prepare_available_machines = _prepare_available_machines
    MainWindow._get_missing_tasks_for_phase = _get_missing_tasks_for_phase
    MainWindow._get_waiting_plots = _get_waiting_plots
    MainWindow._get_plot_areas = _get_plot_areas
    MainWindow._get_plot_positions = _get_plot_positions
    MainWindow._send_allocation_commands = _send_allocation_commands

def sync_client_positions(self):
    try:
        if not hasattr(self, 'client_driven_mode') or not self.client_driven_mode:
            return

        if not hasattr(self, 'cloud_client'):
            return

        all_machine_status = self.cloud_client.get_all_machine_status()

        if not all_machine_status:
            return

        transformer = None
        if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
            transformer = self.field_marking_widget.get_coordinate_transformer()

        if not transformer or not transformer.is_calibrated:
            return

        if hasattr(self, 'visualization_widget') and self.visualization_widget:
            for machine_id, status_data in all_machine_status.items():
                position = status_data.get('position')
                if position:
                    lon, lat = position

                    status = status_data.get('status', '')

                    if machine_id in self.visualization_widget.machine_items:
                        machine_item = self.visualization_widget.machine_items[machine_id]
                        machine_item.client_driven_mode = self.client_driven_mode

                    target_field_id = None
                    if status == '作业中':
                        current_task = status_data.get('current_task')
                        if current_task:
                            target_field_id = current_task.get('plot_id')

                    self.visualization_widget.update_machine_position_from_client_gps(
                        machine_id, lon, lat, transformer, smooth=True, target_field_id=target_field_id
                    )

                    if status == '作业中':
                        current_task = status_data.get('current_task')

                        if current_task:
                            plot_id = current_task.get('plot_id')
                            task_type = current_task.get('task_type')

                            if plot_id and task_type:
                                operation_phase = self._determine_operation_phase(task_type)

                                self.visualization_widget.update_work_effect(
                                    plot_id, task_type, machine_id, operation_phase
                                )

    except Exception as e:
        logger.debug(f"[ERROR] 同步客户端位置失败: {e}")
        import traceback
        traceback.print_exc()
