from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                             QLabel, QListWidget, QListWidgetItem, QFileDialog,
                             QInputDialog, QMessageBox, QGraphicsView,
                             QGraphicsScene, QGraphicsPolygonItem, QGraphicsPixmapItem,
                             QGraphicsTextItem, QTableWidget, QTableWidgetItem,
                             QHeaderView, QGroupBox, QMenu, QAction, QFormLayout,
                             QGraphicsEllipseItem, QGraphicsLineItem, QGraphicsPathItem)
from PyQt5.QtCore import Qt, QPointF, pyqtSignal, QRectF
from PyQt5.QtGui import (QPixmap, QPolygonF, QPen, QBrush, QColor, QPainter,
                        QFont, QTransform, QPainterPath)
from typing import List, Dict, Tuple, Optional
import json
import os
import re
import traceback


from scheduling.road_planning import (WarehousePoint, RoadPolyline, RoadNetwork, RoadGraph,
                              ScaleCalculator, RoadGraphBuilder, PathPlanner)

from scheduling.coordinate_transformer import CoordinateTransformer, generate_five_calibration_points
from ui.gps_calibration_dialog import GPSCalibrationDialog


_PLOT_NAME_PATTERN = re.compile(r"^(?:地块|Field|Plot)\s*(\d+)$", re.IGNORECASE)
_CALIBRATION_POINT_LABELS = {
    "左上角": "Top-Left Point",
    "右上角": "Top-Right Point",
    "左下角": "Bottom-Left Point",
    "右下角": "Bottom-Right Point",
    "中心点": "Center Point",
}


def _display_plot_name(name: str, field_id: Optional[int] = None) -> str:
    match = _PLOT_NAME_PATTERN.match((name or "").strip())
    if match:
        return f"Plot {match.group(1)}"
    if name:
        return name
    return f"Plot {field_id}" if field_id is not None else "Plot"

def _display_depot_name(name: str) -> str:
    return "Warehouse" if name in {"仓库", "Warehouse",} else (name or "Warehouse")

def _display_calibration_point_name(name: str) -> str:
    return _CALIBRATION_POINT_LABELS.get(name, name)

class FieldPolygon:
    def __init__(self, field_id: int, name: str, points: List[QPointF], area: float = 0.0):
        self.field_id = field_id
        self.name = name
        self.points = points
        self.area = area
        self.color = QColor(100, 200, 100, 100)
        self.gps_points = []
        self.area_hectares = 0.0

    def to_dict(self) -> Dict:
        return {
            'field_id': self.field_id,
            'name': self.name,
            'points': [(p.x(), p.y()) for p in self.points],
            'area': self.area,
            'color': self.color.name(),
            'gps_points': self.gps_points,
            'area_hectares': self.area_hectares
        }

    @staticmethod
    def from_dict(data: Dict) -> 'FieldPolygon':
        points = [QPointF(x, y) for x, y in data['points']]
        area = data.get('area', 0.0)
        field = FieldPolygon(data['field_id'], data['name'], points, area)
        if 'color' in data:
            field.color = QColor(data['color'])
        field.gps_points = data.get('gps_points', [])
        field.area_hectares = data.get('area_hectares', 0.0)
        return field

class FieldMarkingView(QGraphicsView):
    point_added = pyqtSignal(QPointF)
    polygon_completed = pyqtSignal(list)

    def __init__(self, parent=None, field_marking_widget=None):
        super().__init__(parent)
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)

        self.field_marking_widget = field_marking_widget

        self.setRenderHint(QPainter.Antialiasing)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)

        self.marking_mode = False
        self.current_points = []
        self.temp_lines = []
        self.temp_points = []

        self.warehouse_marking_mode = False

        self.road_marking_mode = False
        self.road_points = []
        self.current_road_segment = []
        self.all_road_points = []
        self.road_temp_lines = []
        self.road_temp_points = []

        self.pixmap_item = None

        self.field_polygons = {}

        self.warehouse_item = None
        self.warehouse_label_item = None
        self.road_line_items = []
        self.road_point_items = []
        self.field_entry_items = {}

    def load_image(self, image_path: str):
        try:
            if not os.path.exists(image_path):
                print(f"[ERROR] 文件不存在: {image_path}")
                return False

            if not os.path.isfile(image_path):
                print(f"[ERROR] 不是文件: {image_path}")
                return False

            file_size = os.path.getsize(image_path)

            if file_size == 0:
                print(f"[ERROR] 文件为空")
                return False

            pixmap = QPixmap()
            if not pixmap.load(image_path):
                print(f"[ERROR] QPixmap加载失败")
                return False

            if pixmap.isNull():
                print(f"[ERROR] 加载的图片为空")
                return False

            self.safe_clear_scene()

            self.pixmap_item = QGraphicsPixmapItem(pixmap)
            self.pixmap_item.setZValue(0)
            self.scene.addItem(self.pixmap_item)

            self.scene.setSceneRect(QRectF(pixmap.rect()))

            self.fitInView(self.pixmap_item, Qt.KeepAspectRatio)

            return True

        except Exception as e:
            print(f"[ERROR] 加载图片异常: {e}")
            traceback.print_exc()
            return False

    def safe_clear_scene(self):
        try:
            self.clear_temp_graphics()

            for field_id in list(self.field_polygons.keys()):
                polygon_item, text_item = self.field_polygons[field_id]
                if polygon_item.scene():
                    self.scene.removeItem(polygon_item)
                if text_item.scene():
                    self.scene.removeItem(text_item)

            self.field_polygons.clear()

            if self.pixmap_item and self.pixmap_item.scene():
                self.scene.removeItem(self.pixmap_item)
            self.pixmap_item = None

            self.scene.clear()

            self.current_points = []
            self.temp_lines = []
            self.temp_points = []

            self.warehouse_item = None
            self.warehouse_label_item = None
            self.road_line_items.clear()
            self.road_point_items.clear()
            self.road_temp_lines.clear()
            self.road_temp_points.clear()

        except Exception as e:
            print(f"[ERROR] 清空场景异常: {e}")
            traceback.print_exc()

    def start_marking(self):
        self.marking_mode = True
        self.current_points = []
        self.clear_temp_graphics()
        self.setDragMode(QGraphicsView.NoDrag)

    def stop_marking(self):
        self.marking_mode = False
        self.clear_temp_graphics()
        self.setDragMode(QGraphicsView.ScrollHandDrag)

    def clear_temp_graphics(self):
        for item in self.temp_lines + self.temp_points:
            self.scene.removeItem(item)
        self.temp_lines = []
        self.temp_points = []

    def mousePressEvent(self, event):
        scene_pos = self.mapToScene(event.pos())

        if not (self.pixmap_item and self.pixmap_item.contains(scene_pos)):
            super().mousePressEvent(event)
            return

        if self.warehouse_marking_mode and event.button() == Qt.LeftButton:
            self.warehouse_completed_signal = scene_pos
            return

        elif self.road_marking_mode and event.button() == Qt.LeftButton:
            snapped_point = self._find_nearby_point(scene_pos, self.all_road_points)
            if snapped_point:
                scene_pos = snapped_point
            else:
                self.all_road_points.append(scene_pos)

            self.current_road_segment.append(scene_pos)

            point_item = self.scene.addEllipse(
                scene_pos.x() - 4, scene_pos.y() - 4, 8, 8,
                QPen(QColor(100, 100, 255), 2), QBrush(QColor(100, 100, 255))
            )
            point_item.setZValue(85)
            self.road_temp_points.append(point_item)

            if len(self.current_road_segment) > 1:
                prev_point = self.current_road_segment[-2]
                line_item = self.scene.addLine(
                    prev_point.x(), prev_point.y(),
                    scene_pos.x(), scene_pos.y(),
                    QPen(QColor(100, 100, 255, 180), 4)
                )
                line_item.setZValue(84)
                self.road_temp_lines.append(line_item)

        elif self.road_marking_mode and event.button() == Qt.RightButton:
            clicked_point = self._find_nearby_point(scene_pos, self.all_road_points)
            if clicked_point:
                if len(self.current_road_segment) >= 2:
                    if self.field_marking_widget and hasattr(self.field_marking_widget, 'road_network'):
                        segment = RoadPolyline(
                            self.current_road_segment.copy(),
                            f"线段{len(self.field_marking_widget.road_network.segments)+1}"
                        )
                        self.field_marking_widget.road_network.add_segment(segment)
                        print(f"[INFO] 保存线段: {len(self.current_road_segment)} 个点")
                    else:
                        print(f"[ERROR] FieldMarkingWidget引用无效，无法保存线段")

                self.current_road_segment = [clicked_point]
                QMessageBox.information(None, "Notice", "Restart a new segment from an existing point")
            else:
                QMessageBox.warning(None, "Notice", "Right-click a marked road point (blue circle).")

        elif self.marking_mode and event.button() == Qt.LeftButton:
            self.current_points.append(scene_pos)

            point_item = self.scene.addEllipse(
                scene_pos.x() - 3, scene_pos.y() - 3, 6, 6,
                QPen(Qt.red, 2), QBrush(Qt.red)
            )
            self.temp_points.append(point_item)

            if len(self.current_points) > 1:
                prev_point = self.current_points[-2]
                line_item = self.scene.addLine(
                    prev_point.x(), prev_point.y(),
                    scene_pos.x(), scene_pos.y(),
                    QPen(Qt.red, 2, Qt.DashLine)
                )
                self.temp_lines.append(line_item)

            self.point_added.emit(scene_pos)

        elif self.marking_mode and event.button() == Qt.RightButton:
            if len(self.current_points) >= 3:
                line_item = self.scene.addLine(
                    self.current_points[-1].x(), self.current_points[-1].y(),
                    self.current_points[0].x(), self.current_points[0].y(),
                    QPen(Qt.red, 2, Qt.DashLine)
                )
                self.temp_lines.append(line_item)

                self.polygon_completed.emit(self.current_points.copy())

                self.clear_temp_graphics()
                self.current_points = []
        else:
            super().mousePressEvent(event)

    def wheelEvent(self, event):
        if event.angleDelta().y() > 0:
            factor = 1.25
        else:
            factor = 0.8

        self.scale(factor, factor)

    def add_field_polygon(self, field: FieldPolygon):
        polygon = QPolygonF(field.points)

        polygon_item = QGraphicsPolygonItem(polygon)
        polygon_item.setPen(QPen(field.color.darker(), 2))
        polygon_item.setBrush(QBrush(field.color))
        self.scene.addItem(polygon_item)

        center = polygon.boundingRect().center()
        text_item = QGraphicsTextItem(_display_plot_name(field.name, field.field_id))
        text_item.setDefaultTextColor(Qt.black)
        text_item.setFont(QFont("微软雅黑", 12, QFont.Bold))
        text_item.setPos(center.x() - text_item.boundingRect().width() / 2,
                        center.y() - text_item.boundingRect().height() / 2)
        self.scene.addItem(text_item)

        self.field_polygons[field.field_id] = (polygon_item, text_item)

    def remove_field_polygon(self, field_id: int):
        if field_id in self.field_polygons:
            polygon_item, text_item = self.field_polygons[field_id]
            self.scene.removeItem(polygon_item)
            self.scene.removeItem(text_item)
            del self.field_polygons[field_id]

    def clear_all_fields(self):
        for field_id in list(self.field_polygons.keys()):
            self.remove_field_polygon(field_id)

    def clear_scene(self):
        self.clear_all_fields()
        if self.pixmap_item:
            self.scene.removeItem(self.pixmap_item)
            self.pixmap_item = None
        self.scene.clear()

        self.warehouse_item = None
        self.warehouse_label_item = None
        self.road_line_items.clear()
        self.road_point_items.clear()
        self.road_temp_lines.clear()
        self.road_temp_points.clear()

    def highlight_field(self, field_id: int, highlight: bool = True):
        if field_id in self.field_polygons:
            polygon_item, text_item = self.field_polygons[field_id]
            if highlight:
                polygon_item.setPen(QPen(Qt.yellow, 4))
            else:
                polygon_item.setPen(QPen(polygon_item.brush().color().darker(), 2))

    def draw_warehouse(self, warehouse: WarehousePoint):
        if self.warehouse_item:
            self.scene.removeItem(self.warehouse_item)
        if self.warehouse_label_item:
            self.scene.removeItem(self.warehouse_label_item)

        circle = QGraphicsEllipseItem(
            warehouse.point.x() - 15, warehouse.point.y() - 15, 30, 30
        )
        circle.setPen(QPen(QColor(255, 50, 50), 3))
        circle.setBrush(QBrush(QColor(255, 100, 100, 150)))
        circle.setZValue(90)
        self.scene.addItem(circle)
        self.warehouse_item = circle

        label = QGraphicsTextItem(_display_depot_name(warehouse.name))
        label.setDefaultTextColor(Qt.black)
        label.setFont(QFont("微软雅黑", 10, QFont.Bold))
        label.setPos(warehouse.point.x() - 20, warehouse.point.y() + 20)
        label.setZValue(91)
        self.scene.addItem(label)
        self.warehouse_label_item = label

    def draw_road(self, road: RoadPolyline):
        self.clear_road_graphics()

        if len(road.points) < 2:
            return

        path = QPainterPath()
        path.moveTo(road.points[0])
        for point in road.points[1:]:
            path.lineTo(point)

        road_item = QGraphicsPathItem(path)
        road_item.setPen(QPen(road.color, road.width))
        road_item.setZValue(85)
        self.scene.addItem(road_item)

        self.road_line_items.append(road_item)

        for point in road.points:
            point_item = self.scene.addEllipse(
                point.x() - 4, point.y() - 4, 8, 8,
                QPen(road.color.darker(), 2),
                QBrush(road.color)
            )
            point_item.setZValue(86)
            self.road_point_items.append(point_item)

    def draw_field_entry_markers(self, entry_points: Dict[int, QPointF]):
        for item in self.field_entry_items.values():
            self.scene.removeItem(item)
        self.field_entry_items.clear()

        for field_id, entry_point in entry_points.items():
            marker = self.scene.addEllipse(
                entry_point.x() - 5, entry_point.y() - 5, 10, 10,
                QPen(QColor(50, 255, 50), 2),
                QBrush(QColor(100, 255, 100, 150))
            )
            marker.setZValue(87)
            self.field_entry_items[field_id] = marker

    def clear_road_graphics(self):
        if hasattr(self, 'road_line_items'):
            for item in self.road_line_items:
                if item and item.scene():
                    self.scene.removeItem(item)
            self.road_line_items.clear()

        if hasattr(self, 'road_point_items'):
            for item in self.road_point_items:
                if item and item.scene():
                    self.scene.removeItem(item)
            self.road_point_items.clear()

        for item in self.road_temp_lines + self.road_temp_points:
            if item and item.scene():
                self.scene.removeItem(item)
        self.road_temp_lines.clear()
        self.road_temp_points.clear()
        self.road_points.clear()

    def clear_warehouse_graphics(self):
        if self.warehouse_item:
            self.scene.removeItem(self.warehouse_item)
            self.warehouse_item = None
        if self.warehouse_label_item:
            self.scene.removeItem(self.warehouse_label_item)
            self.warehouse_label_item = None

    def _find_nearby_point(self, target: QPointF, points: List[QPointF], threshold: float = 10.0) -> Optional[QPointF]:
        import math
        for p in points:
            dx = p.x() - target.x()
            dy = p.y() - target.y()
            if math.sqrt(dx * dx + dy * dy) < threshold:
                return p
        return None

class FieldMarkingWidget(QWidget):
    fields_changed = pyqtSignal()

    def __init__(self, parent=None, main_window=None):
        super().__init__(parent)
        self.fields = {}
        self.next_field_id = 1
        self.current_image_path = None
        self.main_window = main_window

        self.warehouse = None
        self.road_network = None
        self.current_road_segment = []
        self.all_road_points = []
        self.scale_config = None
        self.road_graph = None
        self.path_planner = None
        self.field_entry_manager = None

        self.coordinate_transformer = CoordinateTransformer()
        self.calibration_points = []
        self.calibration_point_items = []

        self.init_ui()

    def init_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        left_layout = QVBoxLayout()

        marking_group = QGroupBox("Mark Plots")
        marking_layout = QVBoxLayout(marking_group)

        toolbar = QHBoxLayout()

        self.load_image_btn = QPushButton("Load Image")
        self.load_image_btn.clicked.connect(self.load_image)

        self.start_marking_btn = QPushButton("Start Marking")
        self.start_marking_btn.clicked.connect(self.start_marking)
        self.start_marking_btn.setEnabled(False)

        self.cancel_marking_btn = QPushButton("Cancel Marking")
        self.cancel_marking_btn.clicked.connect(self.cancel_marking)
        self.cancel_marking_btn.setEnabled(False)

        self.save_fields_btn = QPushButton("Save Plots")
        self.save_fields_btn.clicked.connect(self.save_fields)

        self.load_fields_btn = QPushButton("Load Plots")
        self.load_fields_btn.clicked.connect(self.load_fields)

        self.delete_image_btn = QPushButton("Delete Image")
        self.delete_image_btn.clicked.connect(self.delete_image)

        self.mark_warehouse_btn = QPushButton("Mark Warehouse")
        self.mark_warehouse_btn.clicked.connect(self.start_warehouse_marking)
        self.mark_warehouse_btn.setEnabled(False)

        self.mark_road_btn = QPushButton("Mark Roads")
        self.mark_road_btn.clicked.connect(self.start_road_marking)
        self.mark_road_btn.setEnabled(False)

        self.finish_road_btn = QPushButton("Finish Roads")
        self.finish_road_btn.clicked.connect(self.finish_road_marking)
        self.finish_road_btn.setEnabled(False)

        self.generate_graph_btn = QPushButton("Generate Route Graph")
        self.generate_graph_btn.clicked.connect(self.generate_road_graph)
        self.generate_graph_btn.setEnabled(False)

        self.toggle_road_btn = QPushButton("Show/Hide Roads")
        self.toggle_road_btn.clicked.connect(self.toggle_road_visibility)
        self.toggle_road_btn.setEnabled(False)

        self.gps_calibration_btn = QPushButton("GPS Calibration")
        self.gps_calibration_btn.clicked.connect(self.start_gps_calibration)
        self.gps_calibration_btn.setEnabled(False)

        toolbar.addWidget(self.load_image_btn)
        toolbar.addWidget(self.start_marking_btn)
        toolbar.addWidget(self.cancel_marking_btn)
        toolbar.addWidget(self.save_fields_btn)
        toolbar.addWidget(self.load_fields_btn)
        toolbar.addWidget(self.delete_image_btn)
        toolbar.addWidget(self.gps_calibration_btn)
        toolbar.addStretch()

        toolbar2 = QHBoxLayout()
        toolbar2.addWidget(self.mark_warehouse_btn)
        toolbar2.addWidget(self.mark_road_btn)
        toolbar2.addWidget(self.finish_road_btn)
        toolbar2.addWidget(self.generate_graph_btn)
        toolbar2.addWidget(self.toggle_road_btn)
        toolbar2.addStretch()

        marking_layout.addLayout(toolbar)
        marking_layout.addLayout(toolbar2)

        self.view = FieldMarkingView(field_marking_widget=self)
        self.view.polygon_completed.connect(self.on_polygon_completed)
        marking_layout.addWidget(self.view)

        self.hint_label = QLabel("")
        self.hint_label.setHidden(True)
        self.hint_label.setMaximumSize(0, 0)

        left_layout.addWidget(marking_group)
        layout.addLayout(left_layout, 3)

        right_layout = QVBoxLayout()

        fields_group = QGroupBox("Marked Plots")
        fields_layout = QVBoxLayout(fields_group)

        self.field_table = QTableWidget()
        self.field_table.setColumnCount(2)
        self.field_table.setHorizontalHeaderLabels(["Plot Name", "Plot Area(mu)"])

        self.field_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.field_table.setSelectionMode(QTableWidget.SingleSelection)
        self.field_table.setEditTriggers(QTableWidget.DoubleClicked | QTableWidget.EditKeyPressed)
        self.field_table.horizontalHeader().setStretchLastSection(True)
        self.field_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.field_table.setColumnWidth(1, 100)
        self.field_table.setAlternatingRowColors(True)

        self.field_table.cellClicked.connect(self.on_field_table_clicked)
        self.field_table.cellChanged.connect(self.on_field_cell_changed)
        self.field_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.field_table.customContextMenuRequested.connect(self.show_context_menu)

        fields_layout.addWidget(self.field_table)

        config_buttons_layout = QHBoxLayout()

        self.save_config_btn = QPushButton("Save to Config File")
        self.save_config_btn.clicked.connect(self.on_save_config_clicked)

        self.refresh_config_btn = QPushButton("Refresh Config")
        self.refresh_config_btn.clicked.connect(self.on_refresh_config_clicked)

        config_buttons_layout.addWidget(self.save_config_btn)
        config_buttons_layout.addWidget(self.refresh_config_btn)
        config_buttons_layout.addStretch()

        fields_layout.addLayout(config_buttons_layout)

        right_layout.addWidget(fields_group)

        scale_group = QGroupBox("Scale Information")
        scale_layout = QFormLayout(scale_group)
        self.pixel_per_meter_label = QLabel("Not calculated")
        self.reference_field_label = QLabel("Not set")
        scale_layout.addRow("Pixels/m:", self.pixel_per_meter_label)
        scale_layout.addRow("Source:", self.reference_field_label)
        right_layout.addWidget(scale_group)

        road_group = QGroupBox("Road Information")
        road_layout = QFormLayout(road_group)
        self.road_length_label = QLabel("0 m")
        self.road_segments_label = QLabel("0 segments")
        road_layout.addRow("Total Length:", self.road_length_label)
        road_layout.addRow("Segments:", self.road_segments_label)
        right_layout.addWidget(road_group)

        layout.addLayout(right_layout, 1)

    def load_image(self):
        try:
            initial_dir = os.path.dirname(os.path.abspath(__file__))
            initial_dir = os.path.dirname(initial_dir)

            file_path, _ = QFileDialog.getOpenFileName(
                self, "Select Plot Image", initial_dir,
                "Image Files (*.png *.jpg *.jpeg *.bmp);;All Files (*.*)"
            )

            if not file_path:
                return

            if not os.path.exists(file_path):
                QMessageBox.warning(self, "Error", f"File does not exist:\n{file_path}")
                return

            ext = os.path.splitext(file_path)[1].lower()
            if ext not in ['.png', '.jpg', '.jpeg', '.bmp']:
                QMessageBox.warning(self, "Error", f"Unsupported image format: {ext}")
                return

            if self.view.load_image(file_path):
                self.current_image_path = file_path

                self.hint_label.setText("Image loaded successfully. Please perform GPS calibration first.")

                pixmap = self.view.pixmap_item.pixmap()
                image_width = pixmap.width()
                image_height = pixmap.height()
                self.calibration_points = generate_five_calibration_points(image_width, image_height)

                self._draw_calibration_points()

                self.gps_calibration_btn.setEnabled(True)
            else:
                QMessageBox.warning(self, "Error", "Unable to load image. Check console output.")
                print("[ERROR] 图片加载失败")

        except Exception as e:
            error_msg = f"加载图片时发生错误:\n{str(e)}"
            print(f"[ERROR] {error_msg}")
            traceback.print_exc()
            QMessageBox.critical(self, "Error", error_msg)

    def start_marking(self):
        if not self.coordinate_transformer.is_calibrated:
            QMessageBox.warning(self, "Error", "Complete GPS calibration before marking fields.")
            return

        self.view.start_marking()
        self.start_marking_btn.setEnabled(False)
        self.cancel_marking_btn.setEnabled(True)
        self.hint_label.setText("Left-click to mark field vertices; right-click to finish the polygon")

    def cancel_marking(self):
        self.view.stop_marking()
        self.start_marking_btn.setEnabled(True)
        self.cancel_marking_btn.setEnabled(False)
        self.hint_label.setText("Marking canceled")

    def refresh_field_table(self):
        self.field_table.blockSignals(True)

        self.field_table.setRowCount(0)

        sorted_fields = sorted(self.fields.items(), key=lambda x: x[0])

        for field_id, field in sorted_fields:
            row = self.field_table.rowCount()
            self.field_table.insertRow(row)

            name_item = QTableWidgetItem(_display_plot_name(field.name, field_id))
            name_item.setData(Qt.UserRole, field_id)
            self.field_table.setItem(row, 0, name_item)

            area_item = QTableWidgetItem(f"{field.area:.2f}")
            area_item.setData(Qt.UserRole, field_id)
            self.field_table.setItem(row, 1, area_item)

        self.field_table.blockSignals(False)

    def on_field_table_clicked(self, row, column):
        item = self.field_table.item(row, 0)
        if item:
            field_id = item.data(Qt.UserRole)
            if field_id in self.fields:
                for fid in self.fields:
                    self.view.highlight_field(fid, fid == field_id)

    def on_field_cell_changed(self, row, column):
        item = self.field_table.item(row, column)
        if not item:
            return

        field_id = item.data(Qt.UserRole)
        if field_id not in self.fields:
            return

        field = self.fields[field_id]

        try:
            if column == 0:
                new_name = item.text().strip()
                if new_name and new_name != _display_plot_name(field.name, field_id):
                    field.name = new_name

                    self.view.remove_field_polygon(field_id)
                    self.view.add_field_polygon(field)
                    self.fields_changed.emit()

                    self.auto_save_config()

            elif column == 1:
                try:
                    new_area = float(item.text())
                    if new_area > 0 and new_area != field.area:
                        field.area = new_area
                        self.fields_changed.emit()

                        self.auto_save_config()
                except ValueError:
                    item.setText(f"{field.area}")

        except Exception as e:
            print(f"[ERROR] 更新地块信息失败: {e}")

    def show_context_menu(self, position):
        item = self.field_table.itemAt(position)
        if not item:
            return

        row = self.field_table.row(item)
        field_id = item.data(Qt.UserRole)

        if field_id not in self.fields:
            return

        menu = QMenu(self)

        rename_action = QAction("Rename", self)
        rename_action.triggered.connect(lambda: self.rename_field_from_table(field_id))
        menu.addAction(rename_action)

        delete_action = QAction("Delete", self)
        delete_action.triggered.connect(lambda: self.delete_field_from_table(field_id))
        menu.addAction(delete_action)

        menu.exec_(self.field_table.mapToGlobal(position))

    def rename_field_from_table(self, field_id):
        if field_id not in self.fields:
            return

        field = self.fields[field_id]

        new_name, ok = QInputDialog.getText(
            self, "Rename Plot",
            "Enter a new name:",
            text=_display_plot_name(field.name, field_id)
        )

        if ok and new_name and new_name != field.name:
            field.name = new_name

            self.refresh_field_table()

            self.view.remove_field_polygon(field_id)
            self.view.add_field_polygon(field)

            self.fields_changed.emit()

    def delete_field_from_table(self, field_id):
        if field_id not in self.fields:
            return

        reply = QMessageBox.question(
            self, "Confirm Deletion",
            "Delete the selected field?",
            QMessageBox.Yes | QMessageBox.No
        )

        if reply == QMessageBox.Yes:
            del self.fields[field_id]
            self.view.remove_field_polygon(field_id)

            self.refresh_field_table()

            self.fields_changed.emit()

            self.auto_save_config()

    def on_polygon_completed(self, points: List[QPointF]):
        name, ok = QInputDialog.getText(
            self, "Plot Name",
            "Enter plot name:",
            text=f"Plot {self.next_field_id}"
        )

        if ok and name:
            if self.coordinate_transformer.is_calibrated:
                gps_points = []
                for point in points:
                    lon, lat = self.coordinate_transformer.pixel_to_gps(point.x(), point.y())
                    gps_points.append((lon, lat))

                area = self.coordinate_transformer.calculate_area_mu(gps_points)

                field = FieldPolygon(self.next_field_id, name, points, area)
                field.gps_points = gps_points
                field.area_hectares = area / 15.0

                self.fields[self.next_field_id] = field
                self.next_field_id += 1

                self.view.add_field_polygon(field)

                self.refresh_field_table()

                self.fields_changed.emit()

                self.auto_save_config()
            else:
                area, ok2 = QInputDialog.getDouble(
                    self, "Plot Area",
                    f"Enter area for {_display_plot_name(name)} (mu):",
                    value=20.0, min=0.1, max=1000.0, decimals=1
                )

                if ok2 and area > 0:
                    field = FieldPolygon(self.next_field_id, name, points, area)
                    self.fields[self.next_field_id] = field
                    self.next_field_id += 1

                    self.view.add_field_polygon(field)

                    self.refresh_field_table()

                    self.fields_changed.emit()

                    self.auto_save_config()

        self.view.start_marking()

    def clear_all_fields(self):
        if not self.fields:
            return

        reply = QMessageBox.question(
            self, "Confirm Clear",
            "Clear all fields?",
            QMessageBox.Yes | QMessageBox.No
        )

        if reply == QMessageBox.Yes:
            self.fields.clear()
            self.view.clear_all_fields()
            self.refresh_field_table()
            self.next_field_id = 1

            self.fields_changed.emit()

            self.auto_save_config()

    def save_fields(self):
        if not self.fields:
            QMessageBox.warning(self, "Notice", "No fields to save")
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self, "Save Plot Data", "",
            "JSONFile (*.json)"
        )

        if file_path:
            data = {
                'image_path': self.current_image_path,
                'fields': [field.to_dict() for field in self.fields.values()],
                'gps_calibration': self.coordinate_transformer.to_dict() if self.coordinate_transformer.is_calibrated else None
            }

            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            QMessageBox.information(self, "Success", "Plot data saved")

    def load_fields(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Load Plot Data", "",
            "JSONFile (*.json)"
        )

        if file_path:
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)

                if 'image_path' in data and data['image_path']:
                    if self.view.load_image(data['image_path']):
                        self.current_image_path = data['image_path']
                        self.start_marking_btn.setEnabled(True)

                        pixmap = self.view.pixmap_item.pixmap()
                        image_width = pixmap.width()
                        image_height = pixmap.height()
                        self.calibration_points = generate_five_calibration_points(image_width, image_height)

                        self.gps_calibration_btn.setEnabled(True)

                if 'gps_calibration' in data and data['gps_calibration']:
                    self.coordinate_transformer.from_dict(data['gps_calibration'])
                    if self.coordinate_transformer.is_calibrated:
                        self.calibration_points = self.coordinate_transformer.calibration_points

                        self._draw_calibration_points()

                        scale_info = self.coordinate_transformer.scale_info
                        self.pixel_per_meter_label.setText(
                            f"{scale_info['pixels_per_meter']:.4f} (pixels per meter {scale_info['meters_per_pixel']:.4f} pixels)"
                        )

                self.fields.clear()
                self.view.clear_all_fields()

                for field_data in data.get('fields', []):
                    field = FieldPolygon.from_dict(field_data)
                    self.fields[field.field_id] = field
                    self.view.add_field_polygon(field)

                    if field.field_id >= self.next_field_id:
                        self.next_field_id = field.field_id + 1

                self.refresh_field_table()

                self.fields_changed.emit()

                self.auto_save_config()

                QMessageBox.information(self, "Success", "Plot data loaded")

            except Exception as e:
                QMessageBox.critical(self, "Error", f"Load Failed:\n{str(e)}")
                traceback.print_exc()

    def get_fields(self) -> Dict[int, FieldPolygon]:
        return self.fields.copy()

    def set_field_color(self, field_id: int, color: QColor):
        if field_id in self.fields:
            field = self.fields[field_id]
            field.color = color
            self.view.remove_field_polygon(field_id)
            self.view.add_field_polygon(field)

    def on_save_config_clicked(self):
        if self.main_window and hasattr(self.main_window, 'save_field_config_to_file'):
            self.main_window.save_field_config_to_file()

    def on_refresh_config_clicked(self):
        if self.main_window and hasattr(self.main_window, 'refresh_field_config'):
            self.main_window.refresh_field_config()

    def delete_image(self):
        if not self.current_image_path and not self.fields:
            QMessageBox.information(self, "Notice", "No image or field needs deletion")
            return

        reply = QMessageBox.question(
            self, "Confirm Deletion",
            "Delete the current image and all marking data?\nThis operation cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )

        if reply != QMessageBox.Yes:
            return

        try:
            self.fields.clear()
            self.next_field_id = 1
            self.current_image_path = None

            self.view.clear_scene()

            self.refresh_field_table()

            self.start_marking_btn.setEnabled(False)
            self.cancel_marking_btn.setEnabled(False)
            self.save_fields_btn.setEnabled(False)

            self.coordinate_transformer = CoordinateTransformer()
            self.calibration_points = []

            self.calibration_point_items.clear()

            self.gps_calibration_btn.setEnabled(False)

            self.fields_changed.emit()

            self.auto_save_config()

            QMessageBox.information(self, "Success", "Image and all marking data deleted")

        except Exception as e:
            error_msg = f"删除图片时发生错误:\n{str(e)}"
            print(f"[ERROR] {error_msg}")
            traceback.print_exc()
            QMessageBox.critical(self, "Error", error_msg)

    def _get_relative_path(self, absolute_path: str) -> str:
        if not absolute_path:
            return ""

        try:
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

            rel_path = os.path.relpath(absolute_path, project_root)
            return rel_path
        except Exception as e:
            print(f"[WARNING] 无法转换为相对路径: {e}")
            return absolute_path

    def _get_absolute_path(self, relative_path: str) -> str:
        if not relative_path:
            return ""

        try:
            relative_path = relative_path.replace('\\', os.sep).replace('/', os.sep)

            if os.path.isabs(relative_path):
                return relative_path

            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

            abs_path = os.path.abspath(os.path.join(project_root, relative_path))
            return abs_path
        except Exception as e:
            print(f"[WARNING] 无法转换为绝对路径: {e}")
            traceback.print_exc()
            return relative_path

    def auto_save_config(self):
        try:
            config_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scheduling", "field_marking_config.json")

            data = {
                'image_path': self._get_relative_path(self.current_image_path) if self.current_image_path else "",
                'fields': [field.to_dict() for field in self.fields.values()]
            }

            if self.warehouse:
                data['warehouse'] = self.warehouse.to_dict()

            if self.road_network:
                data['road_network'] = self.road_network.to_dict()

            if self.scale_config:
                data['scale_config'] = self.scale_config

            if self.coordinate_transformer.is_calibrated:
                data['gps_calibration'] = self.coordinate_transformer.to_dict()

            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            print(f"[INFO] 地块配置已自动保存到: {config_path}")

        except Exception as e:
            print(f"[ERROR] 自动保存配置失败: {e}")
            traceback.print_exc()

    def auto_load_config(self, silent=False):
        try:
            config_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scheduling", "field_marking_config.json")

            if not os.path.exists(config_path):
                print("[INFO] 未找到地块配置文件，跳过自动加载")
                return

            with open(config_path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            image_path = data.get('image_path', '')

            if image_path:
                abs_image_path = self._get_absolute_path(image_path)

                if not os.path.exists(abs_image_path):
                    if silent:
                        print(f"[INFO] 图片文件未找到（静默模式）: {abs_image_path}，跳过自动加载")
                        return
                    else:
                        reply = QMessageBox.question(
                            self, "Image File Not Found",
                            f"The previously used image file was not found:\n{abs_image_path}\n\nChoose the image file again?",
                            QMessageBox.Yes | QMessageBox.No,
                            QMessageBox.Yes
                        )

                        if reply == QMessageBox.Yes:
                            file_path, _ = QFileDialog.getOpenFileName(
                                self, "Select Plot Image", "",
                                "Image Files (*.png *.jpg *.jpeg *.bmp)"
                            )
                            if file_path:
                                abs_image_path = file_path
                            else:
                                print("[INFO] 用户取消选择图片，跳过加载地块配置")
                                return
                        else:
                            print("[INFO] 用户选择不重新加载图片，跳过加载地块配置")
                            return

                if not self.view.load_image(abs_image_path):
                    print("[ERROR] 加载图片失败，跳过加载地块配置")
                    return

                self.current_image_path = abs_image_path

                pixmap = self.view.pixmap_item.pixmap()
                image_width = pixmap.width()
                image_height = pixmap.height()
                self.calibration_points = generate_five_calibration_points(image_width, image_height)

                self.gps_calibration_btn.setEnabled(True)

            if 'gps_calibration' in data and data['gps_calibration']:
                try:
                    self.coordinate_transformer.from_dict(data['gps_calibration'])
                    if self.coordinate_transformer.is_calibrated:
                        self.calibration_points = self.coordinate_transformer.calibration_points

                        self._draw_calibration_points()

                        scale_info = self.coordinate_transformer.scale_info
                        self.pixel_per_meter_label.setText(
                            f"{scale_info['pixels_per_meter']:.4f} (pixels per meter {scale_info['meters_per_pixel']:.4f} pixels)"
                        )

                        self.start_marking_btn.setEnabled(True)
                        print(f"[INFO] 成功加载GPS标定信息，已启用地块标定按钮")
                except Exception as e:
                    print(f"[ERROR] 加载GPS标定信息失败: {e}")
                    traceback.print_exc()
            else:
                print("[INFO] 配置中无GPS标定信息，地块标定按钮保持禁用状态")

            if 'scale_config' in data:
                self.scale_config = data['scale_config']
                self.update_scale_info_display()
                print(f"[INFO] 成功加载比例尺: {self.scale_config['pixels_per_meter']:.2f} 像素/米")
            else:
                print("[INFO] 配置中无比例尺信息")

            fields_data = data.get('fields', [])
            if fields_data:
                self.fields.clear()
                self.view.clear_all_fields()

                max_field_id = 0
                for field_data in fields_data:
                    field = FieldPolygon.from_dict(field_data)
                    self.fields[field.field_id] = field
                    self.view.add_field_polygon(field)
                    max_field_id = max(max_field_id, field.field_id)

                self.next_field_id = max_field_id + 1

                self.refresh_field_table()

                self.fields_changed.emit()

                print(f"[INFO] 成功加载 {len(fields_data)} 个地块")

                if not self.scale_config:
                    print("[INFO] 没有比例尺配置，尝试从地块自动计算...")
                    self.calculate_scale_from_first_field()

            if 'warehouse' in data:
                self.warehouse = WarehousePoint.from_dict(data['warehouse'])
                self.view.draw_warehouse(self.warehouse)
                self.mark_road_btn.setEnabled(True)
                self.mark_warehouse_btn.setText("Remark Warehouse")
                self.mark_warehouse_btn.setEnabled(True)
                print(f"[INFO] 成功加载仓库: {self.warehouse.name}")
            else:
                print("[INFO] 配置中无仓库信息")
                if self.current_image_path:
                    self.mark_warehouse_btn.setEnabled(True)

            if 'road_network' in data:
                self.road_network = RoadNetwork.from_dict(data['road_network'])
                self.draw_road_network(self.road_network)
                self.mark_road_btn.setText("Remark Roads")
                self.mark_road_btn.setEnabled(True)
                self.toggle_road_btn.setEnabled(True)
                self.update_road_info_display()
                print(f"[INFO] 成功加载道路网络: {len(self.road_network.segments)} 个线段")
            elif 'road' in data:
                self.road_network = RoadNetwork()
                old_road = RoadPolyline.from_dict(data['road'])
                self.road_network.add_segment(old_road)
                self.draw_road_network(self.road_network)
                self.mark_road_btn.setText("Remark Roads")
                self.mark_road_btn.setEnabled(True)
                self.toggle_road_btn.setEnabled(True)
                self.update_road_info_display()
                print(f"[INFO] 已将旧格式道路转换为道路网络: {len(old_road.points)} 个点")
            else:
                print("[INFO] 配置中无道路信息")

            if self.calibration_points and not self.coordinate_transformer.is_calibrated:
                print("[INFO] 检测到GPS坐标已输入，尝试自动标定...")
                gps_calibrated = self._silent_gps_calibration()
                if gps_calibrated:
                    print("[INFO] GPS自动标定成功")
                else:
                    print("[INFO] GPS自动标定未执行或失败")

            if self.warehouse and self.road_network and self.road_network.segments and self.fields:
                self.generate_graph_btn.setEnabled(True)
                print("[INFO] 可以生成路径图")

                print("[INFO] 自动生成路径图...")
                try:
                    self.generate_road_graph(silent=True)
                    print("[INFO] 路径图自动生成成功")
                except Exception as e:
                    print(f"[WARNING] 自动生成路径图失败: {e}")
                    traceback.print_exc()

        except Exception as e:
            print(f"[ERROR] 自动加载配置失败: {e}")
            traceback.print_exc()

    def start_warehouse_marking(self):
        if not self.coordinate_transformer.is_calibrated:
            QMessageBox.warning(self, "Error", "Complete GPS calibration before marking the warehouse.")
            return

        if hasattr(self, 'warehouse_check_timer') and self.warehouse_check_timer:
            self.warehouse_check_timer.stop()
            self.warehouse_check_timer.deleteLater()
            del self.warehouse_check_timer

        self.view.warehouse_marking_mode = True
        self.view.setDragMode(QGraphicsView.NoDrag)
        self.mark_warehouse_btn.setEnabled(False)
        QMessageBox.information(self, "Notice", "Left-click on the map to mark the warehouse location.")

        from PyQt5.QtCore import QTimer
        timer = QTimer(self)
        timer.timeout.connect(lambda: self.check_warehouse_completed())
        timer.start(100)
        self.warehouse_check_timer = timer

    def check_warehouse_completed(self):
        if hasattr(self.view, 'warehouse_completed_signal'):
            point = self.view.warehouse_completed_signal
            del self.view.warehouse_completed_signal

            if hasattr(self, 'warehouse_check_timer'):
                self.warehouse_check_timer.stop()
                del self.warehouse_check_timer

            self.warehouse = WarehousePoint(point, "Warehouse")

            self.view.draw_warehouse(self.warehouse)

            self.view.warehouse_marking_mode = False
            self.view.setDragMode(QGraphicsView.ScrollHandDrag)

            self.mark_road_btn.setEnabled(True)
            self.mark_warehouse_btn.setText("Remark Warehouse")
            self.mark_warehouse_btn.setEnabled(True)

            self.auto_save_config()

            QMessageBox.information(self, "Done", "Warehouse marking completed")

    def start_road_marking(self):
        if not self.coordinate_transformer.is_calibrated:
            QMessageBox.warning(self, "Error", "Complete GPS calibration before marking roads.")
            return

        if not self.warehouse:
            QMessageBox.warning(self, "Error", "Mark the warehouse first")
            return

        if self.road_network and len(self.road_network.segments) > 0:
            reply = QMessageBox.question(
                self, "Confirm",
                "Remarking roads will clear existing road data. Continue?",
                QMessageBox.Yes | QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                return

        self.road_network = RoadNetwork()
        self.all_road_points = []
        self.current_road_segment = []

        self.view.clear_road_graphics()

        self.view.current_road_segment = []
        self.view.all_road_points = []

        self.view.road_marking_mode = True
        self.view.setDragMode(QGraphicsView.NoDrag)

        start_point = self.warehouse.point
        self.current_road_segment.append(start_point)
        self.all_road_points.append(start_point)
        self.view.current_road_segment.append(start_point)
        self.view.all_road_points.append(start_point)

        point_item = self.view.scene.addEllipse(
            start_point.x() - 4, start_point.y() - 4, 8, 8,
            QPen(QColor(100, 100, 255), 2), QBrush(QColor(100, 100, 255))
        )
        point_item.setZValue(85)
        self.view.road_temp_points.append(point_item)

        self.mark_road_btn.setEnabled(False)
        self.finish_road_btn.setEnabled(True)
        self.mark_warehouse_btn.setEnabled(False)

        QMessageBox.information(self, "Notice",
                               "Road marking has started.\n"
                               "Left-click: add a road waypoint.\n"
                               "Right-click an existing point: restart a new segment from that point.\n"
                               "After finishing, click'Finish Roads'button")

    def finish_road_marking(self):
        if len(self.view.current_road_segment) >= 2:
            segment = RoadPolyline(
                self.view.current_road_segment.copy(),
                f"线段{len(self.road_network.segments)+1}"
            )
            self.road_network.add_segment(segment)
            print(f"[INFO] 保存最后一个线段: {len(self.view.current_road_segment)} 个点")

        if len(self.road_network.segments) == 0:
            QMessageBox.warning(self, "Error", "At least one road segment is required")
            return

        self.view.road_marking_mode = False

        for item in self.view.road_temp_lines + self.view.road_temp_points:
            self.view.scene.removeItem(item)
        self.view.road_temp_lines.clear()
        self.view.road_temp_points.clear()

        self.draw_road_network(self.road_network)

        self.view.setDragMode(QGraphicsView.ScrollHandDrag)

        self.finish_road_btn.setEnabled(False)
        self.mark_road_btn.setText("Remark Roads")
        self.mark_road_btn.setEnabled(True)
        self.mark_warehouse_btn.setEnabled(True)
        self.generate_graph_btn.setEnabled(True)
        self.toggle_road_btn.setEnabled(True)

        self.update_road_info_display()

        self.auto_save_config()

        QMessageBox.information(self, "Done",
                               f"Road marking completed.\n"
                               f"Road Segments: {len(self.road_network.segments)}\n"
                               f"Road Nodes: {len(self.all_road_points)}\n"
                               f"Click'Generate Route Graph'buttonto plan routes")

    def generate_road_graph(self, silent=False):
        if not self.warehouse:
            QMessageBox.warning(self, "Error", "Mark the warehouse first")
            return

        if not self.road_network or len(self.road_network.segments) == 0:
            QMessageBox.warning(self, "Error", "Mark roads first")
            return

        if not self.fields:
            QMessageBox.warning(self, "Error", "Mark fields first")
            return

        try:
            if not self.scale_config:
                self.calculate_scale_from_first_field()

            if not self.scale_config:
                QMessageBox.warning(self, "Error", "Unable to calculate scale. Ensure field area is set correctly.")
                return

            pixels_per_meter = self.scale_config['pixels_per_meter']

            builder = RoadGraphBuilder(
                self.warehouse,
                self.road_network,
                self.fields,
                pixels_per_meter
            )

            self.road_graph = builder.build_graph()

            self.path_planner = PathPlanner(self.road_graph, pixels_per_meter)
            self.path_planner.precompute_all_paths()

            from scheduling.road_planning import FieldEntryManager
            self.field_entry_manager = FieldEntryManager(
                self.road_graph,
                self.road_network,
                self.fields,
                pixels_per_meter,
                self.path_planner
            )
            print("[INFO] 地块入口管理器已初始化")


            self.auto_save_config()

            if self.main_window and hasattr(self.main_window, 'load_road_planning_data'):
                self.main_window.load_road_planning_data()
                print("[INFO] 已通知主窗口加载道路规划数据")

            cache_stats = self.path_planner.get_cache_stats()

            print(f"[INFO] 路径图生成完成！")
            print(f"[INFO] 节点数: {len(self.road_graph.nodes)}")
            print(f"[INFO] 边数: {len(self.road_graph.edges)//2}")
            print(f"[INFO] 预计算路径数: {cache_stats['cache_size']}")

            if not silent:
                QMessageBox.information(self, "Done",
                                       f"Route graph generated.\n\n"
                                       f"Nodes: {len(self.road_graph.nodes)}\n"
                                       f"Edges: {len(self.road_graph.edges)//2}\n"
                                       f"Precomputed Paths: {cache_stats['cache_size']}\n\n"
                                       f"Plot entry points will be calculated dynamically from machine positions.")

        except Exception as e:
            error_msg = f"生成路径图失败:\n{str(e)}"
            print(f"[ERROR] {error_msg}")
            traceback.print_exc()
            QMessageBox.critical(self, "Error", error_msg)

    def calculate_scale_from_first_field(self):
        if not self.fields:
            return

        try:
            if self.coordinate_transformer.is_calibrated and self.coordinate_transformer.scale_info:
                pixels_per_meter = self.coordinate_transformer.scale_info['pixels_per_meter']

                self.scale_config = {
                    'source': 'gps',
                    'pixels_per_meter': pixels_per_meter,
                    'reference_field_id': None
                }

                self.update_scale_info_display()

                print(f"[INFO] 使用GPS标定比例尺: {pixels_per_meter:.2f} 像素/米")
                return

            first_field_id = sorted(self.fields.keys())[0]
            first_field = self.fields[first_field_id]

            if first_field.area <= 0:
                print(f"[WARNING] 首个地块面积无效: {first_field.area}")
                return

            pixel_area = ScaleCalculator.calculate_pixel_area(first_field.points)

            pixels_per_meter = ScaleCalculator.calculate_scale(pixel_area, first_field.area)

            self.scale_config = {
                'source': 'field_area',
                'reference_field_id': first_field_id,
                'pixel_area': pixel_area,
                'actual_area_mu': first_field.area,
                'pixels_per_meter': pixels_per_meter
            }

            self.update_scale_info_display()

            print(f"[INFO] 基于地块面积计算比例尺: {pixels_per_meter:.2f} 像素/米")

        except Exception as e:
            print(f"[ERROR] 计算比例尺失败: {e}")
            traceback.print_exc()

    def update_scale_info_display(self):
        if self.scale_config:
            pixels_per_meter = self.scale_config['pixels_per_meter']
            source = self.scale_config.get('source', 'field_area')

            self.pixel_per_meter_label.setText(f"{pixels_per_meter:.2f}")

            if source == 'gps':
                self.reference_field_label.setText("Based on GPS calibration")
            else:
                ref_field_id = self.scale_config.get('reference_field_id')
                if ref_field_id is not None:
                    ref_field = self.fields.get(ref_field_id)
                    ref_field_name = _display_plot_name(ref_field.name, ref_field_id) if ref_field else f"Plot {ref_field_id}"
                    self.reference_field_label.setText(ref_field_name)
                else:
                    self.reference_field_label.setText("Not set")
        else:
            self.pixel_per_meter_label.setText("Not calculated")
            self.reference_field_label.setText("Not set")

    def update_road_info_display(self):
        if self.road_network and len(self.road_network.segments) > 0:
            total_length_px = 0.0
            total_segments = 0

            for segment in self.road_network.segments:
                for i in range(len(segment.points) - 1):
                    p1 = segment.points[i]
                    p2 = segment.points[i + 1]
                    dx = p2.x() - p1.x()
                    dy = p2.y() - p1.y()
                    total_length_px += (dx * dx + dy * dy) ** 0.5
                    total_segments += 1

            if self.scale_config:
                pixels_per_meter = self.scale_config['pixels_per_meter']
                total_length_m = total_length_px / pixels_per_meter
                self.road_length_label.setText(f"{total_length_m:.1f} m")
            else:
                self.road_length_label.setText(f"{total_length_px:.0f} px")

            self.road_segments_label.setText(f"{len(self.road_network.segments)} segments")
        else:
            self.road_length_label.setText("0 m")
            self.road_segments_label.setText("0 segments")

    def toggle_road_visibility(self):
        if hasattr(self.view, 'road_line_items') and len(self.view.road_line_items) > 0:
            visible = self.view.road_line_items[0].isVisible()

            for item in self.view.road_line_items:
                item.setVisible(not visible)

            for item in self.view.road_point_items:
                item.setVisible(not visible)

            for item in self.view.field_entry_items.values():
                item.setVisible(not visible)

    def draw_road_network(self, road_network: RoadNetwork):
        if not hasattr(self.view, 'road_line_items'):
            self.view.road_line_items = []
        if not hasattr(self.view, 'road_point_items'):
            self.view.road_point_items = []

        for item in self.view.road_line_items:
            self.view.scene.removeItem(item)
        self.view.road_line_items.clear()

        for item in self.view.road_point_items:
            self.view.scene.removeItem(item)
        self.view.road_point_items.clear()

        for segment in road_network.segments:
            for i in range(len(segment.points) - 1):
                from_point = segment.points[i]
                to_point = segment.points[i + 1]

                line_item = self.view.scene.addLine(
                    from_point.x(), from_point.y(),
                    to_point.x(), to_point.y(),
                    QPen(segment.color, segment.width)
                )
                line_item.setZValue(84)
                self.view.road_line_items.append(line_item)

        all_points = road_network.get_all_points()
        for point in all_points:
            point_item = self.view.scene.addEllipse(
                point.x() - 4, point.y() - 4, 8, 8,
                QPen(QColor(100, 100, 255), 2), QBrush(QColor(100, 100, 255))
            )
            point_item.setZValue(85)
            self.view.road_point_items.append(point_item)

    def _find_nearby_point(self, target: QPointF, points: List[QPointF], threshold: float = 10.0) -> Optional[QPointF]:
        import math
        for p in points:
            dx = p.x() - target.x()
            dy = p.y() - target.y()
            if math.sqrt(dx * dx + dy * dy) < threshold:
                return p
        return None

    def _draw_road_point(self, point: QPointF):
        point_item = self.view.scene.addEllipse(
            point.x() - 4, point.y() - 4, 8, 8,
            QPen(QColor(100, 100, 255), 2), QBrush(QColor(100, 100, 255))
        )
        point_item.setZValue(85)
        self.view.road_temp_points.append(point_item)

    def _draw_road_line(self, from_point: QPointF, to_point: QPointF):
        line_item = self.view.scene.addLine(
            from_point.x(), from_point.y(),
            to_point.x(), to_point.y(),
            QPen(QColor(100, 100, 255, 180), 4)
        )
        line_item.setZValue(84)
        self.view.road_temp_lines.append(line_item)

    def get_warehouse(self) -> Optional[WarehousePoint]:
        return self.warehouse

    def get_road(self) -> Optional[RoadPolyline]:
        if self.road_network and len(self.road_network.segments) > 0:
            return self.road_network.segments[0]
        return None

    def get_road_graph(self) -> Optional[RoadGraph]:
        return self.road_graph

    def get_path_planner(self) -> Optional[PathPlanner]:
        return self.path_planner

    def get_field_entry_manager(self):
        return self.field_entry_manager

    def get_scale_config(self) -> Optional[Dict]:
        return self.scale_config

    def get_field_data(self, field_id: int) -> Optional[Dict]:
        if field_id not in self.fields:
            return None

        field = self.fields[field_id]
        return {
            'polygon': field.points,
            'entry_point': None
        }

    def _draw_calibration_points(self):
        for item in self.calibration_point_items:
            if item and item.scene():
                self.view.scene.removeItem(item)
        self.calibration_point_items.clear()

        for point_info in self.calibration_points:
            pixel = point_info['pixel']
            name = _display_calibration_point_name(point_info['name'])

            size = 15

            h_line = self.view.scene.addLine(
                pixel[0] - size, pixel[1],
                pixel[0] + size, pixel[1],
                QPen(QColor(255, 0, 0), 3)
            )
            h_line.setZValue(100)
            self.calibration_point_items.append(h_line)

            v_line = self.view.scene.addLine(
                pixel[0], pixel[1] - size,
                pixel[0], pixel[1] + size,
                QPen(QColor(255, 0, 0), 3)
            )
            v_line.setZValue(100)
            self.calibration_point_items.append(v_line)

            label = QGraphicsTextItem(name)
            label.setDefaultTextColor(QColor(255, 0, 0))
            label.setFont(QFont("微软雅黑", 9, QFont.Bold))
            label.setPos(pixel[0] + 10, pixel[1] - 20)
            label.setZValue(101)
            self.view.scene.addItem(label)
            self.calibration_point_items.append(label)

    def start_gps_calibration(self):
        if not self.calibration_points:
            QMessageBox.warning(self, "Error", "Load a map image first")
            return

        dialog = GPSCalibrationDialog(self.calibration_points, self)

        if dialog.exec_() == dialog.Accepted:
            result = dialog.get_calibration_result()

            if result:
                self.calibration_points = result

                try:
                    calibration_result = self.coordinate_transformer.calibrate_from_five_points(self.calibration_points)

                    if calibration_result['success']:
                        self._update_fields_gps_coordinates()

                        scale_info = calibration_result['scale_info']
                        self.scale_config = {
                            'source': 'gps',
                            'pixels_per_meter': scale_info['pixels_per_meter'],
                            'reference_field_id': None
                        }

                        self.update_scale_info_display()

                        self.update_road_info_display()

                        if self.road_network and len(self.road_network.segments) > 0 and len(self.fields) > 0:
                            try:
                                print(f"[INFO] GPS标定完成，重新生成路径图以使用GPS比例尺")
                                self.generate_road_graph()
                            except Exception as e:
                                print(f"[WARNING] 重新生成路径图失败: {e}")

                        self.start_marking_btn.setEnabled(True)
                        self.mark_warehouse_btn.setEnabled(True)

                        QMessageBox.information(
                            self, "Calibration Successful",
                            f"GPS calibration completed.\n\n"
                            f"Average Error: {calibration_result['accuracy']['mean_error_meters']:.2f} m\n"
                            f"Maximum Error: {calibration_result['accuracy']['max_error_meters']:.2f} m\n\n"
                            f"Scale: {scale_info['pixels_per_meter']:.4f} pixels/m\n\n"
                            f"You can now start field marking."
                        )

                        self.refresh_field_table()

                        self.auto_save_config()

                except Exception as e:
                    QMessageBox.critical(self, "Calibration Failed", f"An error occurred during GPS calibration:\n{str(e)}")
                    traceback.print_exc()

    def _silent_gps_calibration(self):
        print(f"[INFO] 开始静默GPS标定流程，标定点数量: {len(self.calibration_points)}")

        if not self.calibration_points:
            print("[WARNING] 静默GPS标定失败：无标定点")
            return False

        has_valid_gps = all(
            point.get('gps') and
            point['gps'][0] != 0.0 and
            point['gps'][1] != 0.0
            for point in self.calibration_points
        )

        if not has_valid_gps:
            print("[INFO] 标定点GPS坐标未完全输入，跳过自动标定")
            return False

        try:
            calibration_result = self.coordinate_transformer.calibrate_from_five_points(self.calibration_points)

            if calibration_result['success']:
                self._update_fields_gps_coordinates()

                scale_info = calibration_result['scale_info']
                self.scale_config = {
                    'source': 'gps',
                    'pixels_per_meter': scale_info['pixels_per_meter'],
                    'reference_field_id': None
                }

                self.update_scale_info_display()

                self.update_road_info_display()

                self.start_marking_btn.setEnabled(True)
                self.mark_warehouse_btn.setEnabled(True)

                print(f"[INFO] GPS自动标定完成！")
                print(f"[INFO] 平均误差: {calibration_result['accuracy']['mean_error_meters']:.2f} 米")
                print(f"[INFO] 最大误差: {calibration_result['accuracy']['max_error_meters']:.2f} 米")
                print(f"[INFO] 比例尺: {scale_info['pixels_per_meter']:.4f} 像素/米")

                self.refresh_field_table()

                self.auto_save_config()

                return True

        except Exception as e:
            print(f"[ERROR] 静默GPS标定失败: {str(e)}")
            traceback.print_exc()
            return False

    def _update_fields_gps_coordinates(self):
        if not self.coordinate_transformer.is_calibrated:
            return

        for field_id, field in self.fields.items():
            gps_points = []
            for point in field.points:
                lon, lat = self.coordinate_transformer.pixel_to_gps(point.x(), point.y())
                gps_points.append((lon, lat))

            field.gps_points = gps_points

            field.area_hectares = self.coordinate_transformer.calculate_area_hectares(gps_points)

            field.area = field.area_hectares * 15.0

    def get_coordinate_transformer(self) -> CoordinateTransformer:
        return self.coordinate_transformer

    def get_calibration_points(self) -> List[Dict]:
        return self.calibration_points
