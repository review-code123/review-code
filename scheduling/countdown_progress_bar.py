from PyQt5.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QProgressBar, QLabel
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont
from math import isfinite


class CountdownProgressBar(QWidget):
    time_completed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.total_time = 0.0
        self.remaining_time = 0.0
        self.is_active = False
        self.percentage_mode = False
        self.progress_value = 0.0

        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)

        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(16)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                border: 1px solid #cccccc;
                border-radius: 8px;
                background-color: #f0f0f0;
            }
            QProgressBar::chunk {
                border-radius: 7px;
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                         stop:0 #4CAF50, stop:1 #45a049);
            }
        """)

        time_layout = QHBoxLayout()
        time_layout.setContentsMargins(0, 0, 0, 0)

        self.time_label = QLabel("无")
        self.time_label.setAlignment(Qt.AlignCenter)
        self.time_label.setFont(QFont("微软雅黑", 9))
        self.time_label.setStyleSheet("color: #666666; font-weight: bold;")

        time_layout.addWidget(self.time_label)

        layout.addWidget(self.progress_bar)
        layout.addLayout(time_layout)

    def set_countdown(self, total_hours: float, remaining_hours: float = None):
        self.percentage_mode = False
        self.total_time = max(0.0, total_hours)

        if remaining_hours is None:
            self.remaining_time = self.total_time
        else:
            self.remaining_time = min(self.total_time, max(0.0, remaining_hours))

        self.start_countdown()
        self.update_display()

    def set_percentage_progress(self, progress_value: float):
        self.percentage_mode = True
        self.progress_value = max(0.0, min(100.0, progress_value))
        self.is_active = False
        self.update_display()

    def update_remaining_time(self, remaining_hours: float):
        if self.percentage_mode:
            return
        self.remaining_time = max(0.0, remaining_hours)
        self.total_time = max(self.total_time, self.remaining_time)
        if not self.remaining_time:
            self.is_active = False
        self.update_display()

    def update_countdown_by_animation(self, time_delta: float):
        if self.is_active and self.remaining_time > 0 and isfinite(time_delta) and time_delta > 0:
            self.remaining_time = max(0.0, self.remaining_time - time_delta)
            self.update_display()

            if self.remaining_time <= 0:
                self.remaining_time = 0
                self.is_active = False
                self.time_completed.emit()

    def update_display(self):
        if self.percentage_mode:
            percentage = int(self.progress_value)
            self.progress_bar.setValue(percentage)

            self.update_progress_color(percentage)

            self.time_label.setText(f"{percentage}%")
        else:
            if self.total_time > 0:
                progress = (self.remaining_time / self.total_time) * 100
            else:
                progress = 0
            self.progress_bar.setValue(int(progress))

            self.update_progress_color(progress)

            self.time_label.setText(self.format_time(self.remaining_time))

    def update_progress_color(self, progress: float):
        if progress > 50:
            color = "#4CAF50"
            gradient = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4CAF50, stop:1 #45a049)"
        elif progress > 20:
            color = "#FF9800"
            gradient = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FF9800, stop:1 #F57C00)"
        else:
            color = "#F44336"
            gradient = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #F44336, stop:1 #D32F2F)"

        self.progress_bar.setStyleSheet(f"""
            QProgressBar {{
                border: 1px solid #cccccc;
                border-radius: 8px;
                background-color: #f0f0f0;
            }}
            QProgressBar::chunk {{
                border-radius: 7px;
                background: {gradient};
            }}
        """)

        if progress <= 20:
            self.time_label.setStyleSheet("color: #F44336; font-weight: bold;")
        elif progress <= 50:
            self.time_label.setStyleSheet("color: #FF9800; font-weight: bold;")
        else:
            self.time_label.setStyleSheet("color: #4CAF50; font-weight: bold;")

    def format_time(self, hours: float) -> str:
        if hours <= 0:
            return "已完成"

        total_seconds = int(hours * 3600)
        hrs = total_seconds // 3600
        mins = (total_seconds % 3600) // 60
        secs = total_seconds % 60

        if hrs > 0:
            if hrs >= 24:
                days = hrs // 24
                hrs = hrs % 24
                return f"{days}天{hrs}小时{mins}分钟"
            else:
                return f"{hrs}小时{mins}分钟"
        elif mins > 0:
            return f"{mins}分钟{secs}秒"
        else:
            return f"{secs}秒"

    def start_countdown(self):
        # The animation clock supplies elapsed hours, including its speed factor.
        self.is_active = not self.percentage_mode and self.remaining_time > 0

    def pause_countdown(self):
        self.is_active = False

    def stop_countdown(self):
        self.is_active = False
        self.percentage_mode = False
        self.total_time = 0.0
        self.remaining_time = 0
        self.progress_value = 0.0
        try:
            self.progress_bar.setValue(0)
            self.time_label.setText("无")
            self.time_label.setStyleSheet("color: #666666; font-weight: bold;")
        except RuntimeError:
            pass

    def reset_countdown(self):
        self.stop_countdown()

    def is_counting_down(self) -> bool:
        return self.is_active

    def get_remaining_time(self) -> float:
        return self.remaining_time
