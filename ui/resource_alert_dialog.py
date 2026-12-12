from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTextEdit,
                             QPushButton, QLabel, QFileDialog, QMessageBox)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont


class ResourceAlertDialog(QDialog):
    def __init__(self, title="提示", content="", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.current_font_size = 11
        self.init_ui(title, content)
        self.setup_window_size()

    def init_ui(self, title, content):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(10)

        title_layout = QHBoxLayout()
        self.title_label = QLabel(title)
        title_font = QFont()
        title_font.setPointSize(12)
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        self.title_label.setStyleSheet("color: #2c3e50; padding: 5px;")
        title_layout.addWidget(self.title_label)
        title_layout.addStretch()
        layout.addLayout(title_layout)

        self.content_text = QTextEdit()
        self.content_text.setReadOnly(True)
        self.content_text.setPlainText(content)
        font = QFont("Microsoft YaHei", self.current_font_size)
        self.content_text.setFont(font)
        self.content_text.document().setDefaultFont(font)
        self.content_text.setStyleSheet("""
            QTextEdit {
                background-color: #f8f9fa;
                border: 1px solid #bdc3c7;
                border-radius: 5px;
                padding: 8px;
                font-family: Consolas, monospace;
                font-size: 11pt;
            }
        """)
        layout.addWidget(self.content_text)

        bottom_layout = QHBoxLayout()

        font_label = QLabel("Font Size:")
        font_label.setStyleSheet("color: #7f8c8d;")
        bottom_layout.addWidget(font_label)

        self.decrease_font_btn = QPushButton("−")
        self.decrease_font_btn.setToolTip("Decrease Font Size")
        self.decrease_font_btn.clicked.connect(self.decrease_font_size)
        bottom_layout.addWidget(self.decrease_font_btn)

        self.increase_font_btn = QPushButton("+")
        self.increase_font_btn.setToolTip("Increase Font Size")
        self.increase_font_btn.clicked.connect(self.increase_font_size)
        bottom_layout.addWidget(self.increase_font_btn)

        bottom_layout.addStretch()

        export_btn = QPushButton("Export")
        export_btn.clicked.connect(self.export_content)
        export_btn.setStyleSheet( """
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
        bottom_layout.addWidget(export_btn)

        ok_btn = QPushButton("OK")
        ok_btn.clicked.connect(self.accept)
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
        bottom_layout.addWidget(ok_btn)

        layout.addLayout(bottom_layout)

    def setup_window_size(self):
        if self.parent():
            parent_size = self.parent().size()
            width = int(parent_size.width() * 0.6)
            height = int(parent_size.height() * 0.6)
        else:
            width = 800
            height = 600

        self.resize(width, height)

    def increase_font_size(self):
        if self.current_font_size < 24:
            self.current_font_size += 1
            font = QFont("Microsoft YaHei", self.current_font_size)
            self.content_text.setFont(font)
            self.content_text.document().setDefaultFont(font)

    def decrease_font_size(self):
        if self.current_font_size > 6:
            self.current_font_size -= 1
            font = QFont("Microsoft YaHei", self.current_font_size)
            self.content_text.setFont(font)
            self.content_text.document().setDefaultFont(font)

    def export_content(self):
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Content",
            "",
            "Text Files (*.txt);;All Files (*.*)"
        )

        if file_path:
            try:
                content = self.content_text.toPlainText()
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(content)
                QMessageBox.information(self, "Export Successful", f"Content exported to:\n{file_path}")
            except Exception as e:
                QMessageBox.critical(self, "Export Failed", f"An error occurred while exporting the file:\n{str(e)}")
