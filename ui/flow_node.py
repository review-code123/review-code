from PyQt5.QtWidgets import (QGraphicsRectItem, QGraphicsTextItem,
                             QGraphicsLineItem, QWidget, QVBoxLayout,
                             QHBoxLayout, QGraphicsScene, QGraphicsView)
from PyQt5.QtCore import Qt, QRectF, QPointF, pyqtSignal, QObject
from PyQt5.QtGui import QPen, QBrush, QColor, QFont, QPainter, QPainterPath, QPolygonF
import math


class NodeSignals(QObject):
    clicked = pyqtSignal(object)

class NodeItem(QGraphicsRectItem):
    def __init__(self, node_id, title, description="", node_type="master", parent=None):
        super().__init__(0, 0, 200, 80, parent)

        self.signals = NodeSignals()

        self.node_id = node_id
        self.title = title
        self.description = description
        self.node_type = node_type
        self.status = "pending"
        self.output_content = ""

        title_font = QFont("微软雅黑", 12, QFont.Bold)
        from PyQt5.QtGui import QFontMetrics
        font_metrics = QFontMetrics(title_font)

        max_chars = 20
        display_title = title if len(title) <= max_chars else title[:max_chars] + "..."

        text_width = font_metrics.horizontalAdvance(display_title)
        padding = 30
        min_width = 150
        self.width = max(min_width, text_width + padding)

        self.height = 80
        self.setRect(QRectF(0, 0, self.width, self.height))

        self.title_item = QGraphicsTextItem(self)
        self.title_item.setPlainText(display_title)
        self.title_item.setFont(title_font)

        title_width = self.title_item.boundingRect().width()
        title_x = (self.width - title_width) / 2
        title_y = (self.height - self.title_item.boundingRect().height()) / 2
        self.title_item.setPos(title_x, title_y)

        self.update_style()

        self.setZValue(1)

        self.setAcceptHoverEvents(True)

    def update_style(self):
        if self.status == "active":
            color = QColor(52, 152, 219)
            border_color = QColor(41, 128, 185)
            text_color = Qt.white
        elif self.status == "completed":
            color = QColor(46, 204, 113)
            border_color = QColor(39, 174, 96)
            text_color = Qt.white
        else:
            color = QColor(189, 195, 199)
            border_color = QColor(149, 165, 166)
            text_color = QColor(52, 73, 94)

        self.setBrush(QBrush(color))
        self.setPen(QPen(border_color, 2))

        self.title_item.setDefaultTextColor(text_color)

    def set_status(self, status):
        self.status = status
        self.update_style()
        self.update()

    def set_output_content(self, content):
        self.output_content = content

        if content:
            lines = content.split('\n')
            if len(lines) > 5:
                tooltip_text = '\n'.join(lines[:5]) + '\n...\n(点击查看更多)'
            else:
                tooltip_text = content
            self.setToolTip(tooltip_text)
        else:
            self.setToolTip("No output content")

    def hoverEnterEvent(self, event):
        if self.status == "active":
            self.setPen(QPen(QColor(241, 196, 15), 3))
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.update_style()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.signals.clicked.emit(self)
        super().mousePressEvent(event)

class BranchItem(QGraphicsLineItem):
    def __init__(self, start_node, end_node, branch_type="child", connection_type="first", parent=None):
        super().__init__(parent)

        self.start_node = start_node
        self.end_node = end_node
        self.branch_type = branch_type
        self.connection_type = connection_type

        self.path = QPainterPath()
        self.arrow_head = QPolygonF()

        self.setZValue(0)

        self._setup_pen_style()
        self.update_position()

    def _setup_pen_style(self):
        if self.branch_type == "main":
            pen = QPen(QColor(52, 73, 94, 250), 5)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
        elif self.connection_type == "first":
            pen = QPen(QColor(52, 152, 219, 250), 5, Qt.DashLine)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            pen.setDashPattern([4, 4])
        elif self.connection_type == "sequential":
            pen = QPen(QColor(41, 128, 185, 250), 5)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
        else:
            pen = QPen(QColor(100, 181, 246, 250), 5, Qt.DashLine)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            pen.setDashPattern([4, 4])

        self.setPen(pen)

    def _get_connection_points(self):
        if not self.start_node or not self.end_node:
            return QPointF(0, 0), QPointF(0, 0)

        start_rect = self.start_node.sceneBoundingRect()
        end_rect = self.end_node.sceneBoundingRect()

        start_center = start_rect.center()
        end_center = end_rect.center()

        dx = end_center.x() - start_center.x()
        dy = end_center.y() - start_center.y()

        if abs(dx) > abs(dy):
            if dx > 0:
                start_point = QPointF(start_rect.right(), start_center.y())
                end_point = QPointF(end_rect.left(), end_center.y())
            else:
                start_point = QPointF(start_rect.left(), start_center.y())
                end_point = QPointF(end_rect.right(), end_center.y())
        else:
            if dy > 0:
                start_point = QPointF(start_center.x(), start_rect.bottom())
                end_point = QPointF(end_center.x(), end_rect.top())
            else:
                start_point = QPointF(start_center.x(), start_rect.top())
                end_point = QPointF(end_center.x(), end_rect.bottom())

        return start_point, end_point

    def _create_curved_path(self, start_point, end_point):
        path = QPainterPath()
        path.moveTo(start_point)

        dx = end_point.x() - start_point.x()
        dy = end_point.y() - start_point.y()

        if self.branch_type == "main":
            curve_factor = 0.3
        else:
            curve_factor = 0.5

        if abs(dx) > abs(dy):
            control_x = start_point.x() + dx * curve_factor
            control_y = start_point.y() + dy * 0.5
            control_point = QPointF(control_x, control_y)
        else:
            control_x = start_point.x() + dx * 0.5
            control_y = start_point.y() + dy * curve_factor
            control_point = QPointF(control_x, control_y)

        path.quadTo(control_point, end_point)
        return path

    def _create_arrow_head(self, end_point, path):
        arrow_size = 20

        percent = path.percentAtLength(path.length() - 0.1)
        point_before = path.pointAtPercent(max(0, percent))

        angle = math.atan2(end_point.y() - point_before.y(),
                          end_point.x() - point_before.x())

        arrow = QPolygonF()
        arrow.append(end_point)
        arrow.append(end_point + QPointF(
            -arrow_size * math.cos(angle - math.pi / 6),
            -arrow_size * math.sin(angle - math.pi / 6)
        ))
        arrow.append(end_point + QPointF(
            -arrow_size * math.cos(angle + math.pi / 6),
            -arrow_size * math.sin(angle + math.pi / 6)
        ))

        return arrow

    def update_position(self):
        if self.start_node and self.end_node:
            start_point, end_point = self._get_connection_points()

            self.path = self._create_curved_path(start_point, end_point)

            self.arrow_head = self._create_arrow_head(end_point, self.path)

            self.prepareGeometryChange()

            self.setLine(start_point.x(), start_point.y(), end_point.x(), end_point.y())

    def paint(self, painter, option, widget=None):
        if not self.start_node or not self.end_node:
            return

        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        painter.setPen(self.pen())
        painter.drawPath(self.path)

        painter.setBrush(QBrush(self.pen().color()))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon(self.arrow_head)

    def boundingRect(self):
        if not self.start_node or not self.end_node:
            return QRectF()

        rect = self.path.boundingRect()

        extra = (self.pen().width() + 10) / 2.0
        return rect.adjusted(-extra, -extra, extra, extra)

class OutputWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.step_count = 0
        self.current_font_size = 10
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)

        header_layout = QHBoxLayout()

        from PyQt5.QtWidgets import QLabel, QPushButton
        self.title_label = QLabel("Output Content")
        self.title_label.setFont(QFont("微软雅黑", 10, QFont.Bold))
        self.title_label.setStyleSheet("color: #2c3e50; padding: 5px;")
        header_layout.addWidget(self.title_label)

        self.stats_label = QLabel("Step: 0")
        self.stats_label.setFont(QFont("微软雅黑", 9))
        self.stats_label.setStyleSheet("color: #7f8c8d; padding: 5px;")
        header_layout.addWidget(self.stats_label)

        header_layout.addStretch()

        font_size_label = QLabel("Font Size:")
        font_size_label.setFont(QFont("微软雅黑", 9))
        header_layout.addWidget(font_size_label)

        self.decrease_font_btn = QPushButton("-")
        self.decrease_font_btn.setMaximumWidth(30)
        self.decrease_font_btn.setMaximumHeight(25)
        self.decrease_font_btn.clicked.connect(self.decrease_font_size)
        header_layout.addWidget(self.decrease_font_btn)

        self.font_size_label = QLabel(str(self.current_font_size))
        self.font_size_label.setFont(QFont("微软雅黑", 9))
        self.font_size_label.setMinimumWidth(20)
        self.font_size_label.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(self.font_size_label)

        self.increase_font_btn = QPushButton("+")
        self.increase_font_btn.setMaximumWidth(30)
        self.increase_font_btn.setMaximumHeight(25)
        self.increase_font_btn.clicked.connect(self.increase_font_size)
        header_layout.addWidget(self.increase_font_btn)

        layout.addLayout(header_layout)

        from PyQt5.QtWidgets import QTextEdit
        self.output_text = QTextEdit()
        self.output_text.setReadOnly(True)

        initial_font = QFont("Consolas", self.current_font_size)
        self.output_text.setFont(initial_font)
        self.output_text.document().setDefaultFont(initial_font)
        self.output_text.setStyleSheet("""
            QTextEdit {
                border: 1px solid #bdc3c7;
                border-radius: 5px;
                background-color: #f8f9fa;
                padding: 8px;
            }
        """)
        layout.addWidget(self.output_text)

    def increase_font_size(self):
        if self.current_font_size < 16:
            self.current_font_size += 1
            self.update_font()

    def decrease_font_size(self):
        if self.current_font_size > 8:
            self.current_font_size -= 1
            self.update_font()

    def update_font(self):
        font = QFont("Consolas", self.current_font_size)

        self.output_text.setFont(font)
        self.output_text.document().setDefaultFont(font)
        self.font_size_label.setText(str(self.current_font_size))

    def set_title(self, title):
        self.title_label.setText(f"Output Content - {title}")
        self.step_count += 1
        self.update_stats()

    def set_content(self, content):
        self.output_text.setPlainText(content)

        font = QFont("Consolas", self.current_font_size)
        self.output_text.setFont(font)
        self.output_text.document().setDefaultFont(font)

        from PyQt5.QtWidgets import QScrollBar
        scrollbar = self.output_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.update_stats()

    def append_content(self, content):
        current_content = self.output_text.toPlainText()
        new_content = current_content + content
        self.output_text.setPlainText(new_content)

        font = QFont("Consolas", self.current_font_size)
        self.output_text.setFont(font)
        self.output_text.document().setDefaultFont(font)

        from PyQt5.QtWidgets import QScrollBar
        scrollbar = self.output_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.update_stats()

    def update_stats(self):
        content = self.output_text.toPlainText()
        line_count = len(content.split('\n')) if content else 0
        char_count = len(content)

        self.stats_label.setText(f" Lines: {line_count} | Characters: {char_count}")

    def clear(self):
        self.output_text.clear()
        self.step_count = 0
        self.update_stats()
