import os
import json
from PyQt5.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QDialog, QFormLayout,
                             QLineEdit, QSpinBox, QDoubleSpinBox, QGroupBox,
                             QFileDialog, QMessageBox, QGridLayout, QWidget)
from PyQt5.QtCore import Qt, QSize, pyqtSignal, QRect, QPoint
from PyQt5.QtGui import QPixmap, QFont, QPalette, QPainter, QBrush, QColor, QPen
from PyQt5.QtWidgets import QSizePolicy

class CropperLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.original_pixmap = None
        self.scaled_pixmap = None
        self.crop_rect = QRect(50, 50, 160, 120)
        self.dragging = False
        self.resizing = False
        self.drag_offset = QPoint()
        self.image_offset_x = 0
        self.image_offset_y = 0

        self.aspect_ratio = 4.0 / 3.0
        self.min_size = 80
        self.resize_corner = None
        self.corner_size = 8

        self.CORNER_TOP_LEFT = 0
        self.CORNER_TOP_RIGHT = 1
        self.CORNER_BOTTOM_LEFT = 2
        self.CORNER_BOTTOM_RIGHT = 3
        self.CORNER_NONE = -1

    def set_image(self, image_path):
        try:
            self.original_pixmap = QPixmap(image_path)
            if not self.original_pixmap.isNull():
                self.scaled_pixmap = self.original_pixmap.scaled(
                    400, 300, Qt.KeepAspectRatio, Qt.SmoothTransformation
                )

                label_width = 400
                label_height = 300
                img_width = self.scaled_pixmap.width()
                img_height = self.scaled_pixmap.height()

                self.image_offset_x = (label_width - img_width) // 2
                self.image_offset_y = (label_height - img_height) // 2

                self.crop_rect = QRect(
                    self.image_offset_x + 20,
                    self.image_offset_y + 20,
                    160, 120
                )

                if self.crop_rect.right() > self.image_offset_x + img_width:
                    self.crop_rect.moveRight(self.image_offset_x + img_width - 1)
                if self.crop_rect.bottom() > self.image_offset_y + img_height:
                    self.crop_rect.moveBottom(self.image_offset_y + img_height - 1)

                self.update()
        except Exception as e:
            print(f"设置图片时出错: {e}")

    def get_corner_at_position(self, pos):
        try:
            corners = [
                (self.CORNER_TOP_LEFT, self.crop_rect.topLeft()),
                (self.CORNER_TOP_RIGHT, self.crop_rect.topRight()),
                (self.CORNER_BOTTOM_LEFT, self.crop_rect.bottomLeft()),
                (self.CORNER_BOTTOM_RIGHT, self.crop_rect.bottomRight())
            ]

            for corner_type, corner_pos in corners:
                corner_rect = QRect(
                    corner_pos.x() - self.corner_size // 2,
                    corner_pos.y() - self.corner_size // 2,
                    self.corner_size,
                    self.corner_size
                )
                if corner_rect.contains(pos):
                    return corner_type

            return self.CORNER_NONE
        except Exception as e:
            print(f"检测边角时出错: {e}")
            return self.CORNER_NONE

    def resize_crop_rect(self, pos):
        try:
            if not self.scaled_pixmap:
                return

            img_left = self.image_offset_x
            img_top = self.image_offset_y
            img_right = self.image_offset_x + self.scaled_pixmap.width()
            img_bottom = self.image_offset_y + self.scaled_pixmap.height()

            if self.resize_corner == self.CORNER_TOP_LEFT:
                new_width = self.crop_rect.right() - pos.x()
                new_height = int(new_width / self.aspect_ratio)

                if new_width >= self.min_size:
                    new_left = max(img_left, min(pos.x(), self.crop_rect.right() - self.min_size))
                    new_top = max(img_top, min(self.crop_rect.bottom() - new_height, pos.y()))
                    self.crop_rect.setLeft(new_left)
                    self.crop_rect.setTop(new_top)
                    self.crop_rect.setRight(new_left + new_width)
                    self.crop_rect.setBottom(new_top + new_height)

            elif self.resize_corner == self.CORNER_TOP_RIGHT:
                new_width = pos.x() - self.crop_rect.left()
                new_height = int(new_width / self.aspect_ratio)

                if new_width >= self.min_size:
                    new_right = min(img_right, max(pos.x(), self.crop_rect.left() + self.min_size))
                    new_top = max(img_top, min(self.crop_rect.bottom() - new_height, pos.y()))
                    self.crop_rect.setRight(new_right)
                    self.crop_rect.setTop(new_top)
                    self.crop_rect.setLeft(new_right - new_width)
                    self.crop_rect.setBottom(new_top + new_height)

            elif self.resize_corner == self.CORNER_BOTTOM_LEFT:
                new_width = self.crop_rect.right() - pos.x()
                new_height = int(new_width / self.aspect_ratio)

                if new_width >= self.min_size:
                    new_left = max(img_left, min(pos.x(), self.crop_rect.right() - self.min_size))
                    new_bottom = min(img_bottom, max(pos.y(), self.crop_rect.top() + self.min_size))
                    self.crop_rect.setLeft(new_left)
                    self.crop_rect.setBottom(new_bottom)
                    self.crop_rect.setRight(new_left + new_width)
                    self.crop_rect.setTop(new_bottom - new_height)

            elif self.resize_corner == self.CORNER_BOTTOM_RIGHT:
                new_width = pos.x() - self.crop_rect.left()
                new_height = int(new_width / self.aspect_ratio)

                if new_width >= self.min_size:
                    new_right = min(img_right, max(pos.x(), self.crop_rect.left() + self.min_size))
                    new_bottom = min(img_bottom, max(pos.y(), self.crop_rect.top() + self.min_size))
                    self.crop_rect.setRight(new_right)
                    self.crop_rect.setBottom(new_bottom)
                    self.crop_rect.setLeft(new_right - new_width)
                    self.crop_rect.setTop(new_bottom - new_height)

        except Exception as e:
            print(f"调整裁剪框大小时出错: {e}")

    def get_cursor_shape(self, pos):
        try:
            corner = self.get_corner_at_position(pos)
            if corner == self.CORNER_TOP_LEFT or corner == self.CORNER_BOTTOM_RIGHT:
                return Qt.SizeFDiagCursor
            elif corner == self.CORNER_TOP_RIGHT or corner == self.CORNER_BOTTOM_LEFT:
                return Qt.SizeBDiagCursor
            elif self.crop_rect.contains(pos):
                return Qt.SizeAllCursor
            else:
                return Qt.ArrowCursor
        except Exception as e:
            print(f"获取光标形状时出错: {e}")
            return Qt.ArrowCursor

    def get_cropped_pixmap(self):
        try:
            if self.original_pixmap and self.scaled_pixmap:
                scale_x = self.original_pixmap.width() / self.scaled_pixmap.width()
                scale_y = self.original_pixmap.height() / self.scaled_pixmap.height()

                original_crop_rect = QRect(
                    int((self.crop_rect.x() - self.image_offset_x) * scale_x),
                    int((self.crop_rect.y() - self.image_offset_y) * scale_y),
                    int(self.crop_rect.width() * scale_x),
                    int(self.crop_rect.height() * scale_y)
                )

                cropped = self.original_pixmap.copy(original_crop_rect)
                return cropped.scaled(160, 120, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        except Exception as e:
            print(f"获取裁剪图片时出错: {e}")

        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.pos()

            corner = self.get_corner_at_position(pos)
            if corner != self.CORNER_NONE:
                self.resizing = True
                self.resize_corner = corner

            elif self.crop_rect.contains(pos):
                self.dragging = True
                self.drag_offset = pos - self.crop_rect.topLeft()

    def mouseMoveEvent(self, event):
        pos = event.pos()

        cursor = self.get_cursor_shape(pos)
        if self.cursor() != cursor:
            self.setCursor(cursor)

        if self.dragging:
            new_top_left = pos - self.drag_offset

            if self.scaled_pixmap:
                img_right = self.image_offset_x + self.scaled_pixmap.width()
                img_bottom = self.image_offset_y + self.scaled_pixmap.height()

                new_top_left.setX(max(self.image_offset_x,
                                     min(new_top_left.x(),
                                         img_right - self.crop_rect.width())))
                new_top_left.setY(max(self.image_offset_y,
                                     min(new_top_left.y(),
                                         img_bottom - self.crop_rect.height())))

                self.crop_rect.moveTopLeft(new_top_left)
                self.update()

        elif self.resizing:
            self.resize_crop_rect(pos)
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dragging = False
            self.resizing = False
            self.resize_corner = None
            self.setCursor(Qt.ArrowCursor)

    def paintEvent(self, event):
        try:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)

            painter.fillRect(self.rect(), QColor(240, 240, 240))

            if self.scaled_pixmap:
                painter.drawPixmap(self.image_offset_x, self.image_offset_y, self.scaled_pixmap)

                painter.fillRect(self.rect(), QColor(0, 0, 0, 50))

                painter.setClipRect(self.crop_rect)

                painter.drawPixmap(self.image_offset_x, self.image_offset_y, self.scaled_pixmap)

                painter.setClipping(False)

                pen = QPen(QColor(255, 255, 255), 2)
                painter.setPen(pen)
                painter.drawRect(self.crop_rect)

                corners = [
                    (self.crop_rect.left(), self.crop_rect.top()),
                    (self.crop_rect.right() - self.corner_size, self.crop_rect.top()),
                    (self.crop_rect.left(), self.crop_rect.bottom() - self.corner_size),
                    (self.crop_rect.right() - self.corner_size, self.crop_rect.bottom() - self.corner_size)
                ]

                mouse_pos = self.mapFromGlobal(self.cursor().pos())

                for i, (x, y) in enumerate(corners):
                    corner_rect = QRect(x, y, self.corner_size, self.corner_size)
                    if corner_rect.contains(mouse_pos) or self.resizing and self.resize_corner == i:
                        painter.fillRect(x, y, self.corner_size, self.corner_size, QColor(0, 123, 255))

                        painter.setPen(QPen(QColor(255, 255, 255), 1))
                        painter.drawRect(x, y, self.corner_size, self.corner_size)
                    else:
                        painter.fillRect(x, y, self.corner_size, self.corner_size, QColor(255, 255, 255))

                painter.setPen(QPen(QColor(255, 255, 255), 1))
                font = QFont("Arial", 10)
                painter.setFont(font)

                size_text = f"{self.crop_rect.width()} × {self.crop_rect.height()}"
                text_rect = painter.boundingRect(self.crop_rect, Qt.AlignBottom | Qt.AlignRight, size_text)
                text_rect.adjust(-5, -5, 5, 5)

                painter.fillRect(text_rect, QColor(0, 0, 0, 150))
                painter.drawText(self.crop_rect.adjusted(0, 0, -10, -10),
                                Qt.AlignBottom | Qt.AlignRight, size_text)

        except Exception as e:
            print(f"绘制时出错: {e}")

class ImageCropperDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Crop Image")
        self.setModal(True)
        self.init_ui()

    def init_ui(self):
        try:
            self.setFixedSize(500, 450)
            layout = QVBoxLayout()

            self.image_label = CropperLabel()
            self.image_label.setMinimumSize(400, 300)
            self.image_label.setStyleSheet("border: 1px solid gray; background-color: white;")
            layout.addWidget(self.image_label)

            btn_layout = QHBoxLayout()
            btn_layout.addStretch()
            ok_btn = QPushButton("OK")
            cancel_btn = QPushButton("Cancel")
            ok_btn.clicked.connect(self.accept)
            cancel_btn.clicked.connect(self.reject)

            button_style = """
                QPushButton {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                               stop:0 #5DADE2, stop:0.5 #3498db, stop:1 #2980b9);
                    color: white;
                    border: 1px solid rgba(255, 255, 255, 0.3);
                    border-top: 1px solid rgba(255, 255, 255, 0.5);
                    padding: 10px 20px;
                    border-radius: 10px;
                    font-family: "Microsoft YaHei UI", "微软雅黑", "Segoe UI", -apple-system, system-ui, sans-serif;
                    font-size: 14px;
                    font-weight: 700;
                    letter-spacing: 0.8px;
                    min-height: 18px;
                    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.3);
                    box-shadow: 0 4px 6px rgba(52, 152, 219, 0.3),
                                0 1px 3px rgba(0, 0, 0, 0.2),
                                inset 0 1px 0 rgba(255, 255, 255, 0.3);
                }
                QPushButton:hover {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                               stop:0 #3498db, stop:0.5 #2980b9, stop:1 #21618c);
                    border: 1px solid rgba(255, 255, 255, 0.4);
                    border-top: 1px solid rgba(255, 255, 255, 0.6);
                    box-shadow: 0 6px 10px rgba(41, 128, 185, 0.4),
                                0 2px 4px rgba(0, 0, 0, 0.3),
                                inset 0 1px 0 rgba(255, 255, 255, 0.4);
                }
                QPushButton:pressed {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                               stop:0 #21618c, stop:0.5 #2471a3, stop:1 #1f618d);
                    border: 1px solid rgba(0, 0, 0, 0.3);
                    box-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.3),
                                0 1px 2px rgba(0, 0, 0, 0.2);
                    padding: 11px 20px 9px 20px;
                    text-shadow: 0 -1px 1px rgba(0, 0, 0, 0.4);
                }
                QPushButton:disabled {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                               stop:0 #b0b0b0, stop:0.5 #95a5a6, stop:1 #7f8c8d);
                    color: rgba(255, 255, 255, 0.5);
                    border: 1px solid rgba(255, 255, 255, 0.2);
                    box-shadow: 0 2px 3px rgba(0, 0, 0, 0.1);
                    text-shadow: none;
                }
            """
            ok_btn.setStyleSheet(button_style)
            cancel_btn.setStyleSheet(button_style)

            btn_layout.addWidget(ok_btn)
            btn_layout.addWidget(cancel_btn)
            layout.addLayout(btn_layout)

            self.setLayout(layout)
        except Exception as e:
            print(f"初始化裁剪对话框时出错: {e}")

    def set_image(self, image_path):
        try:
            self.image_label.set_image(image_path)
        except Exception as e:
            print(f"设置图片时出错: {e}")

    def get_cropped_pixmap(self):
        try:
            return self.image_label.get_cropped_pixmap()
        except Exception as e:
            print(f"获取裁剪图片时出错: {e}")
            return None

class MachineCard(QFrame):
    detail_clicked = pyqtSignal(dict)
    delete_requested = pyqtSignal(dict)

    def __init__(self, machine_data, parent=None):
        super().__init__(parent)
        self.machine_data = machine_data
        self.image_path = None

        self.id_label = None
        self.work_type_value = None
        self.capacity_value = None
        self.speed_value = None
        self.delete_btn = None
        self.init_ui()
        self._init_delete_btn()

        self.auto_load_image_config()

    def init_ui(self):
        self.setFrameStyle(QFrame.Box)
        self.setLineWidth(1)
        self.setStyleSheet("""
            QFrame {
                background-color: white;
                border: 2px solid #e0e0e0;
                border-radius: 8px;
                margin: 5px;
            }
            QFrame:hover {
                border: 2px solid #4CAF50;
                box-shadow: 0 2px 8px rgba(0,0,0,0.1);
            }
        """)

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(200)
        self.setMaximumWidth(400)

        layout = QVBoxLayout()
        layout.setSpacing(10)
        layout.setContentsMargins(15, 15, 15, 15)

        self.image_label = QLabel()
        self.image_label.setFixedSize(160, 120)
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setStyleSheet("""
            QLabel {
                border: 1px dashed #ccc;
                border-radius: 6px;
                background-color: #f9f9f9;
            }
        """)
        self.image_label.setText("🚜\nClick to add image")
        self.image_label.setCursor(Qt.PointingHandCursor)
        self.image_label.mousePressEvent = self.on_image_click

        layout.addWidget(self.image_label, 0, Qt.AlignCenter)

        self.id_label = QLabel(self.machine_data.get('ID', 'N/A'))
        self.id_label.setAlignment(Qt.AlignCenter)
        id_font = QFont()
        id_font.setPointSize(12)
        id_font.setBold(True)
        self.id_label.setFont(id_font)
        layout.addWidget(self.id_label)

        line = QLabel()
        line.setFixedHeight(1)
        line.setStyleSheet("background-color: #e0e0e0;")
        layout.addWidget(line)

        self.create_info_section(layout)

        button_layout = QHBoxLayout()

        detail_btn = QPushButton("View Details")
        detail_btn.clicked.connect(self.on_detail_clicked)
        detail_btn.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #5DADE2, stop:0.5 #3498db, stop:1 #2980b9);
                color: white;
                border: 1px solid rgba(255, 255, 255, 0.3);
                border-top: 1px solid rgba(255, 255, 255, 0.5);
                padding: 10px 20px;
                border-radius: 10px;
                font-family: "Microsoft YaHei UI", "微软雅黑", "Segoe UI", -apple-system, system-ui, sans-serif;
                font-size: 14px;
                font-weight: 700;
                letter-spacing: 0.8px;
                min-height: 18px;
                text-shadow: 0 1px 2px rgba(0, 0, 0, 0.3);
                box-shadow: 0 4px 6px rgba(52, 152, 219, 0.3),
                            0 1px 3px rgba(0, 0, 0, 0.2),
                            inset 0 1px 0 rgba(255, 255, 255, 0.3);
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #3498db, stop:0.5 #2980b9, stop:1 #21618c);
                border: 1px solid rgba(255, 255, 255, 0.4);
                border-top: 1px solid rgba(255, 255, 255, 0.6);
                box-shadow: 0 6px 10px rgba(41, 128, 185, 0.4),
                            0 2px 4px rgba(0, 0, 0, 0.3),
                            inset 0 1px 0 rgba(255, 255, 255, 0.4);
            }
            QPushButton:pressed {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #21618c, stop:0.5 #2471a3, stop:1 #1f618d);
                border: 1px solid rgba(0, 0, 0, 0.3);
                box-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.3),
                            0 1px 2px rgba(0, 0, 0, 0.2);
                padding: 11px 20px 9px 20px;
                text-shadow: 0 -1px 1px rgba(0, 0, 0, 0.4);
            }
            QPushButton:disabled {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #b0b0b0, stop:0.5 #95a5a6, stop:1 #7f8c8d);
                color: rgba(255, 255, 255, 0.5);
                border: 1px solid rgba(255, 255, 255, 0.2);
                box-shadow: 0 2px 3px rgba(0, 0, 0, 0.1);
                text-shadow: none;
            }
        """)

        button_layout.addWidget(detail_btn)
        layout.addLayout(button_layout)

        self.setLayout(layout)

    def create_info_section(self, parent_layout):
        info_layout = QGridLayout()
        info_layout.setSpacing(5)

        work_type_label = QLabel("Work Type:")
        self.work_type_value = QLabel(self.machine_data.get('work_type', 'N/A'))
        self.work_type_value.setStyleSheet("color: #333; font-weight: bold;")
        info_layout.addWidget(work_type_label, 0, 0)
        info_layout.addWidget(self.work_type_value, 0, 1)

        capacity_label = QLabel("Quantity:")
        self.capacity_value = QLabel(f"{self.machine_data.get('capacity', 0)}units")
        self.capacity_value.setStyleSheet("color: #333; font-weight: bold;")
        info_layout.addWidget(capacity_label, 1, 0)
        info_layout.addWidget(self.capacity_value, 1, 1)

        work_speed = self.machine_data.get('work_speed_range', [0])[0]
        speed_label = QLabel("Work Speed:")
        self.speed_value = QLabel(f"{work_speed}mu/h")
        self.speed_value.setStyleSheet("color: #333; font-weight: bold;")
        info_layout.addWidget(speed_label, 2, 0)
        info_layout.addWidget(self.speed_value, 2, 1)

        parent_layout.addLayout(info_layout)

    def on_image_click(self, event):
        self.load_image()

    def on_edit_image(self):
        self.load_image()

    def load_image(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                "Select Machinery Image",
                "",
                "Image Files (*.png *.jpg *.jpeg *.bmp *.gif)"
            )

            if file_path:
                if not os.path.exists(file_path):
                    QMessageBox.warning(self, "Error", "The selected file does not exist.")
                    return

                cropper = ImageCropperDialog(self)
                cropper.set_image(file_path)

                if cropper.exec_() == QDialog.Accepted:
                    cropped_pixmap = cropper.get_cropped_pixmap()
                    if cropped_pixmap and not cropped_pixmap.isNull():
                        self.set_pixmap(cropped_pixmap)
                    else:
                        self.set_image(file_path)

        except Exception as e:
            print(f"加载图片时出错: {e}")
            QMessageBox.warning(self, "Error", f"An error occurred while loading the image：{str(e)}")

    def set_pixmap(self, pixmap):
        try:
            if not pixmap.isNull():
                final_pixmap = QPixmap(160, 120)
                final_pixmap.fill(QColor(240, 240, 240))

                x = (160 - pixmap.width()) // 2
                y = (120 - pixmap.height()) // 2

                painter = QPainter(final_pixmap)
                painter.drawPixmap(x, y, pixmap)
                painter.end()

                self.image_label.setPixmap(final_pixmap)
                self.image_label.setText("")

                self._save_cropped_image(final_pixmap)

                self.auto_save_image_config()
        except Exception as e:
            print(f"设置图片时出错: {e}")

    def set_image(self, image_path):
        try:
            pixmap = QPixmap(image_path)

            if not pixmap.isNull():
                scaled_pixmap = pixmap.scaled(
                    160, 120,
                    Qt.KeepAspectRatioByExpanding,
                    Qt.SmoothTransformation
                )

                final_pixmap = QPixmap(160, 120)
                final_pixmap.fill(QColor(240, 240, 240))

                x = (160 - scaled_pixmap.width()) // 2
                y = (120 - scaled_pixmap.height()) // 2

                painter = QPainter(final_pixmap)
                painter.drawPixmap(x, y, scaled_pixmap)
                painter.end()

                self.image_label.setPixmap(final_pixmap)
                self.image_label.setText("")

                self._save_cropped_image(final_pixmap)

                self.auto_save_image_config()
        except Exception as e:
            print(f"设置图片时出错: {e}")

    def on_detail_clicked(self):
        self.detail_clicked.emit(self.machine_data)

    def update_display(self):
        if self.id_label:
            self.id_label.setText(self.machine_data.get('ID', 'N/A'))

        if self.work_type_value:
            self.work_type_value.setText(self.machine_data.get('work_type', 'N/A'))

        if self.capacity_value:
            self.capacity_value.setText(f"{self.machine_data.get('capacity', 0)}units")

        if self.speed_value:
            work_speed = self.machine_data.get('work_speed_range', [0])[0]
            self.speed_value.setText(f"{work_speed}mu/h")

    def _init_delete_btn(self):
        self.delete_btn = QPushButton("✕", self)
        self.delete_btn.setFixedSize(24, 24)
        self.delete_btn.setStyleSheet("""
            QPushButton {
                background-color: #e74c3c;
                color: white;
                border-radius: 12px;
                font-weight: bold;
                font-size: 13px;
                border: none;
            }
            QPushButton:hover {
                background-color: #c0392b;
            }
        """)
        self.delete_btn.setCursor(Qt.PointingHandCursor)
        self.delete_btn.hide()
        self.delete_btn.clicked.connect(self.on_delete_clicked)

        self.delete_btn.move(self.width() - 28, 4)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.delete_btn:
            self.delete_btn.move(self.width() - 28, 4)

    def set_delete_mode(self, enabled: bool):
        if self.delete_btn:
            self.delete_btn.setVisible(enabled)

    def on_delete_clicked(self):
        self.delete_requested.emit(self.machine_data)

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
            return relative_path

    def _save_cropped_image(self, pixmap):
        try:
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

            images_dir = os.path.join(project_root, "machine_images")
            if not os.path.exists(images_dir):
                os.makedirs(images_dir)

            machine_type = self.machine_data.get('machine_type', self.machine_data.get('ID', 'unknown'))

            filename = f"{machine_type}.png"
            file_path = os.path.join(images_dir, filename)

            if pixmap.save(file_path, 'PNG'):
                self.image_path = file_path
                print(f"[INFO] 裁剪后的图片已保存: {file_path}")
                return True
            else:
                print(f"[ERROR] 保存裁剪图片失败: {file_path}")
                return False

        except Exception as e:
            print(f"[ERROR] 保存裁剪图片时出错: {e}")
            return False

    def auto_save_image_config(self):
        try:
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            images_dir = os.path.join(project_root, "machine_images")
            os.makedirs(images_dir, exist_ok=True)
            config_path = os.path.join(images_dir, "machine_images_config.json")
            legacy_config_path = os.path.join(project_root, "machine_images_config.json")

            try:
                with open(config_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                try:
                    with open(legacy_config_path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                except (FileNotFoundError, json.JSONDecodeError):
                    data = {}

            machine_type = self.machine_data.get('machine_type', self.machine_data.get('ID', 'unknown'))
            if self.image_path:
                data[machine_type] = self._get_relative_path(self.image_path)
            else:
                data.pop(machine_type, None)

            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            print(f"[INFO] 农机具图片配置已自动保存: {machine_type}")

        except Exception as e:
            print(f"[ERROR] 自动保存图片配置失败: {e}")

    def auto_load_image_config(self):
        try:
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            config_path = os.path.join(project_root, "machine_images", "machine_images_config.json")
            legacy_config_path = os.path.join(project_root, "machine_images_config.json")

            if not os.path.exists(config_path) and os.path.exists(legacy_config_path):
                config_path = legacy_config_path

            if not os.path.exists(config_path):
                print("[INFO] 未找到农机具图片配置文件，跳过自动加载")
                return

            with open(config_path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            machine_type = self.machine_data.get('machine_type', self.machine_data.get('ID', 'unknown'))

            if machine_type in data:
                relative_path = data[machine_type]
                abs_path = self._get_absolute_path(relative_path)

                if os.path.exists(abs_path):
                    self.set_image(abs_path)
                    print(f"[INFO] 成功加载农机具图片: {machine_type}")
                else:
                    print(f"[WARNING] 图片文件不存在: {abs_path}")

        except Exception as e:
            print(f"[ERROR] 自动加载图片配置失败: {e}")

class MachineDetailDialog(QDialog):
    def __init__(self, machine_data, parent=None):
        super().__init__(parent)
        self.machine_data = machine_data.copy()
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle(f"{self.machine_data.get('name', 'Machine')} - Detailed Configuration")
        self.setFixedSize(650, 550)
        self.setModal(True)

        layout = QVBoxLayout()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)

        basic_group = QGroupBox("Basic Info")
        basic_layout = QFormLayout()

        self.name_edit = QLineEdit(self.machine_data.get('name', ''))
        self.id_edit = QLineEdit(self.machine_data.get('ID', ''))
        self.work_type_edit = QLineEdit(self.machine_data.get('work_type', ''))
        self.special_equipment_edit = QLineEdit(self.machine_data.get('special_equipment', ''))

        basic_layout.addRow("机具名称:", self.name_edit)
        basic_layout.addRow("机具ID:", self.id_edit)
        basic_layout.addRow("工作类型:", self.work_type_edit)
        basic_layout.addRow("特殊装备:", self.special_equipment_edit)

        basic_group.setLayout(basic_layout)
        scroll_layout.addWidget(basic_group)

        work_group = QGroupBox("Work Parameters")
        work_layout = QFormLayout()

        self.capacity_spin = QSpinBox()
        self.capacity_spin.setRange(0, 100)
        self.capacity_spin.setValue(self.machine_data.get('capacity', 0))

        self.work_speed_spin = QDoubleSpinBox()
        self.work_speed_spin.setRange(0.0, 100.0)
        self.work_speed_spin.setDecimals(1)
        self.work_speed_spin.setSingleStep(0.5)
        self.work_speed_spin.setValue(self.machine_data.get('work_speed_range', [0])[0])

        self.work_fuel_spin = QDoubleSpinBox()
        self.work_fuel_spin.setRange(0.0, 100.0)
        self.work_fuel_spin.setDecimals(1)
        self.work_fuel_spin.setValue(self.machine_data.get('work_fuel', 0))

        work_layout.addRow("数量(台):", self.capacity_spin)
        work_layout.addRow("工作速度(亩/时):", self.work_speed_spin)
        work_layout.addRow("油耗(L/亩):", self.work_fuel_spin)

        work_group.setLayout(work_layout)
        scroll_layout.addWidget(work_group)

        custom_group = QGroupBox("Custom Parameters")
        custom_layout = QVBoxLayout()

        add_param_btn = QPushButton("Add Custom Parameter")
        add_param_btn.clicked.connect(self.add_custom_parameter)
        custom_layout.addWidget(add_param_btn)

        self.custom_params_widget = QWidget()
        self.custom_params_layout = QVBoxLayout(self.custom_params_widget)
        custom_layout.addWidget(self.custom_params_widget)

        self.load_custom_parameters()

        custom_group.setLayout(custom_layout)
        scroll_layout.addWidget(custom_group)

        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)

        button_layout = QHBoxLayout()
        button_layout.addStretch()

        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self.save_data)
        save_btn.setStyleSheet("""
        QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #5DADE2, stop:0.5 #3498db, stop:1 #2980b9);
                color: white;
                border: 1px solid rgba(255, 255, 255, 0.3);
                border-top: 1px solid rgba(255, 255, 255, 0.5);
                padding: 10px 20px;
                border-radius: 10px;
                font-family: "Microsoft YaHei UI", "微软雅黑", "Segoe UI", -apple-system, system-ui, sans-serif;
                font-size: 14px;
                font-weight: 700;
                letter-spacing: 0.8px;
                min-height: 18px;
                text-shadow: 0 1px 2px rgba(0, 0, 0, 0.3);
                box-shadow: 0 4px 6px rgba(52, 152, 219, 0.3),
                            0 1px 3px rgba(0, 0, 0, 0.2),
                            inset 0 1px 0 rgba(255, 255, 255, 0.3);
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #3498db, stop:0.5 #2980b9, stop:1 #21618c);
                border: 1px solid rgba(255, 255, 255, 0.4);
                border-top: 1px solid rgba(255, 255, 255, 0.6);
                box-shadow: 0 6px 10px rgba(41, 128, 185, 0.4),
                            0 2px 4px rgba(0, 0, 0, 0.3),
                            inset 0 1px 0 rgba(255, 255, 255, 0.4);
            }
            QPushButton:pressed {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #21618c, stop:0.5 #2471a3, stop:1 #1f618d);
                border: 1px solid rgba(0, 0, 0, 0.3);
                box-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.3),
                            0 1px 2px rgba(0, 0, 0, 0.2);
                padding: 11px 20px 9px 20px;
                text-shadow: 0 -1px 1px rgba(0, 0, 0, 0.4);
            }
            QPushButton:disabled {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                           stop:0 #b0b0b0, stop:0.5 #95a5a6, stop:1 #7f8c8d);
                color: rgba(255, 255, 255, 0.5);
                border: 1px solid rgba(255, 255, 255, 0.2);
                box-shadow: 0 2px 3px rgba(0, 0, 0, 0.1);
                text-shadow: none;
            }
        """)
        button_layout.addWidget(save_btn)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        cancel_btn.setStyleSheet("""
                    QPushButton {
                        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                   stop:0 #5DADE2, stop:0.5 #3498db, stop:1 #2980b9);
                        color: white;
                        border: 1px solid rgba(255, 255, 255, 0.3);
                        border-top: 1px solid rgba(255, 255, 255, 0.5);
                        padding: 10px 20px;
                        border-radius: 10px;
                        font-family: "Microsoft YaHei UI", "微软雅黑", "Segoe UI", -apple-system, system-ui, sans-serif;
                        font-size: 14px;
                        font-weight: 700;
                        letter-spacing: 0.8px;
                        min-height: 18px;
                        text-shadow: 0 1px 2px rgba(0, 0, 0, 0.3);
                        box-shadow: 0 4px 6px rgba(52, 152, 219, 0.3),
                                    0 1px 3px rgba(0, 0, 0, 0.2),
                                    inset 0 1px 0 rgba(255, 255, 255, 0.3);
                    }
                    QPushButton:hover {
                        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                   stop:0 #3498db, stop:0.5 #2980b9, stop:1 #21618c);
                        border: 1px solid rgba(255, 255, 255, 0.4);
                        border-top: 1px solid rgba(255, 255, 255, 0.6);
                        box-shadow: 0 6px 10px rgba(41, 128, 185, 0.4),
                                    0 2px 4px rgba(0, 0, 0, 0.3),
                                    inset 0 1px 0 rgba(255, 255, 255, 0.4);
                    }
                    QPushButton:pressed {
                        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                   stop:0 #21618c, stop:0.5 #2471a3, stop:1 #1f618d);
                        border: 1px solid rgba(0, 0, 0, 0.3);
                        box-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.3),
                                    0 1px 2px rgba(0, 0, 0, 0.2);
                        padding: 11px 20px 9px 20px;
                        text-shadow: 0 -1px 1px rgba(0, 0, 0, 0.4);
                    }
                    QPushButton:disabled {
                        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                                   stop:0 #b0b0b0, stop:0.5 #95a5a6, stop:1 #7f8c8d);
                        color: rgba(255, 255, 255, 0.5);
                        border: 1px solid rgba(255, 255, 255, 0.2);
                        box-shadow: 0 2px 3px rgba(0, 0, 0, 0.1);
                        text-shadow: none;
                    }
                """)
        button_layout.addWidget(cancel_btn)

        layout.addLayout(button_layout)

        self.setLayout(layout)

    def load_custom_parameters(self):
        for i in reversed(range(self.custom_params_layout.count())):
            child = self.custom_params_layout.itemAt(i).widget()
            if child:
                child.setParent(None)

        self.custom_param_widgets = {}

        default_keys = {'capacity', 'name', 'ID', 'work_type', 'special_equipment',
                       'work_speed_range', 'work_fuel', 'work_area_range'}

        for key, value in self.machine_data.items():
            if key not in default_keys and not key.startswith('_'):
                param_widget = self.create_param_widget(key, value)
                self.custom_params_layout.addWidget(param_widget)
                self.custom_param_widgets[key] = param_widget

    def create_param_widget(self, param_name, param_value):
        widget = QWidget()
        layout = QHBoxLayout(widget)

        name_edit = QLineEdit(param_name)

        value_edit = QLineEdit(str(param_value))

        delete_btn = QPushButton("Delete")
        delete_btn.clicked.connect(lambda: self.delete_parameter(widget))

        layout.addWidget(QLabel("Parameter Name:"))
        layout.addWidget(name_edit)
        layout.addWidget(QLabel("Value:"))
        layout.addWidget(value_edit)
        layout.addWidget(delete_btn)

        widget.name_edit = name_edit
        widget.value_edit = value_edit

        return widget

    def add_custom_parameter(self):
        param_widget = self.create_param_widget("新参数", "0")
        self.custom_params_layout.addWidget(param_widget)
        self.custom_param_widgets[f"param_{len(self.custom_param_widgets)}"] = param_widget

    def delete_parameter(self, widget):
        widget.setParent(None)

        keys_to_remove = [k for k, v in self.custom_param_widgets.items() if v == widget]
        for key in keys_to_remove:
            del self.custom_param_widgets[key]

    def save_data(self):
        self.machine_data['name'] = self.name_edit.text()
        self.machine_data['ID'] = self.id_edit.text()
        self.machine_data['work_type'] = self.work_type_edit.text()
        self.machine_data['special_equipment'] = self.special_equipment_edit.text()
        self.machine_data['capacity'] = self.capacity_spin.value()
        self.machine_data['work_speed_range'] = [self.work_speed_spin.value()]
        self.machine_data['work_fuel'] = self.work_fuel_spin.value()

        for widget in self.custom_param_widgets.values():
            if hasattr(widget, 'name_edit') and hasattr(widget, 'value_edit'):
                param_name = widget.name_edit.text()
                param_value = widget.value_edit.text()

                try:
                    if '.' in param_value:
                        param_value = float(param_value)
                    else:
                        param_value = int(param_value)
                except ValueError:
                    pass

                self.machine_data[param_name] = param_value

        QMessageBox.information(self, "Save Successful", "Machinery configuration saved.")
        self.accept()

    def get_machine_data(self):
        return self.machine_data

class AddMachineDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.new_machine_data = None
        self.new_machine_key = None
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle("Add New Machine")
        self.setFixedSize(520, 600)
        self.setModal(True)

        layout = QVBoxLayout()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)

        key_group = QGroupBox("Machine Identity")
        key_layout = QFormLayout()

        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText("e.g. new_harvester (letters/digits/underscore only)")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. 联合收获机")
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("e.g. 型号ABC-100")
        self.work_type_edit = QLineEdit()
        self.work_type_edit.setPlaceholderText("e.g. 采收")
        self.special_equipment_edit = QLineEdit()
        self.special_equipment_edit.setPlaceholderText("e.g. 储粮装置（可选）")

        key_layout.addRow("Machine Key *:", self.key_edit)
        key_layout.addRow("Name *:", self.name_edit)
        key_layout.addRow("Model/ID *:", self.id_edit)
        key_layout.addRow("Work Type *:", self.work_type_edit)
        key_layout.addRow("Special Equipment:", self.special_equipment_edit)
        key_group.setLayout(key_layout)
        scroll_layout.addWidget(key_group)

        work_group = QGroupBox("Work Parameters")
        work_layout = QFormLayout()

        self.capacity_spin = QSpinBox()
        self.capacity_spin.setRange(1, 200)
        self.capacity_spin.setValue(1)

        self.work_speed_spin = QDoubleSpinBox()
        self.work_speed_spin.setRange(0.0, 999.0)
        self.work_speed_spin.setDecimals(1)
        self.work_speed_spin.setValue(5.0)
        self.work_speed_spin.setSuffix(" mu/h")

        self.work_fuel_spin = QDoubleSpinBox()
        self.work_fuel_spin.setRange(0.0, 999.0)
        self.work_fuel_spin.setDecimals(1)
        self.work_fuel_spin.setValue(10.0)
        self.work_fuel_spin.setSuffix(" L/h")

        self.road_speed_spin = QDoubleSpinBox()
        self.road_speed_spin.setRange(0.0, 200.0)
        self.road_speed_spin.setDecimals(1)
        self.road_speed_spin.setValue(20.0)
        self.road_speed_spin.setSuffix(" km/h")

        self.road_fuel_spin = QDoubleSpinBox()
        self.road_fuel_spin.setRange(0.0, 999.0)
        self.road_fuel_spin.setDecimals(1)
        self.road_fuel_spin.setValue(5.0)
        self.road_fuel_spin.setSuffix(" L/h")

        self.refuel_time_spin = QDoubleSpinBox()
        self.refuel_time_spin.setRange(0.0, 24.0)
        self.refuel_time_spin.setDecimals(2)
        self.refuel_time_spin.setValue(0.5)
        self.refuel_time_spin.setSuffix(" h")

        self.oil_capacity_spin = QDoubleSpinBox()
        self.oil_capacity_spin.setRange(0.0, 9999.0)
        self.oil_capacity_spin.setDecimals(1)
        self.oil_capacity_spin.setValue(100.0)
        self.oil_capacity_spin.setSuffix(" L")

        self.safe_oil_spin = QDoubleSpinBox()
        self.safe_oil_spin.setRange(0.0, 9999.0)
        self.safe_oil_spin.setDecimals(1)
        self.safe_oil_spin.setValue(20.0)
        self.safe_oil_spin.setSuffix(" L")

        work_layout.addRow("Quantity *:", self.capacity_spin)
        work_layout.addRow("Work Speed:", self.work_speed_spin)
        work_layout.addRow("Work Fuel:", self.work_fuel_spin)
        work_layout.addRow("Road Speed:", self.road_speed_spin)
        work_layout.addRow("Road Fuel:", self.road_fuel_spin)
        work_layout.addRow("Refuel Time:", self.refuel_time_spin)
        work_layout.addRow("Oil Capacity:", self.oil_capacity_spin)
        work_layout.addRow("Safe Oil Threshold:", self.safe_oil_spin)
        work_group.setLayout(work_layout)
        scroll_layout.addWidget(work_group)

        scroll_layout.addStretch()
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)

        btn_layout = QHBoxLayout()
        ok_btn = QPushButton("Add Machine")
        cancel_btn = QPushButton("Cancel")
        ok_btn.clicked.connect(self.on_confirm)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addStretch()
        btn_layout.addWidget(ok_btn)
        btn_layout.addWidget(cancel_btn)
        layout.addLayout(btn_layout)

        self.setLayout(layout)

    def on_confirm(self):
        import re

        machine_key = self.key_edit.text().strip()
        name = self.name_edit.text().strip()
        model_id = self.id_edit.text().strip()
        work_type = self.work_type_edit.text().strip()

        if not machine_key:
            QMessageBox.warning(self, "Input Error", "Machine Key is required.")
            return
        if not re.match(r'^[a-zA-Z0-9_]+$', machine_key):
            QMessageBox.warning(self, "Input Error",
                                "Machine Key can only contain letters, digits, and underscores.")
            return
        if not name:
            QMessageBox.warning(self, "Input Error", "Name is required.")
            return
        if not work_type:
            QMessageBox.warning(self, "Input Error", "Work Type is required.")
            return

        self.new_machine_key = machine_key
        self.new_machine_data = {
            'capacity': self.capacity_spin.value(),
            'name': name,
            'ID': model_id,
            'work_type': work_type,
            'special_equipment': self.special_equipment_edit.text().strip(),
            'work_speed_range': [self.work_speed_spin.value()],
            'work_area_range': [],
            'work_fuel': self.work_fuel_spin.value(),
            'road_fuel': self.road_fuel_spin.value(),
            'road_speed': self.road_speed_spin.value(),
            'refuel_time': self.refuel_time_spin.value(),
            'safe_oil_threshold': self.safe_oil_spin.value(),
            'oil_capacity': self.oil_capacity_spin.value(),
        }
        self.accept()

    def get_machine_key(self):
        return self.new_machine_key

    def get_machine_data(self):
        return self.new_machine_data
