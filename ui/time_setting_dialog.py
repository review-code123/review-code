from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QPushButton,
                             QLabel, QRadioButton, QButtonGroup, QDateTimeEdit,
                             QGroupBox)
from PyQt5.QtCore import Qt, QDateTime
from PyQt5.QtGui import QFont
from datetime import datetime


class TimeSettingDialog(QDialog):
    def __init__(self, time_manager, parent=None):
        super().__init__(parent)
        self.time_manager = time_manager
        self.setWindowTitle("Time Settings")
        self.init_ui()
        self.setup_window_size()

    def init_ui(self):
        layout = QVBoxLayout(self)

        mode_group = QGroupBox("Time Mode")
        mode_layout = QVBoxLayout(mode_group)

        self.button_group = QButtonGroup(self)

        self.system_time_radio = QRadioButton("Use System Time")
        self.button_group.addButton(self.system_time_radio, 1)
        mode_layout.addWidget(self.system_time_radio)

        self.planning_time_radio = QRadioButton("Use Planning Clock")
        self.button_group.addButton(self.planning_time_radio, 2)
        mode_layout.addWidget(self.planning_time_radio)

        if self.time_manager.get_time_mode() == "system":
            self.system_time_radio.setChecked(True)
        else:
            self.planning_time_radio.setChecked(True)

        layout.addWidget(mode_group)

        time_group = QGroupBox("Planning Date and Time")
        time_layout = QVBoxLayout(time_group)

        datetime_layout = QHBoxLayout()
        datetime_label = QLabel("Set Time：")
        datetime_layout.addWidget(datetime_label)

        self.datetime_edit = QDateTimeEdit()
        self.datetime_edit.setCalendarPopup(True)
        self.datetime_edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")

        current_time = self.time_manager.get_current_time()
        qdt = QDateTime(current_time.year, current_time.month, current_time.day,
                       current_time.hour, current_time.minute, current_time.second)
        self.datetime_edit.setDateTime(qdt)

        datetime_layout.addWidget(self.datetime_edit)
        datetime_layout.addStretch()
        time_layout.addLayout(datetime_layout)

        help_label = QLabel("The planning clock starts at the selected date and advances in real time.")
        time_layout.addWidget(help_label)

        layout.addWidget(time_group)

        layout.addStretch()

        button_layout = QHBoxLayout()
        button_layout.addStretch()

        ok_btn = QPushButton("OK")
        ok_btn.clicked.connect(self.apply_settings)
        ok_btn.setStyleSheet("""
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
        button_layout.addWidget(ok_btn)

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

        self.system_time_radio.toggled.connect(self.update_datetime_edit_state)
        self.update_datetime_edit_state()

    def update_datetime_edit_state(self):
        use_planning_clock = self.planning_time_radio.isChecked()
        self.datetime_edit.setEnabled(use_planning_clock)

    def apply_settings(self):
        if self.system_time_radio.isChecked():
            self.time_manager.set_time_mode("system")
        else:

            qdt = self.datetime_edit.dateTime()
            planning_time = datetime(
                qdt.date().year(),
                qdt.date().month(),
                qdt.date().day(),
                qdt.time().hour(),
                qdt.time().minute(),
                qdt.time().second()
            )
            self.time_manager.set_planning_time(planning_time)

        self.accept()

    def setup_window_size(self):
        self.setFixedSize(450, 350)
