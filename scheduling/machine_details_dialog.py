from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                             QGroupBox, QGridLayout, QPushButton)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QColor
import sys
import os

class MachineDetailsDialog(QDialog):
    TASK_TYPE_MAPPING = {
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
        '无': 'None',
        '未知任务': 'Unknown Task',
    }

    STATUS_MAPPING = {
        '空闲': 'Idle',
        '作业中': 'Working',
        '加油中': 'Refueling',
        '返回中': 'Returning',
        '等待': 'Waiting',
        '已完成': 'Completed',
        '未分配': 'Unassigned',
    }

    def __init__(self, machine_info: dict, parent=None):
        super().__init__(parent)
        self.machine_info = machine_info
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle(f"Machine Details - {self.machine_info.get('name', '')}")
        self.setModal(True)
        self.setMinimumSize(450, 400)
        self.setMaximumWidth(500)

        layout = QVBoxLayout(self)

        basic_group = QGroupBox("Basic Info")
        basic_layout = QGridLayout()

        basic_layout.addWidget(QLabel("Machine Name:"), 0, 0)
        name_label = QLabel(self.machine_info.get('name', ''))
        name_label.setStyleSheet("font-weight: bold; color: #2c3e50;")
        basic_layout.addWidget(name_label, 0, 1)

        basic_layout.addWidget(QLabel("Model:"), 1, 0)
        model_label = QLabel(self.machine_info.get('model', ''))
        model_label.setStyleSheet("font-weight: bold; color: #2c3e50;")
        basic_layout.addWidget(model_label, 1, 1)

        basic_layout.addWidget(QLabel("Current Status:"), 2, 0)
        status_text = self.machine_info.get('status', '')
        status_label = QLabel(self.STATUS_MAPPING.get(status_text, status_text))
        if status_text == '空闲':
            status_label.setStyleSheet("font-weight: bold; color: green;")
        elif status_text == '作业中':
            status_label.setStyleSheet("font-weight: bold; color: blue;")
        else:
            status_label.setStyleSheet("font-weight: bold; color: #2c3e50;")
        basic_layout.addWidget(status_label, 2, 1)

        basic_layout.addWidget(QLabel("Current Task:"), 3, 0)

        task_value = self.machine_info.get('current_task', 'None')
        if isinstance(task_value, dict):
            task_type = task_value.get('task_type', 'Unknown Task')
            task_type_cn = self._convert_task_type_to_english(task_type)
            plot_id = task_value.get('plot_id')
            if plot_id:
                task_text = f"{task_type_cn} (Plot {plot_id})"
            else:
                task_text = task_type_cn
        elif task_value is None or task_value == '':
            task_text = 'None'
        else:
            task_text = str(task_value)

            for source, target in self.TASK_TYPE_MAPPING.items():
                task_text = task_text.replace(source, target)
            task_text = task_text.replace('地块', 'Plot ')

        task_label = QLabel(task_text)
        basic_layout.addWidget(task_label, 3, 1)

        basic_group.setLayout(basic_layout)
        layout.addWidget(basic_group)

        params_group = QGroupBox("Recommended Operation Parameters")
        params_layout = QGridLayout()

        machine_params = self.get_machine_parameters()

        row = 0

        if 'Sowing_depth' in machine_params:
            params_layout.addWidget(QLabel("Sowing Depth:"), row, 0)
            depth_text = f"{machine_params['Sowing_depth']} cm"
            params_layout.addWidget(QLabel(depth_text), row, 1)
            row += 1
        elif 'sowing_depth' in machine_params:
            params_layout.addWidget(QLabel("Sowing Depth:"), row, 0)
            depth_text = f"{machine_params['sowing_depth']} cm"
            params_layout.addWidget(QLabel(depth_text), row, 1)
            row += 1

        if 'line_count' in machine_params:
            params_layout.addWidget(QLabel("Row Count:"), row, 0)
            params_layout.addWidget(QLabel(str(machine_params['line_count'])), row, 1)
            row += 1

        if 'line_spacing' in machine_params:
            params_layout.addWidget(QLabel("Row Spacing:"), row, 0)
            spacing_text = f"{machine_params['line_spacing']} cm"
            params_layout.addWidget(QLabel(spacing_text), row, 1)
            row += 1

        if 'furrow_width' in machine_params:
            params_layout.addWidget(QLabel("Ridge Width:"), row, 0)
            furrow_text = f"{machine_params['furrow_width']} cm"
            params_layout.addWidget(QLabel(furrow_text), row, 1)
            row += 1

        if 'plant_spacing' in machine_params:
            params_layout.addWidget(QLabel("Plant Spacing:"), row, 0)
            plant_text = f"{machine_params['plant_spacing']} cm"
            params_layout.addWidget(QLabel(plant_text), row, 1)
            row += 1

        if 'pesticide_application_rate' in machine_params:
            params_layout.addWidget(QLabel("Pesticide Application Rate:"), row, 0)
            pest_text = f"{machine_params['pesticide_application_rate']} L/mu"
            params_layout.addWidget(QLabel(pest_text), row, 1)
            row += 1

        if 'flight_altitude' in machine_params:
            params_layout.addWidget(QLabel("Flight Altitude:"), row, 0)
            alt_text = f"{machine_params['flight_altitude']} m"
            params_layout.addWidget(QLabel(alt_text), row, 1)
            row += 1

        if 'work_capacity' in machine_params:
            params_layout.addWidget(QLabel("Work Capacity:"), row, 0)
            capacity_text = f"{machine_params['work_capacity']} kg"
            params_layout.addWidget(QLabel(capacity_text), row, 1)
            row += 1

        params_group.setLayout(params_layout)
        layout.addWidget(params_group)

        button_layout = QHBoxLayout()
        button_layout.addStretch()

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        close_btn.setMinimumWidth(100)
        close_btn.setStyleSheet("""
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
        button_layout.addWidget(close_btn)

        layout.addLayout(button_layout)

        self.adjustSize()

    @staticmethod
    def _convert_task_type_to_english(task_type):
        if isinstance(task_type, list):
            task_names = [MachineDetailsDialog.TASK_TYPE_MAPPING.get(t, t) for t in task_type]
            return ', '.join(task_names)
        else:
            return MachineDetailsDialog.TASK_TYPE_MAPPING.get(task_type, task_type)

    def get_machine_parameters(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
            import farm_inputs.farm_resources_config as farm_resources_config

            machine_type = self.machine_info.get('machine_type', '')

            if machine_type in farm_resources_config.MACHINE_CAPACITY_CONFIG:
                return farm_resources_config.MACHINE_CAPACITY_CONFIG[machine_type]

            return {}

        except Exception as e:
            print(f"Error loading machine_materials parameters: {e}")
            return {}
