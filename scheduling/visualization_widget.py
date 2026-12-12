from PyQt5.QtWidgets import (QWidget, QGraphicsView, QGraphicsScene,
                             QGraphicsEllipseItem, QGraphicsTextItem,
                             QGraphicsPolygonItem, QGraphicsLineItem,
                             QGraphicsPixmapItem, QGraphicsRectItem,
                             QGraphicsPathItem)
from PyQt5.QtCore import (Qt, QPointF, QRectF, QPropertyAnimation, QVariantAnimation,
                          QEasingCurve, pyqtProperty, QSequentialAnimationGroup, pyqtSignal)
from PyQt5.QtGui import (QPen, QBrush, QColor, QPainter, QFont, QPolygonF,
                        QPixmap, QPainterPath)
from typing import Dict, List, Tuple, Optional
from ui.field_marking_widget import FieldPolygon
import math
import farm_inputs.farm_resources_config as farm_resources_config


def parse_work_types(work_type_string: str) -> List[str]:
    if not work_type_string:
        return []

    work_types = []

    if "旋耕起垄" in work_type_string or "旋耕" in work_type_string or "起垄" in work_type_string:
        work_types.append("旋耕起垄")

    if "施肥" in work_type_string:
        work_types.append("施肥")

    if "播种" in work_type_string:
        work_types.append("播种")

    if "采收" in work_type_string or "收获" in work_type_string:
        work_types.append("采收")

    if "植保喷药" in work_type_string or "植保" in work_type_string or "喷药" in work_type_string:
        work_types.append("植保喷药")

    if not work_types:
        work_types.append(work_type_string)

    return work_types

def get_machine_config_key(machine_type_chinese: str) -> Optional[str]:
    if machine_type_chinese in farm_resources_config.MACHINE_CAPACITY_CONFIG:
        return machine_type_chinese

    mapping = {
        '旋耕起垄施肥播种一体机': 'cfs_machine',
        '旋耕起垄施肥一体机': 'cf_machine',
        '旋耕起垄机': 'cultivator_machine',
        '施肥机': 'fertilizer_machine',
        '施肥播种一体机': 'fs_machine',
        '带存储装置收获机': 'harvester_machine',
        '收获机': 'harvester_n_machine',
        '播种机': 'seeder_machine',
        '运输车': 'yun_machine',
        '植保机': 'zb_machine',
        '无人机': 'wrj_machine',
    }

    return mapping.get(machine_type_chinese)

class MachineItem(QGraphicsPixmapItem):
    def __init__(self, machine_id: str, x: float, y: float, base_size: float = 40, machine_type: Optional[str] = None, machine_name: Optional[str] = None):
        super().__init__()

        self.machine_id = machine_id
        self.machine_name = machine_name if machine_name else machine_id

        if machine_type and machine_type not in farm_resources_config.MACHINE_CAPACITY_CONFIG:
            config_key = get_machine_config_key(machine_type)
            if config_key:
                machine_type = config_key
            else:
                print(f"[WARNING] {machine_id} 农机类型 '{machine_type}' 无法映射到配置键")

        self.machine_type = machine_type
        self.base_size = base_size
        self.current_scale = 1.0

        import os
        icon_path = self._get_icon_path_static(machine_type)
        original_pixmap = QPixmap(icon_path)

        if original_pixmap.isNull():
            print(f"[WARNING] {machine_id} 图标加载失败，尝试使用默认路径")

            script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            default_path = os.path.join(script_dir, "ui", "M_icon", "播种机.png")
            original_pixmap = QPixmap(default_path)

        if original_pixmap.isNull():
            print(f"[WARNING] {machine_id} 图标加载失败，使用默认图标")
            original_pixmap = QPixmap(int(base_size), int(base_size))
            original_pixmap.fill(Qt.transparent)
            from PyQt5.QtGui import QPainter
            painter = QPainter(original_pixmap)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(255, 150, 50)))
            painter.drawEllipse(2, 2, int(base_size)-4, int(base_size)-4)
            painter.end()

        self.original_pixmap = original_pixmap
        self.current_pixmap_size = base_size

        pixmap = self.original_pixmap.scaled(int(base_size), int(base_size), Qt.KeepAspectRatio, Qt.SmoothTransformation)

        self.setPixmap(pixmap)

        rect = self.boundingRect()
        offset_x = rect.width() / 2.0
        offset_y = rect.height() / 2.0
        self.setPos(x - offset_x, y - offset_y)

        self.setFlag(QGraphicsPixmapItem.ItemIsMovable, False)
        self.setFlag(QGraphicsPixmapItem.ItemClipsChildrenToShape, False)
        self.setZValue(100)

        self.status_color = QColor(255, 150, 50)

        self.status_overlay = QGraphicsRectItem(self.boundingRect(), self)
        self.status_overlay.setPen(QPen(self.status_color, 3))
        self.status_overlay.setBrush(QBrush(Qt.NoBrush))
        self.status_overlay.setZValue(1)

        display_name = self.machine_name
        self.label = QGraphicsTextItem(display_name, self)
        self.label.setDefaultTextColor(Qt.black)
        self.label.setFont(QFont("微软雅黑", 8, QFont.Bold))
        self.label.setZValue(2)

        icon_rect = self.boundingRect()
        label_rect = self.label.boundingRect()
        self.label.setPos(
            icon_rect.width() / 2 - label_rect.width() / 2,
            icon_rect.height()
        )

        self.animation = None
        self.animation_group = None

        self.work_timer = None

        self.trail_points = []
        self.max_trail_points = 100

        self.work_in_progress = False
        self.work_progress = 0.0
        self.work_initial_progress = 0.0
        self.work_start_time = 0.0
        self.work_duration_hours = 0.0
        self.work_path_points = []
        self.work_callbacks = {}
        self.current_segment_index = 0

    @staticmethod
    def _get_icon_path_static(machine_type: Optional[str]) -> str:
        import os

        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        if not machine_type:
            return os.path.join(script_dir, "ui", "M_icon", "播种机.png")

        config = farm_resources_config.MACHINE_CAPACITY_CONFIG.get(machine_type)
        if config:
            machine_name = config.get('name', '')
            if machine_name:
                icon_path = os.path.join(script_dir, "ui", "M_icon", f"{machine_name}.png")
                return icon_path

        return os.path.join(script_dir, "ui", "M_icon", "播种机.png")

    def set_center_pos(self, x: float, y: float):
        rect = self.boundingRect()
        offset_x = rect.width() / 2.0
        offset_y = rect.height() / 2.0
        self.setPos(x - offset_x, y - offset_y)

    def animate_to(self, target_x: float, target_y: float, duration: int = 2000):
        if self.animation:
            self.animation.stop()

        self.animation = QVariantAnimation()
        self.animation.setDuration(duration)
        self.animation.setStartValue(self.pos())
        self.animation.setEndValue(QPointF(target_x, target_y))
        self.animation.setEasingCurve(QEasingCurve.InOutQuad)

        self.animation.valueChanged.connect(self.setPos)

        self.animation.start()

    def update_position_from_client(self, x: float, y: float, smooth: bool = True, is_in_field: bool = False):
        rect = self.boundingRect()
        center_offset = QPointF(rect.width() / 2.0, rect.height() / 2.0)
        current_pos = self.pos() + center_offset
        self.trail_points.append(current_pos)
        if len(self.trail_points) > self.max_trail_points:
            self.trail_points.pop(0)

        if is_in_field:
            self.current_segment_index = 0
        else:
            self.current_segment_index = 1

        rect = self.boundingRect()
        offset_x = rect.width() / 2.0
        offset_y = rect.height() / 2.0

        if smooth:
            self.animate_to(x - offset_x, y - offset_y, duration=500)
        else:
            if self.animation:
                self.animation.stop()
            self.setPos(x - offset_x, y - offset_y)

    def set_status(self, status: str):
        if status == '空闲':
            self.status_color = QColor(100, 200, 100)
        elif status == '作业中':
            self.status_color = QColor(255, 150, 50)
        elif status == '返回中':
            self.status_color = QColor(100, 150, 255)
        elif status == '完成':
            self.status_color = QColor(150, 150, 150)

        self.status_overlay.setPen(QPen(self.status_color, 3))

    def update_scale(self, view_scale: float):
        if view_scale < 0.5:
            target_size = self.base_size * 2.0
        elif view_scale < 1.0:
            target_size = self.base_size * (1.5 / view_scale)
        elif view_scale <= 2.0:
            target_size = self.base_size
        else:
            target_size = self.base_size * (view_scale / 2.0)

        target_size = max(20, min(target_size, 50))

        if abs(target_size - self.current_pixmap_size) < 3:
            return

        new_pixmap = self.original_pixmap.scaled(
            int(target_size), int(target_size),
            Qt.KeepAspectRatio, Qt.SmoothTransformation
        )

        self.setPixmap(new_pixmap)
        self.current_pixmap_size = target_size
        self.setScale(1.0)

        self._update_overlay_size()
        self._update_label_position()

    def _update_label_position(self):
        icon_rect = self.boundingRect()
        label_rect = self.label.boundingRect()
        self.label.setPos(
            icon_rect.width() / 2 - label_rect.width() / 2,
            icon_rect.height()
        )

    def _update_overlay_size(self):
        self.status_overlay.setRect(self.boundingRect())

    def add_trail_point(self, point: QPointF):
        self.trail_points.append(point)
        if len(self.trail_points) > self.max_trail_points:
            self.trail_points.pop(0)

    def update_work_progress(self, current_time: float) -> bool:
        if hasattr(self, 'client_driven_mode') and self.client_driven_mode:
            return self.work_in_progress

        if not self.work_in_progress:
            return False

        if current_time < self.work_start_time:
            new_pos = self._calculate_position_by_progress(0.0)
            if new_pos:
                rect = self.boundingRect()
                offset_x = rect.width() / 2.0
                offset_y = rect.height() / 2.0
                self.setPos(new_pos.x() - offset_x, new_pos.y() - offset_y)
            return False

        elapsed_time = current_time - self.work_start_time
        if self.work_duration_hours > 0:
            self.work_progress = (elapsed_time / self.work_duration_hours) * 100.0
        else:
            self.work_progress = 100.0

        self.work_progress = max(0.0, min(100.0, self.work_progress))

        new_pos = self._calculate_position_by_progress(self.work_progress / 100.0)
        if new_pos:
            rect = self.boundingRect()
            offset_x = rect.width() / 2.0
            offset_y = rect.height() / 2.0
            final_x = new_pos.x() - offset_x
            final_y = new_pos.y() - offset_y
            self.setPos(final_x, final_y)

            if not self.isVisible():
                self.setVisible(True)
                if hasattr(self, 'label') and self.label:
                    self.label.setVisible(True)

            if 'on_position_changed' in self.work_callbacks:
                self.work_callbacks['on_position_changed']()

        if self.work_progress >= 100.0:
            self.work_in_progress = False

            if 'on_all_completed' in self.work_callbacks:
                self.work_callbacks['on_all_completed']()

            return True

        return False

    def _calculate_position_by_progress(self, progress: float) -> Optional[QPointF]:
        if not self.work_path_points or len(self.work_path_points) < 2:
            return None

        total_length = 0.0
        segment_lengths = []
        for i in range(len(self.work_path_points) - 1):
            p1 = self.work_path_points[i]
            p2 = self.work_path_points[i + 1]
            length = math.sqrt((p2.x() - p1.x())**2 + (p2.y() - p1.y())**2)
            segment_lengths.append(length)
            total_length += length

        if total_length == 0:
            return self.work_path_points[0]

        target_distance = progress * total_length

        accumulated_distance = 0.0
        for i, seg_length in enumerate(segment_lengths):
            if accumulated_distance + seg_length >= target_distance:
                self.current_segment_index = i

                p1 = self.work_path_points[i]
                p2 = self.work_path_points[i + 1]

                segment_progress = (target_distance - accumulated_distance) / seg_length if seg_length > 0 else 0

                x = p1.x() + (p2.x() - p1.x()) * segment_progress
                y = p1.y() + (p2.y() - p1.y()) * segment_progress

                return QPointF(x, y)

            accumulated_distance += seg_length

        return self.work_path_points[-1]

    def animate_work_path(self, path_points: List[QPointF], work_duration_hours: float,
                          work_start_time: float, on_position_changed=None,
                          on_segment_completed=None, on_all_completed=None):

        if not path_points or len(path_points) < 2:
            if on_all_completed:
                on_all_completed()
            return

        if self.animation:
            self.animation.stop()
        if self.animation_group:
            self.animation_group.stop()
        if self.work_timer:
            self.work_timer.stop()
            self.work_timer = None

        self.work_in_progress = True
        self.work_progress = 0.0
        self.work_start_time = work_start_time
        self.work_duration_hours = work_duration_hours
        self.work_path_points = path_points

        self.work_callbacks = {}
        if on_position_changed:
            self.work_callbacks['on_position_changed'] = on_position_changed
        if on_all_completed:
            self.work_callbacks['on_all_completed'] = on_all_completed

        initial_pos = self._calculate_position_by_progress(0.0)
        if initial_pos:
            rect = self.boundingRect()
            offset_x = rect.width() / 2.0
            offset_y = rect.height() / 2.0
            self.setPos(initial_pos.x() - offset_x, initial_pos.y() - offset_y)

            self.trail_points.append(initial_pos)

            self._last_work_segment_index = getattr(self, 'current_segment_index', 0)

        self.setVisible(True)
        if hasattr(self, 'label') and self.label:
            self.label.setVisible(True)

    def clear_trail(self):
        self.trail_points.clear()

    def cleanup(self):
        if self.animation:
            try:
                self.animation.stop()

                try:
                    self.animation.valueChanged.disconnect()
                except:
                    pass
                self.animation.deleteLater()
            except:
                pass
            self.animation = None

        if self.animation_group:
            try:
                self.animation_group.stop()
                self.animation_group.clear()
                self.animation_group.deleteLater()
            except:
                pass
            self.animation_group = None

        if self.work_timer:
            try:
                self.work_timer.stop()
                self.work_timer.deleteLater()
            except:
                pass
            self.work_timer = None

        self.work_in_progress = False
        self.work_progress = 0.0
        self.work_initial_progress = 0.0
        self.work_path_points = []
        self.work_callbacks = {}

        self.trail_points.clear()

    def pause_work_animation(self):
        if not self.work_in_progress:
            return

        self._paused_work_state = {
            'work_in_progress': self.work_in_progress,
            'work_progress': self.work_progress,
            'work_initial_progress': self.work_initial_progress,
            'work_start_time': self.work_start_time,
            'work_duration_hours': self.work_duration_hours,
            'work_path_points': self.work_path_points.copy() if self.work_path_points else [],
            'work_callbacks': self.work_callbacks.copy() if self.work_callbacks else {},
            'current_segment_index': self.current_segment_index,
            'position': self.pos()
        }

        self.work_in_progress = False

        print(f"[INFO] 农机 {self.machine_id} 工作动画已暂停，进度: {self.work_progress:.2f}%")

    def resume_work_animation(self, current_time: float):
        if not hasattr(self, '_paused_work_state') or not self._paused_work_state:
            print(f"[WARNING] 农机 {self.machine_id} 没有暂停的动画状态可恢复")
            return

        paused_state = self._paused_work_state
        self.work_in_progress = True
        self.work_progress = paused_state['work_progress']
        self.work_initial_progress = paused_state.get('work_initial_progress', self.work_initial_progress)
        self.work_duration_hours = paused_state['work_duration_hours']
        self.work_path_points = paused_state['work_path_points']
        self.work_callbacks = paused_state['work_callbacks']
        self.current_segment_index = paused_state['current_segment_index']

        remaining_duration = self.work_duration_hours * (1.0 - self.work_progress / 100.0)
        self.work_start_time = current_time - (self.work_duration_hours - remaining_duration)

        self.setPos(paused_state['position'])

        self._paused_work_state = None

        print(f"[INFO] 农机 {self.machine_id} 工作动画已恢复，进度: {self.work_progress:.2f}%，剩余时长: {remaining_duration:.2f}h")

class MachineTrailItem(QGraphicsPathItem):
    def __init__(self, machine_id: str, color: QColor):
        super().__init__()
        self.machine_id = machine_id
        self.trail_color = color
        self.trail_points = []

        pen = QPen(self.trail_color, 2, Qt.DashLine)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        self.setPen(pen)

        self.setZValue(50)

    def update_trail(self, points: List[QPointF]):
        if len(points) < 2:
            return

        self.trail_points = points

        path = QPainterPath()
        path.moveTo(points[0])

        for i in range(1, len(points)):
            path.lineTo(points[i])

        self.setPath(path)

        opacity = 0.3 + 0.5 * (len(points) / 100.0)
        opacity = min(opacity, 0.8)
        self.setOpacity(opacity)

class WorkEffectItem(QGraphicsPathItem):
    def __init__(self, field_id: int, task_type: str = None, work_types: List[str] = None, operation_phase: str = "其他"):
        super().__init__()
        self.field_id = field_id

        if work_types:
            self.work_types = work_types
        elif task_type:
            self.work_types = parse_work_types(task_type)
        else:
            self.work_types = []

        self.task_type = task_type or (work_types[0] if work_types else "")
        self.work_path = QPainterPath()
        self.work_segments = []

        self.total_path_length = 0.0
        self.last_dot_distance = 0.0

        self.operation_phase = operation_phase
        self.show_seedlings = False

        self.is_permanent = self._determine_permanence()

        self.permanent_work_types = []
        self.temporary_work_types = []

        for work_type in self.work_types:
            if work_type in ["旋耕起垄", "播种", "采收"]:
                self.permanent_work_types.append(work_type)
            else:
                self.temporary_work_types.append(work_type)

        self.active_work_types = self.work_types.copy()

        self.setZValue(60)

        pen = QPen(Qt.NoPen)
        self.setPen(pen)
        self.setBrush(QBrush(Qt.NoBrush))

    def add_work_segment(self, start: QPointF, end: QPointF, width: float = 10):
        self.work_segments.append((start, end, width))
        self._rebuild_path()

    def _rebuild_path(self):
        if not self.work_segments:
            return

        path = QPainterPath()
        for start, end, width in self.work_segments:
            path.moveTo(start)
            path.lineTo(end)

        self.setPath(path)

        self.update()

    def paint(self, painter: QPainter, option, widget=None):
        if not self.work_segments:
            return

        painter.setRenderHint(QPainter.Antialiasing)

        if "旋耕起垄" in self.active_work_types:
            path = QPainterPath()

            for i, (start, end, width) in enumerate(self.work_segments):
                if i == 0:
                    path.moveTo(start)
                    path.lineTo(end)
                else:
                    prev_end = self.work_segments[i-1][1]
                    if (abs(start.x() - prev_end.x()) < 0.1 and
                        abs(start.y() - prev_end.y()) < 0.1):

                        path.lineTo(end)
                    else:
                        path.moveTo(start)
                        path.lineTo(end)

            pen = QPen(QColor(101, 67, 33, 220), 8)
            pen.setCapStyle(Qt.FlatCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.strokePath(path, pen)

        if "施肥" in self.active_work_types:
            path = QPainterPath()

            for i, (start, end, width) in enumerate(self.work_segments):
                if i == 0:
                    path.moveTo(start)
                    path.lineTo(end)
                else:
                    prev_end = self.work_segments[i-1][1]
                    if (abs(start.x() - prev_end.x()) < 0.1 and
                        abs(start.y() - prev_end.y()) < 0.1):

                        path.lineTo(end)
                    else:
                        path.moveTo(start)
                        path.lineTo(end)

            pen = QPen(QColor(30, 144, 255, 160), 4)
            pen.setCapStyle(Qt.FlatCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.strokePath(path, pen)

        if "植保喷药" in self.active_work_types:
            path = QPainterPath()

            for i, (start, end, width) in enumerate(self.work_segments):
                wave_path = self._create_wave_path(start, end)

                if i == 0:
                    path.addPath(wave_path)
                else:
                    prev_end = self.work_segments[i-1][1]
                    if (abs(start.x() - prev_end.x()) < 0.1 and
                        abs(start.y() - prev_end.y()) < 0.1):

                        path.addPath(wave_path)
                    else:
                        path.addPath(wave_path)

            pen = QPen(QColor(219, 189, 243, 180), 4)
            pen.setCapStyle(Qt.FlatCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.strokePath(path, pen)

        if "播种" in self.active_work_types:
            if self.show_seedlings:
                self._draw_seedlings(painter, spacing=8)
            else:
                self._draw_dots(painter, QColor(50, 205, 50, 220), dot_size=3, spacing=8)

        if "采收" in self.active_work_types:
            path = QPainterPath()

            for i, (start, end, width) in enumerate(self.work_segments):
                if i == 0:
                    path.moveTo(start)
                    path.lineTo(end)
                else:
                    prev_end = self.work_segments[i-1][1]
                    if (abs(start.x() - prev_end.x()) < 0.1 and
                        abs(start.y() - prev_end.y()) < 0.1):

                        path.lineTo(end)
                    else:
                        path.moveTo(start)
                        path.lineTo(end)

            pen = QPen(QColor(101, 67, 33, 255), 8)
            pen.setCapStyle(Qt.FlatCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.strokePath(path, pen)

    def _create_wave_path(self, start: QPointF, end: QPointF) -> QPainterPath:
        path = QPainterPath()
        path.moveTo(start)

        dx = end.x() - start.x()
        dy = end.y() - start.y()
        length = math.sqrt(dx * dx + dy * dy)

        if length < 0.1:
            path.lineTo(end)
            return path

        dir_x = dx / length
        dir_y = dy / length

        perp_x = -dir_y
        perp_y = dir_x

        wave_length = 4.0
        amplitude = 1.5

        num_points = max(2, int(length / 2.0))

        for i in range(num_points + 1):
            t = i / num_points

            base_x = start.x() + t * dx
            base_y = start.y() + t * dy

            wave_offset = amplitude * math.sin(2 * math.pi * t * length / wave_length)

            x = base_x + wave_offset * perp_x
            y = base_y + wave_offset * perp_y

            path.lineTo(QPointF(x, y))

        return path

    def _draw_dots(self, painter: QPainter, color: QColor, dot_size: float = 9, spacing: float = 17):
        if not self.work_segments:
            return

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        radius = dot_size / 2.0

        accumulated_distance = 0.0
        next_dot_distance = 0.0

        for seg_idx, (start, end, width) in enumerate(self.work_segments):
            dx = end.x() - start.x()
            dy = end.y() - start.y()
            segment_length = math.sqrt(dx * dx + dy * dy)

            if segment_length < 0.1:
                continue

            dir_x = dx / segment_length if segment_length > 0 else 0
            dir_y = dy / segment_length if segment_length > 0 else 0

            segment_start_distance = accumulated_distance
            segment_end_distance = accumulated_distance + segment_length

            while next_dot_distance < segment_end_distance:
                distance_in_segment = next_dot_distance - segment_start_distance

                x = start.x() + dir_x * distance_in_segment
                y = start.y() + dir_y * distance_in_segment

                painter.drawEllipse(QPointF(x, y), radius, radius)

                next_dot_distance += spacing

            accumulated_distance = segment_end_distance

    def _draw_seedlings(self, painter: QPainter, spacing: float = 8):
        if not self.work_segments:
            return

        font = painter.font()
        font.setPointSize(10)
        painter.setFont(font)
        painter.setPen(QColor(34, 139, 34))

        accumulated_distance = 0.0
        next_seedling_distance = 0.0

        for seg_idx, (start, end, width) in enumerate(self.work_segments):
            dx = end.x() - start.x()
            dy = end.y() - start.y()
            segment_length = math.sqrt(dx * dx + dy * dy)

            if segment_length < 0.1:
                continue

            dir_x = dx / segment_length if segment_length > 0 else 0
            dir_y = dy / segment_length if segment_length > 0 else 0

            segment_start_distance = accumulated_distance
            segment_end_distance = accumulated_distance + segment_length

            while next_seedling_distance < segment_end_distance:
                distance_in_segment = next_seedling_distance - segment_start_distance

                x = start.x() + dir_x * distance_in_segment
                y = start.y() + dir_y * distance_in_segment

                painter.drawText(QPointF(x - 5, y + 5), "🌱")

                next_seedling_distance += spacing

            accumulated_distance = segment_end_distance

    def clear_effects(self):
        self.work_segments.clear()
        self.setPath(QPainterPath())

    def _determine_permanence(self) -> bool:
        if "旋耕起垄" in self.work_types or "播种" in self.work_types or "采收" in self.work_types:
            return True

        return False

    def convert_seeds_to_seedlings(self):
        if "播种" in self.work_types:
            self.show_seedlings = True
            self.update()

    def clear_temporary_effects(self):
        self.active_work_types = self.permanent_work_types.copy()

        self.update()

class FieldPolygonItem(QGraphicsPolygonItem):
    def __init__(self, field_id: int, polygon: QPolygonF):
        super().__init__(polygon)
        self.field_id = field_id

        self.default_color = QColor(100, 200, 100, 100)
        self.setPen(QPen(self.default_color.darker(), 2))
        self.setBrush(QBrush(self.default_color))

        self.setZValue(10)

        center = polygon.boundingRect().center()
        self.label = QGraphicsTextItem(f"Plot {field_id}")
        self.label.setDefaultTextColor(Qt.black)
        self.label.setFont(QFont("微软雅黑", 12, QFont.Bold))
        label_rect = self.label.boundingRect()
        self.label.setPos(center.x() - label_rect.width() / 2,
                         center.y() - label_rect.height() / 2)

        self.label.setZValue(80)

        self.progress_bar = None
        self.progress_bg = None
        self.create_progress_bar(center)
        self.set_progress(0.0)

    def create_progress_bar(self, center: QPointF):
        bar_width = 80
        bar_height = 10
        bar_x = center.x() - bar_width / 2
        bar_y = center.y() + 15

        self.progress_bg = QGraphicsRectItem(bar_x, bar_y, bar_width, bar_height, self)
        self.progress_bg.setPen(QPen(Qt.black, 1))
        self.progress_bg.setBrush(QBrush(QColor(200, 200, 200)))

        self.progress_bar = QGraphicsRectItem(bar_x, bar_y, 0, bar_height, self)
        self.progress_bar.setPen(QPen(Qt.NoPen))
        self.progress_bar.setBrush(QBrush(QColor(50, 150, 250)))

    def set_status(self, status: str):
        if status == '等待':
            color = QColor(200, 200, 200, 100)
        elif status == '作业中':
            color = QColor(100, 200, 255, 100)
        elif status == '已完成':
            color = QColor(100, 255, 100, 100)
        else:
            color = self.default_color

        self.setPen(QPen(color.darker(), 2))
        self.setBrush(QBrush(color))

    def set_progress(self, progress: float):
        if not math.isfinite(progress):
            return
        fraction = max(0.0, min(1.0, progress))
        bounds = self.progress_bg.rect()
        self.progress_bar.setRect(bounds.x(), bounds.y(), bounds.width() * fraction, bounds.height())
        self.progress_bg.setVisible(fraction > 0)
        self.progress_bar.setVisible(fraction > 0)
        self.setToolTip(f"Plot {self.field_id} · {fraction:.0%}")

    def highlight(self, highlight: bool = True):
        if highlight:
            self.setPen(QPen(Qt.yellow, 4))
        else:
            color = self.brush().color()
            self.setPen(QPen(color.darker(), 2))

class VisualizationWidget(QGraphicsView):
    machine_returned = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)

        self.setRenderHint(QPainter.Antialiasing)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)

        self.pixmap_item = None

        self.field_items = {}

        self.machine_items = {}

        self.machine_types = {}

        self.trail_items = {}

        self.work_effect_items = {}

        self.field_entry_items = {}
        self.field_exit_items = {}

        self.start_position = QPointF(50, 50)

        self.current_view_scale = 1.0

        self.current_image_path = None

        self.road_graph = None
        self.path_planner = None
        self.warehouse_point = None
        self.pixels_per_meter = None
        self.warehouse_icon_item = None
        self.warehouse_hide_threshold = 30.0

    def load_image(self, image_path: str) -> bool:
        pixmap = QPixmap(image_path)
        if pixmap.isNull():
            return False

        self.scene.clear()
        self.field_items.clear()
        self.machine_items.clear()
        self.trail_items.clear()
        self.work_effect_items.clear()
        self.field_entry_items.clear()
        self.field_exit_items.clear()
        self.warehouse_icon_item = None

        self.pixmap_item = QGraphicsPixmapItem(pixmap)
        self.pixmap_item.setZValue(0)
        self.scene.addItem(self.pixmap_item)

        self.scene.setSceneRect(QRectF(pixmap.rect()))

        self.fitInView(self.pixmap_item, Qt.KeepAspectRatio)

        self.current_image_path = image_path

        return True

    def add_field(self, field: FieldPolygon):
        polygon = QPolygonF(field.points)
        field_item = FieldPolygonItem(field.field_id, polygon)
        field_item.default_color = field.color
        field_item.set_status('等待')
        self.scene.addItem(field_item)

        self.scene.addItem(field_item.label)
        self.field_items[field.field_id] = field_item

    def add_machine(self, machine_id: str, x: Optional[float] = None, y: Optional[float] = None,
                   machine_type: Optional[str] = None, machine_name: Optional[str] = None):

        if machine_id in self.machine_items:
            old_machine_item = self.machine_items[machine_id]

            old_machine_item.cleanup()

            self.scene.removeItem(old_machine_item)
            del self.machine_items[machine_id]

        if machine_id in self.trail_items:
            old_trail_item = self.trail_items[machine_id]
            self.scene.removeItem(old_trail_item)
            del self.trail_items[machine_id]

        if x is None:
            x = self.start_position.x()
        if y is None:
            y = self.start_position.y()

        machine_item = MachineItem(machine_id, x, y, machine_type=machine_type, machine_name=machine_name)
        self.scene.addItem(machine_item)
        self.machine_items[machine_id] = machine_item

        if machine_type:
            self.machine_types[machine_id] = machine_type

        trail_item = MachineTrailItem(machine_id, machine_item.status_color)
        self.scene.addItem(trail_item)
        self.trail_items[machine_id] = trail_item

        machine_item.add_trail_point(QPointF(x, y))

        self.update_machine_visibility(machine_id)

    def move_machine_to_field(self, machine_id: str, field_id: int,
                             machine_index: int = 0, total_machines: int = 1,
                             duration: int = 2000, start_from_progress: float = 0.0,
                             last_work_position: tuple = None):

        if machine_id not in self.machine_items:
            return

        if field_id not in self.field_items:
            return

        machine_item = self.machine_items[machine_id]
        try:
            start_progress_percent = float(start_from_progress or 0.0)
        except (TypeError, ValueError):
            start_progress_percent = 0.0
        if start_progress_percent <= 1.0:
            start_progress_percent *= 100.0
        machine_item.work_initial_progress = max(0.0, min(start_progress_percent, 100.0))
        field_item = self.field_items[field_id]

        current_pos = machine_item.pos()
        machine_item.add_trail_point(current_pos)

        work_path = self.generate_field_work_path(field_id, work_width=10.0)

        if work_path and len(work_path) > 0:
            if start_from_progress > 0.0 and last_work_position:
                target_point = QPointF(last_work_position[0], last_work_position[1])
            elif start_from_progress > 0.0:
                path_index = int(len(work_path) * start_from_progress)
                path_index = min(path_index, len(work_path) - 1)
                target_point = work_path[path_index]
            else:
                target_point = work_path[0]

            machine_item.animate_to(target_point.x(), target_point.y(), duration)
        else:
            center = field_item.polygon().boundingRect().center()
            machine_item.animate_to(center.x(), center.y(), duration)

        machine_item.set_status('作业中')

        if machine_id in self.trail_items:
            trail_item = self.trail_items[machine_id]
            trail_item.update_trail(machine_item.trail_points)

    def move_machine_to_warehouse(self, machine_id: str, duration: int = 2000):
        if machine_id not in self.machine_items:
            print(f"[WARNING] 农机 {machine_id} 不存在，无法返回机库")
            return

        if not self.warehouse_point or not self.warehouse_point.point:
            print(f"[WARNING] 机库位置未设置，无法返回")
            return

        machine_item = self.machine_items[machine_id]
        warehouse_pos = self.warehouse_point.point

        current_pos = machine_item.pos()
        machine_item.add_trail_point(current_pos)

        machine_item.animate_to(warehouse_pos.x(), warehouse_pos.y(), duration)

        machine_item.set_status('返回中')

        if hasattr(machine_item.animation, 'finished'):
            machine_item.animation.finished.connect(
                lambda mid=machine_id: self._on_machine_return_completed(mid)
            )

        if machine_id in self.trail_items:
            trail_item = self.trail_items[machine_id]
            trail_item.update_trail(machine_item.trail_points)

        print(f"[INFO] 农机 {machine_id} 开始返回机库")

    def _on_machine_return_completed(self, machine_id: str):
        if machine_id in self.machine_items:
            self.machine_items[machine_id].set_status('空闲')
            print(f"[INFO] 农机 {machine_id} 已返回机库")

            self.update_machine_visibility(machine_id)

            self.machine_returned.emit(machine_id)

    def update_machine_position_from_client(self, machine_id: str, x: float, y: float, smooth: bool = True, target_field_id: int = None):
        if machine_id not in self.machine_items:
            return

        is_in_field = False
        from PyQt5.QtCore import QPointF, Qt
        point = QPointF(x, y)

        if target_field_id is not None and target_field_id in self.field_items:
            field_item = self.field_items[target_field_id]
            polygon = field_item.polygon()
            if polygon.containsPoint(point, Qt.OddEvenFill):
                is_in_field = True
        else:
            for field_id, field_item in self.field_items.items():
                polygon = field_item.polygon()
                if polygon.containsPoint(point, Qt.OddEvenFill):
                    is_in_field = True
                    break

        machine_item = self.machine_items[machine_id]
        machine_item.update_position_from_client(x, y, smooth=smooth, is_in_field=is_in_field)

        if machine_id in self.trail_items:
            trail_item = self.trail_items[machine_id]
            trail_item.update_trail(machine_item.trail_points)

    def update_machine_position_from_client_gps(self, machine_id: str, lon: float, lat: float,
                                                 coordinate_transformer, smooth: bool = True,
                                                 target_field_id: int = None):

        if machine_id not in self.machine_items:
            return

        if not coordinate_transformer or not coordinate_transformer.is_calibrated:
            print(f"[WARNING] 坐标转换器未标定，无法转换GPS坐标 ({lon}, {lat})")
            return

        try:
            x, y = coordinate_transformer.gps_to_pixel(lon, lat)
        except Exception as e:
            print(f"[ERROR] GPS坐标转换失败: {e}")
            return

        self.update_machine_position_from_client(machine_id, x, y, smooth=smooth, target_field_id=target_field_id)

    def set_field_status(self, field_id: int, status: str):
        if field_id in self.field_items:
            self.field_items[field_id].set_status(status)

    def set_field_progress(self, field_id: int, progress: float):
        if field_id in self.field_items:
            self.field_items[field_id].set_progress(progress)

    def set_machine_status(self, machine_id: str, status: str):
        if machine_id in self.machine_items:
            self.machine_items[machine_id].set_status(status)

    def highlight_field(self, field_id: int, highlight: bool = True):
        if field_id in self.field_items:
            self.field_items[field_id].highlight(highlight)

    def clear_all(self):
        self.scene.clear()
        self.field_items.clear()
        self.machine_items.clear()
        self.trail_items.clear()
        self.work_effect_items.clear()
        self.pixmap_item = None
        self.warehouse_icon_item = None

    def clear_animations_only(self):
        for trail_item in self.trail_items.values():
            self.scene.removeItem(trail_item)
        self.trail_items.clear()

        self.clear_entry_exit_markers()

        keys_to_remove = []
        for key, work_effect in self.work_effect_items.items():
            if not work_effect.is_permanent:
                self.scene.removeItem(work_effect)
                keys_to_remove.append(key)
            elif hasattr(work_effect, 'temporary_work_types') and work_effect.temporary_work_types:
                work_effect.clear_temporary_effects()

        for key in keys_to_remove:
            del self.work_effect_items[key]

        for machine_item in self.machine_items.values():
            machine_item.cleanup()

            self.scene.removeItem(machine_item)
        self.machine_items.clear()

        self.machine_types.clear()

        for field_item in self.field_items.values():
            field_item.set_status('等待')
            field_item.set_progress(0.0)

    def wheelEvent(self, event):
        if event.angleDelta().y() > 0:
            factor = 1.25
        else:
            factor = 0.8

        self.scale(factor, factor)

        self.current_view_scale *= factor

        for machine_item in self.machine_items.values():
            machine_item.update_scale(self.current_view_scale)

    def get_field_center(self, field_id: int) -> Optional[QPointF]:
        if field_id in self.field_items:
            return self.field_items[field_id].polygon().boundingRect().center()
        return None

    def set_start_position(self, x: float, y: float):
        self.start_position = QPointF(x, y)

    def update_machine_trail(self, machine_id: str):
        if machine_id not in self.machine_items or machine_id not in self.trail_items:
            return

        machine_item = self.machine_items[machine_id]
        trail_item = self.trail_items[machine_id]

        rect = machine_item.boundingRect()
        center_offset = QPointF(rect.width() / 2.0, rect.height() / 2.0)
        current_pos = machine_item.pos() + center_offset
        machine_item.add_trail_point(current_pos)

        trail_item.update_trail(machine_item.trail_points)

        self.update_machine_visibility(machine_id)

    def add_work_effect(self, field_id: int, task_type: str, machine_id: Optional[str] = None, operation_phase: str = "其他"):
        work_types = []
        if machine_id:
            machine_type_chinese = self.machine_types.get(machine_id)
            if machine_type_chinese:
                config_key = get_machine_config_key(machine_type_chinese)
                if config_key and config_key in farm_resources_config.MACHINE_CAPACITY_CONFIG:
                    config = farm_resources_config.MACHINE_CAPACITY_CONFIG[config_key]
                    work_type_str = config.get('work_type', task_type)
                    work_types = parse_work_types(work_type_str)
                else:
                    work_types = parse_work_types(machine_type_chinese)
            else:
                work_types = parse_work_types(task_type)
        else:
            work_types = parse_work_types(task_type)

        if machine_id:
            key = (field_id, machine_id)
        else:
            key_task_type = work_types[0] if work_types else task_type
            key = (field_id, key_task_type)

        if key not in self.work_effect_items:
            work_effect = WorkEffectItem(field_id, task_type=task_type, work_types=work_types, operation_phase=operation_phase)
            self.scene.addItem(work_effect)
            self.work_effect_items[key] = work_effect

    def update_work_effect(self, field_id: int, task_type: str, machine_id: str, operation_phase: str = "其他"):
        key = (field_id, machine_id)

        if key not in self.work_effect_items:
            self.add_work_effect(field_id, task_type, machine_id=machine_id, operation_phase=operation_phase)

        if machine_id not in self.machine_items:
            return

        machine_item = self.machine_items[machine_id]
        work_effect = self.work_effect_items.get(key)

        if not work_effect:
            return

        segment_index = getattr(machine_item, 'current_segment_index', 0)

        is_work_segment = (segment_index % 2 == 0)

        if not is_work_segment:
            machine_item._last_work_segment_index = -1
            return

        last_segment_index = getattr(machine_item, '_last_work_segment_index', -1)
        if last_segment_index != segment_index:
            machine_item._last_work_segment_index = segment_index

            rect = machine_item.boundingRect()
            center_offset = QPointF(rect.width() / 2.0, rect.height() / 2.0)
            current_pos = machine_item.pos() + center_offset
            machine_item._last_effect_pos = current_pos
            return

        rect = machine_item.boundingRect()
        center_offset = QPointF(rect.width() / 2.0, rect.height() / 2.0)
        current_pos = machine_item.pos() + center_offset

        last_pos = getattr(machine_item, '_last_effect_pos', None)
        if last_pos is None:
            machine_item._last_effect_pos = current_pos
            return

        dx = current_pos.x() - last_pos.x()
        dy = current_pos.y() - last_pos.y()
        distance = math.sqrt(dx * dx + dy * dy)

        distance_threshold = 5.0

        if distance >= distance_threshold:
            work_effect.add_work_segment(last_pos, current_pos, width=10)

            machine_item._last_effect_pos = current_pos

    def clear_work_effects(self, field_id: int):
        keys_to_remove = [key for key in self.work_effect_items.keys() if key[0] == field_id]
        for key in keys_to_remove:
            work_effect = self.work_effect_items[key]
            self.scene.removeItem(work_effect)
            del self.work_effect_items[key]

    def convert_all_seeds_to_seedlings(self):
        for work_effect in self.work_effect_items.values():
            work_effect.convert_seeds_to_seedlings()

    def generate_field_work_path(self, field_id: int, work_width: float = 20.0) -> List[QPointF]:
        if field_id not in self.field_items:
            return []

        field_item = self.field_items[field_id]
        polygon = field_item.polygon()
        bounding_rect = polygon.boundingRect()

        field_width = bounding_rect.width()
        field_height = bounding_rect.height()

        if field_width >= field_height:
            return self._generate_horizontal_path_clipped(polygon, bounding_rect, work_width)
        else:
            return self._generate_vertical_path_clipped(polygon, bounding_rect, work_width)

    def _line_polygon_intersections(self, p1: QPointF, p2: QPointF, polygon: QPolygonF) -> List[QPointF]:
        intersections = []

        num_points = polygon.count()
        for i in range(num_points):
            edge_start = polygon.at(i)
            edge_end = polygon.at((i + 1) % num_points)

            intersection = self._line_intersection(p1, p2, edge_start, edge_end)
            if intersection is not None:
                intersections.append(intersection)

        if len(intersections) > 1:
            if abs(p2.x() - p1.x()) > abs(p2.y() - p1.y()):
                intersections.sort(key=lambda pt: pt.x() if p2.x() > p1.x() else -pt.x())
            else:
                intersections.sort(key=lambda pt: pt.y() if p2.y() > p1.y() else -pt.y())

        return intersections

    def _line_intersection(self, p1: QPointF, p2: QPointF, p3: QPointF, p4: QPointF) -> Optional[QPointF]:
        x1, y1 = p1.x(), p1.y()
        x2, y2 = p2.x(), p2.y()
        x3, y3 = p3.x(), p3.y()
        x4, y4 = p4.x(), p4.y()

        denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(denom) < 1e-10:
            return None

        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
        u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom

        if 0 <= t <= 1 and 0 <= u <= 1:
            x = x1 + t * (x2 - x1)
            y = y1 + t * (y2 - y1)
            return QPointF(x, y)

        return None

    def _generate_horizontal_path_clipped(self, polygon: QPolygonF, rect: QRectF,
                                         work_width: float) -> List[QPointF]:

        path_points = []

        num_passes = max(1, int(math.ceil(rect.height() / work_width)))

        if num_passes > 1:
            actual_spacing = rect.height() / (num_passes - 1)
        else:
            actual_spacing = 0

        left_x = rect.left()
        right_x = rect.right()
        top_y = rect.top()

        for i in range(num_passes):
            current_y = top_y + i * actual_spacing

            line_start = QPointF(left_x - 10, current_y)
            line_end = QPointF(right_x + 10, current_y)

            intersections = self._line_polygon_intersections(line_start, line_end, polygon)

            if len(intersections) >= 2:
                if i % 2 == 0:
                    for j in range(0, len(intersections) - 1, 2):
                        path_points.append(intersections[j])
                        path_points.append(intersections[j + 1])
                else:
                    for j in range(len(intersections) - 1, 0, -2):
                        path_points.append(intersections[j])
                        path_points.append(intersections[j - 1])

        return path_points

    def _generate_vertical_path_clipped(self, polygon: QPolygonF, rect: QRectF,
                                       work_width: float) -> List[QPointF]:

        path_points = []

        num_passes = max(1, int(math.ceil(rect.width() / work_width)))

        if num_passes > 1:
            actual_spacing = rect.width() / (num_passes - 1)
        else:
            actual_spacing = 0

        top_y = rect.top()
        bottom_y = rect.bottom()
        left_x = rect.left()

        for i in range(num_passes):
            current_x = left_x + i * actual_spacing

            line_start = QPointF(current_x, top_y - 10)
            line_end = QPointF(current_x, bottom_y + 10)

            intersections = self._line_polygon_intersections(line_start, line_end, polygon)

            if len(intersections) >= 2:
                if i % 2 == 0:
                    for j in range(0, len(intersections) - 1, 2):
                        path_points.append(intersections[j])
                        path_points.append(intersections[j + 1])
                else:
                    for j in range(len(intersections) - 1, 0, -2):
                        path_points.append(intersections[j])
                        path_points.append(intersections[j - 1])

        return path_points

    def _normalize_work_path_points(self, path_points) -> List[QPointF]:
        normalized_points = []

        for point in path_points or []:
            if isinstance(point, QPointF):
                normalized_points.append(QPointF(point.x(), point.y()))
            elif hasattr(point, 'x') and hasattr(point, 'y'):
                normalized_points.append(QPointF(float(point.x()), float(point.y())))
            elif isinstance(point, (list, tuple)) and len(point) >= 2:
                normalized_points.append(QPointF(float(point[0]), float(point[1])))

        return normalized_points

    def _slice_work_path_from_position(self, path_points: List[QPointF],
                                       last_work_position: tuple,
                                       current_segment_index: Optional[int] = None) -> List[QPointF]:

        normalized_path = self._normalize_work_path_points(path_points)
        if not normalized_path:
            return []

        if len(normalized_path) == 1:
            return normalized_path

        last_pos = QPointF(float(last_work_position[0]), float(last_work_position[1]))

        search_start_index = 0
        if current_segment_index is not None:
            try:
                search_start_index = max(0, min(int(current_segment_index), len(normalized_path) - 2))
            except (TypeError, ValueError):
                search_start_index = 0

        best_segment_index = search_start_index
        best_projection = QPointF(normalized_path[search_start_index].x(), normalized_path[search_start_index].y())
        best_distance = float('inf')

        for i in range(search_start_index, len(normalized_path) - 1):
            p1 = normalized_path[i]
            p2 = normalized_path[i + 1]

            dx = p2.x() - p1.x()
            dy = p2.y() - p1.y()
            seg_len_sq = dx * dx + dy * dy

            if seg_len_sq <= 1e-9:
                t = 0.0
                projection = QPointF(p1.x(), p1.y())
            else:
                t = ((last_pos.x() - p1.x()) * dx + (last_pos.y() - p1.y()) * dy) / seg_len_sq
                t = max(0.0, min(1.0, t))
                projection = QPointF(p1.x() + t * dx, p1.y() + t * dy)

            distance = math.hypot(projection.x() - last_pos.x(), projection.y() - last_pos.y())
            if distance < best_distance - 1e-6:
                best_distance = distance
                best_segment_index = i
                best_projection = projection

        remaining_path = [best_projection]
        for point in normalized_path[best_segment_index + 1:]:
            if math.hypot(point.x() - remaining_path[-1].x(), point.y() - remaining_path[-1].y()) > 1e-6:
                remaining_path.append(QPointF(point.x(), point.y()))

        return remaining_path

    def generate_field_work_path_from_progress(self, field_id: int,
                                              start_progress: float = 0.0,
                                              work_width: float = 20.0,
                                              last_work_position: tuple = None,
                                              saved_work_path=None,
                                              current_segment_index: Optional[int] = None) -> List[QPointF]:

        full_path = self._normalize_work_path_points(saved_work_path)
        if not full_path:
            full_path = self.generate_field_work_path(field_id, work_width)

        if not full_path:
            return []

        if start_progress >= 100.0:
            return []

        if last_work_position:
            remaining_path = self._slice_work_path_from_position(
                full_path,
                last_work_position,
                current_segment_index=current_segment_index
            )
            if remaining_path:
                print(f"[INFO] 基于上次作业位置恢复剩余路径: {len(remaining_path)}个点")
                return remaining_path

        if start_progress <= 0.0:
            return full_path

        if start_progress <= 1.0:
            progress_ratio = start_progress
        else:
            progress_ratio = start_progress / 100.0

        total_length = 0.0
        segment_lengths = []

        for i in range(len(full_path) - 1):
            p1 = full_path[i]
            p2 = full_path[i + 1]
            length = math.sqrt((p2.x() - p1.x())**2 + (p2.y() - p1.y())**2)
            segment_lengths.append(length)
            total_length += length

        if total_length == 0:
            return full_path

        target_distance = progress_ratio * total_length
        accumulated = 0.0

        for i, seg_len in enumerate(segment_lengths):
            if accumulated + seg_len >= target_distance:
                t = (target_distance - accumulated) / seg_len if seg_len > 0 else 0
                p1 = full_path[i]
                p2 = full_path[i + 1]

                start_point = QPointF(
                    p1.x() + t * (p2.x() - p1.x()),
                    p1.y() + t * (p2.y() - p1.y())
                )

                remaining_path = [start_point] + full_path[i + 1:]
                return remaining_path

            accumulated += seg_len

        return full_path

    def start_field_work_animation(self, machine_id: str, field_id: int,
                                   work_duration_hours: float, work_start_time: float,
                                   task_type: str, start_progress: float = 0.0, on_completed=None):

        if machine_id not in self.machine_items:
            print(f"[ERROR] 农机 {machine_id} 不存在")
            return

        work_path = self.generate_field_work_path_from_progress(
            field_id,
            start_progress=start_progress,
            work_width=10.0
        )

        if not work_path:
            print(f"[ERROR] 无法生成地块 {field_id} 的工作路径（起始进度={start_progress:.2%}）")
            if on_completed:
                on_completed()
            return

        machine_item = self.machine_items[machine_id]

        def on_position_changed():
            self.update_machine_trail(machine_id)

            self.update_work_effect(field_id, task_type, machine_id)

        try:
            start_progress_percent = float(start_progress or 0.0)
        except (TypeError, ValueError):
            start_progress_percent = 0.0
        if start_progress_percent <= 1.0:
            start_progress_percent *= 100.0
        machine_item.work_initial_progress = max(0.0, min(start_progress_percent, 100.0))

        machine_item.animate_work_path(
            work_path,
            work_duration_hours,
            work_start_time,
            on_position_changed=on_position_changed,
            on_all_completed=on_completed
        )

    def update_all_work_animations(self, current_time: float):
        active_count = 0
        for machine_id, machine_item in self.machine_items.items():
            if machine_item.work_in_progress:
                active_count += 1

                completed = machine_item.update_work_progress(current_time)
                if completed:
                    print(f"[INFO] 农机 {machine_id} 动画完成")

        if active_count == 0:
            print(f"[WARNING] 当前时间 {current_time:.4f}h，没有活动的动画")

    def _is_point_in_polygon(self, point: QPointF, polygon: QPolygonF) -> bool:
        return polygon.containsPoint(point, Qt.OddEvenFill)

    def _clamp_point_to_polygon(self, point: QPointF, polygon: QPolygonF) -> QPointF:
        if self._is_point_in_polygon(point, polygon):
            return point

        min_distance = float('inf')
        closest_point = point

        num_points = polygon.count()
        for i in range(num_points):
            edge_start = polygon.at(i)
            edge_end = polygon.at((i + 1) % num_points)

            nearest = self._nearest_point_on_segment(point, edge_start, edge_end)
            distance = self._distance(point, nearest)

            if distance < min_distance:
                min_distance = distance
                closest_point = nearest

        return closest_point

    def _nearest_point_on_segment(self, point: QPointF, seg_start: QPointF, seg_end: QPointF) -> QPointF:
        dx = seg_end.x() - seg_start.x()
        dy = seg_end.y() - seg_start.y()
        length_sq = dx * dx + dy * dy

        if length_sq == 0:
            return seg_start

        t = ((point.x() - seg_start.x()) * dx + (point.y() - seg_start.y()) * dy) / length_sq
        t = max(0, min(1, t))

        nearest_x = seg_start.x() + t * dx
        nearest_y = seg_start.y() + t * dy

        return QPointF(nearest_x, nearest_y)

    def _distance(self, p1: QPointF, p2: QPointF) -> float:
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        return (dx * dx + dy * dy) ** 0.5

    def set_road_graph(self, road_graph, warehouse, pixels_per_meter: float):
        from scheduling.road_planning import PathPlanner

        self.road_graph = road_graph
        self.warehouse_point = warehouse
        self.pixels_per_meter = pixels_per_meter

        self.path_planner = PathPlanner(road_graph)

        if warehouse and warehouse.point:
            self.start_position = warehouse.point
            print(f"[INFO] 农机初始位置已设置为仓库: ({warehouse.point.x():.1f}, {warehouse.point.y():.1f})")

        print(f"[INFO] 道路图已加载到可视化组件: {len(road_graph.nodes)} 个节点")

        self.add_warehouse_icon()

    def add_warehouse_icon(self):
        if not self.warehouse_point or not self.warehouse_point.point:
            print("[WARNING] 仓库位置未设置，无法添加仓库图标")
            return

        if self.warehouse_icon_item:
            self.scene.removeItem(self.warehouse_icon_item)
            self.warehouse_icon_item = None

        import os
        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        icon_path = os.path.join(script_dir, "ui", "M_icon", "仓库.png")

        warehouse_pixmap = QPixmap(icon_path)
        if warehouse_pixmap.isNull():
            print(f"[ERROR] 无法加载仓库图标: {icon_path}")
            return

        icon_size = 80
        warehouse_pixmap = warehouse_pixmap.scaled(
            icon_size, icon_size,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation
        )

        self.warehouse_icon_item = QGraphicsPixmapItem(warehouse_pixmap)

        warehouse_pos = self.warehouse_point.point
        self.warehouse_icon_item.setPos(
            warehouse_pos.x() - icon_size / 2,
            warehouse_pos.y() - icon_size / 2
        )

        self.warehouse_icon_item.setZValue(150)

        self.scene.addItem(self.warehouse_icon_item)

        print(f"[INFO] 仓库图标已添加到位置: ({warehouse_pos.x():.1f}, {warehouse_pos.y():.1f})")

    def is_machine_at_warehouse(self, machine_id: str) -> bool:
        if not self.warehouse_point or not self.warehouse_point.point:
            return False

        if machine_id not in self.machine_items:
            return False

        machine_item = self.machine_items[machine_id]
        machine_pos = machine_item.pos()
        rect = machine_item.boundingRect()
        machine_center = machine_pos + QPointF(rect.width() / 2, rect.height() / 2)

        warehouse_pos = self.warehouse_point.point
        dx = machine_center.x() - warehouse_pos.x()
        dy = machine_center.y() - warehouse_pos.y()
        distance = math.sqrt(dx * dx + dy * dy)

        return distance < self.warehouse_hide_threshold

    def update_machine_visibility(self, machine_id: str):
        if machine_id not in self.machine_items:
            return

        machine_item = self.machine_items[machine_id]

        if machine_item.work_in_progress:
            machine_item.setVisible(True)
            if hasattr(machine_item, 'label') and machine_item.label:
                machine_item.label.setVisible(True)
            return

        at_warehouse = self.is_machine_at_warehouse(machine_id)

        machine_item.setVisible(not at_warehouse)

        if hasattr(machine_item, 'label') and machine_item.label:
            machine_item.label.setVisible(not at_warehouse)

    def get_machine_current_node(self, machine_item) -> str:
        if not self.road_graph:
            return "warehouse"

        current_pos = machine_item.pos()
        center_offset = QPointF(
            machine_item.boundingRect().width() / 2,
            machine_item.boundingRect().height() / 2
        )
        current_center = current_pos + center_offset

        min_dist = float('inf')
        closest_node = "warehouse"

        for node_id, node in self.road_graph.nodes.items():
            dist = self._distance(current_center, node.position)
            if dist < min_dist:
                min_dist = dist
                closest_node = node_id

        return closest_node

    def start_road_travel_animation(self, machine_id: str, from_node: str = None, to_node: str = None,
                                    travel_start_time: float = 0.0, machine_type: Optional[str] = None,
                                    on_completed=None, custom_path_points: Optional[List] = None,
                                    custom_distance_meters: Optional[float] = None):

        if machine_id not in self.machine_items:
            if on_completed:
                on_completed()
            return

        config_key = get_machine_config_key(machine_type) if machine_type else None
        is_drone = (config_key == 'wrj_machine' or machine_type == '无人机')

        if is_drone and custom_path_points is not None and len(custom_path_points) >= 2:
            start_point = custom_path_points[0]
            end_point = custom_path_points[-1]

            custom_path_points = [start_point, end_point]

            import math
            dx = end_point.x() - start_point.x()
            dy = end_point.y() - start_point.y()
            pixel_distance = math.sqrt(dx * dx + dy * dy)

            if hasattr(self, 'pixels_per_meter') and self.pixels_per_meter:
                custom_distance_meters = pixel_distance / self.pixels_per_meter
            else:
                custom_distance_meters = pixel_distance / 10.0
                print(f"[WARNING] 未设置pixels_per_meter,使用估算距离")

            print(f"[INFO] 无人机 {machine_id} 使用直线飞行: "
                  f"起点({start_point.x():.1f}, {start_point.y():.1f}) -> "
                  f"终点({end_point.x():.1f}, {end_point.y():.1f}), "
                  f"距离={custom_distance_meters:.1f}m")

        if custom_path_points is not None:
            path_points = custom_path_points

            if custom_distance_meters is not None:
                distance_meters = custom_distance_meters
            else:
                import math
                pixel_distance = 0.0
                for i in range(len(path_points) - 1):
                    p1, p2 = path_points[i], path_points[i + 1]
                    dx = p2.x() - p1.x()
                    dy = p2.y() - p1.y()
                    pixel_distance += math.sqrt(dx * dx + dy * dy)

                if hasattr(self, 'pixels_per_meter') and self.pixels_per_meter:
                    distance_meters = pixel_distance / self.pixels_per_meter
                else:
                    distance_meters = pixel_distance / 10.0
                    print(f"[WARNING] 未设置pixels_per_meter，使用估算距离")

            print(f"[INFO] 使用自定义路径: {len(path_points)} 个点, 距离={distance_meters:.1f}m")
        else:
            if not from_node or not to_node:
                print(f"[ERROR] 必须提供 from_node 和 to_node，或提供 custom_path_points")
                if on_completed:
                    on_completed()
                return

            if not self.road_graph or not self.path_planner:
                if on_completed:
                    on_completed()
                return

            path_info = self.path_planner.find_shortest_path(from_node, to_node)
            if not path_info:
                print(f"[ERROR] 无法找到从 {from_node} 到 {to_node} 的路径")
                if on_completed:
                    on_completed()
                return

            distance_meters = path_info['distance']
            path_points = path_info['path_points']

        if not path_points or len(path_points) < 2:
            print(f"[ERROR] 路径点数量不足: {len(path_points) if path_points else 0}")
            if on_completed:
                on_completed()
            return

        config_key = get_machine_config_key(machine_type) if machine_type else None
        if config_key:
            config = farm_resources_config.get_machine_config(config_key)
        else:
            config = farm_resources_config.get_machine_config(machine_type)

        if not config:
            print(f"[WARNING] 未找到农机类型 {machine_type} 的配置，使用默认速度25 km/h")
            road_speed_kmh = 25.0
        else:
            road_speed_kmh = config.get('road_speed', 25.0)

        travel_duration_hours = distance_meters / 1000.0 / road_speed_kmh

        print(f"[INFO] 农机 {machine_id} 道路移动: {from_node} -> {to_node}, "
              f"距离={distance_meters:.1f}m, 速度={road_speed_kmh}km/h, "
              f"时长={travel_duration_hours:.4f}h ({travel_duration_hours*60:.2f}分钟)")

        machine_item = self.machine_items[machine_id]

        def on_position_changed():
            self.update_machine_trail(machine_id)

        machine_item.work_initial_progress = 0.0
        machine_item.animate_work_path(
            path_points,
            travel_duration_hours,
            travel_start_time,
            on_position_changed=on_position_changed,
            on_all_completed=on_completed
        )

        machine_item.setVisible(True)
        if hasattr(machine_item, 'label') and machine_item.label:
            machine_item.label.setVisible(True)

    def draw_field_entry_marker(self, field_id: int, entry_point: QPointF):
        if field_id in self.field_entry_items:
            old_marker = self.field_entry_items[field_id]
            if old_marker and old_marker.scene():
                self.scene.removeItem(old_marker)

        marker = self.scene.addEllipse(
            entry_point.x() - 6, entry_point.y() - 6, 12, 12,
            QPen(QColor(0, 120, 255), 2),
            QBrush(QColor(100, 180, 255, 150))
        )
        marker.setZValue(88)
        self.field_entry_items[field_id] = marker

    def draw_field_exit_marker(self, field_id: int, exit_point: QPointF):
        if field_id in self.field_exit_items:
            old_marker = self.field_exit_items[field_id]
            if old_marker and old_marker.scene():
                self.scene.removeItem(old_marker)

        marker = self.scene.addEllipse(
            exit_point.x() - 6, exit_point.y() - 6, 12, 12,
            QPen(QColor(255, 140, 0), 2),
            QBrush(QColor(255, 180, 100, 150))
        )
        marker.setZValue(88)
        self.field_exit_items[field_id] = marker

    def clear_entry_exit_markers(self):
        for item in self.field_entry_items.values():
            if item and item.scene():
                self.scene.removeItem(item)
        self.field_entry_items.clear()

        for item in self.field_exit_items.values():
            if item and item.scene():
                self.scene.removeItem(item)
        self.field_exit_items.clear()

    def move_machine_along_path(self, machine_id: str, path_points: List[Tuple[float, float]],
                               estimated_time: float, callback: Optional[callable] = None):

        if machine_id not in self.machine_items:
            print(f"[WARNING] 农机 {machine_id} 不存在，无法沿路径移动")
            return

        if not path_points or len(path_points) < 2:
            print(f"[WARNING] 农机 {machine_id} 路径点为空，无法移动")
            return

        machine_item = self.machine_items[machine_id]

        qpath_points = [QPointF(x, y) for x, y in path_points]

        duration_ms = int(estimated_time * 3600 * 1000)

        print(f"[INFO] 农机 {machine_id} 沿路径移动，共{len(path_points)}个点，预估时间{estimated_time:.2f}h")

        machine_item.work_initial_progress = 0.0
        machine_item.animate_work_path(
            qpath_points,
            estimated_time,
            0.0,
            on_position_changed=lambda: self.update_machine_trail(machine_id),
            on_all_completed=callback if callback else lambda: None
        )

    def show_planned_path(self, machine_id: str, path_points: List[Tuple[float, float]],
                         target_field_id: Optional[int] = None, path_color: QColor = None):

        if not path_points or len(path_points) < 2:
            return

        if path_color is None:
            path_color = QColor(0, 200, 100, 180)

        qpath_points = [QPointF(x, y) for x, y in path_points]

        from PyQt5.QtGui import QPainterPath
        painter_path = QPainterPath()
        painter_path.moveTo(qpath_points[0])
        for point in qpath_points[1:]:
            painter_path.lineTo(point)

        path_item = QGraphicsPathItem(painter_path)
        path_item.setPen(QPen(path_color, 3))
        path_item.setZValue(85)

        self.scene.addItem(path_item)

        path_key = f"planned_path_{machine_id}"
        if hasattr(self, '_planned_path_items'):
            if path_key in self._planned_path_items:
                old_item = self._planned_path_items[path_key]
                if old_item and old_item.scene():
                    self.scene.removeItem(old_item)
        else:
            self._planned_path_items = {}

        self._planned_path_items[path_key] = path_item

        self._draw_path_markers(qpath_points, target_field_id)

    def _draw_path_markers(self, path_points: List[QPointF], target_field_id: Optional[int] = None):
        start_point = path_points[0]
        start_marker = self.scene.addEllipse(
            start_point.x() - 6, start_point.y() - 6, 12, 12,
            QPen(QColor(0, 180, 0), 2),
            QBrush(QColor(100, 255, 100, 200))
        )
        start_marker.setZValue(86)

        end_point = path_points[-1]
        end_marker = self.scene.addEllipse(
            end_point.x() - 6, end_point.y() - 6, 12, 12,
            QPen(QColor(220, 0, 0), 2),
            QBrush(QColor(255, 100, 100, 200))
        )
        end_marker.setZValue(86)


    def clear_planned_paths(self):
        if hasattr(self, '_planned_path_items'):
            for item in self._planned_path_items.values():
                if item and item.scene():
                    self.scene.removeItem(item)
            self._planned_path_items.clear()

    def update_machine_realtime_position(self, machine_id: str, position: Tuple[float, float]):
        if machine_id not in self.machine_items:
            return

        machine_item = self.machine_items[machine_id]
        x, y = position

        rect = machine_item.boundingRect()
        offset_x = rect.width() / 2.0
        offset_y = rect.height() / 2.0
        machine_item.setPos(x - offset_x, y - offset_y)

        machine_item.add_trail_point(QPointF(x, y))

        if machine_id in self.trail_items:
            trail_item = self.trail_items[machine_id]
            trail_item.update_trail(machine_item.trail_points)

    def animate_machine_along_path_with_progress(self, machine_id: str,
                                                 path_points: List[Tuple[float, float]],
                                                 duration_seconds: float,
                                                 progress_callback: Optional[callable] = None):

        if machine_id not in self.machine_items:
            return

        machine_item = self.machine_items[machine_id]
        qpath_points = [QPointF(x, y) for x, y in path_points]

        total_length = 0.0
        for i in range(len(qpath_points) - 1):
            total_length += self._distance_between_points(qpath_points[i], qpath_points[i + 1])

        if total_length == 0:
            return

        self._current_animation = QPropertyAnimation(machine_item, b"pos")
        self._current_animation.setDuration(int(duration_seconds * 1000))

        current_time = 0
        for i, point in enumerate(qpath_points):
            if i > 0:
                segment_length = self._distance_between_points(qpath_points[i-1], point)

                segment_time = (segment_length / total_length) * duration_seconds * 1000
                current_time += segment_time

            self._current_animation.setValueAt(current_time / (duration_seconds * 1000), point)

        self._current_animation.setEasingCurve(QEasingCurve.Linear)

        if progress_callback:
            self._current_animation.valueChanged.connect(
                lambda value: self._on_animation_progress(value, machine_id, qpath_points, progress_callback)
            )

        self._current_animation.start()

    def _distance_between_points(self, p1: QPointF, p2: QPointF) -> float:
        dx = p1.x() - p2.x()
        dy = p1.y() - p2.y()
        return math.sqrt(dx * dx + dy * dy)

    def _on_animation_progress(self, value: float, machine_id: str,
                               path_points: List[QPointF], callback: callable):

        total_segments = len(path_points) - 1
        if total_segments <= 0:
            return

        segment_index = min(int(value * total_segments), total_segments - 1)
        segment_progress = (value * total_segments) - segment_index

        p1 = path_points[segment_index]
        p2 = path_points[segment_index + 1]

        current_x = p1.x() + (p2.x() - p1.x()) * segment_progress
        current_y = p1.y() + (p2.y() - p1.y()) * segment_progress
        current_pos = QPointF(current_x, current_y)

        callback(value, current_pos)
