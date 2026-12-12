import json
import os
from PyQt5.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QLabel,
                             QGridLayout, QWidget, QSizePolicy)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QPixmap, QColor, QPainter
from datetime import datetime


class MachineStatusCard(QFrame):
    STATUS_COLORS = {
        'IDLE': '#4CAF50',
        'WORKING': '#2196F3',
        'REFUELING': '#FF9800',
        'MOVING': '#9C27B0',
        'PAUSED': '#FFC107',
        'ERROR': '#F44336',
        'OFFLINE': '#9E9E9E',
        'ALLOCATED_WAITING': '#00BCD4'
    }

    STATUS_TEXT = {
        'IDLE': '空闲',
        'WORKING': '作业中',
        'REFUELING': '加油中',
        'MOVING': '移动中',
        'PAUSED': '暂停',
        'ERROR': '故障',
        'OFFLINE': '离线',
        'ALLOCATED_WAITING': '已分配等待'
    }

    CHINESE_TO_ENGLISH_STATUS = {
        '空闲': 'IDLE',
        '作业中': 'WORKING',
        '加油中': 'REFUELING',
        '移动中': 'MOVING',
        '暂停': 'PAUSED',
        '故障': 'ERROR',
        '离线': 'OFFLINE',
        '已分配等待': 'ALLOCATED_WAITING'
    }

    def __init__(self, machine_data, parent=None):
        super().__init__(parent)
        self.machine_data = machine_data
        self.init_ui()

    @staticmethod
    def normalize_status(status):
        if not status:
            return 'OFFLINE'

        if status in MachineStatusCard.STATUS_COLORS:
            return status

        if status in MachineStatusCard.CHINESE_TO_ENGLISH_STATUS:
            return MachineStatusCard.CHINESE_TO_ENGLISH_STATUS[status]

        return 'OFFLINE'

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

        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        self.setFixedWidth(320)

        layout = QVBoxLayout(self)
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
        self.image_label.setText("🚜")
        layout.addWidget(self.image_label, 0, Qt.AlignCenter)

        self.create_info_section(layout)

        self._load_machine_image()

    def create_info_section(self, parent_layout):
        machine_name = self.machine_data.get('machine_name')
        if machine_name:
            self.id_label = QLabel(machine_name)
        else:
            machine_id = self.machine_data.get('machine_id', '未知')
            self.id_label = QLabel(f"Machine {machine_id}")
        self.id_label.setAlignment(Qt.AlignCenter)
        id_font = QFont()
        id_font.setPointSize(12)
        id_font.setBold(True)
        self.id_label.setFont(id_font)
        parent_layout.addWidget(self.id_label)

        line = QLabel()
        line.setFixedHeight(1)
        line.setStyleSheet("background-color: #e0e0e0;")
        parent_layout.addWidget(line)

        title_layout = QHBoxLayout()

        machine_model = self.machine_data.get('machine_model', '未知')
        type_label = QLabel(machine_model)
        type_label.setStyleSheet("color: #333; font-size: 13px;")
        title_layout.addWidget(type_label)

        title_layout.addStretch()

        status = self.normalize_status(self.machine_data.get('status', 'OFFLINE'))
        status_text = self.STATUS_TEXT.get(status, '未知')
        status_color = self.STATUS_COLORS.get(status, '#9E9E9E')

        self.status_label = QLabel(status_text)
        self.status_label.setStyleSheet(f"""
            QLabel {{
                background-color: {status_color};
                color: white;
                padding: 6px 15px;
                border-radius: 12px;
                font-weight: bold;
                font-size: 12px;
            }}
        """)
        title_layout.addWidget(self.status_label)

        parent_layout.addLayout(title_layout)

        grid_layout = QGridLayout()
        grid_layout.setSpacing(5)

        position = self.machine_data.get('position', [0, 0])
        if position is None or not isinstance(position, (list, tuple)) or len(position) < 2:
            position = [0, 0]

        x = position[0] if position[0] is not None else 0
        y = position[1] if position[1] is not None else 0
        position_text = f"({x:.1f}, {y:.1f})"
        self.position_value = self.add_info_row(grid_layout, 0, "位置:", position_text)

        fuel_level = self.machine_data.get('fuel_level', 0)
        if fuel_level is None:
            fuel_level = 0
        fuel_text = f"{fuel_level:.1f}L"
        fuel_color = "#F44336" if fuel_level < 20 else "#333"
        self.fuel_value = self.add_info_row(grid_layout, 1, "油量:", fuel_text, fuel_color)

        current_task = self.machine_data.get('current_task')
        if current_task and isinstance(current_task, dict):
            task_text = f"地块 {current_task.get('plot_id', '未知')}"
        else:
            task_text = "无任务"
        self.task_value = self.add_info_row(grid_layout, 2, "任务:", task_text)

        parent_layout.addLayout(grid_layout)

        update_time = self.machine_data.get('update_time', '')
        time_label = QLabel(f"Updated: {update_time}")
        time_label.setStyleSheet("""
            color: #333;
            font-size: 14px;
            font-weight: bold;
            background-color: #f5f5f5;
            border: 1px solid #e0e0e0;
            border-radius: 4px;
            padding: 5px 10px;
        """)
        time_label.setAlignment(Qt.AlignCenter)
        parent_layout.addWidget(time_label)
        self.time_label = time_label

    def add_info_row(self, layout, row, label_text, value_text, value_color="#333"):
        label = QLabel(label_text)
        label.setStyleSheet("color: #333; font-size: 14px;")
        layout.addWidget(label, row, 0)

        value = QLabel(value_text)
        value.setStyleSheet(f"color: {value_color}; font-weight: bold; font-size: 14px;")
        layout.addWidget(value, row, 1)

        return value

    def load_image_from_config(self):
        try:
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            config_path = os.path.join(project_root, "machine_images", "machine_images_config.json")
            legacy_config_path = os.path.join(project_root, "machine_images_config.json")

            if not os.path.exists(config_path) and os.path.exists(legacy_config_path):
                config_path = legacy_config_path

            if not os.path.exists(config_path):
                print(f"[INFO] 未找到农机具图片配置文件: {config_path}")
                return None

            with open(config_path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            machine_type = self.machine_data.get('machine_type')

            if not machine_type:
                print(f"[INFO] 农机数据中缺少 machine_type")
                return None

            if machine_type in data:
                relative_path = data[machine_type]
                abs_path = self._get_absolute_path(relative_path)

                if os.path.exists(abs_path):
                    print(f"[INFO] 找到农机具图片配置: {machine_type} -> {abs_path}")
                    return abs_path
                else:
                    print(f"[WARNING] 图片文件不存在: {abs_path}")
                    return None
            else:
                print(f"[INFO] 配置文件中未找到农机具类型: {machine_type}")
                return None

        except Exception as e:
            print(f"[ERROR] 读取图片配置失败: {e}")
            return None

    def _get_absolute_path(self, relative_path: str) -> str:
        if not relative_path:
            return ""

        try:
            relative_path = relative_path.replace('\\', os.sep).replace('/', os.sep)

            if os.path.isabs(relative_path):
                return relative_path

            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

            abs_path = os.path.join(project_root, relative_path)

            return os.path.normpath(abs_path)

        except Exception as e:
            print(f"[ERROR] 路径转换失败: {e}")
            return relative_path

    def display_image(self, image_path: str):
        try:
            pixmap = QPixmap(image_path)

            if pixmap.isNull():
                print(f"[WARNING] 无法加载图片: {image_path}")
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
            print(f"[INFO] 成功显示图片: {image_path}")

        except Exception as e:
            print(f"[ERROR] 显示图片失败: {e}")

    def _load_machine_image(self):
        try:
            image_path = self.load_image_from_config()

            if image_path:
                self.display_image(image_path)
            else:
                print(f"[INFO] 农机具 {self.machine_data.get('machine_type', 'unknown')} 未配置图片，使用默认图标")

        except Exception as e:
            print(f"[ERROR] 自动加载农机具图片失败: {e}")

    def update_data(self, machine_data):
        self.machine_data = machine_data

        status = self.normalize_status(machine_data.get('status', 'OFFLINE'))
        status_text = self.STATUS_TEXT.get(status, '未知')
        status_color = self.STATUS_COLORS.get(status, '#9E9E9E')

        self.status_label.setText(status_text)
        self.status_label.setStyleSheet(f"""
            QLabel {{
                background-color: {status_color};
                color: white;
                padding: 6px 15px;
                border-radius: 12px;
                font-weight: bold;
                font-size: 12px;
            }}
        """)

        position = machine_data.get('position', [0, 0])
        if position is None or not isinstance(position, (list, tuple)) or len(position) < 2:
            position = [0, 0]

        x = position[0] if position[0] is not None else 0
        y = position[1] if position[1] is not None else 0
        self.position_value.setText(f"({x:.1f}, {y:.1f})")

        fuel_level = machine_data.get('fuel_level', 0)
        if fuel_level is None:
            fuel_level = 0
        fuel_color = "#F44336" if fuel_level < 20 else "#333"
        self.fuel_value.setText(f"{fuel_level:.1f}L")
        self.fuel_value.setStyleSheet(f"color: {fuel_color}; font-weight: bold; font-size: 14px;")

        current_task = machine_data.get('current_task')
        if current_task and isinstance(current_task, dict):
            task_text = f"地块 {current_task.get('plot_id', '未知')}"
        else:
            task_text = "无任务"
        self.task_value.setText(task_text)

        update_time = machine_data.get('update_time', '')
        self.time_label.setText(f"Updated: {update_time}")
