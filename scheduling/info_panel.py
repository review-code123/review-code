from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                             QTableWidget, QTableWidgetItem, QTextEdit,
                             QGroupBox, QHeaderView, QTabWidget, QToolTip)
from PyQt5.QtCore import Qt, pyqtSignal, QEvent, QPoint
from PyQt5.QtGui import QFont, QColor, QCursor
from math import isfinite
from typing import Dict, List
from scheduling.schedule_parser import MachineInfo, FieldInfo
from scheduling.machine_details_dialog import MachineDetailsDialog
from scheduling.countdown_progress_bar import CountdownProgressBar
import farm_inputs.farm_resources_config as farm_resources_config


MACHINE_TYPE_LABELS = {
    'cfs_machine': 'Tillage-Ridging-Fertilizing-Seeding Machine',
    'cf_machine': 'Tillage-Ridging-Fertilizing Machine',
    'cultivator_machine': 'Tillage-Ridging Machine',
    'fertilizer_machine': 'Fertilizer Applicator',
    'fs_machine': 'Fertilizing-Seeding Machine',
    'harvester_machine': 'Harvester with Storage',
    'harvester_n_machine': 'Harvester',
    'seeder_machine': 'Seeder',
    'yun_machine': 'Transport Vehicle',
    'zb_machine': 'Plant Protection Machine',
    'wrj_machine': 'UAV',
}


STATUS_LABELS = {
    '空闲': 'Idle',
    '作业中': 'Working',
    '加油中': 'Refueling',
    '返回中': 'Returning',
    '等待': 'Waiting',
    '已完成': 'Completed',
    '已分配': 'Assigned',
    '已暂停': 'Paused',
    '未分配': 'Unassigned',
}


TASK_TYPE_LABELS = {
    'tillage': 'Tillage and Ridging',
    'fertilization': 'Fertilization',
    'sowing': 'Sowing',
    'pest_control': 'Pest Control',
    'harvest': 'Harvest',
    '旋耕起垄': 'Tillage and Ridging',
    '施肥': 'Fertilization',
    '播种': 'Sowing',
    '植保': 'Pest Control',
    '植保喷药': 'Pest Control',
    '采收': 'Harvest',
    '收获': 'Harvest',
    '无任务': 'No Task',
}


def _display_status(status: str) -> str:
    return STATUS_LABELS.get(status, status or '')

def _display_task(task) -> str:
    if isinstance(task, list):
        return ', '.join(_display_task(item) for item in task)
    task_text = str(task)
    if task_text in TASK_TYPE_LABELS:
        return TASK_TYPE_LABELS[task_text]
    for source, target in TASK_TYPE_LABELS.items():
        task_text = task_text.replace(source, target)
    return task_text.replace('地块', 'Plot ')

def _display_machine_name(config_info: Dict, machine_id: str) -> str:
    machine_type = config_info.get('machine_type', '')
    base_name = MACHINE_TYPE_LABELS.get(machine_type, config_info.get('name', machine_id))
    number = config_info.get('number', '')
    return f"{base_name} {number}".strip()

class InfoPanel(QWidget):
    machine_task_completed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.machine_states = {}
        self.countdown_bars = {}
        self.machine_monitoring_active = False
        self.field_monitoring_active = False
        self._main_window = None
        self.animation_controller = None
        self.init_ui()

    def set_main_window(self, window):
        self._main_window = window

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.tab_widget = QTabWidget()

        self.machine_tab = self.create_machine_tab()
        self.tab_widget.addTab(self.machine_tab, "Machine Status")

        self.field_tab = self.create_field_tab()
        self.tab_widget.addTab(self.field_tab, "Plot Status")

        self.log_tab = self.create_log_tab()
        self.tab_widget.addTab(self.log_tab, "Decision Log")

        layout.addWidget(self.tab_widget)

    def create_machine_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.machine_table = QTableWidget()
        self.machine_table.setColumnCount(5)
        self.machine_table.setHorizontalHeaderLabels([
            "Machine Name", "Model", "Status", "Remaining Fuel", "Work Progress"
        ])
        self.machine_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.machine_table.setAlternatingRowColors(True)
        self.machine_table.setEditTriggers(QTableWidget.NoEditTriggers)

        self.machine_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.machine_table.setSelectionMode(QTableWidget.SingleSelection)
        self.machine_table.setMouseTracking(True)

        self.machine_table.cellClicked.connect(self.on_machine_clicked)

        layout.addWidget(self.machine_table)

        return widget

    def create_field_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.field_table = QTableWidget()
        self.field_table.setColumnCount(4)
        self.field_table.setHorizontalHeaderLabels([
            "Plot", "Task", "Status", "Assigned Machine"
        ])

        self.field_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.field_table.setAlternatingRowColors(True)
        self.field_table.setEditTriggers(QTableWidget.NoEditTriggers)

        self.field_table.setMouseTracking(True)
        self.field_table.viewport().setMouseTracking(True)

        self.field_table.viewport().installEventFilter(self)

        layout.addWidget(self.field_table)

        return widget

    def create_log_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 9))
        layout.addWidget(self.log_text)

        return widget

    def get_machine_info_from_config(self, machine_id: str) -> Dict:
        import re

        machine_type = re.sub(r'\d+$', '', machine_id)

        match = re.search(r'(\d+)$', machine_id)
        machine_number = match.group(1) if match else ''

        machine_config = farm_resources_config.MACHINE_CAPACITY_CONFIG.get(machine_type, {})

        return {
            'name': machine_config.get('name', machine_id),
            'model': machine_config.get('ID', ''),
            'number': machine_number,
            'machine_type': machine_type
        }

    def update_machine_status(self, machines: Dict[str, Dict]):
        self.machine_states = machines.copy()

        if not machines:
            self.machine_monitoring_active = False
            self.machine_table.setRowCount(0)

            for machine_id in list(self.countdown_bars.keys()):
                self.countdown_bars[machine_id].stop_countdown()
                del self.countdown_bars[machine_id]

            return
        elif not self.machine_monitoring_active:
            self.machine_monitoring_active = True

        if self.machine_table.columnCount() != 5:
            self.machine_table.setColumnCount(5)
            self.machine_table.setHorizontalHeaderLabels([
                "Machine Name", "Model", "Status", "Remaining Fuel", "Work Progress"
            ])

        self.machine_table.setRowCount(len(machines))

        current_machine_ids = set(machines.keys())
        for machine_id in list(self.countdown_bars.keys()):
            if machine_id not in current_machine_ids:
                if machine_id in self.countdown_bars:
                    self.countdown_bars[machine_id].stop_countdown()
                    del self.countdown_bars[machine_id]

        for row, (machine_id, info) in enumerate(machines.items()):
            config_info = self.get_machine_info_from_config(machine_id)

            display_name = _display_machine_name(config_info, machine_id)
            name_item = QTableWidgetItem(display_name)

            name_item.setData(Qt.UserRole, machine_id)
            self.machine_table.setItem(row, 0, name_item)

            model_item = QTableWidgetItem(config_info['model'])
            self.machine_table.setItem(row, 1, model_item)

            status = info.get('status', '')
            status_item = QTableWidgetItem(_display_status(status))
            if status == '空闲':
                status_item.setForeground(QColor('green'))
            elif status == '作业中':
                status_item.setForeground(QColor('blue'))
            elif status == '加油中':
                status_item.setForeground(QColor('orange'))
            self.machine_table.setItem(row, 2, status_item)

            oil_left = info.get('oil_left', 0.0)
            oil_max = info.get('oil_max', 100.0)
            safe_threshold = info.get('safe_oil_threshold', 20.0)

            oil_text = f"{oil_left:.1f}L / {oil_max:.1f}L"
            oil_item = QTableWidgetItem(oil_text)

            if oil_left <= safe_threshold:
                oil_item.setForeground(QColor('red'))
            else:
                oil_item.setForeground(QColor('green'))

            self.machine_table.setItem(row, 3, oil_item)

            remaining_time = info.get('remaining_time', 0.0)
            estimated_completion_time = info.get('estimated_completion_time', None)

            if machine_id not in self.countdown_bars:
                countdown_bar = CountdownProgressBar()
                self.countdown_bars[machine_id] = countdown_bar

                self.machine_table.setCellWidget(row, 4, countdown_bar)

                countdown_bar.time_completed.connect(lambda mid=machine_id: self.on_countdown_completed(mid))
            else:
                countdown_bar = self.countdown_bars[machine_id]

            progress = info.get('progress', None)

            if status != '作业中':
                countdown_bar.stop_countdown()
                continue
            try:
                if progress is not None and isfinite(float(progress)):
                    countdown_bar.set_percentage_progress(float(progress))
                elif estimated_completion_time is not None and remaining_time is not None:
                    remaining = float(remaining_time)
                    duration = float(info.get('duration') or remaining)
                    if not isfinite(remaining) or not isfinite(duration) or remaining < 0:
                        countdown_bar.stop_countdown()
                        continue
                    countdown_bar.set_countdown(max(duration, remaining), remaining)
                    if info.get('paused') or (self.animation_controller and self.animation_controller.is_paused()):
                        countdown_bar.pause_countdown()
                else:
                    countdown_bar.stop_countdown()
            except (ValueError, TypeError, OverflowError):
                countdown_bar.stop_countdown()

    def on_countdown_completed(self, machine_id: str):
        print(f"[INFO] 农机具 {machine_id} 预计完成时间已到（倒计时归零），等待实际完成确认")

    def set_animation_controller(self, animation_controller):
        self.animation_controller = animation_controller

    def on_machine_clicked(self, row: int, column: int):
        if row >= 0 and row < self.machine_table.rowCount():
            machine_name_item = self.machine_table.item(row, 0)
            if machine_name_item:
                machine_id = machine_name_item.data(Qt.UserRole)
                if machine_id:
                    machine_info = self.get_detailed_machine_info(machine_id)

                    if machine_info:
                        dialog = MachineDetailsDialog(machine_info, self)
                        dialog.exec_()

    def get_detailed_machine_info(self, machine_id: str):
        if machine_id in self.machine_states:
            machine_info = self.machine_states[machine_id].copy()

            config_info = self.get_machine_info_from_config(machine_id)

            machine_info['name'] = _display_machine_name(config_info, machine_id)
            machine_info['model'] = config_info['model']
            machine_info['machine_type'] = config_info['machine_type']

            current_task = machine_info.get('current_task')
            if isinstance(current_task, dict):
                task_type = current_task.get('task_type', '未知任务')

                if isinstance(task_type, list):
                    task_type = _display_task(task_type)

                machine_info['current_task'] = task_type
            elif current_task is None:
                machine_info['current_task'] = 'None'
            elif not isinstance(current_task, str):
                machine_info['current_task'] = str(current_task)

            return machine_info
        return None

    def set_field_monitoring_active(self, active: bool):
        self.field_monitoring_active = active

    TASK_TYPE_DISPLAY = TASK_TYPE_LABELS

    def _get_task_progress_from_visualization(self, machine_id: str, field_id: int = None) -> float:
        try:
            if self._main_window is None:
                return -1.0
            if hasattr(self._main_window, '_get_machine_field_work_progress_percent'):
                progress = self._main_window._get_machine_field_work_progress_percent(machine_id, field_id)
                if progress is not None:
                    return max(0.0, min(float(progress), 100.0))
            viz = getattr(self._main_window, 'visualization_widget', None)
            if viz is None:
                return -1.0
            machine_items = getattr(viz, 'machine_items', {})
            item = machine_items.get(machine_id)
            if item is None:
                return -1.0
            wp = getattr(item, 'work_progress', None)
            if wp is None:
                return -1.0
            wp = float(wp)
            if wp <= 1.0:
                wp *= 100.0
            return max(0.0, min(wp, 100.0))
        except Exception:
            return -1.0

    def update_field_status(self, fields: Dict[int, Dict]):
        try:
            if fields is None:
                return

            if not isinstance(fields, dict):
                print(f"[ERROR] update_field_status: 无效的输入类型 {type(fields)}")
                return

            if not fields:
                self.field_monitoring_active = False
                self.field_table.setRowCount(0)
                return

            if not self.field_monitoring_active:
                self.field_table.setRowCount(0)
                return

            plot_completion_status = {}
            if self._main_window is not None:
                plot_completion_status = getattr(self._main_window, 'plot_completion_status', {}) or {}

            rows_data = []

            for field_id in sorted(fields.keys()):
                info = fields.get(field_id)
                if not isinstance(info, dict):
                    continue

                field_status = info.get('status', '等待')

                plot_status = plot_completion_status.get(field_id, {})
                tasks_dict = plot_status.get('tasks', {}) if isinstance(plot_status, dict) else {}

                task_order = ['tillage', 'fertilization', 'sowing', 'pest_control', 'harvest']
                required_tasks = [
                    t for t in task_order
                    if t in tasks_dict and tasks_dict[t].get('required', False)
                ]

                if required_tasks:
                    for task_type_en in required_tasks:
                        task_cn = self.TASK_TYPE_DISPLAY.get(task_type_en, task_type_en)
                        rows_data.append((field_id, task_type_en, task_cn, tasks_dict[task_type_en], field_status))
                else:
                    raw_tasks = info.get('tasks', [])
                    if isinstance(raw_tasks, list) and raw_tasks:
                        for t in raw_tasks:
                            rows_data.append((field_id, None, _display_task(t), {}, field_status))
                    else:
                        rows_data.append((field_id, None, 'No Task', {}, field_status))

            self.field_table.setRowCount(len(rows_data))

            for row, (field_id, task_type_en, task_cn, task_status, field_status) in enumerate(rows_data):
                try:
                    def safe_set_item(col, text, _row=row):
                        try:
                            item = QTableWidgetItem(str(text))
                            self.field_table.setItem(_row, col, item)
                            return item
                        except Exception as e:
                            print(f"[ERROR] 设置表格项失败(行{_row},列{col}): {e}")
                            return None

                    safe_set_item(0, f"Plot {field_id}")

                    safe_set_item(1, _display_task(task_cn))

                    if task_status:
                        if task_status.get('completed', False):
                            task_state_str = '已完成'
                        elif task_status.get('in_progress', False):
                            task_state_str = '作业中'
                        elif task_status.get('assigned', False):
                            task_state_str = '已分配'
                        elif task_status.get('paused', False):
                            task_state_str = '已暂停'
                        else:
                            task_state_str = '等待'
                    else:
                        task_state_str = field_status

                    status_item = safe_set_item(2, _display_status(task_state_str))
                    if status_item:
                        try:
                            if task_state_str == '已完成':
                                status_item.setForeground(QColor('green'))
                            elif task_state_str == '作业中':
                                status_item.setForeground(QColor('blue'))
                            elif task_state_str == '已分配':
                                status_item.setForeground(QColor('#FF8C00'))
                            elif task_state_str in ('等待', '已暂停'):
                                status_item.setForeground(QColor('#FF0000'))
                        except Exception:
                            pass

                    machine_id = task_status.get('machine_materials') if task_status else None
                    if machine_id:
                        try:
                            config_info = self.get_machine_info_from_config(str(machine_id))
                            machine_display = _display_machine_name(config_info, str(machine_id))
                        except Exception:
                            machine_display = str(machine_id)
                    else:
                        machine_display = 'Unassigned'
                    safe_set_item(3, machine_display)

                except Exception as e:
                    print(f"[ERROR] 处理地块{field_id}任务{task_type_en}时发生错误: {e}")
                    continue

        except Exception as e:
            print(f"[ERROR] InfoPanel.update_field_status 发生严重错误: {e}")
            import traceback
            traceback.print_exc()
            try:
                self.field_table.setRowCount(0)
            except Exception:
                pass

    def append_log(self, message: str):
        self.log_text.append(message)

        self.log_text.verticalScrollBar().setValue(
            self.log_text.verticalScrollBar().maximum()
        )

    def clear_log(self):
        self.log_text.clear()

    def clear_all(self):
        for countdown_bar in self.countdown_bars.values():
            countdown_bar.stop_countdown()
        self.countdown_bars.clear()

        self.machine_monitoring_active = False
        self.field_monitoring_active = False

        self.machine_table.setRowCount(0)
        self.field_table.setRowCount(0)
        self.log_text.clear()

    def eventFilter(self, obj, event):
        if obj == self.field_table.viewport():
            if event.type() == QEvent.MouseMove:
                pos = event.pos()

                row = self.field_table.rowAt(pos.y())
                col = self.field_table.columnAt(pos.x())

                if row >= 0 and col >= 0:
                    item = self.field_table.item(row, col)
                    if item:
                        text = item.text()

                        if text and self.should_show_tooltip(row, col, text):
                            global_pos = event.globalPos()

                            QToolTip.showText(global_pos + QPoint(10, 10), text)
                            return True
                        else:
                            QToolTip.hideText()
                    else:
                        QToolTip.hideText()
                else:
                    QToolTip.hideText()
            elif event.type() == QEvent.Leave:
                QToolTip.hideText()

        return super().eventFilter(obj, event)

    def should_show_tooltip(self, row: int, col: int, text: str) -> bool:
        if not text:
            return False

        cell_width = self.field_table.columnWidth(col) - 10

        font_metrics = self.field_table.fontMetrics()
        text_width = font_metrics.width(text)

        return text_width > cell_width or len(text) > 15
