import hashlib
import json
import os

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.machine_card import ImageCropperDialog


CATEGORY_LABELS = {
    "fertilizer": "Fertilizer",
    "pesticide": "Pesticide",
    "seed": "Seed",
}

CATEGORY_UNITS = {
    "fertilizer": "kg",
    "pesticide": "bottles",
    "seed": "克",
}


def normalized_material_unit(category, unit=None):
    if category == "seed":
        return CATEGORY_UNITS["seed"]
    return (unit or "").strip() or CATEGORY_UNITS.get(category, "")

BUTTON_STYLE = """
    QPushButton {
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                   stop:0 #5DADE2, stop:0.5 #3498db, stop:1 #2980b9);
        color: white;
        border: 1px solid rgba(255, 255, 255, 0.3);
        border-top: 1px solid rgba(255, 255, 255, 0.5);
        padding: 10px 20px;
        border-radius: 10px;
        font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", -apple-system, system-ui, sans-serif;
        font-size: 14px;
        font-weight: 700;
        letter-spacing: 0.8px;
        min-height: 18px;
    }
    QPushButton:hover {
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                   stop:0 #3498db, stop:0.5 #2980b9, stop:1 #21618c);
        border: 1px solid rgba(255, 255, 255, 0.4);
        border-top: 1px solid rgba(255, 255, 255, 0.6);
    }
    QPushButton:pressed {
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                   stop:0 #21618c, stop:0.5 #2471a3, stop:1 #1f618d);
        border: 1px solid rgba(0, 0, 0, 0.3);
        padding: 11px 20px 9px 20px;
    }
    QPushButton:disabled {
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                   stop:0 #b0b0b0, stop:0.5 #95a5a6, stop:1 #7f8c8d);
        color: rgba(255, 255, 255, 0.5);
        border: 1px solid rgba(255, 255, 255, 0.2);
    }
"""


class MaterialStockCard(QFrame):
    detail_clicked = pyqtSignal(dict)
    delete_requested = pyqtSignal(dict)

    def __init__(self, material_data, parent=None):
        super().__init__(parent)
        self.material_data = dict(material_data)
        self.image_path = None
        self.image_label = None
        self.name_label = None
        self.category_value = None
        self.stock_value = None
        self.unit_value = None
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
        self.image_label.setText("🛒\nClick to add image")
        self.image_label.setCursor(Qt.PointingHandCursor)
        self.image_label.mousePressEvent = self.on_image_click
        layout.addWidget(self.image_label, 0, Qt.AlignCenter)

        self.name_label = QLabel(self.material_data.get("name", "N/A"))
        self.name_label.setAlignment(Qt.AlignCenter)
        name_font = QFont()
        name_font.setPointSize(12)
        name_font.setBold(True)
        self.name_label.setFont(name_font)
        layout.addWidget(self.name_label)

        line = QLabel()
        line.setFixedHeight(1)
        line.setStyleSheet("background-color: #e0e0e0;")
        layout.addWidget(line)

        self.create_info_section(layout)

        button_layout = QHBoxLayout()
        detail_btn = QPushButton("View Details")
        detail_btn.clicked.connect(self.on_detail_clicked)
        detail_btn.setStyleSheet(BUTTON_STYLE)
        button_layout.addWidget(detail_btn)
        layout.addLayout(button_layout)

        self.setLayout(layout)

    def create_info_section(self, parent_layout):
        info_layout = QGridLayout()
        info_layout.setSpacing(5)

        self.category_value = QLabel(self._category_text())
        self.category_value.setStyleSheet("color: #333; font-weight: bold;")
        info_layout.addWidget(QLabel("Type:"), 0, 0)
        info_layout.addWidget(self.category_value, 0, 1)

        self.stock_value = QLabel(self._stock_text())
        self.stock_value.setStyleSheet("color: #333; font-weight: bold;")
        info_layout.addWidget(QLabel("Stock:"), 1, 0)
        info_layout.addWidget(self.stock_value, 1, 1)

        self.unit_value = QLabel(self._unit_text())
        self.unit_value.setStyleSheet("color: #333; font-weight: bold;")
        info_layout.addWidget(QLabel("Unit:"), 2, 0)
        info_layout.addWidget(self.unit_value, 2, 1)

        parent_layout.addLayout(info_layout)

    def _category_text(self):
        category = self.material_data.get("category", "")
        return CATEGORY_LABELS.get(category, category or "Material")

    def _quantity(self):
        try:
            return float(self.material_data.get("quantity", 0.0) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _stock_text(self):
        quantity = self._quantity()
        if quantity == int(quantity):
            return str(int(quantity))
        return str(round(quantity, 2))

    def _unit_text(self):
        category = self.material_data.get("category", "")
        return normalized_material_unit(category, self.material_data.get("unit"))

    def on_detail_clicked(self):
        self.detail_clicked.emit(dict(self.material_data))

    def update_display(self, material_data=None, old_image_key=None):
        if material_data is not None:
            self.material_data = dict(material_data)

        if self.name_label:
            self.name_label.setText(self.material_data.get("name", "N/A"))
        if self.category_value:
            self.category_value.setText(self._category_text())
        if self.stock_value:
            self.stock_value.setText(self._stock_text())
        if self.unit_value:
            self.unit_value.setText(self._unit_text())

        if old_image_key and old_image_key != self._image_key() and self.image_path:
            self.auto_save_image_config(old_image_key=old_image_key)

    def on_image_click(self, event):
        self.load_image()

    def load_image(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                "Select Material Image",
                "",
                "Image Files (*.png *.jpg *.jpeg *.bmp *.gif)"
            )

            if not file_path:
                return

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
            QMessageBox.warning(self, "Error", f"An error occurred while loading the image: {str(e)}")

    def set_pixmap(self, pixmap):
        try:
            if pixmap.isNull():
                return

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
            print(f"[ERROR] Failed to set material image: {e}")

    def set_image(self, image_path):
        try:
            pixmap = QPixmap(image_path)
            if pixmap.isNull():
                return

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
            print(f"[ERROR] Failed to load material image: {e}")

    def _image_key(self, data=None):
        data = data or self.material_data
        return f"{data.get('category', '')}:{data.get('name', '')}"

    def _project_root(self):
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _get_relative_path(self, absolute_path):
        try:
            return os.path.relpath(absolute_path, self._project_root())
        except Exception:
            return absolute_path

    def _get_absolute_path(self, relative_path):
        if not relative_path:
            return ""
        if os.path.isabs(relative_path):
            return relative_path
        return os.path.abspath(os.path.join(self._project_root(), relative_path))

    def _save_cropped_image(self, pixmap):
        try:
            images_dir = os.path.join(self._project_root(), "material_images")
            os.makedirs(images_dir, exist_ok=True)

            key_hash = hashlib.md5(self._image_key().encode("utf-8")).hexdigest()
            file_path = os.path.join(images_dir, f"{key_hash}.png")
            if pixmap.save(file_path, "PNG"):
                self.image_path = file_path
                return True
            return False
        except Exception as e:
            print(f"[ERROR] Failed to save material image: {e}")
            return False

    def auto_save_image_config(self, old_image_key=None):
        try:
            config_path = os.path.join(self._project_root(), "material_images_config.json")
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                data = {}

            current_key = self._image_key()
            if old_image_key and old_image_key != current_key:
                data.pop(old_image_key, None)

            if self.image_path:
                data[current_key] = self._get_relative_path(self.image_path)
            else:
                data.pop(current_key, None)

            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[ERROR] Failed to save material image config: {e}")

    def auto_load_image_config(self):
        try:
            config_path = os.path.join(self._project_root(), "material_images_config.json")
            if not os.path.exists(config_path):
                return

            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            relative_path = data.get(self._image_key())
            if not relative_path:
                return

            abs_path = self._get_absolute_path(relative_path)
            if os.path.exists(abs_path):
                pixmap = QPixmap(abs_path)
                if pixmap.isNull():
                    return
                self.image_label.setPixmap(pixmap.scaled(
                    160, 120,
                    Qt.KeepAspectRatioByExpanding,
                    Qt.SmoothTransformation
                ))
                self.image_label.setText("")
                self.image_path = abs_path
        except Exception as e:
            print(f"[ERROR] Failed to load material image config: {e}")

    def _init_delete_btn(self):
        self.delete_btn = QPushButton("X", self)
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

    def set_delete_mode(self, enabled):
        if self.delete_btn:
            self.delete_btn.setVisible(enabled)

    def on_delete_clicked(self):
        self.delete_requested.emit(dict(self.material_data))

class MaterialDetailDialog(QDialog):
    def __init__(self, material_data, parent=None):
        super().__init__(parent)
        self.material_data = dict(material_data)
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle(f"{self.material_data.get('name', 'Material')} - Detailed Configuration")
        self.setFixedSize(520, 420)
        self.setModal(True)

        layout = QVBoxLayout()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)

        basic_group = QGroupBox("Basic Info")
        basic_layout = QFormLayout()

        self.category_label = QLabel(CATEGORY_LABELS.get(
            self.material_data.get("category", ""),
            self.material_data.get("category", "")
        ))
        self.name_edit = QLineEdit(self.material_data.get("name", ""))

        self.quantity_spin = QDoubleSpinBox()
        self.quantity_spin.setRange(0.0, 1_000_000_000.0)
        self.quantity_spin.setDecimals(2)
        self.quantity_spin.setSingleStep(1.0)
        self.quantity_spin.setValue(float(self.material_data.get("quantity", 0.0) or 0.0))

        category = self.material_data.get("category", "")
        self.unit_edit = QLineEdit(normalized_material_unit(category, self.material_data.get("unit")))
        if category == "seed":
            self.unit_edit.setReadOnly(True)

        basic_layout.addRow("Material Type:", self.category_label)
        basic_layout.addRow("Material Name:", self.name_edit)
        basic_layout.addRow("Stock:", self.quantity_spin)
        basic_layout.addRow("Unit:", self.unit_edit)

        basic_group.setLayout(basic_layout)
        scroll_layout.addWidget(basic_group)
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)

        button_layout = QHBoxLayout()
        button_layout.addStretch()

        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self.save_data)
        save_btn.setStyleSheet(BUTTON_STYLE)
        button_layout.addWidget(save_btn)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        cancel_btn.setStyleSheet(BUTTON_STYLE)
        button_layout.addWidget(cancel_btn)

        layout.addLayout(button_layout)
        self.setLayout(layout)

    def save_data(self):
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Invalid Input", "Material name cannot be empty.")
            return

        self.material_data["name"] = name
        self.material_data["quantity"] = float(self.quantity_spin.value())
        self.material_data["unit"] = normalized_material_unit(
            self.material_data.get("category", ""),
            self.unit_edit.text()
        )
        self.accept()

    def get_material_data(self):
        return dict(self.material_data)

class AddMaterialStockDialog(QDialog):
    def __init__(self, category, parent=None):
        super().__init__(parent)
        self.category = category
        self.setWindowTitle(f"Add {CATEGORY_LABELS.get(category, 'Material')}")
        self.setModal(True)
        self.init_ui()

    def init_ui(self):
        self.setFixedSize(420, 240)
        layout = QVBoxLayout()
        form = QFormLayout()

        self.category_label = QLabel(CATEGORY_LABELS.get(self.category, self.category))
        form.addRow("Type:", self.category_label)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Material name")
        form.addRow("Name:", self.name_edit)

        self.quantity_spin = QDoubleSpinBox()
        self.quantity_spin.setRange(0.0, 1_000_000_000.0)
        self.quantity_spin.setDecimals(2)
        self.quantity_spin.setSingleStep(1.0)
        form.addRow("Stock:", self.quantity_spin)

        self.unit_edit = QLineEdit(normalized_material_unit(self.category))
        if self.category == "seed":
            self.unit_edit.setReadOnly(True)
        form.addRow("Unit:", self.unit_edit)

        layout.addLayout(form)

        button_layout = QHBoxLayout()
        button_layout.addStretch()

        ok_btn = QPushButton("OK")
        ok_btn.clicked.connect(self.accept)
        ok_btn.setStyleSheet(BUTTON_STYLE)
        button_layout.addWidget(ok_btn)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        cancel_btn.setStyleSheet(BUTTON_STYLE)
        button_layout.addWidget(cancel_btn)

        layout.addLayout(button_layout)
        self.setLayout(layout)

    def accept(self):
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Invalid Input", "Material name cannot be empty.")
            return
        super().accept()

    def get_material_data(self):
        return {
            "category": self.category,
            "name": self.name_edit.text().strip(),
            "quantity": float(self.quantity_spin.value()),
            "unit": normalized_material_unit(self.category, self.unit_edit.text()),
        }
