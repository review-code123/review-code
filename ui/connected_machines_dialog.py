from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QWidget, QGridLayout)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont
from ui.machine_status_card import MachineStatusCard
import sys
import os
import logging
import traceback


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)
console_formatter = logging.Formatter('[%(asctime)s] [%(levelname)s] [ConnectedMachinesDialog] %(message)s')
console_handler.setFormatter(console_formatter)


if not logger.handlers:
    logger.addHandler(console_handler)

class ConnectedMachinesDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.machine_cards = {}
        self.machine_card_list = []
        self.grid_columns = 2
        self.cloud_client = None
        self.refresh_timer = None
        self.init_ui()
        self.init_cloud_client()
        self.start_auto_refresh()

    def init_ui(self):
        self.setWindowTitle("Connected Machine Information")
        self.setFixedSize(900, 600)
        self.setModal(False)

        main_layout = QVBoxLayout(self)
        main_layout.setSpacing(15)
        main_layout.setContentsMargins(20, 20, 20, 20)

        self.create_header(main_layout)

        self.create_scroll_area(main_layout)

        self.create_button_bar(main_layout)

        self.setStyleSheet("""
            QDialog {
                background-color: #f5f5f5;
            }
        """)

    def create_header(self, parent_layout):
        header_layout = QHBoxLayout()

        title_label = QLabel("")
        title_label.setFont(QFont("Microsoft YaHei", 16, QFont.Bold))
        title_label.setStyleSheet("color: #333;")
        header_layout.addWidget(title_label)

        header_layout.addStretch()

        self.count_label = QLabel("Machine Count: 0")
        self.count_label.setFont(QFont("Microsoft YaHei", 12))
        self.count_label.setStyleSheet("color: #666; font-weight: bold;")
        header_layout.addWidget(self.count_label)

        self.online_label = QLabel("Online: 0")
        self.online_label.setFont(QFont("Microsoft YaHei", 12))
        self.online_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
        header_layout.addWidget(self.online_label)

        parent_layout.addLayout(header_layout)

    def create_scroll_area(self, parent_layout):
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setStyleSheet("""
            QScrollArea {
                border: none;
                background-color: transparent;
            }
        """)

        self.cards_container = QWidget()
        self.cards_layout = QGridLayout(self.cards_container)
        self.cards_layout.setSpacing(15)
        self.cards_layout.setContentsMargins(10, 10, 10, 10)
        self.cards_layout.setAlignment(Qt.AlignTop | Qt.AlignHCenter)

        for col in range(self.grid_columns):
            self.cards_layout.setColumnStretch(col, 1)

        self.empty_label = QLabel("No connected machines")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setStyleSheet("""
            QLabel {
                color: #999;
                font-size: 14px;
                padding: 50px;
            }
        """)
        self.cards_layout.addWidget(self.empty_label, 0, 0, 1, self.grid_columns)

        scroll_area.setWidget(self.cards_container)
        parent_layout.addWidget(scroll_area)

    def create_button_bar(self, parent_layout):
        button_layout = QHBoxLayout()


        button_layout.addStretch()

        refresh_btn = QPushButton("Refresh Now")
        refresh_btn.setStyleSheet("""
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
        """)
        refresh_btn.clicked.connect(self.on_refresh_button_clicked)
        button_layout.addWidget(refresh_btn)

        close_btn = QPushButton("Close")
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
        """)
        close_btn.clicked.connect(self.close)
        button_layout.addWidget(close_btn)

        parent_layout.addLayout(button_layout)

    def init_cloud_client(self):
        try:
            from cloud_server.cloud_client import get_cloud_client
            self.cloud_client = get_cloud_client()

            self.refresh_machines()
        except Exception as e:
            logger.error(f"init_cloud_client 发生异常: {type(e).__name__}: {str(e)}")
            logger.error(f"异常堆栈:\n{traceback.format_exc()}")
            self.show_connection_error(f"无法连接到云服务器: {e}")

    def show_connection_error(self, error_msg):
        if hasattr(self, 'error_label'):
            self.error_label.setText(f"⚠️ {error_msg}")
            self.error_label.show()
        else:
            self.error_label = QLabel(f"⚠️ {error_msg}")
            self.error_label.setStyleSheet("""
                QLabel {
                    color: #F44336;
                    background-color: #FFEBEE;
                    padding: 10px;
                    border-radius: 4px;
                    font-size: 12px;
                }
            """)

            self.cards_layout.addWidget(self.error_label, 0, 0, 1, self.grid_columns)

    def start_auto_refresh(self):
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh_machines)
        self.refresh_timer.start(10000)

    def on_refresh_button_clicked(self):
        self.refresh_machines()

    def refresh_machines(self):
        if not self.cloud_client:
            logger.warning("cloud_client 为 None，退出刷新")
            return

        try:
            all_machines = self.cloud_client.get_all_machine_status()

            if not all_machines:
                self.show_empty_state()
                self.update_statistics(0, 0)
                return

            self.empty_label.hide()
            if hasattr(self, 'error_label'):
                self.error_label.hide()

            current_machine_ids = set(all_machines.keys())
            existing_machine_ids = set(self.machine_cards.keys())

            removed_ids = existing_machine_ids - current_machine_ids
            for machine_id in removed_ids:
                self.remove_machine_card(machine_id)

            online_count = 0
            status_counts = {}

            for machine_id, machine_data in all_machines.items():
                if machine_id in self.machine_cards:
                    self.machine_cards[machine_id].update_data(machine_data)
                else:
                    self.add_machine_card(machine_id, machine_data)

                status_raw = machine_data.get('status', 'OFFLINE')

                status_normalized = MachineStatusCard.normalize_status(status_raw)

                status_counts[status_normalized] = status_counts.get(status_normalized, 0) + 1

                if status_normalized != 'OFFLINE':
                    online_count += 1

            self.update_statistics(len(all_machines), online_count, status_counts)

        except Exception as e:
            logger.error(f"refresh_machines 发生异常: {type(e).__name__}: {str(e)}")
            logger.error(f"异常堆栈:\n{traceback.format_exc()}")

            if hasattr(self, 'error_label'):
                self.error_label.setText(f"⚠️ Refresh failed: {str(e)}")
                self.error_label.show()
            else:
                self.error_label = QLabel(f"⚠️ Refresh failed: {str(e)}")
                self.error_label.setStyleSheet("""
                    QLabel {
                        color: #F44336;
                        background-color: #FFEBEE;
                        padding: 10px;
                        border-radius: 4px;
                        font-size: 12px;
                    }
                """)

                self.cards_layout.addWidget(self.error_label, 0, 0, 1, self.grid_columns)

    def add_machine_card(self, machine_id, machine_data):
        card = MachineStatusCard(machine_data)

        self.machine_cards[machine_id] = card
        self.machine_card_list.append((machine_id, card))

        index = len(self.machine_card_list) - 1
        row = index // self.grid_columns
        col = index % self.grid_columns

        self.cards_layout.addWidget(card, row, col, Qt.AlignCenter)

    def remove_machine_card(self, machine_id):
        if machine_id in self.machine_cards:
            card = self.machine_cards[machine_id]

            self.cards_layout.removeWidget(card)
            card.deleteLater()

            del self.machine_cards[machine_id]
            self.machine_card_list = [(mid, c) for mid, c in self.machine_card_list if mid != machine_id]

            self.relayout_cards()

    def relayout_cards(self):
        for machine_id, card in self.machine_card_list:
            self.cards_layout.removeWidget(card)

        for index, (machine_id, card) in enumerate(self.machine_card_list):
            row = index // self.grid_columns
            col = index % self.grid_columns
            self.cards_layout.addWidget(card, row, col, Qt.AlignCenter)

    def show_empty_state(self):
        for machine_id in list(self.machine_cards.keys()):
            self.remove_machine_card(machine_id)

        self.empty_label.show()

    def update_statistics(self, total_count, online_count, status_counts=None):
        self.count_label.setText(f"Machine Count: {total_count}")

        self.online_label.setText(f"Online: {online_count}")

    def closeEvent(self, event):
        if self.refresh_timer:
            self.refresh_timer.stop()
        event.accept()
