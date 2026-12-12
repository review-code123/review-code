import sys
import os
import traceback

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from typing import Any, Optional, Dict, Tuple, List
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QHBoxLayout, QTabWidget, QPushButton, QLabel,
                             QTextEdit, QLineEdit, QGroupBox, QGridLayout,
                             QTableWidget, QTableWidgetItem, QHeaderView,
                             QMessageBox, QSplitter, QStatusBar, QProgressBar,
                             QScrollArea, QSpinBox, QDoubleSpinBox, QSlider,
                             QComboBox, QFileDialog, QCheckBox, QDialog, QSizePolicy,
                             QAbstractItemView, QStackedWidget, QButtonGroup, QRadioButton, QToolButton, QTimeEdit)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QTimer, QMetaObject, Q_ARG, QSize, QRect, QPropertyAnimation, \
    QSequentialAnimationGroup, QEasingCurve, QPointF, pyqtProperty, QTime
from PyQt5.QtGui import QFont, QIcon, QPalette, QColor, QTextCursor, QPixmap, QPainter
from datetime import datetime, timedelta
import json
import hashlib
import math
import re
import time
import logging
logger = logging.getLogger(__name__)
from pydantic import BaseModel, Field


from ui.timeline_widget import TimelineWidget
from ui.output_dialog import OutputDialog
from ui.resource_alert_dialog import ResourceAlertDialog
from shared_state.state_file_utils import read_json_dict, write_json_dict
from ui.time_manager import time_manager
from ui.time_setting_dialog import TimeSettingDialog
from ui.event_driven_scheduling import add_event_driven_methods_to_mainwindow


from ui.field_marking_widget import FieldMarkingWidget
from scheduling.animation_controller import AnimationController, PlayState
from scheduling.visualization_widget import VisualizationWidget
from scheduling.info_panel import InfoPanel


from scheduling.road_planning import PathPlanner, RoadGraph, GraphNode, GraphEdge
from ui.event_driven_scheduling import plan_ui_horizon
from scheduling.tillage_algorithm import (
    calculate_distance,
    get_machine_capabilities,
    get_all_task_types_for_machine,
    calculate_machine_available_time,
    get_tillage_allocation_result,
    MACHINE_STATUS_IDLE,
    MACHINE_STATUS_WORKING,
    MACHINE_STATUS_REFUELING
)


from scheduling.guan_algorithm import (
    get_guan_allocation_result,
    check_field_conditions,
    select_field_machinery,
    GUAN_TASK_NAME_MAP
)


from scheduling.shou_algorithm import (
    get_shou_allocation_result,
    SHOU_TASK_NAME_MAP
)


from ui.machine_card import MachineCard, MachineDetailDialog, AddMachineDialog
from ui.material_card import (
    MaterialStockCard,
    MaterialDetailDialog,
    AddMaterialStockDialog,
    normalized_material_unit,
)

import farm_inputs.farm_resources_config as farm_resources_config


def _read_txt_file(file_path: str) -> str:
    encodings = ["utf-8", "gbk", "gb2312", "utf-8-sig"]
    for enc in encodings:
        try:
            with open(file_path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, LookupError):
            continue
    logging.warning(f"无法解码文件（已尝试所有编码）: {file_path}")
    return ""

def _read_pdf_file(file_path: str) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(file_path)
        text_parts = []
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)
        return "\n".join(text_parts)
    except ImportError:
        logging.error("未安装 pypdf 库，无法解析 PDF 文件，请运行: pip install pypdf")
        return ""
    except Exception as e:
        logging.error(f"PDF 文件解析失败 {file_path}: {str(e)}")
        return ""

def _read_docx_file(file_path: str) -> str:
    try:
        from docx import Document as DocxDocument
        doc = DocxDocument(file_path)
        paragraphs = [para.text for para in doc.paragraphs if para.text.strip()]
        return "\n".join(paragraphs)
    except ImportError:
        logging.error("未安装 python-docx 库，无法解析 Word 文件，请运行: pip install python-docx")
        return ""
    except Exception as e:
        logging.error(f"Word 文件解析失败 {file_path}: {str(e)}")
        return ""


class ConsumptionStandardResult(BaseModel):
    disease_to_pesticide: Dict[str, str] = Field(default_factory=dict, description="Disease-to-pesticide mapping; keys are disease names and values are pesticide names")
    pesticide_rates: Dict[str, float] = Field(default_factory=dict, description="Pesticide usage standards; keys are pesticide names and values are rates in bottles per mu")
    fertilizer_rates: Dict[str, float] = Field(default_factory=dict, description="Fertilizer usage standards; keys are fertilizer names and values are rates in kg per mu")
    seed_rates: Dict[str, float] = Field(default_factory=dict, description="Seed usage standards; keys are seed names and values are rates in grams per mu")

def parse_consumption_standards(file_paths: list, current_date: str = "") -> ConsumptionStandardResult:
    from farm_inputs.llm_config import get_llm

    if not file_paths:
        raise ValueError("未提供任何待解析的文件路径")

    texts_by_file = {}
    for fp in file_paths:
        ext = os.path.splitext(fp)[1].lower()
        if ext in (".txt", ".md"):
            content = _read_txt_file(fp)
        elif ext == ".pdf":
            content = _read_pdf_file(fp)
        elif ext == ".docx":
            content = _read_docx_file(fp)
        else:
            logging.warning(f"不支持的文件格式: {fp}，已跳过")
            continue
        if content.strip():
            texts_by_file[fp] = content

    if not texts_by_file:
        raise ValueError("所有文件读取失败，无有效内容")

    llm = get_llm()

    combined_texts = ""
    for fp, content in texts_by_file.items():
        filename = os.path.basename(fp)
        combined_texts += f"\n\n=== 文件: {filename} ===\n{content[:3000]}\n"

    combined_texts = combined_texts[:80000]

    prompt = f"""你是一个农业种植管理专家和数据提取助手。请从以下农技文档中提取消耗标准信息。

文档内容：
{combined_texts}

请提取以下四类信息（从文档中实际提取，不编造）：

1. 病害→农药映射：文档中提到的病害及其对应防治农药
2. 农药用量标准：各种农药的每亩用量
3. 肥料用量标准：各种肥料的每亩用量
4. 种子用量标准：各种作物的每亩播种量

提取规则：
- 只从文档中提取已有信息，不要编造数据
- 农药用量单位为"瓶/亩"或"毫升/亩"或"克/亩"，统一返回数值（瓶/亩）
- 肥料用量单位为"kg/亩"或"公斤/亩"
- 种子用量单位为"g/亩"、"克/亩"、"kg/亩"或"公斤/亩"，统一换算后返回数值（克/亩）
- 如果文档中没有某类信息，返回空字典即可

返回严格的 JSON 格式（不要有任何其他文字）：
{{
    "disease_to_pesticide": {{"霜霉病": "农药2", "软腐病": "农药1"}},
    "pesticide_rates": {{"农药1": 2.5, "农药2": 1.5}},
    "fertilizer_rates": {{"氮肥": 30, "磷肥": 25, "钾肥": 20}},
    "seed_rates": {{"白萝卜种子": 1500}}
}}
"""

    logging.info(f"开始解析 {len(file_paths)} 个文件的消耗标准...")
    response = llm.invoke(prompt).content

    if '{' in response and '}' in response:
        json_start = response.find('{')
        json_end = response.rfind('}') + 1
        json_str = response[json_start:json_end]
        parsed = json.loads(json_str)
    else:
        logging.warning(f"LLM 返回格式异常，无法提取 JSON: {response[:200]}")
        return ConsumptionStandardResult()

    result = ConsumptionStandardResult(
        disease_to_pesticide=parsed.get("disease_to_pesticide", {}),
        pesticide_rates=parsed.get("pesticide_rates", {}),
        fertilizer_rates=parsed.get("fertilizer_rates", {}),
        seed_rates=parsed.get("seed_rates", {}),
    )

    logging.info(
        f"消耗标准解析完成：病害映射={len(result.disease_to_pesticide)}条, "
        f"农药用量={len(result.pesticide_rates)}条, "
        f"肥料用量={len(result.fertilizer_rates)}条, "
        f"种子用量={len(result.seed_rates)}条"
    )
    return result


ENVIRONMENT_THRESHOLD_KEYS = {
    'ph':             '土壤pH值',
    'soil_temp':      '土壤温度(℃)',
    'soil_moisture':  '土壤湿度(%)',
    'soil_hardness':  '土壤硬度',
    'nitrogen':       '土壤氮含量',
    'phosphorus':     '土壤磷含量',
    'potassium':      '土壤钾含量',
    'rainfall':       '降雨量(mm)',
    'temperature':    '气温(℃)',
    'humidity':       '空气湿度(%)',
    'wind_speed':     '风速',
    'light':          '光照强度',
    'leaf_yellowing': '叶片黄化程度',
    'root_expansion': '根系膨大程度',
}


class ThresholdStandardResult(BaseModel):
    thresholds: Dict[str, list] = Field(
        default_factory=dict,
        description="Environmental parameter threshold ranges; keys are English parameter names and values are [lower, upper] bounds"
    )

def parse_environment_thresholds(file_paths: list, current_date: str = "") -> ThresholdStandardResult:
    from farm_inputs.llm_config import get_llm

    if not file_paths:
        raise ValueError("未提供任何待解析的文件路径")

    texts_by_file = {}
    for fp in file_paths:
        ext = os.path.splitext(fp)[1].lower()
        if ext in (".txt", ".md"):
            content = _read_txt_file(fp)
        elif ext == ".pdf":
            content = _read_pdf_file(fp)
        elif ext == ".docx":
            content = _read_docx_file(fp)
        else:
            logging.warning(f"不支持的文件格式: {fp}，已跳过")
            continue
        if content.strip():
            texts_by_file[fp] = content

    if not texts_by_file:
        raise ValueError("所有文件读取失败，无有效内容")

    llm = get_llm()

    combined_texts = ""
    for fp, content in texts_by_file.items():
        filename = os.path.basename(fp)
        combined_texts += f"\n\n=== 文件: {filename} ===\n{content[:3000]}\n"
    combined_texts = combined_texts[:80000]

    key_desc = "\n".join([f"- {k}: {v}" for k, v in ENVIRONMENT_THRESHOLD_KEYS.items()])

    prompt = f"""你是一个农业种植管理专家和数据提取助手。请从以下农技文档中提取各环境参数的适宜区间（阈值）。

文档内容：
{combined_texts}

需要提取的环境参数（仅提取以下键名对应的参数，使用英文键名作为 key）：
{key_desc}

提取规则：
- 只从文档中提取已有信息，不要编造数据
- 每个参数的值为 [下限, 上限] 两个数字组成的数组
- 若文档只给出单个适宜值或单侧边界，请合理推断区间；若完全没有相关信息则不返回该参数
- 温度类单位统一为摄氏度，百分比类去掉百分号只保留数值
- 如果文档中没有任何阈值信息，返回空字典即可

返回严格的 JSON 格式（不要有任何其他文字）：
{{
    "thresholds": {{"ph": [5.5, 7.0], "soil_temp": [8, 30], "temperature": [15, 25]}}
}}
"""

    logging.info(f"开始解析 {len(file_paths)} 个文件的环境参数阈值...")
    response = llm.invoke(prompt).content

    if '{' in response and '}' in response:
        json_start = response.find('{')
        json_end = response.rfind('}') + 1
        json_str = response[json_start:json_end]
        parsed = json.loads(json_str)
    else:
        logging.warning(f"LLM 返回格式异常，无法提取 JSON: {response[:200]}")
        return ThresholdStandardResult()

    raw_thresholds = parsed.get("thresholds", {})
    cleaned = {}
    for key, value in raw_thresholds.items():
        if key not in ENVIRONMENT_THRESHOLD_KEYS:
            continue
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            try:
                min_v = float(value[0])
                max_v = float(value[1])
            except (TypeError, ValueError):
                continue
            if min_v > max_v:
                min_v, max_v = max_v, min_v
            cleaned[key] = [min_v, max_v]

    result = ThresholdStandardResult(thresholds=cleaned)

    logging.info(f"环境参数阈值解析完成：共 {len(result.thresholds)} 项")
    return result

def _build_task_progress_metadata(road_segment_count: int,
                                  work_segment_count: int,
                                  initial_completed_progress: float = 0.0) -> Dict[str, float]:

    return {
        'road_segment_count': max(int(road_segment_count or 0), 0),
        'work_segment_count': max(int(work_segment_count or 0), 0),
        'initial_completed_progress': max(0.0, min(float(initial_completed_progress or 0.0), 100.0))
    }

def _get_field_initial_completed_progress(window, field_id: int) -> float:
    if hasattr(window, 'field_states') and field_id in window.field_states:
        field_state = window.field_states[field_id] or {}
        completed_progress = field_state.get('completed_progress', 0.0) or 0.0
        return max(0.0, min(float(completed_progress) * 100.0, 100.0))
    return 0.0

def _normalize_progress_ratio(progress: Any) -> float:
    try:
        value = float(progress or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if value > 1.0:
        value = value / 100.0
    return max(0.0, min(value, 1.0))

def _normalize_progress_percent(progress: Any) -> float:
    try:
        value = float(progress or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if value <= 1.0:
        value *= 100.0
    return max(0.0, min(value, 100.0))

def _calculate_field_work_progress_percent_from_path(current_path_point: Any,
                                                     total_path_points: Any,
                                                     road_segment_count: Any,
                                                     work_segment_count: Any,
                                                     initial_completed_progress: Any = 0.0) -> Optional[float]:
    try:
        current_point = max(int(current_path_point or 0), 0)
        road_segments = max(int(road_segment_count or 0), 0)
        work_segments = int(work_segment_count or 0)
    except (TypeError, ValueError):
        return None

    if work_segments <= 0:
        try:
            total_segments = max(int(total_path_points or 0) - 1, 0)
        except (TypeError, ValueError):
            total_segments = 0
        work_segments = max(total_segments - road_segments, 0)

    if work_segments <= 0:
        return None

    initial_percent = _normalize_progress_percent(initial_completed_progress)
    completed_work_segments = max(0, min(current_point - road_segments, work_segments))
    session_progress = completed_work_segments / float(work_segments)
    return max(0.0, min(initial_percent + (100.0 - initial_percent) * session_progress, 100.0))

class TaskExecutionThread(QThread):
    output_signal = pyqtSignal(str)
    step_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(dict)
    error_signal = pyqtSignal(str)

    def __init__(self, user_input):
        super().__init__()
        self.user_input = user_input

    def run(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            from Agents.master_agent import run_master_agent_with_smart_detection

            class RealTimeOutput:
                def __init__(self, thread):
                    self.thread = thread
                    self.buffer = ""

                def write(self, text):
                    self.buffer += text
                    while "\n" in self.buffer:
                        line, self.buffer = self.buffer.split("\n", 1)
                        self._emit(line + "\n")
                    return len(text)

                def _emit(self, text):
                    event = text.strip()
                    if event.startswith("##AGENT_EVENT##"):
                        self.thread.step_signal.emit(event[len("##AGENT_EVENT##"):].strip())
                    else:
                        self.thread.output_signal.emit(text)

                def flush(self):
                    if self.buffer:
                        text, self.buffer = self.buffer, ""
                        self._emit(text)

            original_stdout = sys.stdout
            real_time_output = RealTimeOutput(self)
            sys.stdout = real_time_output

            try:
                from Agents.master_agent import detect_input_type
                request = self.user_input
                if (time_manager.get_time_mode() != "system"
                        and detect_input_type(request)[0] == "task_planning"
                        and not re.search(r"\d{4}(?:年|-|/)", request)):
                    request = f"{time_manager.get_current_time():%Y-%m-%d} {request}"
                result = run_master_agent_with_smart_detection(request)

            finally:
                sys.stdout = original_stdout
                real_time_output.flush()

            self.finished_signal.emit(result)

        except Exception as e:
            self.error_signal.emit(f"执行错误: {str(e)}")

class RemarksDialog(QDialog):
    def __init__(self, parent=None, title="", remarks="", record_info=None):
        super().__init__(parent)
        self.setWindowTitle("Note Details")
        self.setModal(True)
        self.setup_window_size()

        self.settings = {}

        self.current_font_size = 11

        layout = QVBoxLayout(self)

        if title or record_info:
            title_group = QGroupBox("Record Info")
            title_layout = QGridLayout(title_group)

            if title:
                title_layout.addWidget(QLabel("Title:"), 0, 0)
                title_label = QLabel(title)
                title_label.setWordWrap(True)
                title_layout.addWidget(title_label, 0, 1)

            if record_info:
                row = 1 if title else 0
                for key, value in record_info.items():
                    title_layout.addWidget(QLabel(f"{key}:"), row, 0)
                    value_label = QLabel(value)
                    value_label.setWordWrap(True)
                    title_layout.addWidget(value_label, row, 1)
                    row += 1

            layout.addWidget(title_group)

        remarks_group = QGroupBox("Note Content")
        remarks_layout = QVBoxLayout(remarks_group)

        self.remarks_text = QTextEdit()
        self.remarks_text.setPlainText(remarks or "No note content")
        self.remarks_text.setReadOnly(True)
        font = QFont("Consolas", self.current_font_size)
        self.remarks_text.setFont(font)
        self.remarks_text.document().setDefaultFont(font)
        self.remarks_text.setLineWrapMode(QTextEdit.WidgetWidth)
        remarks_layout.addWidget(self.remarks_text)

        button_layout = QHBoxLayout()

        font_label = QLabel("Font Size:")
        font_label.setStyleSheet("color: #7f8c8d;")
        button_layout.addWidget(font_label)

        self.decrease_font_btn = QPushButton("−")
        self.decrease_font_btn.setToolTip("Decrease Font Size")
        self.decrease_font_btn.clicked.connect(self.decrease_font_size)
        button_layout.addWidget(self.decrease_font_btn)

        self.increase_font_btn = QPushButton("+")
        self.increase_font_btn.setToolTip("Increase Font Size")
        self.increase_font_btn.clicked.connect(self.increase_font_size)
        button_layout.addWidget(self.increase_font_btn)

        button_layout.addStretch()

        self.copy_btn = QPushButton("Copy Content")
        self.copy_btn.clicked.connect(self.copy_remarks)
        self.copy_btn.setToolTip("Copy note content to clipboard")

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        self.close_btn.setToolTip("Close dialog (ESC)")

        button_layout.addWidget(self.copy_btn)
        button_layout.addWidget(self.close_btn)

        remarks_layout.addLayout(button_layout)
        layout.addWidget(remarks_group)

        self.set_style()

        self.remarks_text.moveCursor(QTextCursor.Start)

    def set_style(self):
        style = """
        QDialog {
            background-color: #f8f9fa;
        }
        QGroupBox {
            border: 3px solid #3498db;
            border-radius: 15px;
            margin-top: 10px;
            font-weight: bold;
            color: #2c3e50;
            font-family: "微软雅黑";
            font-size: 16px;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 5px;
        }
        QTextEdit {
            border: 1px solid #ced4da;
            border-radius: 4px;
            padding: 8px;
            font-family: Consolas, monospace;
            font-size: 11pt;
            background-color: white;
            font-family: 'Consolas', 'Monaco', monospace;
        }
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
        QLabel {
            color: #495057;
        }
        """
        self.setStyleSheet(style)

    def setup_window_size(self):
        if self.parent():
            parent_size = self.parent().size()
            width = int(parent_size.width() * 0.6)
            height = int(parent_size.height() * 0.6)
        else:
            width = 800
            height = 600

        self.resize(width, height)

    def copy_remarks(self):
        try:
            clipboard = QApplication.clipboard()
            text = self.remarks_text.toPlainText()
            clipboard.setText(text)

            original_text = self.copy_btn.text()
            self.copy_btn.setText("Copied!")
            self.copy_btn.setStyleSheet("""
                QPushButton {
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                               stop:0 #52c41a, stop:0.5 #28a745, stop:1 #1e7e34);
                    color: white;
                    border: 1px solid rgba(255, 255, 255, 0.3);
                    border-radius: 10px;
                    padding: 10px 20px;
                    font-weight: 700;
                    box-shadow: 0 4px 6px rgba(40, 167, 69, 0.3),
                                0 1px 3px rgba(0, 0, 0, 0.2);
                }
            """)

            QTimer.singleShot(2000, lambda: self._restore_copy_button(original_text))

        except Exception as e:
            QMessageBox.warning(self, "Copy Failed", f"Unable to copy to clipboard:\n{str(e)}")

    def _restore_copy_button(self, original_text):
        self.copy_btn.setText(original_text)
        self.set_style()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.accept()
        elif event.key() == Qt.Key_C and event.modifiers() & Qt.ControlModifier:
            self.copy_remarks()
        else:
            super().keyPressEvent(event)

    def increase_font_size(self):
        if self.current_font_size < 24:
            self.current_font_size += 1
            font = QFont("Consolas", self.current_font_size)
            self.remarks_text.setFont(font)
            self.remarks_text.document().setDefaultFont(font)

    def decrease_font_size(self):
        if self.current_font_size > 6:
            self.current_font_size -= 1
            font = QFont("Consolas", self.current_font_size)
            self.remarks_text.setFont(font)
            self.remarks_text.document().setDefaultFont(font)

class EnvironmentParameterConfigDialog(QDialog):
    def __init__(self, parent=None, current_params=None, category=None):
        super().__init__(parent)

        category_titles = {
            "environment": "Environment Parameter Display Settings",
            "soil": "Soil Parameter Display Settings",
            "pest": "Pest and Disease Parameter Display Settings",
            "crop": "Crop Parameter Display Settings"
        }
        self.setWindowTitle(category_titles.get(category, "Environment Parameter Display Settings"))
        self.setFixedSize(400, 500)
        self.setWindowModality(Qt.ApplicationModal)

        self.category = category

        self.available_parameters = self._get_available_parameters()

        if category is None:
            self.current_params = current_params or [
                "temperature", "humidity", "soil_temp", "soil_moisture"
            ]
        else:
            self.current_params = current_params.get(category, []) if isinstance(current_params, dict) else []

        self.param_checkboxes = {}

        self.init_ui()

    def _get_available_parameters(self):
        try:
            import sys
            import os
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            env_options = farm_resources_config.ZD_OPERATION_CONFIG['environment_options'][1]

            parameters = {
                "Environment Parameters": {
                    "temperature": ("Temperature", "C"),
                    "humidity": ("Humidity", "%"),
                    "rainfall": ("Rainfall", "mm"),
                    "wind_speed": ("Wind Speed", "m/s"),
                    "light_intensity": ("Light Intensity", "Level")
                },
                "Soil Parameters": {
                    "soil_temp": ("Soil Temperature", "C"),
                    "soil_moisture": ("Soil Moisture", "%"),
                    "soil_ph": ("Soil pH", ""),
                    "soil_hardness": ("Soil Hardness", "kPa"),
                    "nitrogen_content": ("Nitrogen Content", "mg/kg"),
                    "phosphorus_content": ("Phosphorus Content", "mg/kg"),
                    "potassium_content": ("Potassium Content", "mg/kg")
                },
                "Crop Parameters": {
                    "leaf_yellowing_levels": ("Leaf Yellowing Level", "Level"),
                    "root_expansion_levels": ("Root Expansion Level", "Level")
                },
                "Pest and Disease Info": {
                    "disease_status": ("Disease Status", ""),
                    "disease_type": ("Disease Type", "")
                }
            }

            return parameters

        except Exception as e:
            logger.debug(f"获取环境参数失败: {e}")
            return {}

    def init_ui(self):
        layout = QVBoxLayout(self)

        if self.category is None:
            title_text = "Select Environment Parameters to Display"
        else:
            category_names = {
                "environment": "Environment Parameters",
                "soil": "Soil Parameters",
                "pest": "Pest and Disease Parameters",
                "crop": "Crop Parameters"
            }
            title_text = f"Select {category_names.get(self.category, '')} to Display"

        title_label = QLabel(title_text)
        title_label.setFont(QFont("微软雅黑", 12, QFont.Bold))
        title_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(title_label)

        scroll_area = QScrollArea()
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout(scroll_widget)

        if self.category is None:
            for group_name, params in self.available_parameters.items():
                group_label = QLabel(group_name)
                group_label.setFont(QFont("微软雅黑", 10, QFont.Bold))
                group_label.setStyleSheet("color: #3498db; margin-top: 10px;")
                scroll_layout.addWidget(group_label)

                for param_key, (param_name, unit) in params.items():
                    checkbox = QCheckBox(f"{param_name} ({unit})" if unit else param_name)
                    checkbox.setChecked(param_key in self.current_params)
                    self.param_checkboxes[param_key] = checkbox
                    scroll_layout.addWidget(checkbox)
        else:
            category_map = {
                "environment": "Environment Parameters",
                "soil": "Soil Parameters",
                "pest": "Pest and Disease Info",
                "crop": "Crop Parameters"
            }
            group_name = category_map.get(self.category, "")
            if group_name in self.available_parameters:
                params = self.available_parameters[group_name]
                for param_key, (param_name, unit) in params.items():
                    checkbox = QCheckBox(f"{param_name} ({unit})" if unit else param_name)
                    checkbox.setChecked(param_key in self.current_params)
                    self.param_checkboxes[param_key] = checkbox
                    scroll_layout.addWidget(checkbox)

        scroll_area.setWidget(scroll_widget)
        scroll_area.setWidgetResizable(True)
        layout.addWidget(scroll_area)

        button_layout = QHBoxLayout()

        select_all_btn = QPushButton("Select All")
        select_all_btn.clicked.connect(self.select_all)
        button_layout.addWidget(select_all_btn)

        deselect_all_btn = QPushButton("Deselect All")
        deselect_all_btn.clicked.connect(self.deselect_all)
        button_layout.addWidget(deselect_all_btn)

        ok_btn = QPushButton("OK")
        ok_btn.clicked.connect(self.accept)
        button_layout.addWidget(ok_btn)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        button_layout.addWidget(cancel_btn)

        layout.addLayout(button_layout)

    def select_all(self):
        for checkbox in self.param_checkboxes.values():
            checkbox.setChecked(True)

    def deselect_all(self):
        for checkbox in self.param_checkboxes.values():
            checkbox.setChecked(False)

    def get_selected_parameters(self):
        selected = []
        for param_key, checkbox in self.param_checkboxes.items():
            if checkbox.isChecked():
                selected.append(param_key)
        return selected

class DynamicStepSpinBox(QDoubleSpinBox):
    def stepBy(self, steps):
        current_value = self.value()

        if current_value >= 100:
            step = 10
        elif current_value >= 10:
            step = 1
        else:
            step = 0.1

        new_value = current_value + (step * steps)
        new_value = max(self.minimum(), min(new_value, self.maximum()))

        self.setValue(new_value)

class IOSToggleSwitch(QCheckBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(60, 28)
        self._circle_position = 0

        self._animation = QPropertyAnimation(self, b"circle_position", self)
        self._animation.setDuration(200)

        self.stateChanged.connect(self._animate_toggle)

    def _animate_toggle(self, state):
        if state == Qt.Checked:
            self._animation.setStartValue(self._circle_position)
            self._animation.setEndValue(1.0)
        else:
            self._animation.setStartValue(self._circle_position)
            self._animation.setEndValue(0.0)
        self._animation.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        if self.isChecked():
            painter.setBrush(QColor(84, 168, 224))
        else:
            painter.setBrush(QColor(167, 172, 173))

        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(0, 0, self.width(), self.height(),
                               self.height() / 2, self.height() / 2)

        circle_diameter = self.height() - 4
        circle_x = 2 + (self.width() - circle_diameter - 4) * self._circle_position
        circle_y = 2

        painter.setBrush(QColor(255, 255, 255))
        painter.drawEllipse(int(circle_x), circle_y, circle_diameter, circle_diameter)

    def get_circle_position(self):
        return self._circle_position

    def set_circle_position(self, pos):
        self._circle_position = pos
        self.update()

    circle_position = pyqtProperty(float, get_circle_position, set_circle_position)

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.client_driven_mode = True
        self.init_ui()
        self.load_state()

        QTimer.singleShot(100, self.delayed_load_field_config)

        self.use_timeline_display = True

        self.current_active_node_id = None

        self.pending_nodes_queue = []
        self.is_displaying_node = False
        self.node_display_timer = QTimer()
        self.node_display_timer.timeout.connect(self.process_node_display_queue)
        self.node_display_delay = 500

        self.latest_schedule_output = None
        self.is_capturing_schedule = False
        self.schedule_capture_buffer = []
        self._last_auto_schedule_signature = ""
        self.captured_operation_type = ''

        self.agent_name_mapping = {
            "Master Agent": "任务规划总Agent",
            "Decision Agent": "预测决策Agent",
            "Environment Agent": "环境数据Agent",
            "Farm Agent": "任务触发Agent",
            "Query Agent": "资料查询Agent",
            "Prompt Generation Agent": "数据拟合Agent"
        }

        self.auto_mode_enabled = False
        self.last_auto_execution_date = ""
        self.syncing_mode = False

        self.auto_execution_timer = QTimer()
        self.auto_execution_timer.timeout.connect(self.check_auto_execution_time)
        self.auto_execution_timer.start(1000)

        self.resource_alerts = {}
        self.flashing_timers = {}
        self.flashing_states = {}

        self.field_management_started = False

        self.waiting_to_start_plots = set()

        self.event_poll_timer = QTimer()
        self.event_poll_timer.timeout.connect(self.poll_system_events)
        self._event_poll_interval_ms = 2000
        self._event_polling_enabled = True
        self.event_poll_timer.start(self._event_poll_interval_ms)

        self.client_position_sync_timer = QTimer()
        self.client_position_sync_timer.timeout.connect(self.sync_client_positions)
        self.client_position_sync_timer.start(500)

        self.env_auto_refresh_timer = QTimer()
        self.env_auto_refresh_timer.timeout.connect(self._auto_refresh_env_data)
        self.env_auto_refresh_timer.start(30000)

        self.init_event_driven_scheduling()

        self.machines_dialog = None

    def init_ui(self):
        self.setWindowTitle("Cultivation Management and Farm Machinery Scheduling Support System")
        self.setGeometry(200, 100, 2132, 1277)

        self.set_style()

        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(3)

        title_label = QLabel("Cultivation Management and Farm Machinery Scheduling Support System")
        title_label.setFont(QFont("微软雅黑", 18, QFont.Bold))
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setStyleSheet("color: #2c3e50; padding: 15px;")
        main_layout.addWidget(title_label)

        icon_bar_widget = self.create_icon_button_bar()
        main_layout.addWidget(icon_bar_widget)

        self.stacked_widget = QStackedWidget()

        self.stacked_widget.setStyleSheet("""
            QStackedWidget {
                border: 1px solid #bdc3c7;
                background-color: white;
                border-radius: 5px;
                margin: 10px 10px 5px 10px;
            }
        """)

        self.stacked_widget.addWidget(self.create_task_planning_tab())
        self.stacked_widget.addWidget(self.create_field_marking_tab())
        self.stacked_widget.addWidget(self.create_scheduling_visualization_tab())
        self.stacked_widget.addWidget(self.create_environment_tab())
        self.stacked_widget.addWidget(self.create_operation_tab())
        self.stacked_widget.addWidget(self.create_log_tab())
        self.stacked_widget.addWidget(self.create_config_tab())
        self.stacked_widget.addWidget(self.create_machine_config_tab())
        self.stacked_widget.addWidget(self.create_warehouse_config_tab())

        main_layout.addWidget(self.stacked_widget)

        self.create_status_bar()

        self.reset_operation_status_display()

    def create_icon_button_bar(self):
        button_bar = QWidget()
        button_bar.setObjectName("iconButtonBar")
        button_layout = QHBoxLayout(button_bar)
        button_layout.setContentsMargins(10, 5, 10, 5)
        button_layout.setSpacing(0)

        self.pages_info = [
            ("Task Planning", "任务规划.png", 0),
            ("Lot Demarcation", "地块标定.png", 1),
            ("Scheduling Visualization", "农机调度可视化.png", 2),
            ("Condition Monitoring", "状态监测.png", 3),
            ("Assignment Management", "作业管理.png", 4),
            ("System Log", "系统日志.png", 5),
            ("System Setup", "系统配置.png", 6),
            ("Agricultural Equipment Setup", "农机具配置.png", 7),
            ("Material Setup", "物料仓库配置.png", 8)
        ]

        button_layout.addStretch()

        self.icon_buttons = []
        for i, (page_name, icon_file, page_index) in enumerate(self.pages_info):
            button = self.create_icon_button(page_name, icon_file, page_index)
            self.icon_buttons.append(button)
            button_layout.addWidget(button)

            if i < len(self.pages_info) - 1:
                button_layout.addStretch()

        button_layout.addStretch()

        self.icon_buttons[0].setChecked(True)

        return button_bar

    def create_icon_button(self, page_name, icon_file, page_index):
        icon_path = os.path.join(os.path.dirname(__file__), "icon", icon_file)

        button = QPushButton()
        button.setCheckable(True)
        button.setAutoExclusive(True)
        button.setFixedSize(200, 200)

        main_layout = QVBoxLayout(button)
        main_layout.setContentsMargins(5, 6, 5, 6)
        main_layout.setSpacing(2)

        icon_label = QLabel()
        icon_label.setAlignment(Qt.AlignCenter)
        icon_label.setFixedSize(80, 80)
        icon_label.setStyleSheet("""
            QLabel {
                border: none;
                background-color: transparent;
            }
        """)

        if os.path.exists(icon_path):
            centered_pixmap = self.create_centered_pixmap(icon_path, 90, page_name)
            icon_label.setPixmap(centered_pixmap)
        else:
            logger.debug(f"警告：找不到图标文件 {icon_path}")
            icon_label.setText("图标")
            icon_label.setStyleSheet("border: 1px solid #bdc3c7; background-color: #f8f9fa;")

        text_label = QLabel(page_name)
        text_label.setAlignment(Qt.AlignCenter)
        text_label.setWordWrap(True)
        text_label.setFont(QFont("微软雅黑", 10, QFont.Bold))
        text_label.setStyleSheet("color: #2c3e50; background-color: transparent;")

        main_layout.addWidget(icon_label, 0, Qt.AlignCenter)
        main_layout.addWidget(text_label, 0, Qt.AlignCenter)

        main_layout.addStretch()

        button.clicked.connect(lambda checked, index=page_index: self.switch_page(index))

        return button

    def create_centered_pixmap(self, icon_path, size, page_name):
        original_pixmap = QPixmap(icon_path)

        if original_pixmap.isNull():
            default_icon = QPixmap(size, size)
            default_icon.fill(Qt.lightGray)
            return default_icon

        scaled_pixmap = original_pixmap.scaled(
            size, size,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation
        )

        final_pixmap = QPixmap(size, size)
        final_pixmap.fill(Qt.transparent)

        x = (size - scaled_pixmap.width()) // 2
        y = (size - scaled_pixmap.height()) // 2

        painter = QPainter(final_pixmap)
        painter.drawPixmap(x, y, scaled_pixmap)
        painter.end()

        return final_pixmap

    def switch_page(self, page_index):
        self.stacked_widget.setCurrentIndex(page_index)

        if page_index in self.resource_alerts:
            alert_data = self.resource_alerts[page_index]

            if isinstance(alert_data, dict):
                alert_message = alert_data['message']
                alert_title = alert_data['title']
            else:
                alert_message = alert_data
                alert_title = "【资源需求提示】"

            self.stop_icon_flashing(page_index)

            dialog = ResourceAlertDialog(
                title=alert_title,
                content=alert_message,
                parent=self
            )
            dialog.exec_()

            del self.resource_alerts[page_index]

    def start_icon_flashing(self, page_index, color='red'):
        if page_index >= len(self.icon_buttons):
            return

        if page_index in self.flashing_timers:
            self.stop_icon_flashing(page_index)

        self.flashing_states[page_index] = {'active': False, 'color': color}

        timer = QTimer()
        timer.timeout.connect(lambda: self.toggle_icon_flash(page_index))
        timer.start(500)
        self.flashing_timers[page_index] = timer

    def stop_icon_flashing(self, page_index):
        if page_index in self.flashing_timers:
            self.flashing_timers[page_index].stop()
            del self.flashing_timers[page_index]
            del self.flashing_states[page_index]

            if page_index < len(self.icon_buttons):
                button = self.icon_buttons[page_index]
                button.setStyleSheet("")

    def toggle_icon_flash(self, page_index):
        if page_index >= len(self.icon_buttons):
            return

        button = self.icon_buttons[page_index]
        state_info = self.flashing_states.get(page_index, {'active': False, 'color': 'red'})
        current_active = state_info.get('active', False)
        color = state_info.get('color', 'red')

        if current_active:
            button.setStyleSheet("")
        else:
            if color == 'green':
                bg_color = "rgba(100, 255, 100, 0.3)"
            else:
                bg_color = "rgba(255, 100, 100, 0.3)"

            button.setStyleSheet(f"""
                QPushButton {{
                    background-color: {bg_color};
                }}
            """)

        state_info['active'] = not current_active
        self.flashing_states[page_index] = state_info

    def set_style(self):
        style = """
        QMainWindow {
            background-color: #ecf0f1;
        }
        QStackedWidget {
            border: 1px solid #bdc3c7;
            background-color: white;
            border-radius: 5px;
        }
        #iconButtonBar {
            background-color: #f8f9fa;
            border: 1px solid #e9ecef;
            border-radius: 8px;
            margin: 5px;
        }
        #iconButtonBar QPushButton {
            border: 2px solid #bdc3c7;
            border-radius: 8px;
            background-color: white;
            min-width: 120px;
            min-height: 105px;
            max-width: 120px;
            max-height: 105px;
        }
        #iconButtonBar QPushButton:hover {
            border-color: #3498db;
            background-color: #e8f4f8;
        }
        #iconButtonBar QPushButton:checked {
            border-color: #3498db;
            background-color: #AAC6DD;
        }
        #iconButtonBar QPushButton:checked QLabel {
            color: white;
        }
        #iconButtonBar QPushButton QLabel {
            background-color: transparent;
        }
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
        QLineEdit, QTextEdit {
            border: 1px solid #bdc3c7;
            border-radius: 5px;
            padding: 8px;
            background-color: white;
            font-size: 11px;
        }
        QGroupBox {
            border: 3px solid #3498db;
            border-radius: 15px;
            margin-top: 10px;
            font-weight: bold;
            color: #2c3e50;
            font-family: "微软雅黑";
            font-size: 19px;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 5px;
        }
        QTableWidget {
            border: 1px solid #bdc3c7;
            border-radius: 5px;
            background-color: white;
            gridline-color: #ecf0f1;
        }
        QHeaderView::section {
            background-color: #3498db;
            color: white;
            padding: 8px;
            border: none;
            font-weight: bold;
        }
        """
        self.setStyleSheet(style)

    def create_task_planning_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        input_group = QGroupBox("Task Input")
        input_layout = QVBoxLayout()

        help_label = QLabel(
            "Input format examples:\n"
            "1. New task: 2025-03-08start land preparation and seeding\n"
            "2. Field Management: 2025-03-08start field management\n"
            "3. Continue Operation: 2025-03-09"
        )

        mode_layout = QHBoxLayout()
        mode_label = QLabel("Execution Mode:")
        mode_label.setFont(QFont("微软雅黑", 10))
        mode_layout.addWidget(mode_label)

        manual_label = QLabel("Manual")
        manual_label.setFont(QFont("微软雅黑", 10))
        mode_layout.addWidget(manual_label)

        self.mode_toggle = IOSToggleSwitch()
        self.mode_toggle.setChecked(False)
        self.mode_toggle.stateChanged.connect(self.on_mode_changed)
        mode_layout.addWidget(self.mode_toggle)

        auto_label = QLabel("Auto")
        auto_label.setFont(QFont("微软雅黑", 10))
        mode_layout.addWidget(auto_label)

        self.mode_hint_label = QLabel("Manual Mode: enter a task description or date, then click Start")
        self.mode_hint_label.setFont(QFont("微软雅黑", 9))
        self.mode_hint_label.setStyleSheet("color: #7f8c8d; padding: 5px;")
        mode_layout.addWidget(self.mode_hint_label)
        mode_layout.addStretch()

        input_layout.addLayout(mode_layout)

        self.task_manual_control_widget = QWidget()
        manual_control_layout = QVBoxLayout(self.task_manual_control_widget)
        manual_control_layout.setContentsMargins(0, 0, 0, 0)

        self.task_input = QLineEdit()
        self.task_input.setPlaceholderText("Enter a task description or date...")
        self.task_input.setFont(QFont("微软雅黑", 11))
        manual_control_layout.addWidget(self.task_input)

        button_layout = QHBoxLayout()

        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self.start_task)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop_task)
        self.stop_btn.setEnabled(False)

        self.clear_btn = QPushButton("Clear Output")
        self.clear_btn.clicked.connect(self.clear_output)

        self.toggle_display_btn = QPushButton("Toggle Display Mode")
        self.toggle_display_btn.clicked.connect(self.toggle_display_mode)

        button_layout.addWidget(self.start_btn)
        button_layout.addWidget(self.stop_btn)
        button_layout.addWidget(self.clear_btn)
        button_layout.addWidget(self.toggle_display_btn)
        button_layout.addStretch()

        manual_control_layout.addLayout(button_layout)

        self.task_auto_control_widget = QWidget()
        auto_control_layout = QVBoxLayout(self.task_auto_control_widget)
        auto_control_layout.setContentsMargins(0, 0, 0, 0)

        info_card = QGroupBox()
        info_card.setFixedHeight(85)
        info_card.setStyleSheet("""
            QGroupBox {
                background-color: #ECF0F1;
                border: 0px solid #90CAF9;
                border-radius: 6px;
                padding: 10px;
                font-family: "微软雅黑";
            }
        """)

        card_layout = QVBoxLayout(info_card)
        card_layout.setContentsMargins(10, 10, 10, 10)
        card_layout.setSpacing(8)


        info_layout = QHBoxLayout()
        info_layout.setSpacing(15)

        run_time_title = QLabel("Run Time:")
        run_time_title.setFont(QFont("微软雅黑", 10))
        run_time_title.setStyleSheet("""
            QLabel {
                color: #1976D2;
                font-weight: bold;
                background: transparent;
                border: none;
            }
        """)
        info_layout.addWidget(run_time_title)

        self.auto_time_edit = QTimeEdit()
        self.auto_time_edit.setDisplayFormat("HH:mm")
        self.auto_time_edit.setTime(QTime(6, 0))
        self.auto_time_edit.setFont(QFont("微软雅黑", 10))
        self.auto_time_edit.setFixedWidth(110)
        self.auto_time_edit.setStyleSheet("""
            QTimeEdit {
                color: #0D47A1;
                font-weight: bold;
                background: #FFFFFF;
                border: 1px solid #90CAF9;
                border-radius: 4px;
                padding: 2px 20px 2px 6px;
            }
            QTimeEdit::up-button, QTimeEdit::down-button {
                width: 16px;
            }
        """)
        self.auto_time_edit.timeChanged.connect(self.on_auto_time_changed)
        info_layout.addWidget(self.auto_time_edit)

        separator_0 = QLabel("|")
        separator_0.setFont(QFont("微软雅黑", 10))
        separator_0.setStyleSheet("color: #BDBDBD; background: transparent; border: none;")
        info_layout.addWidget(separator_0)

        self.next_execution_time_label = QLabel("Next Run: Calculating...")
        self.next_execution_time_label.setFont(QFont("微软雅黑", 10))
        self.next_execution_time_label.setStyleSheet("""
            QLabel {
                color: #1976D2;
                font-weight: bold;
                background: transparent;
                border: none;
            }
        """)
        info_layout.addWidget(self.next_execution_time_label)

        separator_1 = QLabel("|")
        separator_1.setFont(QFont("微软雅黑", 10))
        separator_1.setStyleSheet("color: #BDBDBD; background: transparent; border: none;")
        info_layout.addWidget(separator_1)

        self.countdown_label = QLabel("Countdown: Calculating...")
        self.countdown_label.setFont(QFont("微软雅黑", 10))
        self.countdown_label.setStyleSheet("""
            QLabel {
                color: #0D47A1;
                font-weight: bold;
                background: transparent;
                border: none;
            }
        """)
        info_layout.addWidget(self.countdown_label)

        separator_2 = QLabel("|")
        separator_2.setFont(QFont("微软雅黑", 10))
        separator_2.setStyleSheet("color: #BDBDBD; background: transparent; border: none;")
        info_layout.addWidget(separator_2)

        self.next_task_preview_label = QLabel("Next Task: Loading...")
        self.next_task_preview_label.setFont(QFont("微软雅黑", 10))
        self.next_task_preview_label.setStyleSheet("""
            QLabel {
                color: #1976D2;
                font-weight: bold;
                background: transparent;
                border: none;
            }
        """)
        self.next_task_preview_label.setWordWrap(False)
        info_layout.addWidget(self.next_task_preview_label)

        info_layout.addStretch()

        card_layout.addLayout(info_layout)

        auto_control_layout.addWidget(info_card)
        auto_control_layout.addStretch()

        input_layout.addWidget(self.task_manual_control_widget)
        input_layout.addWidget(self.task_auto_control_widget)

        self.task_manual_control_widget.setVisible(True)
        self.task_auto_control_widget.setVisible(False)

        input_group.setLayout(input_layout)
        layout.addWidget(input_group)

        timeline_group = QGroupBox("Agent Process Visualization")
        timeline_layout = QVBoxLayout()
        self.timeline_widget = TimelineWidget()
        self.timeline_widget.node_clicked.connect(self.on_timeline_node_clicked)
        timeline_layout.addWidget(self.timeline_widget)
        timeline_group.setLayout(timeline_layout)
        layout.addWidget(timeline_group)

        output_group = QGroupBox("Execution Output")
        output_layout = QVBoxLayout()

        self.output_text = QTextEdit()
        self.output_text.setReadOnly(True)
        self.output_text.setFont(QFont("Consolas", 10))
        output_layout.addWidget(self.output_text)

        output_group.setLayout(output_layout)
        layout.addWidget(output_group)

        self.timeline_widget.show()
        output_group.hide()

        layout.setStretch(0, 0)
        layout.setStretch(1, 3)

        return widget

    def create_environment_tab(self):
        widget = QWidget()
        layout = QHBoxLayout(widget)

        self.env_tab_widget = QTabWidget()
        self.env_tab_widget.setFont(QFont("微软雅黑", 9))

        self.init_env_parameter_settings()

        self.env_tab_widget.addTab(self.create_environment_monitoring_tab(), "Environment Monitoring")
        self.env_tab_widget.addTab(self.create_soil_monitoring_tab(), "Soil Monitoring")
        self.env_tab_widget.addTab(self.create_pest_monitoring_tab(), "Pest and Disease Monitoring")
        self.env_tab_widget.addTab(self.create_crop_monitoring_tab(), "Crop Monitoring")

        env_table_group = QGroupBox("Condition Monitoring")
        env_table_layout = QVBoxLayout()
        env_table_layout.addWidget(self.env_tab_widget)

        button_layout = QHBoxLayout()

        self.env_tab_types = {
            0: "environment",
            1: "soil",
            2: "pest",
            3: "crop"
        }

        self.env_config_btn = QPushButton("Parameter Settings")
        self.env_config_btn.clicked.connect(self.on_env_config_clicked)
        button_layout.addWidget(self.env_config_btn)

        self.env_refresh_btn = QPushButton("Refresh Data")
        self.env_refresh_btn.clicked.connect(self.on_env_refresh_clicked)
        button_layout.addWidget(self.env_refresh_btn)

        self.env_reset_btn = QPushButton("Reset Display")
        self.env_reset_btn.clicked.connect(self.on_env_reset_clicked)
        button_layout.addWidget(self.env_reset_btn)

        button_layout.addStretch()
        env_table_layout.addLayout(button_layout)

        self.env_tab_widget.currentChanged.connect(self.on_env_tab_changed)

        env_table_group.setLayout(env_table_layout)

        sensor_group = QGroupBox("Sensor Status")
        sensor_layout = QVBoxLayout()

        sensors = ["Temperature Sensor", "Humidity Sensor", "Soil Temperature Sensor",
                   "Soil Moisture Sensor", "Wind Speed Sensor", "Light Sensor"]

        self.sensor_labels = {}
        self.sensor_cards = {}

        for i, sensor in enumerate(sensors):
            sensor_card = self.create_sensor_card(sensor)
            sensor_layout.addWidget(sensor_card)
            self.sensor_cards[sensor] = sensor_card

        sensor_layout.addStretch()
        sensor_group.setLayout(sensor_layout)

        layout.addWidget(sensor_group, 1)
        layout.addWidget(env_table_group, 4)

        sensor_group.setMinimumWidth(220)
        sensor_group.setMaximumWidth(360)
        env_table_group.setMinimumWidth(400)

        sensor_group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        for sensor_name, card in self.sensor_cards.items():
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.update_all_sensor_status()

        return widget

    def on_env_config_clicked(self):
        current_index = self.env_tab_widget.currentIndex()
        tab_type = self.env_tab_types.get(current_index, "environment")
        self.open_env_parameter_config(tab_type)

    def on_env_refresh_clicked(self):
        current_index = self.env_tab_widget.currentIndex()
        tab_type = self.env_tab_types.get(current_index, "environment")
        self.refresh_environment_data(tab_type)

    def on_env_reset_clicked(self):
        current_index = self.env_tab_widget.currentIndex()
        tab_type = self.env_tab_types.get(current_index, "environment")
        self.reset_env_table_display(tab_type)

    def on_env_tab_changed(self, index):
        category = self.env_tab_types.get(index)
        if category and self.env_tab_widget.isVisible():
            self.refresh_environment_data(category)

    def create_sensor_card(self, sensor_name):
        card = QGroupBox()
        card.setMinimumHeight(70)
        card.setMaximumHeight(110)
        card.setStyleSheet("""
            QGroupBox {
                background-color: #FAFAFA;
                border: 1px solid #E0E0E0;
                border-radius: 8px;
                margin: 5px;
                padding: 10px;
                font-family: "微软雅黑";
                font-size: 12px;
                font-weight: bold;
            }
            QGroupBox:hover {
                background-color: #F5F5F5;
                border: 1px solid #D0D0D0;
            }
        """)

        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(10, 5, 10, 5)
        card_layout.setSpacing(10)

        sensor_name_lower = sensor_name.lower()
        icon_label = QLabel(
            "🌡️" if "temperature" in sensor_name_lower else
            "💧" if "humidity" in sensor_name_lower or "moisture" in sensor_name_lower else
            "🌪" if "wind" in sensor_name_lower else
            "🔆"
        )
        icon_label.setStyleSheet("font-size: 16px;")
        icon_label.setMinimumWidth(20)
        card_layout.addWidget(icon_label)

        name_label = QLabel(sensor_name)
        name_label.setStyleSheet("""
            QLabel {
                color: #333333;
                font-family: "微软雅黑";
                font-size: 14px;
                font-weight: bold;
            }
        """)
        name_label.setWordWrap(True)
        name_label.setMinimumWidth(80)
        name_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        card_layout.addWidget(name_label, 1)

        card_layout.addStretch()

        status_indicator = QLabel()
        status_indicator.setFixedSize(12, 12)
        status_indicator.setStyleSheet("""
            QLabel {
                background-color: #4CAF50;
                border-radius: 14px;
                border: 2px solid #FFFFFF;
                box-shadow: 0 2px 4px rgba(0,0,0,0.2);
            }
        """)
        card_layout.addWidget(status_indicator)

        status_label = QLabel("Normal")
        status_label.setStyleSheet("""
            QLabel {
                color: #4CAF50;
                font-family: "微软雅黑";
                font-size: 14px;
                font-weight: bold;
                padding: 2px;
            }
        """)
        status_label.setMinimumWidth(35)
        card_layout.addWidget(status_label)

        self.sensor_labels[sensor_name] = {
            'indicator': status_indicator,
            'label': status_label,
            'card': card
        }

        return card

    def update_all_sensor_status(self):
        try:
            sensor_param_map = {
                "Temperature Sensor": "temperature",
                "Humidity Sensor": "humidity",
                "Soil Temperature Sensor": "soil_temp",
                "Soil Moisture Sensor": "soil_moisture",
                "Wind Speed Sensor": "wind_speed",
                "Light Sensor": "light",
            }

            config = farm_resources_config.ZD_OPERATION_CONFIG
            environment_options = config.get("environment_options", {})

            if not environment_options:
                for sensor_name in sensor_param_map:
                    self.update_sensor_status(sensor_name, is_normal=False, status_text="Abnormal")
                return

            for sensor_name, param_key in sensor_param_map.items():
                if sensor_name not in getattr(self, "sensor_labels", {}):
                    continue

                is_normal = True

                for plot_id, opts in environment_options.items():
                    value_list = opts.get(param_key, None)

                    if not isinstance(value_list, list) or len(value_list) == 0:
                        is_normal = False
                        break
                    raw = value_list[0]
                    if raw is None or (isinstance(raw, str) and raw.strip() in ("", "--")):
                        is_normal = False
                        break
                    try:
                        float(raw)
                    except (TypeError, ValueError):
                        is_normal = False
                        break

                self.update_sensor_status(
                    sensor_name,
                    is_normal=is_normal,
                    status_text="Normal" if is_normal else "Abnormal",
                )
        except Exception as e:
            self.append_log(f"[WARN] 更新传感器状态失败（数据库未配置时为正常现象）: {e}")

    def update_sensor_status(self, sensor_name, is_normal=True, status_text=None):
        if sensor_name in self.sensor_labels:
            controls = self.sensor_labels[sensor_name]
            indicator = controls['indicator']
            label = controls['label']
            card = controls['card']

            if is_normal:
                indicator.setStyleSheet("""
                    QLabel {
                        background-color: #4CAF50;
                        border-radius: 6px;
                        border: 2px solid #FFFFFF;
                        box-shadow: 0 2px 4px rgba(0,0,0,0.2);
                    }
                """)
                label.setStyleSheet("""
                    QLabel {
                        color: #4CAF50;
                        font-family: "微软雅黑";
                        font-size: 14px;
                        font-weight: bold;
                        padding: 2px;
                    }
                """)
                label.setText(status_text or "Normal")
                card.setStyleSheet("""
                    QGroupBox {
                        background-color: #FAFAFA;
                        border: 1px solid #E0E0E0;
                        border-radius: 8px;
                        margin: 5px;
                        padding: 10px;
                        font-family: "微软雅黑";
                        font-size: 12px;
                        font-weight: bold;
                    }
                    QGroupBox:hover {
                        background-color: #F5F5F5;
                        border: 1px solid #D0D0D0;
                    }
                """)
            else:
                indicator.setStyleSheet("""
                    QLabel {
                        background-color: #F44336;
                        border-radius: 6px;
                        border: 2px solid #FFFFFF;
                        box-shadow: 0 2px 4px rgba(0,0,0,0.2);
                    }
                """)
                label.setStyleSheet("""
                    QLabel {
                        color: #F44336;
                        font-family: "微软雅黑";
                        font-size: 14px;
                        font-weight: bold;
                        padding: 2px;
                    }
                """)
                label.setText(status_text or "Abnormal")
                card.setStyleSheet("""
                    QGroupBox {
                        background-color: #FFEBEE;
                        border: 1px solid #FFCDD2;
                        border-radius: 8px;
                        margin: 5px;
                        padding: 10px;
                        font-family: "微软雅黑";
                        font-size: 12px;
                        font-weight: bold;
                    }
                    QGroupBox:hover {
                        background-color: #FFCDD2;
                        border: 1px solid #FF8A80;
                    }
                """)

    def create_environment_monitoring_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.env_table_environment = QTableWidget()
        self.setup_env_table(self.env_table_environment, "environment")
        layout.addWidget(self.env_table_environment)

        return widget

    def create_soil_monitoring_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.env_table_soil = QTableWidget()
        self.setup_env_table(self.env_table_soil, "soil")
        layout.addWidget(self.env_table_soil)

        return widget

    def create_pest_monitoring_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.env_table_pest = QTableWidget()
        self.setup_env_table(self.env_table_pest, "pest")
        layout.addWidget(self.env_table_pest)

        return widget

    def create_crop_monitoring_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.env_table_crop = QTableWidget()
        self.setup_env_table(self.env_table_crop, "crop")
        layout.addWidget(self.env_table_crop)

        return widget

    def create_operation_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        status_group = QGroupBox("Current Operation Status")
        status_layout = QGridLayout()

        self.operation_type_label = QLabel("--")
        self.current_date_label = QLabel("--")
        self.suggested_date_label = QLabel("--")
        self.planting_date_label = QLabel("--")
        self.days_since_planting_label = QLabel("--")
        self.operation_status_label = QLabel("--")
        self.operation_progress_label = QLabel("--")

        self.operation_type_label_text = QLabel("Operation Type:")
        self.current_date_label_text = QLabel("Current Date:")
        self.suggested_date_label_text = QLabel("Suggested Operation Date:")
        self.operation_status_label_text = QLabel("Operation Status:")

        status_layout.addWidget(self.operation_type_label_text, 0, 0)
        status_layout.addWidget(self.operation_type_label, 0, 1)
        status_layout.addWidget(self.current_date_label_text, 1, 0)
        status_layout.addWidget(self.current_date_label, 1, 1)
        status_layout.addWidget(self.suggested_date_label_text, 2, 0)
        status_layout.addWidget(self.suggested_date_label, 2, 1)
        status_layout.addWidget(self.operation_status_label_text, 3, 0)
        status_layout.addWidget(self.operation_status_label, 3, 1)

        self.no_task_label = QLabel("Current task not completed")
        self.no_task_label.setAlignment(Qt.AlignCenter)
        self.no_task_label.setStyleSheet("""
            QLabel {
                color: #000000;
                font-size: 18px;
                padding: 10px;
                border-radius: 5px;
                margin: 10px;
            }
        """)
        status_layout.addWidget(self.no_task_label, 0, 0, 1, 2)
        self.no_task_label.hide()

        self.operation_type_label_text.hide()
        self.operation_type_label.hide()
        self.current_date_label_text.hide()
        self.current_date_label.hide()
        self.suggested_date_label_text.hide()
        self.suggested_date_label.hide()
        self.operation_status_label_text.hide()
        self.operation_status_label.hide()

        self.planting_date_label_text = QLabel("Planting Date:")
        self.days_since_planting_label_text = QLabel("Days After Planting:")

        status_group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        status_group.setLayout(status_layout)
        layout.addWidget(status_group)

        self.status_labels = {
            'operation_type': self.operation_type_label,
            'current_date': self.current_date_label,
            'suggested_date': self.suggested_date_label,
            'planting_date': self.planting_date_label,
            'days_since_planting': self.days_since_planting_label,
            'operation_status': self.operation_status_label
        }

        self.status_label_texts = {
            'operation_type': self.operation_type_label_text,
            'current_date': self.current_date_label_text,
            'suggested_date': self.suggested_date_label_text,
            'planting_date': self.planting_date_label_text,
            'days_since_planting': self.days_since_planting_label_text,
            'operation_status': self.operation_status_label_text
        }

        history_group = QGroupBox("Operation History")
        history_layout = QVBoxLayout()

        history_toolbar = QHBoxLayout()

        self.refresh_history_btn = QPushButton("Refresh History")
        self.refresh_history_btn.clicked.connect(self.refresh_operation_history)
        self.refresh_history_btn.setToolTip("Extract operation history from output again")

        self.clear_history_btn = QPushButton("Clear History")
        self.clear_history_btn.clicked.connect(self.clear_operation_history)
        self.clear_history_btn.setToolTip("Clear all history records")

        history_toolbar.addWidget(self.refresh_history_btn)
        history_toolbar.addWidget(self.clear_history_btn)
        history_toolbar.addStretch()


        self.history_table = QTableWidget()
        self.history_table.setColumnCount(4)
        self.history_table.setHorizontalHeaderLabels([
            "Date", "Operation Type", "Operation Status", "Notes"
        ])
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

        self.history_table.cellClicked.connect(self.on_history_table_cell_clicked)

        self.history_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.history_table.setSelectionMode(QAbstractItemView.SingleSelection)

        self.history_table.setColumnWidth(3, 150)
        self.history_table.setWordWrap(True)

        self.history_table.setEditTriggers(QAbstractItemView.NoEditTriggers)

        history_layout.addLayout(history_toolbar)
        history_layout.addWidget(self.history_table)
        history_group.setLayout(history_layout)
        layout.addWidget(history_group)

        return widget

    def create_field_marking_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        self.field_marking_widget = FieldMarkingWidget(main_window=self)
        self.field_marking_widget.fields_changed.connect(self.on_fields_changed)

        layout.addWidget(self.field_marking_widget)

        return widget

    def create_scheduling_visualization_tab(self):
        widget = QWidget()
        main_layout = QVBoxLayout(widget)

        control_group = QGroupBox("Scheduling Control Panel")
        control_main_layout = QVBoxLayout()
        control_main_layout.setSpacing(0)

        mode_layout = QHBoxLayout()
        mode_label = QLabel("Control Mode:")
        mode_label.setFont(QFont("微软雅黑", 10))
        mode_layout.addWidget(mode_label)

        viz_manual_label = QLabel("Manual")
        viz_manual_label.setFont(QFont("微软雅黑", 10))
        mode_layout.addWidget(viz_manual_label)

        self.viz_mode_toggle = IOSToggleSwitch()
        self.viz_mode_toggle.setChecked(False)
        self.viz_mode_toggle.stateChanged.connect(self.on_control_mode_changed)
        mode_layout.addWidget(self.viz_mode_toggle)

        viz_auto_label = QLabel("Auto")
        viz_auto_label.setFont(QFont("微软雅黑", 10))
        mode_layout.addWidget(viz_auto_label)

        self.manual_control_widget = QWidget()
        manual_control_layout = QVBoxLayout(self.manual_control_widget)
        manual_control_layout.setContentsMargins(0, 0, 0, 0)
        manual_control_layout.setSpacing(0)

        toolbar = QHBoxLayout()

        self.pause_playback_btn = QPushButton("Pause")
        self.pause_playback_btn.clicked.connect(self.pause_playback)
        self.pause_playback_btn.setEnabled(False)

        speed_label = QLabel("Speed:")
        self.speed_combo = QComboBox()
        self.speed_combo.addItems([
            "1x (1 sec = 1 sec)",
            "60x (1 sec = 1 min)",
            "600x (1 sec = 10 min)",
            "3600x (1 sec = 1 h)"
        ])
        self.speed_combo.setCurrentIndex(1)
        self.speed_combo.currentIndexChanged.connect(self.on_speed_changed)

        toolbar.addWidget(self.pause_playback_btn)
        toolbar.addWidget(speed_label)
        toolbar.addWidget(self.speed_combo)

        self.pause_playback_btn.hide()
        speed_label.hide()
        self.speed_combo.hide()

        self.realtime_dispatch_btn = QPushButton("Real-time Scheduling")
        self.realtime_dispatch_btn.setStyleSheet("""
            QPushButton {
                background-color: #4CAF50;
                color: white;
                border: none;
                padding: 8px 16px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #45a049;
            }
            QPushButton:disabled {
                background-color: #cccccc;
            }
        """)
        self.realtime_dispatch_btn.clicked.connect(self.on_realtime_dispatch_clicked)

        self.load_task_file_btn = QPushButton("Load Task File")
        self.load_task_file_btn.clicked.connect(self.on_load_task_file_clicked)

        self.task_file_label = QLabel("No file loaded")
        self.task_file_label.setStyleSheet("color: #666; font-style: italic;")
        self.task_file_label.hide()

        self.manual_mode_action_widget = QWidget()
        manual_mode_action_layout = QHBoxLayout(self.manual_mode_action_widget)
        manual_mode_action_layout.setContentsMargins(12, 0, 0, 0)
        manual_mode_action_layout.setSpacing(6)
        manual_mode_action_layout.addWidget(self.realtime_dispatch_btn)
        manual_mode_action_layout.addWidget(self.load_task_file_btn)
        manual_mode_action_layout.addWidget(self.task_file_label)
        mode_layout.addWidget(self.manual_mode_action_widget)

        toolbar.addStretch()
        mode_layout.addStretch()
        control_main_layout.addLayout(mode_layout)

        manual_control_layout.addLayout(toolbar)

        timeline_layout = QVBoxLayout()
        timeline_label = QLabel("Timeline Control:")
        timeline_layout.addWidget(timeline_label)

        self.time_slider = QSlider(Qt.Horizontal)
        self.time_slider.setMinimum(0)
        self.time_slider.setMaximum(1000)
        self.time_slider.setValue(0)
        self.time_slider.sliderPressed.connect(self.on_slider_pressed)
        self.time_slider.sliderReleased.connect(self.on_slider_released)
        timeline_layout.addWidget(self.time_slider)

        time_display_layout = QHBoxLayout()
        self.current_time_label = QLabel("Current Time: 0.00h")
        self.total_time_label = QLabel("Total Duration: 0.00h")
        time_display_layout.addWidget(self.current_time_label)
        time_display_layout.addStretch()
        time_display_layout.addWidget(self.total_time_label)
        timeline_layout.addLayout(time_display_layout)


        control_main_layout.addWidget(self.manual_control_widget)
        control_group.setLayout(control_main_layout)
        control_group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        control_group.layout().activate()

        fixed_control_height = control_group.sizeHint().height()
        control_group.setFixedHeight(fixed_control_height)
        main_layout.addWidget(control_group)

        content_layout = QHBoxLayout()

        left_layout = QVBoxLayout()

        monitoring_group = QGroupBox("Operation Monitoring")
        monitoring_layout = QVBoxLayout()

        self.visualization_widget = VisualizationWidget()
        monitoring_layout.addWidget(self.visualization_widget)

        monitoring_group.setLayout(monitoring_layout)
        left_layout.addWidget(monitoring_group)
        content_layout.addLayout(left_layout, 3)

        status_monitoring_group = QGroupBox("Status Monitoring")
        status_layout = QVBoxLayout()

        self.info_panel = InfoPanel()
        self.info_panel.set_main_window(self)
        status_layout.addWidget(self.info_panel)

        status_monitoring_group.setLayout(status_layout)
        content_layout.addWidget(status_monitoring_group, 1)

        main_layout.addLayout(content_layout)

        self.animation_controller = AnimationController()
        self.animation_controller.time_updated.connect(self.on_time_updated)
        self.animation_controller.event_triggered.connect(self.on_event_triggered)
        self.animation_controller.state_changed.connect(self.on_animation_state_changed)
        self.animation_controller.completed.connect(self.on_dispatch_completed)

        self.schedule_data = None
        self.field_states = {}
        self.machine_states = {}
        self.dispatch_active = False
        self.last_update_time = None

        self.road_graph = None
        self.path_planner = None
        self.plot_positions = {}
        self.warehouse_position = None

        self.realtime_mode = False
        self.machine_realtime_positions = {}
        self.field_entry_points = {}
        self.task_file_path = ""
        self.task_file_content = None
        self.task_file_source_name = ""
        self.task_file_source_kind = ""
        self.loaded_task_data = None
        self.waiting_to_start_plots = set()
        self.plot_completion_status = {}
        self.current_dispatch_phase = 'tillage_sowing'
        self._pending_completion_wait = {}
        self._processed_completion_signatures = set()
        self._dispatch_active_machine_ids = set()

        self._dispatch_completion_handled = False
        self._rescheduling_in_progress = False
        self._rescheduling_requested_while_running = False
        self._completion_dialog_title = "Done"
        self._completion_dialog_message = "Schedule playback finished."
        self.info_panel.set_animation_controller(self.animation_controller)

        self.info_panel.machine_task_completed.connect(self.on_machine_task_completed)

        self.visualization_widget.machine_returned.connect(self.on_machine_returned_to_warehouse)

        return widget

    def create_log_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        filter_layout = QHBoxLayout()
        filter_layout.addWidget(QLabel("Log Level:"))

        self.log_filter_all = QPushButton("All")
        self.log_filter_info = QPushButton("Info")
        self.log_filter_warning = QPushButton("Warning")
        self.log_filter_error = QPushButton("Error")

        for btn in [self.log_filter_all, self.log_filter_info,
                   self.log_filter_warning, self.log_filter_error]:
            btn.setCheckable(True)
            filter_layout.addWidget(btn)

        self.log_filter_all.setChecked(True)
        filter_layout.addStretch()

        layout.addLayout(filter_layout)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 9))
        layout.addWidget(self.log_text)

        log_btn_layout = QHBoxLayout()

        clear_log_btn = QPushButton("Clear Log")
        clear_log_btn.clicked.connect(lambda: self.log_text.clear())

        export_log_btn = QPushButton("Export Log")
        export_log_btn.clicked.connect(self.export_log)

        log_btn_layout.addWidget(clear_log_btn)
        log_btn_layout.addWidget(export_log_btn)
        log_btn_layout.addStretch()

        layout.addLayout(log_btn_layout)

        return widget

    def create_config_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)

        info_group = QGroupBox("System Info")
        info_layout = QGridLayout()

        info_layout.addWidget(QLabel("System Version:"), 0, 0)
        info_layout.addWidget(QLabel("v1.0.0"), 0, 1)


        info_group.setLayout(info_layout)
        scroll_layout.addWidget(info_group)

        config_group = QGroupBox("API Configuration")
        config_layout = QVBoxLayout()

        self.config_tab_widget = QTabWidget()
        self.config_tab_widget.setFont(QFont("微软雅黑", 9))

        self.llm_config_table = self.create_llm_subtab()
        self.crop_config_table = self.create_crop_subtab()
        self.weather_forecast_table = self.create_weather_forecast_subtab()
        self.weather_warning_table = self.create_weather_warning_subtab()
        self.search_config_table = self.create_search_subtab()
        self.amap_config_table = self.create_amap_subtab()
        self.database_config_table = self.create_database_subtab()

        self.config_tab_widget.addTab(self.llm_config_table, "LLM Configuration")
        self.config_tab_widget.addTab(self.crop_config_table, "Crop Configuration")
        self.config_tab_widget.addTab(self.weather_forecast_table, "Weather API")
        self.config_tab_widget.addTab(self.weather_warning_table, "Weather Alert API")
        self.config_tab_widget.addTab(self.search_config_table, "Web Search API")
        self.config_tab_widget.addTab(self.amap_config_table, "AMap API")
        self.config_tab_widget.addTab(self.database_config_table, "Database Configuration")

        config_layout.addWidget(self.config_tab_widget)

        config_btn_layout = QHBoxLayout()
        reload_config_btn = QPushButton("Reload Configuration")
        reload_config_btn.clicked.connect(self.load_llm_config)
        save_all_config_btn = QPushButton("Save All Configurations")
        save_all_config_btn.clicked.connect(self.save_llm_config)

        config_btn_layout.addWidget(reload_config_btn)
        config_btn_layout.addWidget(save_all_config_btn)
        config_btn_layout.addStretch()

        config_layout.addLayout(config_btn_layout)

        config_group.setLayout(config_layout)
        scroll_layout.addWidget(config_group)

        config_group = QGroupBox("Local Knowledge Base")
        config_layout = QVBoxLayout()

        self.knowledge_table = QTableWidget(0, 2)
        self.knowledge_table.setHorizontalHeaderLabels(["File Name", "Production Stage"])
        self.knowledge_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.knowledge_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.knowledge_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.knowledge_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.knowledge_table.setMinimumHeight(180)
        config_layout.addWidget(self.knowledge_table)

        kb_btn_layout = QHBoxLayout()
        kb_import_btn = QPushButton("Import File")
        kb_import_btn.clicked.connect(self.import_knowledge_files)
        kb_delete_btn = QPushButton("Delete Selected")
        kb_delete_btn.clicked.connect(self.delete_knowledge_file)
        kb_opendir_btn = QPushButton("Open Folder")
        kb_opendir_btn.clicked.connect(self.open_knowledge_dir)
        kb_btn_layout.addWidget(kb_import_btn)
        kb_btn_layout.addWidget(kb_delete_btn)
        kb_btn_layout.addWidget(kb_opendir_btn)
        kb_btn_layout.addStretch()
        config_layout.addLayout(kb_btn_layout)

        config_group.setLayout(config_layout)
        scroll_layout.addWidget(config_group)

        std_group = QGroupBox("Consumption Standard Parsing")
        std_layout = QVBoxLayout()

        self.std_files_table = QTableWidget(0, 1)
        self.std_files_table.setHorizontalHeaderLabels(["Selected File"])
        self.std_files_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.std_files_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.std_files_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.std_files_table.setMinimumHeight(180)
        std_layout.addWidget(self.std_files_table)

        std_btn_layout = QHBoxLayout()
        std_select_btn = QPushButton("Select Documents")
        std_select_btn.clicked.connect(self.select_standard_docs)
        std_clear_btn = QPushButton("Clear Selection")
        std_clear_btn.clicked.connect(self.clear_standard_docs)
        std_parse_btn = QPushButton("Parse (LLM)")
        std_parse_btn.clicked.connect(self.parse_standard_docs)
        std_write_btn = QPushButton("Confirm Write to Database")
        std_write_btn.clicked.connect(self.confirm_write_standards)
        std_btn_layout.addWidget(std_select_btn)
        std_btn_layout.addWidget(std_clear_btn)
        std_btn_layout.addWidget(std_parse_btn)
        std_btn_layout.addStretch()
        std_btn_layout.addWidget(std_write_btn)
        std_layout.addLayout(std_btn_layout)

        self._std_parsed_result = None

        std_group.setLayout(std_layout)
        scroll_layout.addWidget(std_group)

        thresh_group = QGroupBox("Environment Threshold Parsing")
        thresh_layout = QVBoxLayout()

        self.thresh_files_table = QTableWidget(0, 1)
        self.thresh_files_table.setHorizontalHeaderLabels(["Selected File"])
        self.thresh_files_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.thresh_files_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.thresh_files_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.thresh_files_table.setMinimumHeight(180)
        thresh_layout.addWidget(self.thresh_files_table)

        thresh_btn_layout = QHBoxLayout()
        thresh_select_btn = QPushButton("Select Documents")
        thresh_select_btn.clicked.connect(self.select_threshold_docs)
        thresh_clear_btn = QPushButton("Clear Selection")
        thresh_clear_btn.clicked.connect(self.clear_threshold_docs)
        thresh_parse_btn = QPushButton("Parse (LLM)")
        thresh_parse_btn.clicked.connect(self.parse_threshold_docs)
        thresh_write_btn = QPushButton("Confirm Write to Database")
        thresh_write_btn.clicked.connect(self.confirm_write_thresholds)
        thresh_btn_layout.addWidget(thresh_select_btn)
        thresh_btn_layout.addWidget(thresh_clear_btn)
        thresh_btn_layout.addWidget(thresh_parse_btn)
        thresh_btn_layout.addStretch()
        thresh_btn_layout.addWidget(thresh_write_btn)
        thresh_layout.addLayout(thresh_btn_layout)

        self._thresh_parsed_result = None

        thresh_group.setLayout(thresh_layout)
        scroll_layout.addWidget(thresh_group)

        self.refresh_knowledge_list()
        self._refresh_std_files_table()
        self._refresh_thresh_files_table()

        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)

        self.load_llm_config()

        return widget

    def create_machine_config_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)

        machine_group = QGroupBox("Farm Machinery Parameter Configuration")
        machine_layout = QVBoxLayout()

        card_scroll = QScrollArea()
        card_scroll.setWidgetResizable(True)
        card_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        card_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.cards_container = QWidget()
        self.cards_layout = QGridLayout(self.cards_container)
        self.cards_layout.setSpacing(15)
        self.cards_layout.setContentsMargins(15, 15, 15, 15)

        self.machine_cards = {}
        self._delete_mode = False

        card_scroll.setWidget(self.cards_container)
        machine_layout.addWidget(card_scroll)

        machine_btn_layout = QHBoxLayout()
        load_machine_btn = QPushButton("Load Machinery Configuration")
        load_machine_btn.clicked.connect(self.load_machine_cards_config)
        save_machine_btn = QPushButton("Save Machinery Configuration")
        save_machine_btn.clicked.connect(self.save_cards_config)
        add_machine_btn = QPushButton("+ Add Machine")
        add_machine_btn.clicked.connect(self.add_machine_card)
        remove_machine_btn = QPushButton("- Remove Machine")
        remove_machine_btn.clicked.connect(self.remove_machine_card)
        machine_btn_layout.addWidget(load_machine_btn)
        machine_btn_layout.addWidget(save_machine_btn)
        machine_btn_layout.addWidget(add_machine_btn)
        machine_btn_layout.addWidget(remove_machine_btn)
        machine_btn_layout.addStretch()
        machine_layout.addLayout(machine_btn_layout)


        machine_group.setLayout(machine_layout)
        scroll_layout.addWidget(machine_group)

        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)

        self.load_machine_cards_config()

        return widget

    def create_warehouse_config_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)

        warehouse_group = QGroupBox("Material Warehouse Configuration")
        warehouse_layout = QVBoxLayout()

        self.warehouse_tabs = QTabWidget()
        self.warehouse_tabs.setFont(QFont("微软雅黑", 9))

        self.material_cards = {}
        self.material_cards_layouts = {}
        self._material_delete_modes = {}

        self.warehouse_tabs.addTab(self.create_material_stock_cards_tab("fertilizer"), "Fertilizer Stock")

        self.warehouse_tabs.addTab(self.create_material_stock_cards_tab("pesticide"), "Pesticide Stock")

        self.warehouse_tabs.addTab(self.create_material_stock_cards_tab("seed"), "Seed Stock")

        warehouse_layout.addWidget(self.warehouse_tabs)

        warehouse_btn_layout = QHBoxLayout()
        load_warehouse_btn = QPushButton("Load Warehouse Configuration")
        load_warehouse_btn.clicked.connect(self.load_warehouse_config)
        save_warehouse_btn = QPushButton("Save Warehouse Configuration")
        save_warehouse_btn.clicked.connect(self.save_warehouse_config)
        warehouse_btn_layout.addWidget(load_warehouse_btn)
        warehouse_btn_layout.addWidget(save_warehouse_btn)
        warehouse_btn_layout.addStretch()
        warehouse_layout.addLayout(warehouse_btn_layout)

        warehouse_group.setLayout(warehouse_layout)
        scroll_layout.addWidget(warehouse_group)

        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)

        self.load_warehouse_config()

        return widget

    def create_material_stock_cards_tab(self, category):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)

        card_scroll = QScrollArea()
        card_scroll.setWidgetResizable(True)
        card_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        card_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        cards_container = QWidget()
        cards_layout = QGridLayout(cards_container)
        cards_layout.setSpacing(15)
        cards_layout.setContentsMargins(15, 15, 15, 15)
        card_scroll.setWidget(cards_container)

        self.material_cards[category] = {}
        self.material_cards_layouts[category] = cards_layout
        self._material_delete_modes[category] = False

        layout.addWidget(card_scroll)

        button_layout = QHBoxLayout()
        category_label_map = {
            "fertilizer": "Fertilizer",
            "pesticide": "Pesticide",
            "seed": "Seed",
        }
        label = category_label_map.get(category, "Material")

        add_btn = QPushButton(f"+ Add {label}")
        add_btn.clicked.connect(lambda checked=False, c=category: self.add_material_stock_card(c))
        remove_btn = QPushButton(f"- Remove {label}")
        remove_btn.clicked.connect(lambda checked=False, c=category: self.remove_material_stock_card(c))

        button_layout.addWidget(add_btn)
        button_layout.addWidget(remove_btn)
        button_layout.addStretch()
        layout.addLayout(button_layout)

        return widget

    def create_status_bar(self):
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        self.status_bar.setContentsMargins(10, 2, 10, 2)

        self.task_status_indicator = QLabel()
        self.task_status_indicator.setFixedSize(16, 16)
        self.task_status_indicator.setStyleSheet("""
            QLabel {
                background-color: #4CAF50;
                border-radius: 8px;
                border: 2px solid #388E3C;
            }
        """)
        self.status_bar.addWidget(self.task_status_indicator)

        self.breathing_timer = QTimer()
        self.breathing_timer.timeout.connect(self._update_breathing_effect)
        self.breathing_alpha = 1.0
        self.breathing_direction = -1
        self.breathing_color = "#4CAF50"

        self.completion_timer = QTimer()
        self.completion_timer.setSingleShot(True)
        self.completion_timer.timeout.connect(self.set_indicator_ready)

        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("""
            QLabel {
                font-family: "微软雅黑";
                font-size: 14px;
                font-weight: bold;
                margin-left: 5px;
                color: #333333;
            }
        """)
        self.status_bar.addWidget(self.status_label)

        self.status_bar.addWidget(QLabel(""), 1)

        cloud_switch_label = QLabel("Cloud Server")
        cloud_switch_label.setStyleSheet("""
            QLabel {
                font-family: "微软雅黑";
                font-size: 14px;
                font-weight: bold;
                margin-right: 4px;
                color: #333333;
            }
        """)
        self.status_bar.addPermanentWidget(cloud_switch_label)

        self.cloud_server_toggle = IOSToggleSwitch()
        self.cloud_server_toggle.setChecked(True)
        self.status_bar.addPermanentWidget(self.cloud_server_toggle)

        self.cloud_status_indicator = QLabel()
        self.cloud_status_indicator.setFixedSize(16, 16)
        self.cloud_status_indicator.setStyleSheet("""
            QLabel {
                background-color: #9E9E9E;
                border-radius: 8px;
                border: 2px solid #757575;
            }
        """)
        self.status_bar.addPermanentWidget(self.cloud_status_indicator)

        self.cloud_status_label = QLabel("Cloud Server: Disconnected")
        self.cloud_status_label.setStyleSheet("""
            QLabel {
                font-family: "微软雅黑";
                font-size: 14px;
                font-weight: bold;
                margin-left: 5px;
                margin-right: 15px;
                color: #757575;
            }
        """)
        self.status_bar.addPermanentWidget(self.cloud_status_label)

        self.connected_machines_btn = QPushButton("Machine Directory")
        self.connected_machines_btn.setStyleSheet("""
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
        self.connected_machines_btn.clicked.connect(self.show_connected_machines_dialog)
        self.status_bar.addPermanentWidget(self.connected_machines_btn)

        self.time_label = QPushButton()
        self.time_label.setStyleSheet("""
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

        self.time_label.clicked.connect(self.on_time_label_clicked)
        self.update_time()
        self.status_bar.addPermanentWidget(self.time_label)

        self.timer = QTimer()
        self.timer.timeout.connect(self.update_time)
        self.timer.start(1000)

    def update_time(self):
        current_time = time_manager.get_current_time().strftime("%Y-%m-%d  %H:%M:%S")
        time_mode = time_manager.get_time_mode()
        mode_text = "[Planning clock] " if time_mode == "planning" else ""
        self.time_label.setText(f"{mode_text}Current Time： {current_time}")

    def on_time_label_clicked(self):
        dialog = TimeSettingDialog(time_manager, self)
        if dialog.exec_() == QDialog.Accepted:
            self.update_time()

            if self.mode_toggle.isChecked():
                self.update_auto_mode_info()

    def show_connected_machines_dialog(self):
        if self.machines_dialog is not None and self.machines_dialog.isVisible():
            self.machines_dialog.raise_()
            self.machines_dialog.activateWindow()
            return

        from ui.connected_machines_dialog import ConnectedMachinesDialog
        self.machines_dialog = ConnectedMachinesDialog(self)
        self.machines_dialog.show()

        self.machines_dialog.finished.connect(
            lambda: setattr(self, 'machines_dialog', None)
        )

    def set_indicator_ready(self):
        self.breathing_timer.stop()
        self.completion_timer.stop()
        self.task_status_indicator.setStyleSheet("""
            QLabel {
                background-color: #4CAF50;
                border-radius: 8px;
                border: 2px solid #388E3C;
            }
        """)

    def set_indicator_running(self):
        self.completion_timer.stop()
        self.breathing_color = "#F44336"
        self.breathing_alpha = 1.0
        self.breathing_direction = -1
        self.breathing_timer.start(50)

    def set_indicator_completed(self):
        self.breathing_color = "#4CAF50"
        self.breathing_alpha = 1.0
        self.breathing_direction = -1
        self.breathing_timer.start(50)

        self.completion_timer.start(3000)

    def _update_breathing_effect(self):
        self.breathing_alpha += self.breathing_direction * 0.05

        if self.breathing_alpha <= 0.3:
            self.breathing_alpha = 0.3
            self.breathing_direction = 1
        elif self.breathing_alpha >= 1.0:
            self.breathing_alpha = 1.0
            self.breathing_direction = -1

        hex_color = self.breathing_color.lstrip('#')
        r = int(hex_color[0:2], 16)
        g = int(hex_color[2:4], 16)
        b = int(hex_color[4:6], 16)

        if self.breathing_color == "#F44336":
            border_color = "#C62828"
        else:
            border_color = "#388E3C"

        self.task_status_indicator.setStyleSheet(f"""
            QLabel {{
                background-color: rgba({r}, {g}, {b}, {self.breathing_alpha});
                border-radius: 8px;
                border: 2px solid {border_color};
            }}
        """)

    def on_mode_changed(self):
        if not self.mode_toggle.isChecked():
            self.task_manual_control_widget.setVisible(True)
            self.task_auto_control_widget.setVisible(False)
            self.mode_hint_label.setText("Manual Mode: enter a task description or date, then click Start")
            self.append_log("[INFO] 已切换到手动模式")

            if not self.syncing_mode and hasattr(self, 'viz_mode_toggle'):
                self.syncing_mode = True
                self.viz_mode_toggle.setChecked(False)
                self.syncing_mode = False
        else:
            self.task_manual_control_widget.setVisible(False)
            self.task_auto_control_widget.setVisible(True)
            run_time_str = self.get_auto_execution_time_str()
            self.mode_hint_label.setText(f"Auto Mode: the system runs tasks automatically every day at {run_time_str}")
            self.append_log(f"[INFO] 已切换到自动模式，系统将在每天{run_time_str}自动执行任务")

            self.update_auto_mode_info()

            if not self.syncing_mode and hasattr(self, 'viz_mode_toggle'):
                self.syncing_mode = True
                self.viz_mode_toggle.setChecked(True)
                self.syncing_mode = False

        self.save_auto_mode_config()

    def get_auto_execution_time(self):
        if hasattr(self, 'auto_time_edit'):
            t = self.auto_time_edit.time()
            return t.hour(), t.minute()
        return 6, 0

    def get_auto_execution_time_str(self):
        hour, minute = self.get_auto_execution_time()
        return f"{hour:02d}:{minute:02d}"

    def on_auto_time_changed(self, new_time):
        run_time_str = self.get_auto_execution_time_str()
        self.mode_hint_label.setText(f"Auto Mode: the system runs tasks automatically every day at {run_time_str}")
        self.update_auto_mode_info()
        self.save_auto_mode_config()

    def calculate_next_execution_time(self):
        now = time_manager.get_current_time()

        hour, minute = self.get_auto_execution_time()
        next_execution = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

        if next_execution <= now:
            next_execution = next_execution + timedelta(days=1)

        return next_execution

    def format_countdown(self, target_time):
        now = time_manager.get_current_time()
        delta = target_time - now

        if delta.total_seconds() <= 0:
            return "Starting soon"

        total_seconds = int(delta.total_seconds())
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        seconds = total_seconds % 60

        if hours > 0:
            return f"In {hours}h {minutes}m {seconds}s"
        elif minutes > 0:
            return f"In {minutes}m {seconds}s"
        else:
            return f"In {seconds}s"

    def format_auto_task_preview(self, task_input):
        if not task_input:
            return ""

        text = str(task_input).strip()
        date_match = re.match(r'^(\d{4})年(\d{1,2})月(\d{1,2})日(.*)$', text)
        if date_match:
            year, month, day, action = date_match.groups()
            date_part = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
            action = action.strip()

            action_map = {
                "开始田间管理": "start field management",
                "开始准备耕整地和播种的作业": "start land preparation and seeding",
                "开始作物采收": "start crop harvesting",
                "开始耕整播种": "start land preparation and seeding",
            }
            if action in action_map:
                return f"{date_part} {action_map[action]}"

            if action.startswith("开始"):
                operation = action[2:].strip()
                operation_map = {
                    "耕整播种": "land preparation and seeding",
                    "田间管理": "field management",
                    "作物采收": "crop harvesting",
                    "采收": "harvesting",
                }
                return f"{date_part} start {operation_map.get(operation, 'next operation')}"

            return date_part

        return text

    def update_auto_mode_info(self):
        try:
            next_execution = self.calculate_next_execution_time()

            now = time_manager.get_current_time()
            if next_execution.date() == now.date():
                time_str = f"Today {next_execution.strftime('%H:%M')}"
            elif next_execution.date() == (now + timedelta(days=1)).date():
                time_str = f"Tomorrow {next_execution.strftime('%H:%M')}"
            else:
                time_str = next_execution.strftime('%Y-%m-%d %H:%M')

            self.next_execution_time_label.setText(f"Next Run Time: {time_str}")

            countdown_str = self.format_countdown(next_execution)
            self.countdown_label.setText(f"Countdown: {countdown_str}")

            if hasattr(self, 'task_thread') and self.task_thread.isRunning():
                self.next_task_preview_label.setText("Next Task: Determined after the current task completes")
            else:
                try:
                    next_task = self.generate_auto_task_input(
                        target_date=next_execution,
                        assume_current_completed=False
                    )
                    if next_task:
                        preview_task = self.format_auto_task_preview(next_task)
                        self.next_task_preview_label.setText(f"Next Task: {preview_task}")
                    else:
                        self.next_task_preview_label.setText("Next Task: No pending tasks")
                except Exception as e:
                    self.next_task_preview_label.setText("Next Task: Preview generation failed")

        except Exception as e:
            self.append_log(f"[ERROR] 更新自动模式信息失败: {str(e)}")

    def check_auto_execution_time(self):
        if not self.mode_toggle.isChecked():
            return

        self.update_auto_mode_info()

        current_time = time_manager.get_current_time()
        current_date = current_time.strftime("%Y-%m-%d")
        current_hour = current_time.hour
        current_minute = current_time.minute

        target_hour, target_minute = self.get_auto_execution_time()
        if current_hour == target_hour and current_minute == target_minute:
            if self.last_auto_execution_date == current_date:
                return

            if hasattr(self, 'task_thread') and self.task_thread.isRunning():
                self.append_log("[WARNING] 自动执行被跳过：有任务正在执行中")
                return

            self.append_log(f"[INFO] 自动执行触发：{current_time.strftime('%Y-%m-%d %H:%M:%S')}")
            self.auto_execute_task()

            self.last_auto_execution_date = current_date
            self.save_auto_mode_config()

    def auto_execute_task(self):
        try:
            current_time = time_manager.get_current_time()

            task_input = self.generate_auto_task_input(
                target_date=current_time,
                assume_current_completed=False
            )

            if not task_input or task_input.strip() == "":
                self.append_log("[INFO] 作物采收已完成，自动模式停止。请手动开始新一轮任务。")
                self.status_label.setText("Crop harvest is complete. Please proceed manually.")

                if hasattr(self, 'auto_mode_checkbox') and self.auto_mode_checkbox.isChecked():
                    self.auto_mode_checkbox.setChecked(False)
                    self.append_log("[INFO] 自动模式已关闭")

                return

            self.task_input.setText(task_input)

            self.output_text.clear()
            self.timeline_widget.clear_timeline()
            self.current_active_node_id = None
            self._agent_step_counters = {}

            self.reset_operation_status_display()

            self.status_label.setText("Running auto task...")

            self.task_thread = TaskExecutionThread(task_input)

            self.task_thread.output_signal.connect(self.append_output)
            self.task_thread.step_signal.connect(self.parse_and_update_timeline)
            self.task_thread.finished_signal.connect(self.task_finished)
            self.task_thread.error_signal.connect(self.task_error)

            self.task_thread.start()

            self.append_log(f"[INFO] 自动执行任务: {task_input}")

        except Exception as e:
            self.append_log(f"[ERROR] 自动执行任务失败: {e}")
            self.status_label.setText("Auto execution failed")

    def start_task(self):
        user_input = self.task_input.text().strip()

        if not user_input:
            QMessageBox.warning(self, "Warning", "Enter a task description or date")
            return

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

        self.output_text.clear()
        self.timeline_widget.clear_timeline()
        self.current_active_node_id = None
        self._agent_step_counters = {}

        self.reset_operation_status_display()

        self.status_label.setText("Generating scheduling information...")
        self.set_indicator_running()

        self.task_thread = TaskExecutionThread(user_input)

        self.task_thread.output_signal.connect(self.append_output)
        self.task_thread.step_signal.connect(self.parse_and_update_timeline)
        self.task_thread.finished_signal.connect(self.task_finished)
        self.task_thread.error_signal.connect(self.task_error)

        self.task_thread.start()

        self.append_log(f"[INFO] 开始执行任务: {user_input}")

    def stop_task(self):
        if hasattr(self, 'task_thread') and self.task_thread.isRunning():
            self.task_thread.terminate()
            self.task_thread.wait()

        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.status_label.setText("Task stopped")
        self.set_indicator_ready()

        self.append_log("[WARNING] 任务被用户停止")

    def clear_output(self):
        self.output_text.clear()

    def append_output(self, text):
        if "##AGENT_EVENT##" in text:
            filtered_lines = [l for l in text.split('\n') if not l.strip().startswith("##AGENT_EVENT##")]
            text = '\n'.join(filtered_lines)
            if not text.strip():
                return

        if self.current_active_node_id:
            self.timeline_widget.update_node_output(self.current_active_node_id, text)

        self.output_text.append(text)
        self.output_text.verticalScrollBar().setValue(
            self.output_text.verticalScrollBar().maximum()
        )

        self.capture_schedule_data(text)

        _op_match = re.search(r'作业类型:\s*(.+)', text)
        if _op_match:
            self.captured_operation_type = _op_match.group(1).strip()

        self.detect_and_process_daily_summary(text)

        self.detect_resource_alert(text)

        self.detect_notice_alert(text)

        self.detect_cancellation_alerts(text)

        self.detect_correction_alert(text)


    def detect_resource_alert(self, text):
        lines = text.split('\n')

        if "=== 物料清单 ===" in text:
            material_content = []
            capturing = False

            for line in lines:
                if "=== 物料清单 ===" in line:
                    capturing = True
                    material_content.append(line)
                elif capturing:
                    if line.strip().startswith("===") and "物料清单" not in line:
                        break
                    material_content.append(line)

            if material_content:
                alert_message = '\n'.join(material_content).strip()
                warehouse_config_index = 8

                if warehouse_config_index not in self.resource_alerts:
                    self.resource_alerts[warehouse_config_index] = {
                        'message': alert_message,
                        'title': '【物料清单】'
                    }
                    self.start_icon_flashing(warehouse_config_index)

        if "=== 农机具清单 ===" in text:
            machine_content = []
            capturing = False

            for line in lines:
                if "=== 农机具清单 ===" in line:
                    capturing = True
                    machine_content.append(line)
                elif capturing:
                    if line.strip().startswith("===") and "农机具清单" not in line:
                        break

                    if not line.strip() and len(machine_content) > 1:
                        break
                    machine_content.append(line)

            if machine_content:
                alert_message = '\n'.join(machine_content).strip()
                machine_config_index = 7

                if machine_config_index not in self.resource_alerts:
                    self.resource_alerts[machine_config_index] = {
                        'message': alert_message,
                        'title': '【农机具清单】'
                    }
                    self.start_icon_flashing(machine_config_index)

    def detect_notice_alert(self, text):
        if "【注意事项】" in text:
            lines = text.split('\n')
            notice_content = []
            capturing = False

            for line in lines:
                if "【注意事项】" in line:
                    capturing = True
                    notice_content.append(line)
                elif capturing:
                    if line.strip().startswith("==="):
                        break
                    if line.strip().startswith("【") and "注意事项" not in line:
                        break
                    notice_content.append(line)

            if notice_content:
                alert_message = '\n'.join(notice_content).strip()
                task_planning_index = 0

                if task_planning_index not in self.resource_alerts:
                    self.resource_alerts[task_planning_index] = {
                        'message': alert_message,
                        'title': '【注意事项】'
                    }
                    self.start_icon_flashing(task_planning_index)

    def detect_cancellation_alerts(self, text):
        summary_marker_1 = "【任务取消统计汇总信息】"
        summary_marker_2 = "基于任务取消统计汇总信息的补充提示:"

        if summary_marker_1 in text:
            summary_start_index = text.find(summary_marker_1)
        elif summary_marker_2 in text:
            summary_start_index = text.find(summary_marker_2)
        else:
            return

        summary_section = text[summary_start_index:]
        lines = summary_section.split('\n')

        if "=== 物料不足导致的任务取消详情 ===" in summary_section:
            alert_content = []
            capturing = False

            for line in lines:
                if "=== 物料不足导致的任务取消详情 ===" in line:
                    capturing = True
                    alert_content.append(line)
                elif capturing:
                    if line.strip().startswith("===") and "物料不足" not in line:
                        break
                    alert_content.append(line)

            if alert_content:
                alert_message = '\n'.join(alert_content)
                warehouse_config_index = 8

                self.resource_alerts[warehouse_config_index] = {
                    'message': alert_message,
                    'title': '【物料不足详情】'
                }

                self.start_icon_flashing(warehouse_config_index)

        if "=== 农机具不足导致的任务取消详情 ===" in summary_section:
            alert_content = []
            capturing = False

            for line in lines:
                if "=== 农机具不足导致的任务取消详情 ===" in line:
                    capturing = True
                    alert_content.append(line)
                elif capturing:
                    if line.strip().startswith("===") and "农机具不足" not in line:
                        break
                    alert_content.append(line)

            if alert_content:
                alert_message = '\n'.join(alert_content)
                machine_config_index = 7

                self.resource_alerts[machine_config_index] = {
                    'message': alert_message,
                    'title': '【农机具不足详情】'
                }

                self.start_icon_flashing(machine_config_index)

    def detect_correction_alert(self, text):
        lines = text.split('\n')

        correction_markers = [
            "=== 用药用肥安全修正结果 ===",
            "=== 播种状态修正结果 ===",
            "=== 起垄状态修正结果 ===",
            "=== 采收状态修正结果 ===",
            "=== 数据修正详情 ==="
        ]

        found_any_marker = False
        for marker in correction_markers:
            if marker in text:
                correction_content = []
                capturing = False

                for line in lines:
                    if marker in line:
                        capturing = True
                        correction_content.append(line)
                    elif capturing:
                        if line.strip().startswith("===") and marker not in line:
                            break
                        correction_content.append(line)

                if correction_content:
                    alert_message = '\n'.join(correction_content).strip()
                    status_monitor_index = 3

                    if status_monitor_index not in self.resource_alerts:
                        self.resource_alerts[status_monitor_index] = {
                            'message': alert_message,
                            'title': '【数据修正提示】'
                        }
                    else:
                        existing_message = self.resource_alerts[status_monitor_index]['message']
                        self.resource_alerts[status_monitor_index]['message'] = existing_message + '\n\n' + alert_message

                    found_any_marker = True

        if found_any_marker:
            status_monitor_index = 3
            self.start_icon_flashing(status_monitor_index)

    def parse_and_update_timeline(self, text):
        try:
            import json
            event = json.loads(text)
            event_type = event.get('type')
            agent_name = event.get('agent', '')

            if event_type == 'plan':
                steps = event.get('steps', [])
                if agent_name and isinstance(steps, list):
                    offset = getattr(self, '_agent_step_counters', {}).get(agent_name, 0)
                    self.timeline_widget.pre_create_nodes(agent_name, steps, offset)

            elif event_type == 'step_start':
                desc = event.get('desc', '')

                if not hasattr(self, '_agent_step_counters'):
                    self._agent_step_counters = {}
                self._agent_step_counters[agent_name] = self._agent_step_counters.get(agent_name, 0) + 1
                actual_step_num = self._agent_step_counters[agent_name]
                node_id = f"{agent_name}_{actual_step_num}"

                if node_id not in self.timeline_widget.nodes:
                    if 'Master Agent' in agent_name:
                        display_name = self.get_agent_display_name(agent_name)
                        self.timeline_widget.add_master_node(
                            node_id, f"{display_name} 步骤 {actual_step_num}", desc)
                    else:
                        parent_id = self.find_parent_node_for_agent(agent_name)
                        if parent_id:
                            display_name = self.get_agent_display_name(agent_name)
                            node_type = agent_name.lower().replace(' agent', '').replace(' ', '_')
                            self.timeline_widget.add_child_node(
                                parent_id, node_id,
                                f"{display_name} 步骤 {actual_step_num}", desc, node_type)

                self.current_active_node_id = node_id
                self.timeline_widget.set_active_node(node_id)

        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("无法解析时间轴事件，%s", exc)

    def extract_current_step_info(self, text):
        if not ("执行计划" in text and "/" in text and "===" in text):
            return None

        try:
            lines = text.strip().split('\n')
            for line in lines:
                if "执行计划" in line and "/" in line and "===" in line:
                    import re

                    step_pattern = r'===\s*(.+?)\s*执行计划\s*(\d+)/(\d+):\s*(.+?)\s*==='
                    match = re.search(step_pattern, line)

                    if match:
                        agent_name = match.group(1).strip()
                        current_step = match.group(2).strip()
                        total_steps = match.group(3).strip()
                        description = match.group(4).strip()

                        return agent_name, current_step, total_steps, description

                    clean_line = line.replace("===", "").strip()

                    if "执行计划" in clean_line:
                        plan_index = clean_line.find("执行计划")
                        agent_part = clean_line[:plan_index].strip()
                        step_part = clean_line[plan_index + 4:].strip()

                        agent_name = agent_part

                        if "/" in step_part and ":" in step_part:
                            slash_index = step_part.find("/")
                            colon_index = step_part.find(":")

                            step_numbers = step_part[:colon_index].strip()
                            description = step_part[colon_index + 1:].strip()

                            if "/" in step_numbers:
                                current_step, total_steps = step_numbers.split("/", 1)
                                current_step = current_step.strip()
                                total_steps = total_steps.strip()

                                return agent_name, current_step, total_steps, description

        except Exception as e:
            logger.error(f"Exception in extract_current_step_info: {e}")
            import traceback
            traceback.print_exc()

        return None

    def find_parent_node_for_agent(self, agent_name):
        try:
            if self.timeline_widget.master_nodes:
                return self.timeline_widget._find_parent_for_plan_agent(agent_name)

            for node_id, node in self.timeline_widget.nodes.items():
                if "Master" in node.title:
                    return node_id

            parent_id = self.timeline_widget._find_parent_for_plan_agent(agent_name)
            if parent_id:
                return parent_id

            if self.timeline_widget.nodes:
                return list(self.timeline_widget.nodes.keys())[0]

            return None

        except Exception as e:
            logger.error(f"Exception in find_parent_node_for_agent: {e}")
            return None

    def process_other_text_outputs(self, text):
        try:
            if self.pending_nodes_queue:
                last_pending_node = self.pending_nodes_queue[-1]

                if not ("执行计划" in text and "/" in text and "===" in text):
                    last_pending_node['accumulated_outputs'].append(text)
                return

            if hasattr(self, 'current_active_node_id') and self.current_active_node_id:
                if not ("执行计划" in text and "/" in text and "===" in text):
                    self.timeline_widget.update_node_output(self.current_active_node_id, text)

        except Exception as e:
            logger.error(f"Exception in process_other_text_outputs: {e}")

    def capture_schedule_data(self, text):
        try:
            if "=== 农机决策系统运行开始 ===" in text:
                self.is_capturing_schedule = True
                self.schedule_capture_buffer = [text]
                return

            if self.is_capturing_schedule:
                self.schedule_capture_buffer.append(text)

                if "=== Master Agent 执行计划" in text:
                    self.latest_schedule_output = '\n'.join(self.schedule_capture_buffer[:-1])
                    self.is_capturing_schedule = False

                    self.update_schedule_data_status(True)

                    schedule_viz_index = 2
                    self.start_icon_flashing(schedule_viz_index, color='red')

                    if hasattr(self, 'viz_mode_toggle') and self.viz_mode_toggle.isChecked():
                        QTimer.singleShot(100, self.auto_load_and_dispatch)

        except Exception as e:
            logger.error(f"Exception in capture_schedule_data: {e}")

    def update_schedule_data_status(self, has_data):
        try:
            if hasattr(self, 'load_task_file_btn'):
                if has_data:
                    self.load_task_file_btn.setStyleSheet("""
                        QPushButton {
                            background-color: #27ae60;
                            color: white;
                            border: none;
                            padding: 8px 16px;
                            border-radius: 4px;
                            font-weight: bold;
                        }
                        QPushButton:hover {
                            background-color: #229954;
                        }
                    """)
                    self.load_task_file_btn.setText("Load Task File (New Data)")
                else:
                    self.load_task_file_btn.setStyleSheet("")
                    self.load_task_file_btn.setText("Load Task File")

            if hasattr(self, 'task_file_label'):
                if has_data and not self._has_loaded_task_source():
                    self.task_file_label.setText("Auto-captured data detected")
                    self.task_file_label.setStyleSheet("color: #e67e22; font-weight: bold;")
                elif not has_data and not self._has_loaded_task_source():
                    self.task_file_label.setText("No file loaded")
                    self.task_file_label.setStyleSheet("color: #666; font-style: italic;")
        except Exception as e:
            logger.error(f"Exception in update_schedule_data_status: {e}")

    def _has_loaded_task_source(self) -> bool:
        return bool(self.task_file_path or self.task_file_content)

    def _set_task_source(self, file_path=None, content=None, source_name=None, auto_mode=False):
        self.loaded_task_data = None

        if file_path:
            self.task_file_path = file_path
            self.task_file_content = None
            self.task_file_source_kind = "file"
            self.task_file_source_name = source_name or os.path.basename(file_path)
        elif content is not None:
            self.task_file_path = ""
            self.task_file_content = content
            self.task_file_source_kind = "captured"
            self.task_file_source_name = source_name or "自动捕获的Geng_Zhong输出"
        else:
            self.task_file_path = ""
            self.task_file_content = None
            self.task_file_source_kind = ""
            self.task_file_source_name = ""

        if hasattr(self, 'task_file_label'):
            if self._has_loaded_task_source():
                label_text = self.task_file_source_name or "已加载任务数据"
                self.task_file_label.setText(f"Loaded: {label_text}")
                self.task_file_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
            else:
                self.task_file_label.setText("No file loaded")
                self.task_file_label.setStyleSheet("color: #666; font-style: italic;")

        if not auto_mode and self._has_loaded_task_source():
            self.append_log(f"[INFO] 当前任务来源已切换为: {self.task_file_source_name}")

    def _parse_task_content(self, content: str) -> Dict:
        try:
            if not content or not content.strip():
                return {}

            result = {
                'fields': {},
                'machines': {},
                'warehouse': {}
            }

            lines = content.split('\n')

            field_pattern = re.compile(r'正在处理组合.*?地块 (\d+)/\d+，面积: ([\d.]+)')
            task_pattern = re.compile(r'地块 (\d+) 最终任务列表: \[(.*?)\]')

            for line in lines:
                field_match = field_pattern.search(line)
                if field_match:
                    field_id = int(field_match.group(1))
                    area = float(field_match.group(2))
                    result['fields'][field_id] = {'area': area, 'tasks': []}

                task_match = task_pattern.search(line)
                if task_match:
                    field_id = int(task_match.group(1))
                    tasks_str = task_match.group(2)
                    tasks = [t.strip() for t in tasks_str.split(',') if t.strip()]
                    if field_id in result['fields']:
                        result['fields'][field_id]['tasks'] = tasks

            machine_pattern = re.compile(r'(.+?)(\d+)\(型号：.+?\)状态：(.+?)，剩余油量：([\d.]+)')

            in_machine_section = False
            for line in lines:
                if '农机具库所有农机具及其状态' in line:
                    in_machine_section = True
                    continue

                if in_machine_section:
                    machine_match = machine_pattern.search(line)
                    if machine_match:
                        machine_type = machine_match.group(1).strip()
                        machine_num = machine_match.group(2)
                        machine_id = f"{machine_type}{machine_num}"
                        status = machine_match.group(3).strip()
                        oil = float(machine_match.group(4))

                        result['machines'][machine_id] = {
                            'type': machine_type,
                            'id': machine_num,
                            'name': machine_id,
                            'status': status,
                            'oil_left': oil
                        }

            logger.debug(f"解析任务内容成功:")
            logger.debug(f"  - 地块数: {len(result['fields'])}")
            logger.debug(f"  - 农机数: {len(result['machines'])}")

            return result

        except Exception as e:
            logger.error(f"解析任务内容失败: {e}")
            import traceback
            traceback.print_exc()
            return {}

    def _get_loaded_task_data(self, force_reload=False) -> Dict:
        if not force_reload and self.loaded_task_data is not None:
            return self.loaded_task_data

        task_data = {}
        if self.task_file_content:
            task_data = self._parse_task_content(self.task_file_content)
        elif self.task_file_path:
            task_data = self.parse_task_file(self.task_file_path)

        self.loaded_task_data = task_data if task_data else None
        return task_data

    def load_schedule_data(self, auto_mode=False):
        latest_output = (self.latest_schedule_output or "").strip()

        if latest_output:
            use_latest = auto_mode
            if not auto_mode:
                reply = QMessageBox.question(
                    self,
                    "Select Task Data Source",
                    "Latest Geng_Zhong output detected. Use it directly?\n\n"
                    "Click Yes to use auto-captured content\n"
                    "Click No to choose a task file manually",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes
                )
                use_latest = (reply == QMessageBox.Yes)

            if use_latest:
                task_data = self._parse_task_content(latest_output)
                if task_data and task_data.get('fields'):
                    self._set_task_source(
                        content=latest_output,
                        source_name="自动捕获的Geng_Zhong输出",
                        auto_mode=auto_mode
                    )
                    self.loaded_task_data = task_data
                    self.update_schedule_data_status(False)
                    self.append_log("[INFO] 已加载自动捕获的 Geng_Zhong 输出")
                    return True

                if auto_mode:
                    self.append_log("[WARNING] 自动捕获的 Geng_Zhong 输出解析失败，未启动实时调度")
                    return False

                QMessageBox.warning(self, "Warning", "Failed to parse the latest auto-captured content. Please choose a task file manually.")

        if auto_mode:
            self.append_log("[WARNING] 自动模式未检测到可加载的 Geng_Zhong 输出")
            return False

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Task File",
            "",
            "Text Files (*.txt);;All Files (*)"
        )
        if not file_path:
            return False

        task_data = self.parse_task_file(file_path)
        if not task_data or not task_data.get('fields'):
            QMessageBox.warning(self, "Warning", "Task file parsing failed or the file format is invalid.")
            return False

        self._set_task_source(file_path=file_path, source_name=os.path.basename(file_path))
        self.loaded_task_data = task_data
        self.update_schedule_data_status(False)
        self.append_log(f"[INFO] 已通过兼容入口加载任务文件: {os.path.basename(file_path)}")
        return True

    def start_dispatch(self, auto_mode=False):
        if not self._has_loaded_task_source():
            if auto_mode:
                self.append_log("[WARNING] 自动模式未找到可启动的任务数据源")
            else:
                QMessageBox.warning(self, "Warning", "Load a task file or auto-captured task data first")
            return False

        source_name = self.task_file_source_name or "任务数据"
        self.append_log(f"[INFO] 开始使用{source_name}执行实时调度")

        task_data = self._get_loaded_task_data(force_reload=bool(self.task_file_path))
        if not task_data or not task_data.get('fields'):
            if auto_mode:
                self.append_log(f"[WARNING] {source_name}解析失败，无法启动实时调度")
            else:
                QMessageBox.warning(self, "Warning", f"{source_name}parse failed; unable to start real-time scheduling")
            return False

        current_operation_type = ''
        try:
            if getattr(self, 'captured_operation_type', ''):
                current_operation_type = self.captured_operation_type
                self.append_log(f"[INFO] 从输出流捕获到作业类型: {current_operation_type}")
            else:
                op_state = self.get_current_work_status()
                current_operation_type = op_state.get('operation_type', '')
        except Exception as e:
            self.append_log(f"[WARNING] 读取作业阶段失败，默认使用耕整播种调度: {e}")

        if '田间管理' in current_operation_type:
            self.append_log(f"[INFO] 检测到田间管理阶段，使用 guan_algorithm 进行调度")
            return bool(self.perform_field_management_dispatch(task_data, auto_mode=auto_mode))
        elif '采收' in current_operation_type:
            self.append_log(f"[INFO] 检测到采收阶段，使用 shou_algorithm 进行调度")
            return bool(self.perform_harvest_dispatch(task_data, auto_mode=auto_mode))
        else:
            return bool(self.perform_realtime_dispatch(task_data, auto_mode=auto_mode))

    def auto_load_and_dispatch(self):
        try:
            if not self.latest_schedule_output:
                self.append_log("[WARNING] 自动模式未检测到可加载的 Geng_Zhong 输出")
                return False

            schedule_signature = hashlib.sha1(self.latest_schedule_output.encode('utf-8')).hexdigest()
            if schedule_signature == self._last_auto_schedule_signature:
                self.append_log("[INFO] 检测到重复的调度输出，已跳过重复自动调度")
                return False

            success = self.load_schedule_data(auto_mode=True)
            if success and self.start_dispatch(auto_mode=True):
                self._last_auto_schedule_signature = schedule_signature
                return True

            return False
        except Exception as e:
            logger.error(f"Exception in auto_load_and_dispatch: {e}")
            import traceback
            traceback.print_exc()
            self.append_log(f"[ERROR] 自动模式启动实时调度失败: {e}")
            return False

    def get_agent_display_name(self, agent_name):
        return self.agent_name_mapping.get(agent_name, agent_name)

    def process_node_display_queue(self):
        try:
            self.node_display_timer.stop()

            if not self.pending_nodes_queue or self.is_displaying_node:
                return

            self.is_displaying_node = True

            node_info = self.pending_nodes_queue.pop(0)
            agent_name = node_info['agent_name']
            current_step = node_info['current_step']
            total_steps = node_info['total_steps']
            description = node_info['description']
            accumulated_outputs = node_info['accumulated_outputs']
            node_id = node_info['node_id']

            if node_id not in self.timeline_widget.nodes:
                if "Master Agent" in agent_name:
                    display_name = self.get_agent_display_name(agent_name)
                    step_title = f"{display_name} 步骤 {current_step}"
                    self.timeline_widget.add_master_node(node_id, step_title, description)
                else:
                    parent_id = self.find_parent_node_for_agent(agent_name)
                    if parent_id:
                        display_name = self.get_agent_display_name(agent_name)
                        node_type = agent_name.lower().replace(" agent", "").replace(" ", "_")
                        self.timeline_widget.add_child_node(parent_id, node_id, f"{display_name} 步骤 {current_step}", description, node_type)

            self.current_active_node_id = node_id
            self.timeline_widget.set_active_node(node_id)

            for output_text in accumulated_outputs:
                self.timeline_widget.update_node_output(node_id, output_text)

            self.is_displaying_node = False

            if self.pending_nodes_queue:
                self.node_display_timer.start(self.node_display_delay)

        except Exception as e:
            logger.error(f"Exception in process_node_display_queue: {e}")
            import traceback
            traceback.print_exc()
            self.is_displaying_node = False

    def task_finished(self, result):
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.status_label.setText("Task execution completed")

        self.update_operation_status(result)

        self._process_pending_daily_summary()

        self.append_log("[INFO] 任务执行完成")

        self.set_indicator_completed()

        if hasattr(self, 'mode_toggle') and self.mode_toggle.isChecked():
            self.update_auto_mode_info()
            self.append_log("[INFO] 已更新下次任务预览")

    def _process_pending_daily_summary(self):
        try:
            if hasattr(self, '_daily_summary_buffer') and self._daily_summary_buffer:
                if self._has_minimum_summary_content(self._daily_summary_buffer):
                    self.update_operation_history_from_summary(self._daily_summary_buffer)
                    self.append_log("[INFO] 已处理未完成的每日总结")
                else:
                    self.append_log("[WARNING] 缓冲区内容不完整，无法处理")

                self._daily_summary_buffer = ''
                self._daily_summary_detected = False

            self._extract_daily_summary_from_output()

        except Exception as e:
            self.append_log(f"[ERROR] 处理未完成的每日总结失败: {e}")

    def _extract_daily_summary_from_output(self):
        try:
            full_output = self.output_text.toPlainText()

            import re

            summary_pattern = r'(=== 每日总结 \[.*?\] ===.*?)(?=\n\n===|\Z)'
            matches = re.findall(summary_pattern, full_output, re.DOTALL)

            if matches:
                for i, match in enumerate(matches):
                    date = self.extract_date_from_summary(match)
                    if date and self._is_date_already_in_history(date):
                        continue

                    self.update_operation_history_from_summary(match)
                    self.append_log(f"[INFO] 从输出中提取并处理了每日总结 {i+1}")

        except Exception as e:
            self.append_log(f"[ERROR] 从输出提取每日总结失败: {e}")

    def _is_date_already_in_history(self, date):
        try:
            for row in range(self.history_table.rowCount()):
                item = self.history_table.item(row, 0)
                if item and item.text() == date:
                    return True
            return False
        except Exception as e:
            self.append_log(f"[ERROR] 检查历史记录失败: {e}")
            return False

    def refresh_operation_history(self):
        try:
            self.append_log("[INFO] 手动刷新作业历史记录")

            self.history_table.setRowCount(0)

            self._extract_daily_summary_from_output()

            if hasattr(self, '_daily_summary_buffer') and self._daily_summary_buffer:
                if self._has_minimum_summary_content(self._daily_summary_buffer):
                    self.update_operation_history_from_summary(self._daily_summary_buffer)
                    self.append_log("[INFO] 处理了缓冲区中的每日总结")

                self._daily_summary_buffer = ''
                self._daily_summary_detected = False

            self.append_log(f"[INFO] 刷新完成，当前历史记录数: {self.history_table.rowCount()}")

        except Exception as e:
            self.append_log(f"[ERROR] 刷新作业历史失败: {e}")

    def clear_operation_history(self):
        try:
            reply = QMessageBox.question(
                self, 'Confirm Clear',
                'Clear all operation history records?',
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )

            if reply == QMessageBox.Yes:
                self.history_table.setRowCount(0)
                self.append_log("[INFO] 已清空作业历史记录")

        except Exception as e:
            self.append_log(f"[ERROR] 清空作业历史失败: {e}")

    def task_error(self, error_msg):
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.status_label.setText("Task execution failed")

        self.append_output(f"\n错误: {error_msg}")
        self.append_log(f"[ERROR] {error_msg}")

        self.set_indicator_ready()

        QMessageBox.critical(self, "Error", f"Task execution failed:\n{error_msg}")

    def update_operation_status_layout(self, operation_type):
        try:
            status_layout = self.status_labels['operation_type'].parent().layout()

            items_to_remove = []
            for i in range(status_layout.count()):
                item = status_layout.itemAt(i)
                if item and item.widget():
                    widget = item.widget()

                    if not (hasattr(self, 'no_task_label') and widget == self.no_task_label):
                        items_to_remove.append(widget)

            for widget in items_to_remove:
                status_layout.removeWidget(widget)
                widget.hide()

            if hasattr(self, 'no_task_label'):
                self.no_task_label.hide()

            if "田间管理" in operation_type:
                status_layout.addWidget(self.status_label_texts['operation_type'], 0, 0)
                status_layout.addWidget(self.status_labels['operation_type'], 0, 1)
                status_layout.addWidget(self.status_label_texts['current_date'], 1, 0)
                status_layout.addWidget(self.status_labels['current_date'], 1, 1)
                status_layout.addWidget(self.status_label_texts['planting_date'], 2, 0)
                status_layout.addWidget(self.status_labels['planting_date'], 2, 1)
                status_layout.addWidget(self.status_label_texts['days_since_planting'], 3, 0)
                status_layout.addWidget(self.status_labels['days_since_planting'], 3, 1)
                status_layout.addWidget(self.status_label_texts['operation_status'], 4, 0)
                status_layout.addWidget(self.status_labels['operation_status'], 4, 1)

                self.status_label_texts['planting_date'].show()
                self.status_labels['planting_date'].show()
                self.status_label_texts['days_since_planting'].show()
                self.status_labels['days_since_planting'].show()
                if 'suggested_date' in self.status_label_texts:
                    self.status_label_texts['suggested_date'].hide()
                if 'suggested_date' in self.status_labels:
                    self.status_labels['suggested_date'].hide()

            elif "作物采收" in operation_type:
                status_layout.addWidget(self.status_label_texts['operation_type'], 0, 0)
                status_layout.addWidget(self.status_labels['operation_type'], 0, 1)
                status_layout.addWidget(self.status_label_texts['current_date'], 1, 0)
                status_layout.addWidget(self.status_labels['current_date'], 1, 1)
                status_layout.addWidget(self.status_label_texts['operation_status'], 2, 0)
                status_layout.addWidget(self.status_labels['operation_status'], 2, 1)

                if 'suggested_date' in self.status_label_texts:
                    self.status_label_texts['suggested_date'].hide()
                if 'suggested_date' in self.status_labels:
                    self.status_labels['suggested_date'].hide()
                if 'planting_date' in self.status_label_texts:
                    self.status_label_texts['planting_date'].hide()
                if 'planting_date' in self.status_labels:
                    self.status_labels['planting_date'].hide()
                if 'days_since_planting' in self.status_label_texts:
                    self.status_label_texts['days_since_planting'].hide()
                if 'days_since_planting' in self.status_labels:
                    self.status_labels['days_since_planting'].hide()

            else:
                status_layout.addWidget(self.status_label_texts['operation_type'], 0, 0)
                status_layout.addWidget(self.status_labels['operation_type'], 0, 1)
                status_layout.addWidget(self.status_label_texts['current_date'], 1, 0)
                status_layout.addWidget(self.status_labels['current_date'], 1, 1)
                status_layout.addWidget(self.status_label_texts['suggested_date'], 2, 0)
                status_layout.addWidget(self.status_labels['suggested_date'], 2, 1)
                status_layout.addWidget(self.status_label_texts['operation_status'], 3, 0)
                status_layout.addWidget(self.status_labels['operation_status'], 3, 1)

                self.status_label_texts['suggested_date'].show()
                self.status_labels['suggested_date'].show()
                if 'planting_date' in self.status_label_texts:
                    self.status_label_texts['planting_date'].hide()
                if 'planting_date' in self.status_labels:
                    self.status_labels['planting_date'].hide()
                if 'days_since_planting' in self.status_label_texts:
                    self.status_label_texts['days_since_planting'].hide()
                if 'days_since_planting' in self.status_labels:
                    self.status_labels['days_since_planting'].hide()

            status_layout.update()

        except Exception as e:
            self.append_log(f"[ERROR] 更新作业状态布局失败: {e}")

    def update_operation_status(self, result):
        try:
            output_text = result.get('output', '')

            if not output_text:
                for label in self.status_labels.values():
                    label.setText("--")
                    label.hide()
                for label_text in self.status_label_texts.values():
                    label_text.hide()

                if hasattr(self, 'no_task_label'):
                    self.no_task_label.show()
                return

            summary_info = self.parse_operation_summary(output_text)

            if not summary_info:
                for label in self.status_labels.values():
                    label.setText("--")
                    label.hide()
                for label_text in self.status_label_texts.values():
                    label_text.hide()

                if hasattr(self, 'no_task_label'):
                    self.no_task_label.show()
                return

            operation_type = summary_info.get('operation_type', '--')

            if hasattr(self, 'no_task_label'):
                self.no_task_label.hide()

            self.update_operation_status_layout(operation_type)

            self.status_labels['operation_type'].setText(operation_type)
            self.status_labels['current_date'].setText(summary_info.get('current_date', '--'))
            self.status_label_texts['operation_type'].show()
            self.status_labels['operation_type'].show()
            self.status_label_texts['current_date'].show()
            self.status_labels['current_date'].show()
            self.status_label_texts['operation_status'].show()
            self.status_labels['operation_status'].show()

            if "田间管理" in operation_type:
                self.status_labels['planting_date'].setText(summary_info.get('planting_date', '--'))
                self.status_labels['days_since_planting'].setText(summary_info.get('days_since_planting', '--'))
                self.status_labels['operation_status'].setText(summary_info.get('operation_status', '--'))
                self.status_label_texts['planting_date'].show()
                self.status_labels['planting_date'].show()
                self.status_label_texts['days_since_planting'].show()
                self.status_labels['days_since_planting'].show()
            else:
                self.status_labels['suggested_date'].setText(summary_info.get('suggested_work_date', '--'))
                self.status_labels['operation_status'].setText(summary_info.get('operation_status', '--'))
                self.status_label_texts['suggested_date'].show()
                self.status_labels['suggested_date'].show()

        except Exception as e:
            self.append_log(f"[ERROR] 更新作业状态失败: {e}")

            for label in self.status_labels.values():
                label.setText("--")
                label.hide()
            for label_text in self.status_label_texts.values():
                label_text.hide()

            if hasattr(self, 'no_task_label'):
                self.no_task_label.show()

    def reset_operation_status_display(self):
        try:
            for label in self.status_labels.values():
                label.setText("--")
                label.hide()

            for label_text in self.status_label_texts.values():
                label_text.hide()

            if hasattr(self, 'no_task_label'):
                self.no_task_label.show()

            self.append_log("[INFO] 作业状态显示已重置为初始状态")

        except Exception as e:
            self.append_log(f"[ERROR] 重置作业状态显示失败: {e}")

    def parse_operation_summary(self, output_text):
        import re

        try:
            summary_match = re.search(r'=== 每日总结 \[(\d{4}-\d{2}-\d{2})\] ===.*?(?=\n=== [^=]|$)', output_text, re.DOTALL)

            if not summary_match:
                return None

            summary_date = summary_match.group(1)
            summary_content = summary_match.group(0)

            result = {
                'current_date': summary_date,
                'operation_type': '--',
                'suggested_work_date': '--',
                'planting_date': '--',
                'days_since_planting': '--',
                'operation_status': '--'
            }

            operation_type_match = re.search(r'作业类型:\s*([^\n]+)', summary_content)
            if operation_type_match:
                result['operation_type'] = operation_type_match.group(1).strip()

            suggested_date_match = re.search(r'建议作业日期[:：]\s*第\d+天\((\d{4}-\d{2}-\d{2})\)', summary_content)
            if suggested_date_match:
                result['suggested_work_date'] = suggested_date_match.group(1).strip()
            else:
                suggested_date_match = re.search(r'建议作业日期[:：]\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?)', summary_content)
                if suggested_date_match:
                    result['suggested_work_date'] = suggested_date_match.group(1).strip()

            status_match = re.search(r'作业状态:\s*([^\n]+)', summary_content)
            if status_match:
                result['operation_status'] = status_match.group(1).strip()

            if "田间管理" in result['operation_type']:
                work_record_match = re.search(r'====== 作业记录 ======\s*(.*?)(?=\n\n|$)', summary_content, re.DOTALL)
                if work_record_match:
                    work_record = work_record_match.group(1)

                    planting_date_match = re.search(r'定植日期:\s*([^\n]+)', work_record)
                    if planting_date_match:
                        result['planting_date'] = planting_date_match.group(1).strip()

                    days_match = re.search(r'定植天数:\s*([^\n]+)', work_record)
                    if days_match:
                        result['days_since_planting'] = days_match.group(1).strip()


            return result

        except Exception as e:
            self.append_log(f"[ERROR] 解析每日总结失败: {e}")
            return None

    def extract_date_from_summary(self, summary_text):
        import re
        try:
            match = re.search(r'=== 每日总结 \[(\d{4}-\d{2}-\d{2})\] ===', summary_text)
            if match:
                return match.group(1)

            match = re.search(r'建议作业日期: (\d{4}-\d{2}-\d{2})', summary_text)
            if match:
                return match.group(1)

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取日期失败: {e}")
            return None

    def extract_operation_type(self, summary_text):
        import re
        try:
            match = re.search(r'作业类型: ([^\n]+)', summary_text)
            if match:
                return match.group(1).strip()
            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取作业类型失败: {e}")
            return None

    def extract_operation_status(self, summary_text):
        import re
        try:
            operation_type_match = re.search(r'作业类型:\s*([^\n]+)', summary_text)
            if operation_type_match and "田间管理" in operation_type_match.group(1).strip():
                work_record_match = re.search(r'====== 作业记录 ======\s*(.*?)(?=\n\n|$)', summary_text, re.DOTALL)
                if work_record_match:
                    work_record = work_record_match.group(1)

                    work_status_match = re.search(r'作业状态:\s*([^\n]+)', work_record)
                    if work_status_match:
                        return work_status_match.group(1).strip()

                match = re.search(r'作业状态: ([^\n]+)', summary_text)
                if match:
                    return match.group(1).strip()
            else:
                match = re.search(r'作业状态: ([^\n]+)', summary_text)
                if match:
                    return match.group(1).strip()

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取作业状态失败: {e}")
            return None

    def extract_remarks(self, summary_text):
        try:
            import re

            if not summary_text or not isinstance(summary_text, str):
                return ''

            text_length = len(summary_text)

            start_keyword = "【任务取消统计汇总信息】"
            end_keyword = "任务规划总Agent 执行完成"

            start_exists = start_keyword in summary_text
            end_exists = end_keyword in summary_text

            patterns = [

                rf'{re.escape(start_keyword)}\s*(.*?){re.escape(end_keyword)}',

                rf'{re.escape(start_keyword)}[\s\S]*?(.*?)[\s\S]*?{re.escape(end_keyword)}',

                rf'\s*{re.escape(start_keyword)}\s*(.*?)\s*{re.escape(end_keyword)}\s*',

                rf'{re.escape(start_keyword)}\s*(.*?)(?=\Z|【|\n\n\n)',
            ]

            match = None
            pattern_used = 0

            for i, pattern in enumerate(patterns):
                try:
                    match = re.search(pattern, summary_text, re.DOTALL)
                    if match:
                        pattern_used = i + 1
                        break
                except re.error as e:
                    continue

            if match:
                matched_content = match.group(1)

                if pattern_used == 4:
                    full_content = start_keyword + matched_content
                else:
                    full_content = start_keyword + matched_content + end_keyword

                lines = full_content.split('\n')
                cleaned_lines = []
                prev_empty = False

                for line in lines:
                    line = line.rstrip()
                    if line:
                        cleaned_lines.append(line)
                        prev_empty = False
                    elif not prev_empty:
                        cleaned_lines.append(line)
                        prev_empty = True

                cleaned_content = '\n'.join(cleaned_lines)

                return cleaned_content
            else:
                self.append_log(f"[WARNING] 未找到从【任务取消统计汇总信息】到任务规划总Agent 执行完成的内容")

                if start_exists and not end_exists:
                    start_pos = summary_text.find(start_keyword)
                    if start_pos != -1:
                        snippet = summary_text[start_pos:start_pos + 200]
                elif end_exists and not start_exists:
                    end_pos = summary_text.find(end_keyword)
                    if end_pos != -1:
                        snippet = summary_text[max(0, end_pos-100):end_pos + 100]
                else:
                    similar_keywords = ["任务取消", "统计汇总", "任务规划", "Agent"]
                    for keyword in similar_keywords:
                        if keyword in summary_text:
                            pos = summary_text.find(keyword)
                            snippet = summary_text[max(0, pos-50):pos + 100]

                return ''

        except Exception as e:
            self.append_log(f"[ERROR] 提取备注失败: {e}")
            import traceback
            self.append_log(f"[ERROR] 详细错误: {traceback.format_exc()}")
            return ''

    def _extract_replan_details(self, summary_text):
        try:
            import re

            pattern = r'【重新评估作业计划】\s*--------------------------------------------------\s*(.*?)\s*--------------------------------------------------'
            match = re.search(pattern, summary_text, re.DOTALL)

            if match:
                content = match.group(1).strip()

                lines = content.split('\n')
                cleaned_lines = []

                for line in lines:
                    line = line.strip()
                    if line:
                        cleaned_lines.append(line)

                return '\n'.join(cleaned_lines)

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取重新评估详情失败: {e}")
            return None

    def _extract_cancellation_details(self, summary_text):
        try:
            import re

            pattern = r'=== 任务取消统计汇总 ===\s*(.*?)(?=\n=== |\Z)'
            match = re.search(pattern, summary_text, re.DOTALL)

            if match:
                content = match.group(1).strip()
                if content:
                    lines = content.split('\n')
                    cleaned_lines = []

                    for line in lines:
                        line = line.strip()
                        if line:
                            cleaned_lines.append(line)

                    return f"=== 任务取消统计汇总 ===\n" + '\n'.join(cleaned_lines)

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取取消统计详情失败: {e}")
            return None

    def _extract_completed_fields_details(self, summary_text):
        try:
            import re

            pattern = r'=== 完成作业的地块 ===\s*(.*?)(?=\n=== |\Z)'
            match = re.search(pattern, summary_text, re.DOTALL)

            if match:
                content = match.group(1).strip()
                if content:
                    lines = content.split('\n')
                    cleaned_lines = []

                    for line in lines:
                        line = line.strip()
                        if line:
                            cleaned_lines.append(line)

                    return f"=== 完成作业的地块 ===\n" + '\n'.join(cleaned_lines)

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取完成作业地块信息失败: {e}")
            return None

    def _format_remarks_text(self, remarks_parts):
        try:
            if not remarks_parts:
                return ''

            if len(remarks_parts) == 1:
                return self._truncate_text(remarks_parts[0], max_length=500)

            combined_text = '\n\n'.join(remarks_parts)

            return self._truncate_text(combined_text, max_length=2000)

        except Exception as e:
            self.append_log(f"[ERROR] 格式化备注文本失败: {e}")
            return ''

    def _truncate_text(self, text, max_length=200):
        try:
            if len(text) <= max_length:
                return text

            truncated = text[:max_length-3]

            last_period = truncated.rfind('。')
            last_newline = truncated.rfind('\n')
            last_space = truncated.rfind(' ')

            best_cut = max(last_period, last_newline, last_space)

            if best_cut > max_length * 0.7:
                return truncated[:best_cut+1] + "..."
            else:
                return truncated + "..."

        except Exception as e:
            self.append_log(f"[ERROR] 截断文本失败: {e}")
            return text[:max_length] + "..." if len(text) > max_length else text

    def create_llm_subtab(self):
        table = QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Parameter Name", "Parameter Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setMinimumHeight(200)
        table.setAlternatingRowColors(True)
        return table

    def create_crop_subtab(self):
        table = QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Parameter Name", "Parameter Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setMinimumHeight(200)
        table.setAlternatingRowColors(True)
        return table

    def create_weather_forecast_subtab(self):
        table = QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Parameter Name", "Parameter Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setMinimumHeight(200)
        table.setAlternatingRowColors(True)
        return table

    def create_weather_warning_subtab(self):
        table = QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Parameter Name", "Parameter Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setMinimumHeight(200)
        table.setAlternatingRowColors(True)
        return table

    def create_search_subtab(self):
        table = QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Parameter Name", "Parameter Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setMinimumHeight(200)
        table.setAlternatingRowColors(True)
        return table

    def create_amap_subtab(self):
        table = QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Parameter Name", "Parameter Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setMinimumHeight(200)
        table.setAlternatingRowColors(True)
        return table

    def create_database_subtab(self):
        table = QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["Parameter Name", "Parameter Value"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setMinimumHeight(200)
        table.setAlternatingRowColors(True)
        return table

    def parse_daily_summary(self, summary_text):
        try:
            cleaned_text = self._preprocess_summary_text(summary_text)

            if '=== 每日总结' not in cleaned_text:
                return None

            date = self.extract_date_from_summary(cleaned_text)
            operation_type = self.extract_operation_type(cleaned_text)
            status = self.extract_operation_status(cleaned_text)
            remarks = self.extract_remarks(cleaned_text)

            replan_details = self._extract_replan_details(cleaned_text)

            if replan_details:
                if remarks:
                    remarks = f"【重新评估作业计划】\n{replan_details}\n\n{remarks}"
                else:
                    remarks = f"【重新评估作业计划】\n{replan_details}"

            suggested_date = self._extract_suggested_date(cleaned_text)
            planting_date = self._extract_planting_date(cleaned_text)
            planting_days = self._extract_planting_days(cleaned_text)
            progress = self._extract_operation_progress(cleaned_text)

            if not date:
                date = self._extract_date_from_context(cleaned_text)

            if not operation_type:
                operation_type = self._infer_operation_type(cleaned_text)

            if not status:
                status = self._infer_operation_status(cleaned_text)

            if not date or not operation_type:
                self.append_log("[WARNING] 无法提取必要信息（日期或作业类型）")

                return {
                    'date': date or '未知日期',
                    'operation_type': operation_type or '未知作业',
                    'status': status or '未知状态',
                    'remarks': remarks or '',
                    'suggested_date': suggested_date or '',
                    'planting_date': planting_date or '',
                    'planting_days': planting_days or '',
                    'progress': progress or ''
                }

            result = {
                'date': date,
                'operation_type': operation_type,
                'status': status,
                'remarks': remarks,
                'suggested_date': suggested_date,
                'planting_date': planting_date,
                'planting_days': planting_days,
                'progress': progress
            }

            return result

        except Exception as e:
            self.append_log(f"[ERROR] 解析每日总结失败: {e}")
            return None

    def _preprocess_summary_text(self, text):
        try:
            cleaned = text.strip()

            cleaned = cleaned.replace('\r\n', '\n').replace('\r', '\n')

            import re
            cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)

            return cleaned
        except Exception as e:
            self.append_log(f"[ERROR] 预处理文本失败: {e}")
            return text

    def _extract_date_from_context(self, text):
        try:
            import re

            date_patterns = [
                r'(\d{4}-\d{2}-\d{2})',
                r'(\d{4}年\d{1,2}月\d{1,2}日)',
                r'(\d{4}/\d{2}/\d{2})',
            ]

            for pattern in date_patterns:
                matches = re.findall(pattern, text)
                if matches:
                    date = matches[0]

                    if '年' in date:
                        import re
                        match = re.match(r'(\d{4})年(\d{1,2})月(\d{1,2})日', date)
                        if match:
                            date = f"{match.group(1)}-{match.group(2).zfill(2)}-{match.group(3).zfill(2)}"
                    return date

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 从上下文提取日期失败: {e}")
            return None

    def _infer_operation_type(self, text):
        try:
            operation_keywords = {
                '耕整播种': ['耕整', '播种', '旋耕', '起垄'],
                '田间管理': ['田间管理', '施肥', '施药', '除草', '灌溉'],
                '收获': ['收获', '收割', '采收'],
                '病虫害防治': ['病虫害', '防治', '施药', '除草'],
                '施肥': ['施肥', '追肥', '底肥'],
                '播种': ['播种', '种植', '移栽'],
                '耕整': ['耕整', '旋耕', '翻耕', '耙地']
            }

            for op_type, keywords in operation_keywords.items():
                if any(keyword in text for keyword in keywords):
                    return op_type

            return '一般作业'
        except Exception as e:
            self.append_log(f"[ERROR] 推断作业类型失败: {e}")
            return '未知作业'

    def _infer_operation_status(self, text):
        try:
            status_indicators = {
                '未完成（存在任务取消）': ['任务取消', '未完成', '取消'],
                '已完成': ['完成', '成功', '结束'],
                '进行中': ['进行中', '正在', '执行中', '已调度', '计划', '安排'],
                '未开始': ['未开始', '待执行', '计划中']
            }

            for status, keywords in status_indicators.items():
                if any(keyword in text for keyword in keywords):
                    return status

            if '【重新评估作业计划】' in text:
                return '未完成（存在任务取消）'

            return '未知状态'
        except Exception as e:
            self.append_log(f"[ERROR] 推断作业状态失败: {e}")
            return '未知状态'

    def add_history_entry(self, date, operation_type, status, remarks, full_status_info=None):
        try:
            existing_rows = self.history_table.rowCount()
            for row in range(existing_rows):
                existing_date = self.history_table.item(row, 0).text()
                if existing_date == date:
                    self._update_table_item(row, 1, operation_type or '--')
                    self._update_table_item(row, 2, status or '--')
                    self._update_remarks_item(row, remarks)

                    if full_status_info:
                        self._update_full_status_info(row, full_status_info)
                    return

            row = self.history_table.rowCount()
            self.history_table.insertRow(row)

            self.history_table.setItem(row, 0, QTableWidgetItem(date or '--'))
            self._update_table_item(row, 1, operation_type or '--')
            self._update_table_item(row, 2, status or '--')
            self._update_remarks_item(row, remarks)

            if full_status_info:
                self._update_full_status_info(row, full_status_info)

            self.history_table.resizeRowToContents(row)

        except Exception as e:
            self.append_log(f"[ERROR] 添加历史记录失败: {e}")

    def _update_table_item(self, row, column, text):
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.history_table.setItem(row, column, item)

    def _update_full_status_info(self, row, full_status_info):
        try:
            date_item = self.history_table.item(row, 0)
            if date_item:
                date_item.setData(Qt.UserRole + 1, full_status_info)
        except Exception as e:
            self.append_log(f"[ERROR] 更新完整状态信息失败: {e}")

    def _update_remarks_item(self, row, remarks):
        try:
            if remarks and remarks.strip():
                summary = remarks.strip()
                if len(summary) > 60:
                    cut_pos = summary.rfind('。', 0, 60)
                    if cut_pos == -1:
                        cut_pos = summary.rfind('，', 0, 60)
                    if cut_pos == -1:
                        cut_pos = summary.rfind(' ', 0, 60)
                    if cut_pos == -1 or cut_pos < 40:
                        cut_pos = 60

                    summary = summary[:cut_pos] + "..."

                remarks_item = QTableWidgetItem(summary)

                remarks_item.setData(Qt.UserRole, remarks.strip())

                tooltip = remarks.strip()
                if len(tooltip) > 200:
                    tooltip = tooltip[:200] + "..."
                remarks_item.setToolTip(tooltip)

                remarks_item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)

                self.history_table.setItem(row, 3, remarks_item)
            else:
                remarks_item = QTableWidgetItem("No Notes")
                remarks_item.setForeground(QColor("#999999"))
                remarks_item.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
                remarks_item.setData(Qt.UserRole, "")
                remarks_item.setToolTip("View details")
                self.history_table.setItem(row, 3, remarks_item)

        except Exception as e:
            self.append_log(f"[ERROR] 更新备注项失败: {e}")

            self.history_table.setItem(row, 3, QTableWidgetItem(remarks or 'No Notes'))

    def update_operation_history_from_summary(self, summary_text):
        try:
            parsed_data = self.parse_daily_summary(summary_text)
            if parsed_data:
                full_status_info = {
                    'suggested_date': parsed_data.get('suggested_date', ''),
                    'planting_date': parsed_data.get('planting_date', ''),
                    'planting_days': parsed_data.get('planting_days', ''),
                    'progress': parsed_data.get('progress', '')
                }

                self.add_history_entry(
                    parsed_data['date'],
                    parsed_data['operation_type'],
                    parsed_data['status'],
                    parsed_data['remarks'],
                    full_status_info
                )
                self.append_log(f"[INFO] 已更新作业历史: {parsed_data['date']} - {parsed_data['operation_type']}")
        except Exception as e:
            self.append_log(f"[ERROR] 从每日总结更新历史失败: {e}")

    def detect_and_process_daily_summary(self, text):
        try:
            if not hasattr(self, '_daily_summary_buffer'):
                self._daily_summary_buffer = ''
                self._daily_summary_detected = False

            if '=== 每日总结' in text:
                self._daily_summary_detected = True
                self._daily_summary_buffer = text

            elif self._daily_summary_detected:
                self._daily_summary_buffer += text

                summary_complete = self._check_summary_completion(self._daily_summary_buffer)

                if summary_complete:
                    self.update_operation_history_from_summary(self._daily_summary_buffer)
                    self._daily_summary_buffer = ''
                    self._daily_summary_detected = False

            if (self._daily_summary_detected and
                len(self._daily_summary_buffer) > 8000):
                self._daily_summary_buffer = ''
                self._daily_summary_detected = False
                self.append_log("[WARNING] 每日总结缓冲区过长，已重置")

        except Exception as e:
            self.append_log(f"[ERROR] 检测每日总结失败: {e}")

    def _check_summary_completion(self, buffer_text):
        try:
            end_markers = [
                '=== 任务规划总Agent 执行汇总 ===',
                '任务规划总Agent执行完成',
                '执行完成',
                '=== 任务规划总Agent执行汇总 ===',
                '\n\n=== 任务规划总Agent',
                '\n\n执行完成'
            ]

            for marker in end_markers:
                if marker in buffer_text:
                    summary_part = buffer_text.split(marker)[0]
                    if self._has_minimum_summary_content(summary_part):
                        return True

            if self._has_comprehensive_summary_content(buffer_text):
                return True

            if self._has_complete_summary_structure(buffer_text):
                return True

            return False

        except Exception as e:
            self.append_log(f"[ERROR] 检查每日总结完成状态失败: {e}")
            return False

    def _has_minimum_summary_content(self, text):
        required_elements = [
            '=== 每日总结',
            '作业类型:'
        ]
        return all(element in text for element in required_elements)

    def _has_comprehensive_summary_content(self, text):
        if not self._has_minimum_summary_content(text):
            return False

        completion_indicators = [
            '任务取消总数:',
            '各地块任务取消详情',
            '会话ID:',
            '提取时间:',
            '=== 完成作业的地块 ==='
        ]

        return any(indicator in text for indicator in completion_indicators)

    def _has_complete_summary_structure(self, text):
        try:
            if '=== 每日总结' not in text:
                return False

            basic_fields = ['作业类型:', '作业状态:']
            has_basic = all(field in text for field in basic_fields)

            has_content = len(text) > 200

            end_indicators = ['\n\n', '===', '任务取消', '会话ID:']
            has_proper_end = any(text.rstrip().endswith(indicator) for indicator in end_indicators)

            return has_basic and has_content and (has_proper_end or len(text) > 1000)

        except Exception as e:
            self.append_log(f"[ERROR] 检查每日总结结构失败: {e}")
            return False

    def init_env_parameter_settings(self):
        self.env_display_params = {
            "environment": ["temperature", "humidity", "rainfall", "wind_speed", "light_intensity"],
            "soil": ["soil_temp", "soil_moisture", "soil_ph", "soil_hardness",
                     "nitrogen_content", "phosphorus_content", "potassium_content"],
            "pest": ["disease_status", "disease_type"],
            "crop": ["leaf_yellowing_levels", "root_expansion_levels"]
        }

        self.env_param_names = {
            "temperature": ("Temperature", "C"),
            "humidity": ("Humidity", "%"),
            "rainfall": ("Rainfall", "mm"),
            "wind_speed": ("Wind Speed", "m/s"),
            "light_intensity": ("Light Intensity", "Level"),
            "soil_temp": ("Soil Temperature", "C"),
            "soil_moisture": ("Soil Moisture", "%"),
            "soil_ph": ("Soil pH", ""),
            "soil_hardness": ("Soil Hardness", "kPa"),
            "nitrogen_content": ("Nitrogen Content", "mg/kg"),
            "phosphorus_content": ("Phosphorus Content", "mg/kg"),
            "potassium_content": ("Potassium Content", "mg/kg"),
            "leaf_yellowing_levels": ("Leaf Yellowing Level", "Level"),
            "root_expansion_levels": ("Root Expansion Level", "Level"),
            "disease_status": ("Disease Status", ""),
            "disease_type": ("Disease Type", "")
        }

        self.env_param_categories = {
            "environment": ["temperature", "humidity", "rainfall", "wind_speed", "light_intensity"],
            "soil": ["soil_temp", "soil_moisture", "soil_ph", "soil_hardness",
                     "nitrogen_content", "phosphorus_content", "potassium_content"],
            "pest": ["disease_status", "disease_type"],
            "crop": ["leaf_yellowing_levels", "root_expansion_levels"]
        }

        self.env_display_params_flat = ["temperature", "humidity", "soil_temp", "soil_moisture"]

    def setup_env_table(self, table_widget=None, category=None):
        if table_widget is None:
            table_widget = getattr(self, 'env_table', None)
        if category is None:
            category = "environment"

            if hasattr(self, 'env_display_params_flat'):
                display_params = self.env_display_params_flat
            else:
                display_params = self.env_display_params.get(category, [])
        else:
            display_params = self.env_display_params.get(category, [])

        try:
            config = farm_resources_config.ZD_OPERATION_CONFIG
            plot_count = config['plot_config']['plot_count']
        except Exception:
            plot_count = 0
        table_widget.setRowCount(plot_count)

        col_count = 1 + len(display_params)
        table_widget.setColumnCount(col_count)

        headers = ["Plot"]
        for param_key in display_params:
            param_name, unit = self.env_param_names.get(param_key, (param_key, ""))
            if unit:
                headers.append(f"{param_name}({unit})")
            else:
                headers.append(param_name)
        table_widget.setHorizontalHeaderLabels(headers)

        table_widget.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

        table_widget.setWordWrap(True)

        table_widget.horizontalHeader().setStyleSheet(
            "QHeaderView::section { white-space: normal; }"
        )

        table_widget.horizontalHeader().sectionResized.connect(
            lambda idx, old, new: table_widget.resizeRowsToContents()
        )

        table_widget.setEditTriggers(QTableWidget.NoEditTriggers)

        for i in range(plot_count):
            table_widget.setItem(i, 0, QTableWidgetItem(f"Plot {i+1}"))
            for j in range(1, col_count):
                table_widget.setItem(i, j, QTableWidgetItem("--"))

        table_widget.resizeRowsToContents()

    def open_env_parameter_config(self, category=None):
        dialog = EnvironmentParameterConfigDialog(self, self.env_display_params, category)
        if dialog.exec_() == QDialog.Accepted:
            if category is None:
                selected_params = dialog.get_selected_parameters()
                if selected_params != self.env_display_params_flat:
                    self.env_display_params_flat = selected_params
                    self.setup_env_table()
                    self.refresh_environment_data()
            else:
                selected_params = dialog.get_selected_parameters()
                if selected_params != self.env_display_params.get(category, []):
                    self.env_display_params[category] = selected_params
                    table = getattr(self, f'env_table_{category}', None)
                    if table is not None:
                        self.setup_env_table(table, category)
                        self.refresh_environment_data(category)

            self.save_env_parameter_settings()
            self.append_log("[INFO] 环境参数显示设置已更新并保存")

    def reset_env_table_display(self, category=None):
        default_params = {
            "environment": ["temperature", "humidity", "rainfall", "wind_speed", "light_intensity"],
            "soil": ["soil_temp", "soil_moisture", "soil_ph", "soil_hardness",
                     "nitrogen_content", "phosphorus_content", "potassium_content"],
            "pest": ["disease_status", "disease_type"],
            "crop": ["leaf_yellowing_levels", "root_expansion_levels"]
        }

        if category is None:
            for cat, params in default_params.items():
                if params != self.env_display_params.get(cat, []):
                    self.env_display_params[cat] = params.copy()
                    table = getattr(self, f'env_table_{cat}', None)
                    if table is not None:
                        self.setup_env_table(table, cat)
                        self.refresh_environment_data(cat)

            old_default = ["temperature", "humidity", "soil_temp", "soil_moisture"]
            if hasattr(self, 'env_display_params_flat') and old_default != self.env_display_params_flat:
                self.env_display_params_flat = old_default.copy()
                if hasattr(self, 'env_table'):
                    self.setup_env_table(self.env_table, None)
                    self.refresh_environment_data()
            self.append_log("[INFO] 所有环境参数显示已重置为默认设置")
        else:
            if category in default_params:
                if default_params[category] != self.env_display_params.get(category, []):
                    self.env_display_params[category] = default_params[category].copy()
                    table = getattr(self, f'env_table_{category}', None)
                    if table is not None:
                        self.setup_env_table(table, category)
                        self.refresh_environment_data(category)
                    self.append_log(f"[INFO] {category}类别参数显示已重置为默认设置")

    def refresh_environment_data(self, category=None):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

            config = farm_resources_config.ZD_OPERATION_CONFIG
            plot_count = config['plot_config']['plot_count']

            if category is None:
                categories = ["environment", "soil", "pest", "crop"]
                tables = [
                    getattr(self, 'env_table_environment', None),
                    getattr(self, 'env_table_soil', None),
                    getattr(self, 'env_table_pest', None),
                    getattr(self, 'env_table_crop', None)
                ]
                for cat, table in zip(categories, tables):
                    if table is not None:
                        self._refresh_single_category_data(table, cat, plot_count, config)

                if hasattr(self, 'env_table'):
                    self._refresh_single_category_data(self.env_table, "all", plot_count, config,
                                                      self.env_display_params_flat)
            else:
                table_map = {
                    "environment": getattr(self, 'env_table_environment', None),
                    "soil": getattr(self, 'env_table_soil', None),
                    "pest": getattr(self, 'env_table_pest', None),
                    "crop": getattr(self, 'env_table_crop', None)
                }
                table = table_map.get(category)
                if table is not None:
                    self._refresh_single_category_data(table, category, plot_count, config)

            self.update_all_sensor_status()
            self.append_log(f"[INFO] 环境数据已刷新 - {category if category else '全部类别'}")
            self.status_label.setText("Environment data refreshed")

        except Exception as e:
            self.append_log(f"[ERROR] 刷新环境数据失败: {e}")
            QMessageBox.warning(self, "Warning", f"Failed to refresh environment data:\n{str(e)}")

    def _auto_refresh_env_data(self):
        try:
            config = farm_resources_config.ZD_OPERATION_CONFIG
            plot_count = config['plot_config']['plot_count']

            for cat in ["environment", "soil", "pest", "crop"]:
                table = getattr(self, f'env_table_{cat}', None)
                if table is not None and table.rowCount() != plot_count:
                    self.setup_env_table(table, cat)

            categories = ["environment", "soil", "pest", "crop"]
            tables = [
                getattr(self, 'env_table_environment', None),
                getattr(self, 'env_table_soil', None),
                getattr(self, 'env_table_pest', None),
                getattr(self, 'env_table_crop', None)
            ]
            for cat, table in zip(categories, tables):
                if table is not None:
                    self._refresh_single_category_data(table, cat, plot_count, config)

            self.update_all_sensor_status()
        except Exception:
            pass

    def _refresh_single_category_data(self, table_widget, category, plot_count, config, display_params=None):
        if display_params is None:
            if category == "all":
                display_params = self.env_display_params_flat
            else:
                display_params = self.env_display_params.get(category, [])

        for i in range(plot_count):
            plot_id = i + 1
            env_options = config['environment_options'][plot_id]

            for j, param_key in enumerate(display_params):
                value = self._get_parameter_value(env_options, param_key)
                table_widget.setItem(i, j + 1, QTableWidgetItem(str(value)))

        table_widget.resizeRowsToContents()

    def _get_parameter_value(self, env_options, param_key):
        try:
            if param_key == "disease_status":
                disease_config = env_options.get('disease_config', {})
                return "Detected" if disease_config.get('has_disease', False) else "Normal"
            elif param_key == "disease_type":
                disease_config = env_options.get('disease_config', {})
                return disease_config.get('disease_type', "--") if disease_config.get('has_disease', False) else "None"
            elif param_key in env_options:
                value_list = env_options[param_key]
                if isinstance(value_list, list) and len(value_list) > 0:
                    return value_list[0]
                else:
                    return "--"
            else:
                return "--"
        except Exception as e:
            logger.debug(f"获取参数 {param_key} 的值失败: {e}")
            return "--"

    def append_log(self, message):
        timestamp = time_manager.get_current_time().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = f"[{timestamp}] {message}"
        if hasattr(self, "log_text") and self.log_text is not None:
            self.log_text.append(log_entry)
        else:
            logger.debug("%s", log_entry)

    def export_log(self):
        try:
            log_content = self.log_text.toPlainText()
            filename = f"log_{time_manager.get_current_time().strftime('%Y%m%d_%H%M%S')}.txt"

            with open(filename, 'w', encoding='utf-8') as f:
                f.write(log_content)

            QMessageBox.information(self, "Success", f"Log exported to: {filename}")
            self.append_log(f"[INFO] 日志已导出: {filename}")

        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to export log:\n{str(e)}")

    def open_config_file(self):
        try:
            config_path = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                "farm_inputs",
                "farm_resources_config.py"
            )

            if sys.platform == 'win32':
                os.startfile(config_path)
            else:
                import subprocess
                subprocess.call(['xdg-open', config_path])

            self.append_log("[INFO] 已打开配置文件")

        except Exception as e:
            QMessageBox.warning(self, "Warning", f"Failed to open configuration file:\n{str(e)}")

    def reload_config(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

            QMessageBox.information(self, "Success", "Configuration reloaded")
            self.append_log("[INFO] 配置已重新加载")

        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to reload configuration:\n{str(e)}")

    def load_llm_config(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.llm_config as llm_config

            config_data = {
                "LLM配置": [
                    ("LLM_MODEL", llm_config.LLM_MODEL),
                    ("LLM_BASE_URL", os.getenv("LLM_BASE_URL", "")),
                    ("LLM_API_KEY", llm_config.LLM_API_KEY),
                ],
                "作物配置": [
                    ("DEFAULT_CROP_TYPE", llm_config.DEFAULT_CROP_TYPE),
                ],
                "天气API": [
                    ("api_url", llm_config.WEATHER_FORECAST_CONFIG["api_url"]),
                    ("api_key", llm_config.WEATHER_FORECAST_CONFIG["api_key"]),
                    ("default_city", llm_config.WEATHER_FORECAST_CONFIG["default_city"]),
                ],
                "气象预警API": [
                    ("api_url", llm_config.WEATHER_WARNING_CONFIG["api_url"]),
                    ("api_key", llm_config.WEATHER_WARNING_CONFIG["api_key"]),
                    ("default_city", llm_config.WEATHER_WARNING_CONFIG["default_city"]),
                    ("province_code", llm_config.WEATHER_WARNING_CONFIG["province_code"]),
                    ("city_code", llm_config.WEATHER_WARNING_CONFIG["city_code"]),
                ],
                "网络查询API": [
                    ("api_url", llm_config.SEARCH_CONFIG["api_url"]),
                    ("api_key", llm_config.SEARCH_CONFIG["api_key"]),
                    ("default_count", str(llm_config.SEARCH_CONFIG["default_count"])),
                    ("default_freshness", llm_config.SEARCH_CONFIG["default_freshness"]),
                ],
                "高德地图API": [
                    ("api_key", os.getenv("AMAP_API_KEY", "")),
                ],
                "数据库配置": [
                    ("host", llm_config.DB_CONFIG["host"]),
                    ("user", llm_config.DB_CONFIG["user"]),
                    ("password", llm_config.DB_CONFIG["password"]),
                    ("database", llm_config.DB_CONFIG["database"]),
                    ("port", str(llm_config.DB_CONFIG["port"])),
                    ("charset", llm_config.DB_CONFIG["charset"]),
                ],
            }

            self._fill_config_table(self.llm_config_table, config_data["LLM配置"])
            self._fill_config_table(self.crop_config_table, config_data["作物配置"])
            self._fill_config_table(self.weather_forecast_table, config_data["天气API"])
            self._fill_config_table(self.weather_warning_table, config_data["气象预警API"])
            self._fill_config_table(self.search_config_table, config_data["网络查询API"])
            self._fill_config_table(self.amap_config_table, config_data["高德地图API"])
            self._fill_config_table(self.database_config_table, config_data["数据库配置"])

            self.append_log("[INFO] 所有配置已加载")

        except Exception as e:
            self.append_log(f"[WARN] 配置加载失败（可在系统设置页面填写后保存）: {e}")

    def _fill_config_table(self, table, config_items):
        table.setRowCount(len(config_items))

        for row, (param_name, param_value) in enumerate(config_items):
            table.setItem(row, 0, QTableWidgetItem(param_name))

            value_item = QTableWidgetItem(param_value)
            if "key" in param_name.lower() or "password" in param_name.lower():
                value_item.setText(param_value)
            else:
                value_item.setText(param_value)
            table.setItem(row, 1, value_item)

    def open_llm_config_file(self):
        try:
            config_path = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                ".env"
            )
            if not os.path.exists(config_path):
                example_path = os.path.join(
                    os.path.dirname(os.path.dirname(__file__)),
                    ".env.example"
                )
                if os.path.exists(example_path):
                    with open(example_path, 'r', encoding='utf-8') as src:
                        content = src.read()
                else:
                    content = ""
                with open(config_path, 'x', encoding='utf-8') as dst:
                    dst.write(content)

            if sys.platform == 'win32':
                os.startfile(config_path)
            else:
                import subprocess
                subprocess.call(['xdg-open', config_path])

            self.append_log("[INFO] 已打开本地 .env 配置文件")

        except Exception as e:
            QMessageBox.warning(self, "Warning", f"Failed to open local .env configuration file:\n{str(e)}")


    def _get_knowledge_dir(self) -> str:
        return os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "knowledge")

    def _get_std_docs_dir(self) -> str:
        return os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "consumption_docs")

    def _get_thresh_docs_dir(self) -> str:
        return os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "threshold_docs")

    def _list_docs_in_dir(self, docs_dir):
        if not os.path.isdir(docs_dir):
            return []
        supported_exts = {".pdf", ".docx", ".txt", ".md"}
        return sorted([
            f for f in os.listdir(docs_dir)
            if os.path.isfile(os.path.join(docs_dir, f))
            and os.path.splitext(f)[1].lower() in supported_exts
        ])

    def _copy_docs_into_dir(self, file_paths, docs_dir):
        import shutil
        os.makedirs(docs_dir, exist_ok=True)
        success_count = 0
        for src_path in file_paths:
            filename = os.path.basename(src_path)
            dst_path = os.path.join(docs_dir, filename)
            if os.path.abspath(src_path) == os.path.abspath(dst_path):
                success_count += 1
                continue
            if os.path.exists(dst_path):
                reply = QMessageBox.question(
                    self, "File Already Exists",
                    f"File {filename} already exists. Overwrite?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No
                )
                if reply != QMessageBox.Yes:
                    continue
            try:
                shutil.copy2(src_path, dst_path)
                success_count += 1
            except Exception as e:
                QMessageBox.warning(self, "Import Failed", f"File {filename} Import Failed:\n{str(e)}")
        return success_count

    def refresh_knowledge_list(self):
        stage_prefixes = ["耕整播种", "田间管理", "作物采收", "产后处理"]
        docs_dir = self._get_knowledge_dir()

        self.knowledge_table.setRowCount(0)

        if not os.path.isdir(docs_dir):
            return

        supported_exts = {".pdf", ".docx", ".txt", ".md"}
        files = sorted([
            f for f in os.listdir(docs_dir)
            if os.path.isfile(os.path.join(docs_dir, f))
            and os.path.splitext(f)[1].lower() in supported_exts
        ])

        for filename in files:
            stage = "通用"
            for prefix in stage_prefixes:
                if filename.startswith(prefix):
                    stage = prefix
                    break

            row = self.knowledge_table.rowCount()
            self.knowledge_table.insertRow(row)
            self.knowledge_table.setItem(row, 0, QTableWidgetItem(filename))
            self.knowledge_table.setItem(row, 1, QTableWidgetItem(stage))

    def import_knowledge_files(self):
        docs_dir = self._get_knowledge_dir()
        os.makedirs(docs_dir, exist_ok=True)

        file_paths, _ = QFileDialog.getOpenFileNames(
            self, "选择知识库文件", "",
            "支持的文件 (*.pdf *.docx *.txt *.md);;所有文件 (*)"
        )
        if not file_paths:
            return

        import shutil
        success_count = 0
        skip_count = 0
        for src_path in file_paths:
            filename = os.path.basename(src_path)
            dst_path = os.path.join(docs_dir, filename)
            if os.path.exists(dst_path):
                reply = QMessageBox.question(
                    self, "File Already Exists",
                    f"File {filename} already exists. Overwrite?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No
                )
                if reply != QMessageBox.Yes:
                    skip_count += 1
                    continue
            try:
                shutil.copy2(src_path, dst_path)
                success_count += 1
            except Exception as e:
                QMessageBox.warning(self, "Import Failed", f"File {filename} Import Failed:\n{str(e)}")

        self.refresh_knowledge_list()
        msg = f"导入完成：成功 {success_count} 个"
        if skip_count:
            msg += f"，跳过 {skip_count} 个"
        self.append_log(f"[INFO] {msg}")
        QMessageBox.information(self, "Import Result", msg)

    def delete_knowledge_file(self):
        selected_rows = self.knowledge_table.selectionModel().selectedRows()
        if not selected_rows:
            QMessageBox.information(self, "Notice", "Select a file to delete first")
            return

        filenames = [self.knowledge_table.item(idx.row(), 0).text() for idx in selected_rows]
        reply = QMessageBox.question(
            self, "Confirm Deletion",
            f"Delete the following {len(filenames)} files?\n" + "\n".join(filenames),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        docs_dir = self._get_knowledge_dir()
        for filename in filenames:
            file_path = os.path.join(docs_dir, filename)
            try:
                os.remove(file_path)
            except Exception as e:
                QMessageBox.warning(self, "Delete Failed", f"File {filename} Delete Failed:\n{str(e)}")

        self.refresh_knowledge_list()
        self.append_log(f"[INFO] 已删除知识库文件: {', '.join(filenames)}")

    def open_knowledge_dir(self):
        docs_dir = self._get_knowledge_dir()
        os.makedirs(docs_dir, exist_ok=True)
        try:
            if sys.platform == 'win32':
                os.startfile(docs_dir)
            elif sys.platform == 'darwin':
                import subprocess
                subprocess.call(['open', docs_dir])
            else:
                import subprocess
                subprocess.call(['xdg-open', docs_dir])
        except Exception as e:
            QMessageBox.warning(self, "Warning", f"Failed to open directory:\n{str(e)}")

    def select_standard_docs(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Documents",
            "",
            "支持的文件 (*.pdf *.docx *.txt *.md);;所有文件 (*)"
        )
        if not files:
            return
        docs_dir = self._get_std_docs_dir()
        count = self._copy_docs_into_dir(files, docs_dir)
        self._refresh_std_files_table()
        self.append_log(f"[INFO] 已导入 {count} 个消耗标准文档")

    def clear_standard_docs(self):
        docs_dir = self._get_std_docs_dir()
        filenames = self._list_docs_in_dir(docs_dir)
        if not filenames:
            self._std_parsed_result = None
            self._refresh_std_files_table()
            return
        reply = QMessageBox.question(
            self, "Confirm Deletion",
            f"删除以下 {len(filenames)} 个消耗标准文档？\n" + "\n".join(filenames),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        for filename in filenames:
            try:
                os.remove(os.path.join(docs_dir, filename))
            except Exception as e:
                QMessageBox.warning(self, "Delete Failed", f"File {filename} Delete Failed:\n{str(e)}")
        self._std_parsed_result = None
        self._refresh_std_files_table()
        self.append_log("[INFO] 已清空消耗标准文档")

    def _refresh_std_files_table(self):
        self.std_files_table.setRowCount(0)
        for filename in self._list_docs_in_dir(self._get_std_docs_dir()):
            row = self.std_files_table.rowCount()
            self.std_files_table.insertRow(row)
            self.std_files_table.setItem(row, 0, QTableWidgetItem(filename))

    def parse_standard_docs(self):
        docs_dir = self._get_std_docs_dir()
        filenames = self._list_docs_in_dir(docs_dir)
        if not filenames:
            QMessageBox.warning(self, "Warning", "请先选择待解析的文档")
            return

        file_paths = [os.path.join(docs_dir, f) for f in filenames]
        self.append_log(f"[INFO] 开始解析 {len(file_paths)} 个文档的消耗标准...")
        try:
            result = parse_consumption_standards(file_paths)
        except Exception as e:
            QMessageBox.warning(self, "Parse Failed", f"消耗标准解析失败:\n{str(e)}")
            self.append_log(f"[ERROR] 消耗标准解析失败: {str(e)}")
            return

        self._std_parsed_result = result

        total = (
            len(result.disease_to_pesticide) + len(result.pesticide_rates)
            + len(result.fertilizer_rates) + len(result.seed_rates)
        )
        self.append_log(
            f"[INFO] 解析完成：病害映射{len(result.disease_to_pesticide)}条, "
            f"农药用量{len(result.pesticide_rates)}条, "
            f"肥料用量{len(result.fertilizer_rates)}条, "
            f"种子用量{len(result.seed_rates)}条"
        )
        if total == 0:
            QMessageBox.information(self, "Parse Result", "未从文档中提取到任何消耗标准信息")
        else:
            QMessageBox.information(
                self, "Parse Result",
                f"解析完成：病害映射{len(result.disease_to_pesticide)}条, "
                f"农药用量{len(result.pesticide_rates)}条, "
                f"肥料用量{len(result.fertilizer_rates)}条, "
                f"种子用量{len(result.seed_rates)}条。\n请点击“Confirm Write to Database”写入。"
            )

    def confirm_write_standards(self):
        result = self._std_parsed_result
        if result is None:
            QMessageBox.warning(self, "Warning", "请先解析文档后再写入")
            return

        total = (
            len(result.disease_to_pesticide) + len(result.pesticide_rates)
            + len(result.fertilizer_rates) + len(result.seed_rates)
        )
        if total == 0:
            QMessageBox.warning(self, "Warning", "没有可写入的解析结果")
            return

        reply = QMessageBox.question(
            self,
            "Confirm Write",
            f"确认将 {total} 条消耗标准写入数据库？\n"
            f"病害映射{len(result.disease_to_pesticide)}条, "
            f"农药用量{len(result.pesticide_rates)}条, "
            f"肥料用量{len(result.fertilizer_rates)}条, "
            f"种子用量{len(result.seed_rates)}条",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            from farm_inputs.farm_resources_config import (
                set_disease_pesticide, set_pesticide_rate,
                set_fertilizer_rate, set_seed_rate
            )
        except Exception as e:
            QMessageBox.warning(self, "Import Failed", f"无法导入配置模块:\n{str(e)}")
            return

        success_count = 0
        failed = []

        for disease, pesticide in result.disease_to_pesticide.items():
            try:
                if set_disease_pesticide(disease, pesticide):
                    success_count += 1
                else:
                    failed.append(f"病害映射 {disease}")
            except Exception as e:
                failed.append(f"病害映射 {disease} ({e})")

        for pesticide, rate in result.pesticide_rates.items():
            try:
                if set_pesticide_rate(pesticide, rate):
                    success_count += 1
                else:
                    failed.append(f"农药用量 {pesticide}")
            except Exception as e:
                failed.append(f"农药用量 {pesticide} ({e})")

        for fertilizer, rate in result.fertilizer_rates.items():
            try:
                if set_fertilizer_rate(fertilizer, rate):
                    success_count += 1
                else:
                    failed.append(f"肥料用量 {fertilizer}")
            except Exception as e:
                failed.append(f"肥料用量 {fertilizer} ({e})")

        for seed, rate in result.seed_rates.items():
            try:
                if set_seed_rate(seed, rate):
                    success_count += 1
                else:
                    failed.append(f"种子用量 {seed}")
            except Exception as e:
                failed.append(f"种子用量 {seed} ({e})")

        self.append_log(f"[INFO] 消耗标准写入完成：成功 {success_count} 条，失败 {len(failed)} 条")

        if failed:
            failed_preview = "\n".join(failed[:10])
            if len(failed) > 10:
                failed_preview += f"\n... 及其他 {len(failed) - 10} 条"
            QMessageBox.warning(
                self,
                "Write Completed (with failures)",
                f"成功写入 {success_count} 条。\n以下 {len(failed)} 条未写入"
                f"（可能是数据库中不存在该项，需先在物料设置中添加）：\n{failed_preview}"
            )
        else:
            QMessageBox.information(self, "Success", f"已成功写入 {success_count} 条消耗标准")

    def select_threshold_docs(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Documents",
            "",
            "支持的文件 (*.pdf *.docx *.txt *.md);;所有文件 (*)"
        )
        if not files:
            return
        docs_dir = self._get_thresh_docs_dir()
        count = self._copy_docs_into_dir(files, docs_dir)
        self._refresh_thresh_files_table()
        self.append_log(f"[INFO] 已导入 {count} 个阈值文档")

    def clear_threshold_docs(self):
        docs_dir = self._get_thresh_docs_dir()
        filenames = self._list_docs_in_dir(docs_dir)
        if not filenames:
            self._thresh_parsed_result = None
            self._refresh_thresh_files_table()
            return
        reply = QMessageBox.question(
            self, "Confirm Deletion",
            f"删除以下 {len(filenames)} 个阈值文档？\n" + "\n".join(filenames),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        for filename in filenames:
            try:
                os.remove(os.path.join(docs_dir, filename))
            except Exception as e:
                QMessageBox.warning(self, "Delete Failed", f"File {filename} Delete Failed:\n{str(e)}")
        self._thresh_parsed_result = None
        self._refresh_thresh_files_table()
        self.append_log("[INFO] 已清空阈值文档")

    def _refresh_thresh_files_table(self):
        self.thresh_files_table.setRowCount(0)
        for filename in self._list_docs_in_dir(self._get_thresh_docs_dir()):
            row = self.thresh_files_table.rowCount()
            self.thresh_files_table.insertRow(row)
            self.thresh_files_table.setItem(row, 0, QTableWidgetItem(filename))

    def parse_threshold_docs(self):
        docs_dir = self._get_thresh_docs_dir()
        filenames = self._list_docs_in_dir(docs_dir)
        if not filenames:
            QMessageBox.warning(self, "Warning", "请先选择待解析的文档")
            return

        file_paths = [os.path.join(docs_dir, f) for f in filenames]
        self.append_log(f"[INFO] 开始解析 {len(file_paths)} 个文档的环境参数阈值...")
        try:
            result = parse_environment_thresholds(file_paths)
        except Exception as e:
            QMessageBox.warning(self, "Parse Failed", f"环境参数阈值解析失败:\n{str(e)}")
            self.append_log(f"[ERROR] 环境参数阈值解析失败: {str(e)}")
            return

        self._thresh_parsed_result = result

        total = len(result.thresholds)
        self.append_log(f"[INFO] 解析完成：共 {total} 项环境参数阈值")
        if total == 0:
            QMessageBox.information(self, "Parse Result", "未从文档中提取到任何环境参数阈值信息")
        else:
            QMessageBox.information(
                self, "Parse Result",
                f"解析完成：共 {total} 项环境参数阈值。\n请点击“Confirm Write to Database”写入。"
            )

    def confirm_write_thresholds(self):
        result = self._thresh_parsed_result
        if result is None:
            QMessageBox.warning(self, "Warning", "请先解析文档后再写入")
            return

        total = len(result.thresholds)
        if total == 0:
            QMessageBox.warning(self, "Warning", "没有可写入的解析结果")
            return

        preview_lines = "\n".join(
            f"{k}: [{v[0]}, {v[1]}]" for k, v in result.thresholds.items()
        )
        reply = QMessageBox.question(
            self,
            "Confirm Write",
            f"确认将 {total} 项环境参数阈值写入数据库？\n{preview_lines}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            from farm_inputs.farm_resources_config import set_environment_threshold
        except Exception as e:
            QMessageBox.warning(self, "Import Failed", f"无法导入配置模块:\n{str(e)}")
            return

        success_count = 0
        failed = []

        for param_key, (min_val, max_val) in result.thresholds.items():
            try:
                if set_environment_threshold(param_key, min_val, max_val):
                    success_count += 1
                else:
                    failed.append(f"参数 {param_key}")
            except Exception as e:
                failed.append(f"参数 {param_key} ({e})")

        self.append_log(f"[INFO] 环境参数阈值写入完成：成功 {success_count} 项，失败 {len(failed)} 项")

        if failed:
            failed_preview = "\n".join(failed[:10])
            if len(failed) > 10:
                failed_preview += f"\n... 及其他 {len(failed) - 10} 项"
            QMessageBox.warning(
                self,
                "Write Completed (with failures)",
                f"成功写入 {success_count} 项。\n以下 {len(failed)} 项未写入：\n{failed_preview}"
            )
        else:
            QMessageBox.information(self, "Success", f"已成功写入 {success_count} 项环境参数阈值")

    def save_llm_config(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.llm_config as llm_config

            config_updates = {}

            config_updates.update(self._read_config_table(self.llm_config_table, "LLM配置"))

            config_updates.update(self._read_config_table(self.crop_config_table, "作物配置"))

            weather_forecast_data = self._read_config_table(self.weather_forecast_table, "天气API")
            if weather_forecast_data:
                config_updates["weather_forecast"] = weather_forecast_data

            weather_warning_data = self._read_config_table(self.weather_warning_table, "气象预警API")
            if weather_warning_data:
                config_updates["weather_warning"] = weather_warning_data

            search_data = self._read_config_table(self.search_config_table, "网络查询API")
            if search_data:
                config_updates["search"] = search_data

            amap_data = self._read_config_table(self.amap_config_table, "高德地图API")
            if amap_data:
                config_updates["amap"] = amap_data

            database_data = self._read_config_table(self.database_config_table, "数据库配置")
            if database_data:
                config_updates["database"] = database_data

            self._write_llm_config_to_file(config_updates)

            try:
                from cloud_server.init_database import ensure_database_initialized
                if ensure_database_initialized():
                    self.append_log("[INFO] 数据库表结构已成功初始化/验证")
                else:
                    self.append_log("[WARN] 数据库表结构初始化未完全成功，请检查数据库连接配置")
            except Exception as db_err:
                self.append_log(f"[WARN] 数据库初始化失败: {db_err}")

            QMessageBox.information(self, "Success", "All configurations saved to local .env")
            self.append_log("[INFO] 所有配置已保存到本地 .env")

            try:
                self.load_machine_cards_config()
                self.load_warehouse_config()
                self.update_all_sensor_status()
                self.append_log("[INFO] 数据库配置已生效，界面数据已刷新")
            except Exception:
                pass

        except Exception as e:
            self.append_log(f"[ERROR] 保存配置失败: {e}")
            QMessageBox.critical(self, "Error", f"Failed to save configuration:\n{str(e)}")

    def _read_config_table(self, table, config_type):
        config_data = {}

        for row in range(table.rowCount()):
            param_name_item = table.item(row, 0)
            param_value_item = table.item(row, 1)

            if param_name_item and param_value_item:
                param_name = param_name_item.text()
                param_value = param_value_item.text()

                if config_type == "网络查询API" and param_name == "default_count":
                    param_value = int(param_value)
                elif config_type == "数据库配置" and param_name == "port":
                    param_value = int(param_value)

                config_data[param_name] = param_value

        return config_data

    def _write_llm_config_to_file(self, config_updates):
        try:
            env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
            env_updates = self._build_env_updates(config_updates)
            env_values = self._read_env_file(env_path)
            env_values.update(env_updates)
            self._write_env_file(env_path, env_values)
            for key, value in env_updates.items():
                os.environ[key] = value
            import importlib
            import farm_inputs.llm_config as llm_config
            importlib.reload(llm_config)
        except Exception as e:
            raise Exception(f"Failed to write local .env config: {str(e)}")

    def _build_env_updates(self, config_updates):
        env_updates = {}

        direct_map = {
            "LLM_MODEL": "LLM_MODEL",
            "LLM_BASE_URL": "LLM_BASE_URL",
            "LLM_API_KEY": "LLM_API_KEY",
            "DEFAULT_CROP_TYPE": "DEFAULT_CROP_TYPE",
        }
        for source_key, env_key in direct_map.items():
            if source_key in config_updates:
                env_updates[env_key] = str(config_updates[source_key])

        weather_forecast = config_updates.get("weather_forecast", {})
        weather_forecast_map = {
            "api_url": "WEATHER_FORECAST_API_URL",
            "api_key": "WEATHER_FORECAST_API_KEY",
            "default_city": "DEFAULT_CITY",
        }
        for source_key, env_key in weather_forecast_map.items():
            if source_key in weather_forecast:
                env_updates[env_key] = str(weather_forecast[source_key])

        weather_warning = config_updates.get("weather_warning", {})
        weather_warning_map = {
            "api_url": "WEATHER_WARNING_API_URL",
            "api_key": "WEATHER_WARNING_API_KEY",
            "default_city": "DEFAULT_CITY",
            "province_code": "WEATHER_WARNING_PROVINCE_CODE",
            "city_code": "WEATHER_WARNING_CITY_CODE",
        }
        for source_key, env_key in weather_warning_map.items():
            if source_key in weather_warning:
                env_updates[env_key] = str(weather_warning[source_key])

        search = config_updates.get("search", {})
        search_map = {
            "api_url": "SEARCH_API_URL",
            "api_key": "SEARCH_API_KEY",
            "default_count": "SEARCH_DEFAULT_COUNT",
            "default_freshness": "SEARCH_DEFAULT_FRESHNESS",
        }
        for source_key, env_key in search_map.items():
            if source_key in search:
                env_updates[env_key] = str(search[source_key])

        amap = config_updates.get("amap", {})
        amap_map = {
            "api_key": "AMAP_API_KEY",
        }
        for source_key, env_key in amap_map.items():
            if source_key in amap:
                env_updates[env_key] = str(amap[source_key])

        database = config_updates.get("database", {})
        database_map = {
            "host": "DB_HOST",
            "user": "DB_USER",
            "password": "DB_PASSWORD",
            "database": "DB_NAME",
            "port": "DB_PORT",
            "charset": "DB_CHARSET",
        }
        for source_key, env_key in database_map.items():
            if source_key in database:
                env_updates[env_key] = str(database[source_key])

        return env_updates

    def _read_env_file(self, env_path):
        values = {}
        if not os.path.exists(env_path):
            return values
        with open(env_path, 'r', encoding='utf-8') as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, value = line.split('=', 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
        return values

    def _write_env_file(self, env_path, values):
        ordered_keys = [
            "DEFAULT_CITY", "DEFAULT_CROP_TYPE",
            "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_TEMPERATURE", "LLM_TOP_P", "LLM_MAX_TOKENS",
            "HF_TOKEN",
            "WEATHER_FORECAST_API_URL", "WEATHER_FORECAST_API_KEY",
            "WEATHER_WARNING_API_URL", "WEATHER_WARNING_API_KEY",
            "WEATHER_WARNING_PROVINCE_CODE", "WEATHER_WARNING_CITY_CODE",
            "SEARCH_API_URL", "SEARCH_API_KEY", "SEARCH_DEFAULT_COUNT", "SEARCH_DEFAULT_FRESHNESS",
            "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME", "DB_CHARSET",
            "AMAP_API_KEY",
        ]
        emitted = set()
        lines = ["# Local runtime configuration. Do not commit this file.\n"]
        for key in ordered_keys:
            if key in values:
                lines.append(f"{key}={values[key]}\n")
                emitted.add(key)
        for key in sorted(k for k in values if k not in emitted):
            lines.append(f"{key}={values[key]}\n")
        with open(env_path, 'w', encoding='utf-8') as f:
            f.writelines(lines)

    def create_increment_buttons(self, table, row, table_type="inventory"):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        up_button = QToolButton()
        up_button.setArrowType(Qt.UpArrow)
        up_button.setFixedSize(20, 15)
        up_button.setAutoRaise(False)

        down_button = QToolButton()
        down_button.setArrowType(Qt.DownArrow)
        down_button.setFixedSize(20, 15)
        down_button.setAutoRaise(False)

        up_button.clicked.connect(lambda: self.increment_value(table, row))
        down_button.clicked.connect(lambda: self.decrement_value(table, row))

        layout.addWidget(up_button)
        layout.addWidget(down_button)

        return widget

    def sync_spinbox_to_table(self, table, row, value):
        item = table.item(row, 1)
        if item:
            if value >= 10:
                item.setText(str(int(value)) if value == int(value) else str(round(value, 1)))
            else:
                item.setText(str(round(value, 1)))

    def increment_value(self, table, row):
        item = table.item(row, 1)
        if item:
            try:
                current_value = float(item.text())

                if current_value >= 100:
                    step = 10
                elif current_value >= 10:
                    step = 1
                else:
                    step = 0.1
                new_value = current_value + step

                if step == 10:
                    item.setText(str(int(new_value)))
                else:
                    item.setText(str(round(new_value, 1)))
            except ValueError:
                pass

    def decrement_value(self, table, row):
        item = table.item(row, 1)
        if item:
            try:
                current_value = float(item.text())

                if current_value >= 100:
                    step = 10
                elif current_value >= 10:
                    step = 1
                else:
                    step = 0.1
                new_value = max(0, current_value - step)

                if step == 10:
                    item.setText(str(int(new_value)))
                else:
                    item.setText(str(round(new_value, 1)))
            except ValueError:
                pass

    def load_machine_config(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            machine_config = farm_resources_config.MACHINE_CAPACITY_CONFIG

            self.machine_table.setRowCount(len(machine_config))

            for row, (machine_type, config) in enumerate(machine_config.items()):
                self.machine_table.setItem(row, 0, QTableWidgetItem(machine_type))
                self.machine_table.setItem(row, 1, QTableWidgetItem(config.get('name', '')))
                self.machine_table.setItem(row, 2, QTableWidgetItem(config.get('ID', '')))
                self.machine_table.setItem(row, 3, QTableWidgetItem(str(config.get('capacity', 0))))
                self.machine_table.setItem(row, 4, QTableWidgetItem(config.get('work_type', '')))

                work_speed = config.get('work_speed_range', [0])
                self.machine_table.setItem(row, 5, QTableWidgetItem(str(work_speed[0])))

                work_area = config.get('work_area_range', [0, 0])
                self.machine_table.setItem(row, 6, QTableWidgetItem(f"{work_area[0]}-{work_area[1]}"))

                self.machine_table.setItem(row, 7, QTableWidgetItem(str(config.get('work_fuel', 0))))

                self.machine_table.setItem(row, 8, QTableWidgetItem(config.get('special_equipment', '')))

            self.append_log("[INFO] 农机具配置已加载")

        except Exception as e:
            self.append_log(f"[ERROR] 加载农机具配置失败: {e}")
            QMessageBox.warning(self, "Warning", f"Failed to load machinery configuration:\n{str(e)}")

    def load_machine_cards_config(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            machine_config = farm_resources_config.MACHINE_CAPACITY_CONFIG

            self.clear_cards_container()

            row, col = 0, 0
            max_cols = 3

            for machine_type, config in machine_config.items():
                config['machine_type'] = machine_type

                card = MachineCard(config, self)
                card.detail_clicked.connect(self.show_machine_detail)
                card.delete_requested.connect(self.on_card_delete_requested)

                self.cards_layout.addWidget(card, row, col)
                self.machine_cards[machine_type] = card

                col += 1
                if col >= max_cols:
                    col = 0
                    row += 1

            self.cards_layout.setRowStretch(row + 1, 1)

            self.append_log(f"[INFO] 已加载 {len(machine_config)} 种农机具配置")

        except Exception as e:
            self.append_log(f"[WARN] 加载农机具配置失败（数据库未配置时为正常现象）: {e}")

    def clear_cards_container(self):
        for i in reversed(range(self.cards_layout.count())):
            child = self.cards_layout.itemAt(i).widget()
            if child:
                child.setParent(None)
        self.machine_cards.clear()

    def show_machine_detail(self, machine_data):
        try:
            dialog = MachineDetailDialog(machine_data, self)
            if dialog.exec_() == QDialog.Accepted:
                updated_data = dialog.get_machine_data()
                machine_type = updated_data.get('machine_type')

                sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
                import farm_inputs.farm_resources_config as farm_resources_config

                if machine_type in farm_resources_config.MACHINE_CAPACITY_CONFIG:
                    _field_map = {
                        'capacity': 'capacity',
                        'work_fuel': 'work_fuel',
                        'road_fuel': 'road_fuel', 'road_speed': 'road_speed',
                        'refuel_time': 'refuel_time', 'safe_oil_threshold': 'safe_oil_threshold',
                        'oil_capacity': 'oil_capacity', 'line_count': 'line_count',
                        'line_spacing': 'line_spacing', 'furrow_width': 'furrow_width',
                        'plant_spacing': 'plant_spacing', 'pesticide_application_rate': 'pesticide_application_rate',
                        'flight_altitude': 'flight_altitude',
                    }
                    for ui_key, db_field in _field_map.items():
                        if ui_key in updated_data and updated_data[ui_key] is not None:
                            if not farm_resources_config.update_machine_field(machine_type, db_field, updated_data[ui_key]):
                                raise RuntimeError(f"Could not update {machine_type}.{db_field}")

                    work_speed_range = updated_data.get('work_speed_range', [])
                    if work_speed_range and not farm_resources_config.update_machine_field(
                        machine_type, 'work_speed', work_speed_range[0]
                    ):
                        raise RuntimeError(f"Could not update {machine_type}.work_speed")

                    if machine_type in self.machine_cards:
                        card = self.machine_cards[machine_type]

                        card.machine_data = updated_data

                        card.update_display()


                    self.append_log(f"[INFO] 农机具 {updated_data.get('name', machine_type)} 配置已更新")

        except Exception as e:
            self.append_log(f"[ERROR] 显示农机具详情失败: {e}")
            QMessageBox.critical(self, "Error", f"Failed to show machinery details:\n{str(e)}")

    def save_cards_config(self):
        try:
            from cloud_server.sync_machines_to_db import sync_machines_to_database

            if not sync_machines_to_database():
                raise RuntimeError("Check the database connection and machinery configuration.")
            QMessageBox.information(self, "Save Successful",
                                    "Machinery records synchronized with the database.")
            self.append_log("[INFO] 农机具配置已同步到数据库")

        except Exception as e:
            self.append_log(f"[ERROR] 保存农机具配置失败: {e}")
            QMessageBox.critical(self, "Save Failed", f"Failed to save machinery configuration:\n{str(e)}")

    def add_machine_card(self):
        try:
            dialog = AddMachineDialog(self)
            if dialog.exec_() != QDialog.Accepted:
                return

            machine_key = dialog.get_machine_key()
            machine_data = dialog.get_machine_data()

            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config
            success, msg = farm_resources_config.add_machine_to_db(machine_key, machine_data)
            if not success:
                QMessageBox.warning(self, "Add Failed", f"Failed to add machine_materials:\n{msg}")
                self.append_log(f"[WARNING] 添加农机具失败: {msg}")
                return

            try:
                from cloud_server.sync_machines_to_db import sync_machines_to_database
                if not sync_machines_to_database():
                    self.append_log("[WARNING] 已添加配置，农机记录同步失败")
            except Exception as sync_err:
                self.append_log(f"[WARNING] machines 表同步失败（不影响配置）: {sync_err}")

            self.load_machine_cards_config()

            machine_name = machine_data.get('name', machine_key)
            self.append_log(f"[INFO] 已添加新农机具: {machine_name} ({machine_key})")
            QMessageBox.information(self, "Success",
                                    f"Machine '{machine_name}' has been added successfully.\n"
                                    f"Key: {machine_key}")

        except Exception as e:
            self.append_log(f"[ERROR] 添加农机具失败: {e}")
            QMessageBox.critical(self, "Error", f"Failed to add machine_materials:\n{str(e)}")

    def remove_machine_card(self):
        if not self.machine_cards:
            QMessageBox.information(self, "Info", "No machines available to remove.")
            return

        self._delete_mode = not self._delete_mode

        for card in self.machine_cards.values():
            card.set_delete_mode(self._delete_mode)

    def on_card_delete_requested(self, machine_data):
        machine_key = machine_data.get('machine_type', '')
        machine_name = machine_data.get('name', machine_key)

        reply = QMessageBox.question(
            self, "Confirm Delete",
            f"Are you sure you want to permanently delete:\n\n"
            f"  {machine_name}  ({machine_key})\n\n"
            f"This will remove it from machine_capacity_config and machines tables.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            success, msg = farm_resources_config.remove_machine_from_db(machine_key)
            if not success:
                QMessageBox.warning(self, "Delete Failed", f"Failed to remove machine_materials:\n{msg}")
                self.append_log(f"[WARNING] 删除农机具失败: {msg}")
                return

            self._delete_mode = False
            self.load_machine_cards_config()

            self.append_log(f"[INFO] 已删除农机具: {machine_name} ({machine_key})")
            QMessageBox.information(self, "Success",
                                    f"Machine '{machine_name}' has been removed successfully.")

        except Exception as e:
            self.append_log(f"[ERROR] 删除农机具失败: {e}")
            QMessageBox.critical(self, "Error", f"Failed to remove machine_materials:\n{str(e)}")

    def clear_material_cards_container(self, category):
        layout = getattr(self, 'material_cards_layouts', {}).get(category)
        if not layout:
            return

        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()

        if hasattr(self, 'material_cards'):
            self.material_cards[category] = {}

    def load_material_stock_cards_config(self, category, materials):
        if not hasattr(self, 'material_cards_layouts') or category not in self.material_cards_layouts:
            return

        self.clear_material_cards_container(category)

        row, col = 0, 0
        max_cols = 3

        for material_data in materials:
            card = MaterialStockCard(material_data, self)
            card.detail_clicked.connect(self.show_material_detail)
            card.delete_requested.connect(self.on_material_card_delete_requested)

            self.material_cards_layouts[category].addWidget(card, row, col)
            self.material_cards[category][material_data.get('name', '')] = card

            col += 1
            if col >= max_cols:
                col = 0
                row += 1

        self.material_cards_layouts[category].setRowStretch(row + 1, 1)
        self._material_delete_modes[category] = False

    def get_material_stock_rows(self, category, fallback_items):
        default_units = {
            'fertilizer': 'kg',
            'pesticide': 'bottles',
            'seed': '克',
        }

        try:
            rows = farm_resources_config.get_warehouse_inventory_items(category)
        except Exception:
            rows = []

        if rows:
            return [
                {
                    'category': category,
                    'name': row.get('item_name', ''),
                    'quantity': row.get('quantity', 0.0),
                    'unit': normalized_material_unit(category, row.get('unit')),
                }
                for row in rows
            ]

        return [
            {
                'category': category,
                'name': name,
                'quantity': quantity,
                'unit': normalized_material_unit(category, default_units.get(category, '')),
            }
            for name, quantity in fallback_items.items()
        ]

    def show_material_detail(self, material_data):
        try:
            dialog = MaterialDetailDialog(material_data, self)
            if dialog.exec_() != QDialog.Accepted:
                return

            updated_data = dialog.get_material_data()
            category = material_data.get('category', '')
            updated_data['unit'] = normalized_material_unit(category, updated_data.get('unit'))
            old_name = material_data.get('name', '')
            old_image_key = f"{category}:{old_name}"

            success, msg = farm_resources_config.update_warehouse_inventory_record(
                category,
                old_name,
                updated_data.get('name'),
                updated_data.get('quantity'),
                updated_data.get('unit'),
            )
            if not success:
                QMessageBox.warning(self, "Update Failed", f"Failed to update material:\n{msg}")
                self.append_log(f"[WARNING] Failed to update material details: {msg}")
                return

            self._sync_dispatch_inventory()
            card = self.sender()
            if isinstance(card, MaterialStockCard):
                cards = self.material_cards.get(category, {})
                if old_name in cards:
                    cards.pop(old_name)
                cards[updated_data.get('name', '')] = card
                card.update_display(updated_data, old_image_key=old_image_key)
            else:
                current_index = self.warehouse_tabs.currentIndex()
                self.load_warehouse_config()
                self.warehouse_tabs.setCurrentIndex(current_index)

            self.append_log(f"[INFO] Material details updated: {updated_data.get('name')}")

        except Exception as e:
            self.append_log(f"[ERROR] Failed to update material details: {e}")
            QMessageBox.critical(self, "Error", f"Failed to update material:\n{str(e)}")

    def add_material_stock_card(self, category):
        try:
            dialog = AddMaterialStockDialog(category, self)
            if dialog.exec_() != QDialog.Accepted:
                return

            material_data = dialog.get_material_data()
            material_data['unit'] = normalized_material_unit(category, material_data.get('unit'))
            success, msg = farm_resources_config.add_warehouse_inventory_item(
                material_data['category'],
                material_data['name'],
                material_data['quantity'],
                material_data.get('unit'),
            )
            if not success:
                QMessageBox.warning(self, "Add Failed", f"Failed to add material:\n{msg}")
                self.append_log(f"[WARNING] Failed to add material stock: {msg}")
                return

            current_index = self.warehouse_tabs.currentIndex()
            self.load_warehouse_config()
            self.warehouse_tabs.setCurrentIndex(current_index)

            self._sync_dispatch_inventory()
            self.append_log(f"[INFO] Added material stock: {material_data['name']}")
            QMessageBox.information(
                self,
                "Success",
                f"Material '{material_data['name']}' has been added successfully."
            )

        except Exception as e:
            self.append_log(f"[ERROR] Failed to add material stock: {e}")
            QMessageBox.critical(self, "Error", f"Failed to add material:\n{str(e)}")

    def remove_material_stock_card(self, category):
        cards = getattr(self, 'material_cards', {}).get(category, {})
        if not cards:
            QMessageBox.information(self, "Info", "No material cards available to remove.")
            return

        self._material_delete_modes[category] = not self._material_delete_modes.get(category, False)
        for card in cards.values():
            card.set_delete_mode(self._material_delete_modes[category])

    def on_material_card_delete_requested(self, material_data):
        category = material_data.get('category', '')
        name = material_data.get('name', '')

        reply = QMessageBox.question(
            self,
            "Confirm Delete",
            f"Are you sure you want to permanently delete:\n\n"
            f"  {name}\n\n"
            f"This will remove it from warehouse_inventory.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        try:
            success, msg = farm_resources_config.remove_warehouse_inventory_item(category, name)
            if not success:
                QMessageBox.warning(self, "Delete Failed", f"Failed to remove material:\n{msg}")
                self.append_log(f"[WARNING] Failed to delete material stock: {msg}")
                return

            self._material_delete_modes[category] = False
            current_index = self.warehouse_tabs.currentIndex()
            self.load_warehouse_config()
            self.warehouse_tabs.setCurrentIndex(current_index)

            self._sync_dispatch_inventory()
            self.append_log(f"[INFO] Deleted material stock: {name}")
            QMessageBox.information(self, "Success", f"Material '{name}' has been removed successfully.")

        except Exception as e:
            self.append_log(f"[ERROR] Failed to delete material stock: {e}")
            QMessageBox.critical(self, "Error", f"Failed to remove material:\n{str(e)}")

    def _sync_dispatch_inventory(self):
        from scheduling.replanning import _load_master_run_context
        from shared_state.manager import SharedStateManager
        from shared_state.persistence import SharedStatePersistence
        state_id = _load_master_run_context().get("shared_state_id")
        if not state_id:
            return
        persistence = SharedStatePersistence()
        latest = persistence.load_latest_snapshot(state_id)
        if latest is None:
            raise RuntimeError("库存已保存，当前调度快照读取失败")
        counts = dict(farm_resources_config.WAREHOUSE_INVENTORY_CONFIG)
        inventory = {k: counts[k] for k in ("seeds", "fertilizers", "pesticides")}
        if not SharedStateManager({}, state_id, persistence, latest).record_inventory_configuration(inventory):
            raise RuntimeError("库存已保存，当前调度快照更新失败")

    def save_material_stock_cards(self):
        for category, cards in getattr(self, 'material_cards', {}).items():
            for card in cards.values():
                material_data = dict(card.material_data)
                material_data['unit'] = normalized_material_unit(category, material_data.get('unit'))
                success, msg = farm_resources_config.update_warehouse_inventory_item(
                    category,
                    material_data.get('name'),
                    material_data.get('quantity'),
                    material_data.get('unit'),
                )
                if not success:
                    raise Exception(msg)

        self._sync_dispatch_inventory()

    def load_warehouse_config(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            warehouse_config = farm_resources_config.WAREHOUSE_INVENTORY_CONFIG
            farm_resources_config.normalize_seed_inventory_units()

            fertilizers = warehouse_config['fertilizers']
            fertilizer_cards = self.get_material_stock_rows('fertilizer', fertilizers)
            self.load_material_stock_cards_config('fertilizer', fertilizer_cards)

            pesticides = warehouse_config['pesticides']
            pesticide_cards = self.get_material_stock_rows('pesticide', pesticides)
            self.load_material_stock_cards_config('pesticide', pesticide_cards)

            seed_fallback = warehouse_config.get('seed_stocks') or {}
            if not seed_fallback:
                seed_rates = warehouse_config['consumption_rates']['seed_rates']
                seed_fallback = {
                    seed_type: warehouse_config.get('seeds', 0.0)
                    for seed_type in seed_rates.keys()
                }
            seed_cards = self.get_material_stock_rows('seed', seed_fallback)
            self.load_material_stock_cards_config('seed', seed_cards)

            self.append_log("[INFO] 仓库配置已加载")

        except Exception as e:
            self.append_log(f"[WARN] 加载仓库配置失败（数据库未配置时为正常现象）: {e}")

    def save_warehouse_config(self):
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            self.save_material_stock_cards()

            QMessageBox.information(self, "Success", "Warehouse configuration saved")
            self.append_log("[INFO] 仓库配置已保存到数据库")

        except Exception as e:
            self.append_log(f"[ERROR] 保存仓库配置失败: {e}")
            QMessageBox.critical(self, "Error", f"Failed to save warehouse configuration:\n{str(e)}")

    def load_state(self):
        try:
            state_file = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                "Agents",
                "master_agent_state.json"
            )

            state = read_json_dict(state_file)
            if state:

                self.operation_type_label.setText(
                    state.get('operation_type', '--'))
                self.operation_date_label.setText(
                    state.get('suggested_work_date', '--'))
                self.operation_status_label.setText(
                    state.get('work_status', '--'))

                if hasattr(self, 'env_display_params'):
                    saved_env_params = state.get('env_display_params')
                    if saved_env_params and isinstance(saved_env_params, list):
                        self.env_display_params = saved_env_params

                        if hasattr(self, 'env_table'):
                            self.setup_env_table()
                            self.refresh_environment_data()

                if hasattr(self, 'mode_toggle'):
                    auto_mode_enabled = state.get('auto_mode_enabled', False)
                    last_auto_execution_date = state.get('last_auto_execution_date', '')
                    auto_execution_time = state.get('auto_execution_time', '06:00')

                    self.auto_mode_enabled = auto_mode_enabled
                    self.last_auto_execution_date = last_auto_execution_date

                    if hasattr(self, 'auto_time_edit') and auto_execution_time:
                        try:
                            hour_str, minute_str = auto_execution_time.split(':')
                            self.auto_time_edit.blockSignals(True)
                            self.auto_time_edit.setTime(QTime(int(hour_str), int(minute_str)))
                            self.auto_time_edit.blockSignals(False)
                        except (ValueError, AttributeError):
                            pass

                    if auto_mode_enabled:
                        self.mode_toggle.setChecked(True)
                    else:
                        self.mode_toggle.setChecked(False)

                self.append_log("[INFO] 已加载上次状态")

        except Exception as e:
            self.append_log(f"[WARNING] 加载状态失败: {e}")

    def delayed_load_field_config(self):
        try:
            pass

            if hasattr(self, 'field_marking_widget'):
                self.field_marking_widget.auto_load_config(silent=True)

                self.load_road_planning_data()
            else:
                logger.warning("field_marking_widget 不存在，无法加载地块配置")

        except Exception as e:
            logger.error(f"延迟加载地块配置失败: {e}")
            traceback.print_exc()

    def save_env_parameter_settings(self):
        try:
            state_file = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                "Agents",
                "master_agent_state.json"
            )

            state = read_json_dict(state_file)

            if hasattr(self, 'env_display_params'):
                state['env_display_params'] = self.env_display_params

            write_json_dict(state_file, state)

            self.append_log("[INFO] 环境参数显示偏好已保存")

        except Exception as e:
            self.append_log(f"[ERROR] 保存环境参数显示偏好失败: {e}")

    def save_auto_mode_config(self):
        try:
            state_file = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                "Agents",
                "master_agent_state.json"
            )

            state = read_json_dict(state_file)

            state['auto_mode_enabled'] = self.mode_toggle.isChecked()
            state['last_auto_execution_date'] = self.last_auto_execution_date
            state['auto_execution_time'] = self.get_auto_execution_time_str()

            write_json_dict(state_file, state)

        except Exception as e:
            self.append_log(f"[ERROR] 保存自动模式配置失败: {e}")

    def get_latest_operation_from_history(self):
        try:
            row_count = self.history_table.rowCount()
            if row_count == 0:
                return ''

            last_row = row_count - 1
            operation_item = self.history_table.item(last_row, 1)

            if operation_item:
                operation_type = operation_item.text()
                return operation_type

            return ''
        except Exception as e:
            self.append_log(f"[ERROR] 从作业历史读取作业类型失败: {e}")
            return ''

    def get_latest_work_completion_from_history(self):
        try:
            row_count = self.history_table.rowCount()

            if row_count == 0:
                return False

            last_row = row_count - 1
            status_item = self.history_table.item(last_row, 2)

            if not status_item:
                return False

            status_text = status_item.text().strip()

            if not status_text or status_text == '--':
                return False

            if "已完成" in status_text:
                return True

            return False

        except Exception as e:
            self.append_log(f"[ERROR] 作业历史读取完成状态失败: {e}")
            return False

    def get_current_work_status(self):
        try:
            state_file = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                "Agents",
                "master_agent_state.json"
            )

            state = read_json_dict(state_file)
            if not state:
                return {
                    'operation_type': '',
                    'work_status': 'not_started',
                    'work_completed': False,
                    'is_work_scheduled': False
                }

            operation_type_from_history = self.get_latest_operation_from_history()

            if operation_type_from_history:
                final_operation_type = operation_type_from_history
            else:
                plan_operation_type = state.get('plan_operation_type', '')
                operation_type = state.get('operation_type', '')

                final_operation_type = plan_operation_type if plan_operation_type else operation_type

            work_completed_from_history = self.get_latest_work_completion_from_history()

            work_status = state.get('work_status', 'not_started')
            work_completed_from_file = state.get('work_completed', False)
            is_work_scheduled = state.get('is_work_scheduled', False)

            row_count = self.history_table.rowCount()
            if row_count > 0:
                final_work_completed = work_completed_from_history
            else:
                final_work_completed = work_completed_from_file

            return {
                'operation_type': final_operation_type,
                'work_status': work_status,
                'work_completed': final_work_completed,
                'is_work_scheduled': is_work_scheduled
            }

        except Exception as e:
            self.append_log(f"[ERROR] 读取作业状态失败: {e}")
            return {
                'operation_type': '',
                'work_status': 'not_started',
                'work_completed': False,
                'is_work_scheduled': False
            }

    def get_next_operation_type(self, current_operation_type):
        operation_flow = {
            '耕整播种': '田间管理',
            '田间管理': '作物采收',
            '作物采收': '耕整播种'
        }

        current_type_normalized = current_operation_type.strip()

        if current_type_normalized in operation_flow:
            return operation_flow[current_type_normalized]

        for key in operation_flow.keys():
            if key in current_type_normalized:
                return operation_flow[key]

        self.append_log(f"[WARNING] 无法识别作业类型'{current_operation_type}'，默认开始耕整播种")
        return '耕整播种'

    def generate_auto_task_input(self, target_date=None, assume_current_completed=False):
        if target_date is None:
            current_date = time_manager.get_current_time()
        else:
            current_date = target_date

        date_str_dash = current_date.strftime("%Y-%m-%d")

        year = current_date.year
        month = current_date.month
        day = current_date.day
        date_str_chinese = f"{year}年{month}月{day}日"

        work_status = self.get_current_work_status()
        operation_type = work_status['operation_type']
        work_completed = work_status['work_completed']
        is_work_scheduled = work_status['is_work_scheduled']

        operation_type_normalized = operation_type.strip()

        if '耕整播种' in operation_type_normalized:
            if work_completed or assume_current_completed:
                task_input = f"{date_str_chinese}开始田间管理"
                self.append_log(f"[INFO] 耕整播种已完成，生成田间管理任务: {task_input}")
                return task_input
            else:
                self.append_log(f"[INFO] 耕整播种未完成，延续当前任务: {date_str_dash}")
                return date_str_dash

        elif '田间管理' in operation_type_normalized:
            return date_str_dash

        elif '作物采收' in operation_type_normalized or '采收' in operation_type_normalized:
            if work_completed:
                return ""
            else:
                self.append_log(f"[INFO] 作物采收未完成，延续当前任务: {date_str_dash}")
                return date_str_dash

        else:
            self.append_log(f"[WARNING] 未识别的作业类型 '{operation_type}'，使用默认逻辑")
            task_is_completed = work_completed or is_work_scheduled

            if task_is_completed:
                next_operation_type = self.get_next_operation_type(operation_type)

                if next_operation_type == '耕整播种':
                    task_input = f"{date_str_chinese}开始准备耕整地和播种的作业"
                elif next_operation_type == '田间管理':
                    task_input = f"{date_str_chinese}开始田间管理"
                elif next_operation_type == '作物采收':
                    task_input = f"{date_str_chinese}开始作物采收"
                else:
                    task_input = f"{date_str_chinese}开始{next_operation_type}"

                self.append_log(f"[INFO] 生成新阶段任务: {task_input}")
                return task_input
            else:
                self.append_log(f"[INFO] 任务未完成，延续当前任务: {date_str_dash}")
                return date_str_dash

    def on_history_table_cell_clicked(self, row, column):
        try:
            if column != 3:
                return

            remarks_item = self.history_table.item(row, 3)
            if not remarks_item:
                return

            remarks = remarks_item.data(Qt.UserRole) or remarks_item.text()

            if not remarks or remarks.strip() == "":
                QMessageBox.information(self, "Notes", "This record has no notes")
                return

            date_item = self.history_table.item(row, 0)
            operation_type_item = self.history_table.item(row, 1)
            status_item = self.history_table.item(row, 2)

            date = date_item.text() if date_item else ""
            operation_type = operation_type_item.text() if operation_type_item else ""
            status = status_item.text() if status_item else ""

            record_info = {
                "日期": date,
                "作业类型": operation_type,

            }

            if date_item:
                full_status_info = date_item.data(Qt.UserRole + 1)
                if full_status_info and isinstance(full_status_info, dict):
                    if "田间管理" in operation_type:
                        if full_status_info.get('planting_date'):
                            record_info["定植日期"] = full_status_info['planting_date']
                        if full_status_info.get('planting_days'):
                            record_info["定植天数"] = full_status_info['planting_days']
                    else:
                        if full_status_info.get('suggested_date'):
                            record_info["建议作业日期"] = full_status_info['suggested_date']

                    if full_status_info.get('progress'):
                        record_info["作业状态"] = full_status_info['progress']

            title = f"{date} - {operation_type}"

            dialog = RemarksDialog(self, title=title, remarks=remarks, record_info=record_info)
            dialog.exec_()

        except Exception as e:
            self.append_log(f"[ERROR] 显示备注详情失败: {e}")
            QMessageBox.critical(self, "Error", f"Failed to show note details:\n{str(e)}")

    def resizeEvent(self, event):
        super().resizeEvent(event)

        if hasattr(self, 'icon_buttons') and self.icon_buttons:
            for button in self.icon_buttons:
                button.updateGeometry()

    def closeEvent(self, event):
        reply = QMessageBox.question(
            self, 'Confirm Exit',
            'Exit the system?',
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )

        if reply == QMessageBox.Yes:
            if hasattr(self, 'task_thread') and self.task_thread.isRunning():
                self.task_thread.terminate()
                self.task_thread.wait()

            if hasattr(self, 'field_marking_widget'):
                self.field_marking_widget.auto_save_config()

            event.accept()
        else:
            event.ignore()

    def on_timeline_node_clicked(self, node):
        content = node.output_content if node.output_content else "暂无输出内容"
        dialog = OutputDialog(title=node.title, content=content, parent=self)
        dialog.exec_()

    def toggle_display_mode(self):
        try:
            if hasattr(self, '_is_toggling') and self._is_toggling:
                return

            self._is_toggling = True

            if not hasattr(self, 'stacked_widget') or self.stacked_widget is None:
                self.append_log("[ERROR] 堆叠窗口未初始化")
                return

            task_planning_widget = self.stacked_widget.widget(0)

            if task_planning_widget is None:
                self.append_log("[ERROR] 无法获取任务规划页面")
                return

            layout = task_planning_widget.layout()
            if layout is None:
                self.append_log("[ERROR] 无法获取任务规划页面布局")
                return

            timeline_group = None
            output_group = None

            for i in range(layout.count()):
                item = layout.itemAt(i)
                if item is None:
                    continue

                widget = item.widget()
                if widget is None:
                    continue

                if isinstance(widget, QGroupBox) and widget.title() == "Agent Process Visualization":
                    timeline_group = widget
                elif isinstance(widget, QGroupBox) and widget.title() == "Execution Output":
                    output_group = widget

            if timeline_group is None and output_group is None:
                self.append_log("[ERROR] 未找到时间线或输出组件")
                return

            if self.use_timeline_display:
                if timeline_group:
                    timeline_group.hide()
                if output_group:
                    output_group.show()

                layout.setStretch(1, 0)
                layout.setStretch(2, 3)
                self.use_timeline_display = False
                if hasattr(self, 'toggle_display_btn'):
                    self.toggle_display_btn.setText("Switch to Flowchart")
                self.append_log("[INFO] 已切换到传统文本输出模式")
            else:
                if output_group:
                    output_group.hide()
                if timeline_group:
                    timeline_group.show()

                layout.setStretch(1, 3)
                layout.setStretch(2, 0)
                self.use_timeline_display = True
                if hasattr(self, 'toggle_display_btn'):
                    self.toggle_display_btn.setText("Switch to Text Output")
                self.append_log("[INFO] 已切换到时间线流程图模式")

        except Exception as e:
            error_msg = f"[ERROR] 切换显示模式失败: {str(e)}"
            self.append_log(error_msg)
            logger.debug(f"toggle_display_mode错误: {e}")

        finally:
            self._is_toggling = False

    def clear_output(self):
        self.output_text.clear()

        if hasattr(self, 'timeline_widget'):
            self.timeline_widget.clear_timeline()
        self.current_active_node_id = None

    def get_machine_current_node(self, machine_id: str) -> str:
        if not hasattr(self, 'visualization_widget'):
            return "warehouse"

        if machine_id not in self.visualization_widget.machine_items:
            return "warehouse"

        machine_item = self.visualization_widget.machine_items[machine_id]
        return self.visualization_widget.get_machine_current_node(machine_item)

    def load_road_planning_data(self):
        try:
            if not hasattr(self, 'field_marking_widget'):
                logger.warning(f"field_marking_widget未初始化")
                return False

            road_graph = self.field_marking_widget.get_road_graph()
            path_planner = self.field_marking_widget.get_path_planner()
            warehouse = self.field_marking_widget.get_warehouse()
            scale_config = self.field_marking_widget.get_scale_config()

            if road_graph and path_planner and warehouse and scale_config:
                self.road_graph = road_graph
                self.path_planner = path_planner

                pixels_per_meter = scale_config['pixels_per_meter']
                self.visualization_widget.set_road_graph(
                    road_graph,
                    warehouse,
                    pixels_per_meter
                )
                self.info_panel.append_log(f"[INFO] 道路规划数据已加载: {len(road_graph.nodes)}个节点")
                return True
            else:
                logger.warning(f"道路规划数据不完整，农机将直接移动到地块")
                self.info_panel.append_log(f"[WARNING] 道路规划数据不完整，农机将直接移动到地块")

                self.road_graph = None
                self.path_planner = None
                return False

        except Exception as e:
            logger.error(f"加载道路规划数据失败: {e}")
            import traceback
            traceback.print_exc()

            self.road_graph = None
            self.path_planner = None
            return False

    def sync_fields_to_config(self):
        try:
            import sys
            import os
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            fields = self.field_marking_widget.get_fields()

            if not fields:
                return

            sorted_fields = sorted(fields.items(), key=lambda x: x[0])

            plot_areas = [field.area for field_id, field in sorted_fields]

            farm_resources_config.set_plot_areas(plot_areas)

            self.append_log(f"[INFO] 地块信息已同步到配置: {len(plot_areas)}个地块, 面积: {plot_areas}亩")

        except Exception as e:
            error_msg = f"同步地块信息到配置失败: {str(e)}"
            self.append_log(f"[ERROR] {error_msg}")

    def save_field_config_to_file(self):
        try:
            fields = self.field_marking_widget.get_fields()

            if not fields:
                QMessageBox.warning(self, "Warning", "No marked fields to save")
                return

            reply = QMessageBox.question(
                self, "Confirm Save",
                f"Save {len(fields)} field configurations to the database?",
                QMessageBox.Yes | QMessageBox.No
            )

            if reply != QMessageBox.Yes:
                return

            sorted_fields = sorted(fields.items(), key=lambda x: x[0])

            plot_areas = [round(field.area, 2) for field_id, field in sorted_fields]
            plot_count = len(plot_areas)

            import sys
            import os
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            farm_resources_config.set_plot_areas(plot_areas)

            from farm_inputs.farm_resources_config import sync_environment_options_with_plot_count
            sync_environment_options_with_plot_count(template_idx=1, verbose=False)

            QMessageBox.information(
                self, "Save Successful",
                f"Field configuration saved:\n"
                f"Field Count: {plot_count}\n"
                f"Field Area: {plot_areas} mu"
            )

            self.append_log(f"[INFO] 地块配置已保存到数据库: {plot_count}个地块, 面积: {plot_areas}亩")

            if hasattr(self, 'field_marking_widget'):
                self.field_marking_widget.auto_save_config()

        except Exception as e:
            error_msg = f"保存地块配置失败: {str(e)}"
            self.append_log(f"[ERROR] {error_msg}")
            QMessageBox.critical(self, "Error", error_msg)

    def refresh_field_config(self):
        try:
            import sys
            import os
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            import farm_inputs.farm_resources_config as farm_resources_config

            plot_areas = farm_resources_config.get_plot_areas()
            plot_count = farm_resources_config.get_plot_count()

            QMessageBox.information(
                self, "Configuration Refreshed",
                f"Current field configuration:\n"
                f"Field Count: {plot_count}\n"
                f"Field Area: {plot_areas} mu"
            )

            self.append_log(f"[INFO] 配置已刷新: {plot_count}个地块, 面积: {plot_areas}亩")

        except Exception as e:
            error_msg = f"刷新配置失败: {str(e)}"
            self.append_log(f"[ERROR] {error_msg}")
            QMessageBox.critical(self, "Error", error_msg)

    def on_fields_changed(self):
        fields = self.field_marking_widget.get_fields()

        self.sync_fields_to_config()

        if hasattr(self, 'visualization_widget') and self.visualization_widget:
            self.visualization_widget.clear_animations_only()

            if fields:
                if self.field_marking_widget.current_image_path:
                    if (not hasattr(self.visualization_widget, 'current_image_path') or
                        not self.visualization_widget.current_image_path or
                        self.visualization_widget.current_image_path != self.field_marking_widget.current_image_path):

                        self.visualization_widget.load_image(self.field_marking_widget.current_image_path)

                for field_id, field in fields.items():
                    self.visualization_widget.add_field(field)

    def pause_playback(self):
        if self.animation_controller.is_playing():
            self.animation_controller.pause()
            self.info_panel.append_log("[INFO] 调度回放已暂停")
        else:
            self.animation_controller.play()
            self.info_panel.append_log("[INFO] 调度回放已继续")

    def on_control_mode_changed(self, checked):
        if not self.viz_mode_toggle.isChecked():
            self.manual_control_widget.setVisible(True)
            if hasattr(self, 'manual_mode_action_widget'):
                self.manual_mode_action_widget.setVisible(True)

            if not self.syncing_mode and hasattr(self, 'mode_toggle'):
                self.syncing_mode = True
                self.mode_toggle.setChecked(False)
                self.syncing_mode = False
        else:
            self.manual_control_widget.setVisible(False)
            if hasattr(self, 'manual_mode_action_widget'):
                self.manual_mode_action_widget.setVisible(False)

            if not self.syncing_mode and hasattr(self, 'mode_toggle'):
                self.syncing_mode = True
                self.mode_toggle.setChecked(True)
                self.syncing_mode = False

    def on_speed_changed(self, index):
        speed_map = {
            0: 1.0,
            1: 60.0,
            2: 600.0,
            3: 3600.0
        }

        speed = speed_map.get(index, 60.0)
        self.animation_controller.set_speed(speed)

    def update_countdown_bars_with_delta(self, current_time: float, time_delta: float):
        if not hasattr(self, 'machine_states') or not self.dispatch_active:
            return

        for machine_id, state in self.machine_states.items():
            if state.get('status') == '作业中' and state.get('estimated_completion_time'):
                if hasattr(self.info_panel, 'countdown_bars') and machine_id in self.info_panel.countdown_bars:
                    countdown_bar = self.info_panel.countdown_bars[machine_id]

                    countdown_bar.update_countdown_by_animation(time_delta)

    def update_work_animations(self):
        if not hasattr(self, 'visualization_widget') or not self.visualization_widget:
            return

        if not hasattr(self, 'machine_states') or not self.dispatch_active:
            return

        for machine_id, state in self.machine_states.items():
            if state.get('status') == '作业中':
                field_id = state.get('field_id')
                task_type = state.get('task_type')

                if field_id is not None:
                    try:
                        self.visualization_widget.update_machine_trail(machine_id)
                    except Exception as e:
                        pass

                    if task_type:
                        try:
                            if isinstance(task_type, list):
                                display_task_type = task_type[0] if task_type else None
                            else:
                                display_task_type = task_type

                            if display_task_type:
                                operation_phase = self._determine_operation_phase(display_task_type)
                                self.visualization_widget.update_work_effect(field_id, display_task_type, machine_id, operation_phase)
                        except Exception as e:
                            pass

    def on_time_updated(self, current_time: float):
        if self.last_update_time is not None:
            time_delta = current_time - self.last_update_time
        else:
            time_delta = 0
        self.last_update_time = current_time

        self.current_time_label.setText(
            f"Current Time: {self.animation_controller.format_time(current_time)}"
        )

        progress = self.animation_controller.get_progress()
        self.time_slider.setValue(int(progress * 1000))

        self.update_field_progress(current_time)

        if time_delta > 0 and self.animation_controller.is_playing():
            self.update_fuel_consumption(time_delta)
            self.update_countdown_bars_with_delta(current_time, time_delta)
        self.update_machine_remaining_time(current_time)

        if not self.client_driven_mode and getattr(self, 'visualization_widget', None):
            self.visualization_widget.update_all_work_animations(current_time)

        self._check_refuel_completion(current_time)

    def _get_machine_field_work_progress_percent(self,
                                                 machine_id: str,
                                                 field_id: Optional[int] = None,
                                                 status_data: Optional[Dict[str, Any]] = None,
                                                 prefer_visualization: Optional[bool] = None) -> Optional[float]:
        machine_key = str(machine_id)
        status_data = status_data or {}
        machine_state = getattr(self, 'machine_states', {}).get(machine_key, {}) or {}

        def to_int_or_none(value):
            try:
                return int(value) if value is not None else None
            except (TypeError, ValueError):
                return None

        resolved_field_id = to_int_or_none(field_id)
        if resolved_field_id is None:
            current_task = status_data.get('current_task')
            if isinstance(current_task, dict):
                resolved_field_id = to_int_or_none(current_task.get('plot_id') or current_task.get('field_id'))
        if resolved_field_id is None:
            for key in ('current_plot_id', 'plot_id', 'field_id'):
                resolved_field_id = to_int_or_none(status_data.get(key))
                if resolved_field_id is not None:
                    break
        if resolved_field_id is None:
            for key in ('current_field', 'field_id', 'next_field'):
                resolved_field_id = to_int_or_none(machine_state.get(key))
                if resolved_field_id is not None:
                    break

        def get_path_progress() -> Optional[float]:
            current_path_point = status_data.get('current_path_point')
            if current_path_point is None:
                current_path_point = machine_state.get('current_path_point')

            path_sources = [
                status_data,
                machine_state.get('next_path') or {},
                machine_state.get('complete_path') or {},
            ]

            for path_info in path_sources:
                if not isinstance(path_info, dict):
                    continue

                path_field_id = to_int_or_none(
                    path_info.get('field_id') or path_info.get('plot_id') or path_info.get('next_field')
                )
                if (
                    resolved_field_id is not None
                    and path_field_id is not None
                    and path_field_id != resolved_field_id
                ):
                    continue

                road_segment_count = path_info.get('road_segment_count')
                work_segment_count = path_info.get('work_segment_count')
                has_road_metadata = (
                    road_segment_count is not None
                    or path_info.get('road_points_count') is not None
                )
                has_work_metadata = (
                    work_segment_count is not None
                    or path_info.get('field_points_count') is not None
                )
                path_points = path_info.get('path_points') or []
                if not has_work_metadata and not (path_points and has_road_metadata):
                    continue

                if road_segment_count is None and path_info.get('road_points_count') is not None:
                    road_points_count = to_int_or_none(path_info.get('road_points_count'))
                    road_segment_count = max((road_points_count or 0) - 1, 0)
                if work_segment_count is None and path_info.get('field_points_count') is not None:
                    field_points_count = to_int_or_none(path_info.get('field_points_count'))
                    work_segment_count = max(field_points_count or 0, 0)

                total_path_points = (
                    status_data.get('total_path_points')
                    or machine_state.get('total_path_points')
                    or len(path_points)
                )

                initial_completed_progress = path_info.get('initial_completed_progress')
                if initial_completed_progress is None and resolved_field_id is not None:
                    initial_completed_progress = _get_field_initial_completed_progress(self, resolved_field_id)

                progress = _calculate_field_work_progress_percent_from_path(
                    current_path_point,
                    total_path_points,
                    road_segment_count,
                    work_segment_count,
                    initial_completed_progress or 0.0
                )
                if progress is not None:
                    return progress

            return None

        def get_visual_progress() -> Optional[float]:
            viz = getattr(self, 'visualization_widget', None)
            if viz is None:
                return None
            machine_items = getattr(viz, 'machine_items', {})
            item = machine_items.get(machine_key)
            if item is None:
                return None
            work_progress = getattr(item, 'work_progress', None)
            if work_progress is None:
                return None
            session_percent = _normalize_progress_percent(work_progress)
            initial_percent = _normalize_progress_percent(getattr(item, 'work_initial_progress', 0.0))
            return max(0.0, min(initial_percent + (100.0 - initial_percent) * (session_percent / 100.0), 100.0))

        if prefer_visualization is None:
            prefer_visualization = not (status_data or getattr(self, 'client_driven_mode', False))

        progress = get_visual_progress() if prefer_visualization else get_path_progress()
        if progress is not None:
            return progress

        progress = get_path_progress() if prefer_visualization else get_visual_progress()
        if progress is not None:
            return progress

        if resolved_field_id is not None and hasattr(self, 'field_states') and resolved_field_id in self.field_states:
            field_state = self.field_states[resolved_field_id] or {}
            return _normalize_progress_percent(field_state.get('progress', field_state.get('completed_progress', 0.0)))

        return None

    def update_field_progress(self, current_time: float):
        for field_id, state in self.field_states.items():
            if state.get('paused'):
                progress = _normalize_progress_ratio(state.get('completed_progress', state.get('progress', 0.0)))
                state['progress'] = progress
                self.visualization_widget.set_field_progress(field_id, progress)
                continue

            if state.get('status') != '作业中':
                continue

            if self.client_driven_mode:
                best_progress = None
                machines_in_field = state.get('machines', [])
                for mid in machines_in_field:
                    work_percent = self._get_machine_field_work_progress_percent(
                        str(mid),
                        field_id,
                        prefer_visualization=False
                    )
                    if work_percent is not None:
                        work_ratio = _normalize_progress_ratio(work_percent)
                        best_progress = work_ratio if best_progress is None else max(best_progress, work_ratio)
                if best_progress is None:
                    best_progress = _normalize_progress_ratio(state.get('completed_progress', state.get('progress', 0.0)))
                state['progress'] = best_progress
                self.visualization_widget.set_field_progress(field_id, best_progress)
                continue

            if state.get('start_time') is not None:
                elapsed = current_time - state['start_time']
                if state.get('duration') and state['duration'] > 0:
                    base_progress = _normalize_progress_ratio(state.get('completed_progress', 0.0))
                    session_progress = max(0.0, min(1.0, elapsed / state['duration']))
                    progress = base_progress + (1.0 - base_progress) * session_progress
                    state['progress'] = progress
                    self.visualization_widget.set_field_progress(field_id, progress)

        self.info_panel.update_field_status(self.field_states)

    def update_machine_remaining_time(self, current_time: float):
        if not hasattr(self, 'machine_states') or not self.dispatch_active:
            return

        for machine_id, state in self.machine_states.items():
            if state.get('status') == '作业中' and state.get('estimated_completion_time'):
                remaining = max(0, state['estimated_completion_time'] - current_time)
                state['remaining_time'] = remaining
            elif state.get('status') != '作业中':
                state['remaining_time'] = 0.0

        if self.dispatch_active:
            self.info_panel.update_machine_status(self.machine_states)

    def update_all_countdown_bars(self, current_time: float):
        if not hasattr(self, 'machine_states') or not self.dispatch_active:
            return

        for machine_id, state in self.machine_states.items():
            if state.get('status') == '作业中' and state.get('estimated_completion_time'):
                remaining = max(0, state['estimated_completion_time'] - current_time)

                if hasattr(self.info_panel, 'countdown_bars') and machine_id in self.info_panel.countdown_bars:
                    self.info_panel.countdown_bars[machine_id].update_remaining_time(remaining)

    def on_event_triggered(self, event_time: float, event_type: str, event_data: dict):
        try:
            if not isinstance(event_time, (int, float)):
                logger.error(f"无效的事件时间类型: {type(event_time)}")
                return

            if not isinstance(event_type, str):
                logger.error(f"无效的事件类型: {type(event_type)}")
                return

            if not isinstance(event_data, dict):
                logger.error(f"无效的事件数据类型: {type(event_data)}")
                return

            if event_type == 'allocation':
                self._handle_allocation_event(event_time, event_data)
            elif event_type == 'field_completed':
                self._handle_field_completed_event(event_time, event_data)
            elif event_type == 'refuel_complete':
                machine_id = event_data.get('machine_id')
                if machine_id:
                    logger.debug(f"处理农机{machine_id}加油完成事件，时间={event_time:.2f}h")
                    self._complete_refuel(machine_id)

        except Exception as e:
            logger.error(f"on_event_triggered发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _handle_allocation_event(self, event_time: float, event_data: dict):
        try:
            if not self.dispatch_active:
                return

            if hasattr(self, 'client_driven_mode') and self.client_driven_mode:
                field_id = event_data.get('field_id')
                machines = event_data.get('machines', [])
                estimated_time = event_data.get('estimated_time', 0.0)

                if field_id is None or not isinstance(machines, list):
                    return

                if field_id in self.field_states:
                    self.field_states[field_id]['status'] = '作业中'
                    self.field_states[field_id]['machines'] = machines
                    self.field_states[field_id]['start_time'] = event_time
                    self.field_states[field_id]['duration'] = estimated_time

                self._send_task_commands_to_clients(field_id, machines, event_time, estimated_time)

                if hasattr(self, 'info_panel'):
                    self.info_panel.update_field_status(self.field_states)

                return

            field_id = event_data.get('field_id')
            machines = event_data.get('machines', [])
            estimated_time = event_data.get('estimated_time', 0.0)

            if field_id is None:
                logger.error(f"分配事件缺少field_id: {event_data}")
                return

            if not isinstance(machines, list):
                logger.error(f"machines不是列表类型: {type(machines)}")
                return

            try:
                estimated_time = float(estimated_time)
            except (ValueError, TypeError):
                logger.error(f"estimated_time转换为float失败: {estimated_time}")
                return

            if field_id not in self.field_states:
                logger.error(f"地块{field_id}不在field_states中，跳过更新")
                return

            try:
                if not isinstance(self.field_states[field_id], dict):
                    logger.error(f"field_states[{field_id}]不是字典类型: {type(self.field_states[field_id])}")
                    return

                self.field_states[field_id]['status'] = '作业中'

                existing_machines = self.field_states[field_id].get('machines', [])

                merged_machines = list(set(existing_machines) | set(machines))
                self.field_states[field_id]['machines'] = merged_machines

                self.field_states[field_id]['start_time'] = event_time
                self.field_states[field_id]['duration'] = estimated_time

            except Exception as e:
                logger.error(f"更新地块{field_id}状态失败: {e}")
                return

            machines_with_sufficient_fuel = []
            for machine_id in machines:
                is_sufficient, expected_remaining = self.check_fuel_for_task(
                    machine_id, field_id, estimated_time
                )

                if is_sufficient:
                    machines_with_sufficient_fuel.append(machine_id)
                else:
                    logger.warning(f"农机{machine_id}油量不足以完成任务，触发加油")
                    self._check_and_trigger_refuel(machine_id)

            if not machines_with_sufficient_fuel:
                logger.warning(f"所有农机油量均不足，跳过地块{field_id}的任务分配")
                return

            machines = machines_with_sufficient_fuel
            self.field_states[field_id]['machines'] = machines

            self._safe_update_ui_after_allocation(field_id, machines, event_time, estimated_time)

            self._send_task_commands_to_clients(field_id, machines, event_time, estimated_time)

        except Exception as e:
            logger.error(f"_handle_allocation_event发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _determine_operation_phase(self, task_type) -> str:
        if not task_type:
            return "作物采收"

        if isinstance(task_type, list):
            if any("田间管理" in str(t) for t in task_type):
                return "田间管理"

            if any(any(kw in str(t) for kw in ["旋耕", "起垄", "播种", "耕整"])
                   for t in task_type):
                return "耕整播种"

            return "其他"

        task_type_lower = task_type.lower() if isinstance(task_type, str) else str(task_type)

        if "田间管理" in task_type:
            return "田间管理"

        if any(keyword in task_type for keyword in ["旋耕", "起垄", "播种", "耕整"]):
            return "耕整播种"

        return "其他"

    def _safe_update_ui_after_allocation(self, field_id, machines, event_time, estimated_time):
        try:
            if not hasattr(self, 'visualization_widget') or not self.visualization_widget:
                logger.error(f"visualization_widget不存在")
                return

            if not hasattr(self, 'info_panel') or not self.info_panel:
                return

            try:
                self.visualization_widget.set_field_status(field_id, '作业中')
            except Exception as e:
                logger.error(f"设置地块状态失败: {e}")

            task_type = None
            if hasattr(self, 'schedule_data') and self.schedule_data:
                if field_id in self.schedule_data.fields:
                    field_info = self.schedule_data.fields[field_id]
                    if field_info.tasks:
                        task_type = field_info.tasks[0]

            operation_phase = self._determine_operation_phase(task_type)

            if operation_phase == "田间管理" and not self.field_management_started:
                self.field_management_started = True
                try:
                    self.visualization_widget.convert_all_seeds_to_seedlings()
                except Exception as e:
                    logger.error(f"转换播种点为小苗失败: {e}")

            completion_time = event_time + estimated_time

            MACHINE_INTERVAL = 0.175

            for index, machine_id in enumerate(machines):
                try:
                    start_pos = self._get_machine_current_position(machine_id)
                    end_pos = self._get_field_position(field_id)

                    if start_pos and end_pos:
                        distance_m = self._calculate_distance(start_pos, end_pos)

                        self._consume_travel_fuel(machine_id, distance_m)

                        if machine_id in self.machine_states:
                            self.machine_states[machine_id]['current_position'] = end_pos

                    if task_type:
                        self.visualization_widget.add_work_effect(field_id, task_type, machine_id=machine_id, operation_phase=operation_phase)

                    time_offset = index * MACHINE_INTERVAL
                    work_start_time = event_time
                    adjusted_start_time = work_start_time + time_offset

                    machine_type = None
                    if hasattr(self, 'schedule_data') and self.schedule_data:
                        if machine_id in self.schedule_data.initial_machines:
                            machine_info = self.schedule_data.initial_machines[machine_id]
                            if hasattr(machine_info, 'machine_type'):
                                machine_type = machine_info.machine_type

                    if not machine_type and hasattr(self.visualization_widget, 'machine_types'):
                        machine_type = self.visualization_widget.machine_types.get(machine_id)

                    if hasattr(self.visualization_widget, 'road_graph') and self.visualization_widget.road_graph:
                        field_entry_manager = None
                        if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                            field_entry_manager = self.field_marking_widget.get_field_entry_manager()

                        if field_entry_manager:
                            if machine_id in self.visualization_widget.machine_items:
                                machine_item = self.visualization_widget.machine_items[machine_id]
                                machine_position = machine_item.pos()
                            else:
                                warehouse = self.field_marking_widget.get_warehouse()
                                machine_position = warehouse.point if warehouse else QPointF(0, 0)

                            start_progress = 0.0
                            if hasattr(self, 'field_states') and field_id in self.field_states:
                                field_state = self.field_states[field_id]
                                start_progress = field_state.get('completed_progress', 0.0)

                            entry_result = field_entry_manager.get_or_compute_entry(
                                field_id, machine_position, self.visualization_widget, start_progress=start_progress
                            )

                            if entry_result:
                                entry_point, road_point, work_start_point, segment_info = entry_result

                                if hasattr(self.visualization_widget, 'draw_field_entry_marker'):
                                    self.visualization_widget.draw_field_entry_marker(field_id, entry_point)

                                start_node_id = field_entry_manager._find_closest_road_node(machine_position)

                                if start_node_id:
                                    from scheduling.road_planning import GraphNode, GraphEdge, ScaleCalculator
                                    road_graph = self.visualization_widget.road_graph
                                    pixels_per_meter = self.field_marking_widget.get_scale_config().get('pixels_per_meter', 1.0)

                                    start_node_pos = road_graph.nodes[start_node_id].position
                                    start_distance = field_entry_manager._distance(machine_position, start_node_pos)

                                    MAX_START_DISTANCE_METERS = 200.0
                                    start_distance_meters = ScaleCalculator.pixel_distance_to_meters(start_distance, pixels_per_meter)
                                    if start_distance_meters > MAX_START_DISTANCE_METERS:
                                        logger.warning(f"起点节点距离过远 ({start_distance_meters:.1f}m)，路径可能不合理")

                                    temp_road_node_id = f"temp_road_point_{field_id}_{id(road_point)}"
                                    temp_road_node = GraphNode(temp_road_node_id, road_point, "temp_road_point")
                                    road_graph.add_node(temp_road_node)

                                    endpoint_node_1, endpoint_node_2 = field_entry_manager.get_segment_endpoint_nodes(
                                        segment_info, road_graph
                                    )

                                    if endpoint_node_1:
                                        point_1 = road_graph.nodes[endpoint_node_1].position
                                        dist = field_entry_manager._distance(road_point, point_1)
                                        meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, pixels_per_meter)
                                        edge_1 = GraphEdge(
                                            temp_road_node_id, endpoint_node_1, meter_dist,
                                            [road_point, point_1]
                                        )
                                        road_graph.add_edge(edge_1)
                                        logger.debug(f"临时节点连接到端点1: {endpoint_node_1}")

                                    if endpoint_node_2:
                                        point_2 = road_graph.nodes[endpoint_node_2].position
                                        dist = field_entry_manager._distance(road_point, point_2)
                                        meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, pixels_per_meter)
                                        edge_2 = GraphEdge(
                                            temp_road_node_id, endpoint_node_2, meter_dist,
                                            [road_point, point_2]
                                        )
                                        road_graph.add_edge(edge_2)
                                        logger.debug(f"临时节点连接到端点2: {endpoint_node_2}")

                                    if not endpoint_node_1 and not endpoint_node_2:
                                        logger.warning(f"无法找到线段端点，使用降级方案")
                                        closest_road_id = field_entry_manager._find_closest_road_node(road_point)
                                        if closest_road_id:
                                            closest_pos = road_graph.nodes[closest_road_id].position
                                            dist = field_entry_manager._distance(road_point, closest_pos)
                                            meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, pixels_per_meter)

                                            MAX_FALLBACK_DISTANCE_METERS = 500.0
                                            if meter_dist > MAX_FALLBACK_DISTANCE_METERS:
                                                logger.error(f"降级连接距离过远 ({meter_dist:.1f}m > {MAX_FALLBACK_DISTANCE_METERS}m)，"
                                                      f"跳过连接以触发快速传送")

                                            else:
                                                edge = GraphEdge(
                                                    temp_road_node_id, closest_road_id, meter_dist,
                                                    [road_point, road_graph.nodes[closest_road_id].position]
                                                )
                                                road_graph.add_edge(edge)
                                                logger.debug(f"临时节点连接到最近节点: {closest_road_id} (距离 {meter_dist:.1f}m)")
                                        else:
                                            logger.error(f"降级方案失败：无法找到任何可连接的道路节点")

                                    path_planner = self.field_marking_widget.get_path_planner()
                                    path_to_road_point = path_planner.find_shortest_path(start_node_id, temp_road_node_id)

                                    road_graph.remove_node(temp_road_node_id)

                                    if path_to_road_point:
                                        field_work_path_qpoints = self.visualization_widget.generate_field_work_path(field_id, work_width=10.0)

                                        if field_work_path_qpoints and len(field_work_path_qpoints) > 0:
                                            full_path_points = path_to_road_point['path_points'].copy()
                                            full_path_points.append(entry_point)

                                            for qpoint in field_work_path_qpoints:
                                                full_path_points.append([qpoint.x(), qpoint.y()])

                                            extra_dist_px = field_entry_manager._distance(road_point, entry_point)
                                            extra_dist_m = ScaleCalculator.pixel_distance_to_meters(extra_dist_px, pixels_per_meter)

                                            field_work_dist_px = 0.0
                                            for i in range(len(field_work_path_qpoints) - 1):
                                                p1 = field_work_path_qpoints[i]
                                                p2 = field_work_path_qpoints[i + 1]
                                                field_work_dist_px += field_entry_manager._distance(p1, p2)
                                            field_work_dist_m = ScaleCalculator.pixel_distance_to_meters(field_work_dist_px, pixels_per_meter)

                                            total_distance_m = path_to_road_point['distance'] + extra_dist_m + field_work_dist_m

                                            logger.debug(f"完整路径距离: {total_distance_m:.1f}米")
                                            logger.debug(f"  - 道路路径: {path_to_road_point['distance']:.1f}m ({len(path_to_road_point['path_points'])}个点)")
                                            logger.debug(f"  - 到入口点: {extra_dist_m:.1f}m")
                                            logger.debug(f"  - 地块内作业: {field_work_dist_m:.1f}m ({len(field_work_path_qpoints)}个点)")
                                            logger.debug(f"  - 总路径点数: {len(full_path_points)}个")

                                            if machine_id in self.machine_states:
                                                self.machine_states[machine_id]['complete_path'] = {
                                                    'path_points': full_path_points,
                                                    'distance': total_distance_m,
                                                    'road_points_count': len(path_to_road_point['path_points']) + 1,
                                                    'field_points_count': len(field_work_path_qpoints),
                                                    'road_segment_count': len(path_to_road_point['path_points']),
                                                    'work_segment_count': len(field_work_path_qpoints)
                                                }
                                        else:
                                            logger.warning(f"无法生成地块{field_id}的作业路径，仅使用道路路径")
                                            full_path_points = path_to_road_point['path_points'].copy()
                                            full_path_points.append(entry_point)

                                            extra_dist_px = field_entry_manager._distance(road_point, entry_point)
                                            extra_dist_m = ScaleCalculator.pixel_distance_to_meters(extra_dist_px, pixels_per_meter)
                                            total_distance_m = path_to_road_point['distance'] + extra_dist_m

                                        def on_complete_path_animation_completed(mid=machine_id, fid=field_id, dur_hours=estimated_time, start_time=adjusted_start_time, tt=task_type):
                                            logger.debug(f"农机 {mid} 完成地块 {fid} 的完整路径动画")
                                            self._on_work_animation_completed(mid, fid)

                                        self.visualization_widget.start_road_travel_animation(
                                            machine_id,
                                            travel_start_time=adjusted_start_time,
                                            machine_type=machine_type,
                                            custom_path_points=full_path_points,
                                            custom_distance_meters=total_distance_m,
                                            on_completed=on_complete_path_animation_completed
                                        )
                                    else:
                                        logger.error(f"无法计算到地块 {field_id} 入口的路径")
                                        logger.debug(f"  - 起点节点: {start_node_id}")
                                        logger.debug(f"  - 目标节点: {temp_road_node_id} (临时，已清理)")
                                        logger.debug(f"  - 可能原因:")
                                        logger.debug(f"    1. 临时节点未成功连接到道路图")
                                        logger.debug(f"    2. 道路图存在断点或孤立区域")
                                        logger.debug(f"    3. 起点节点与临时节点不在同一连通分量中")

                                        if start_node_id in road_graph.nodes:
                                            start_neighbors = road_graph.get_neighbors(start_node_id)
                                            logger.debug(f"  - 起点节点邻居数: {len(start_neighbors)}")

                                        logger.debug(f"使用快速传送替代路径规划")

                                        move_duration = 1500
                                        self.visualization_widget.move_machine_to_field(machine_id, field_id, index, len(machines), move_duration)
                                        QTimer.singleShot(move_duration + 100, lambda mid=machine_id, fid=field_id, dur_hours=estimated_time, start_time=adjusted_start_time, tt=task_type:
                                                         self._start_work_animation_phase(mid, fid, dur_hours, start_time, tt))
                                else:
                                    logger.warning(f"无法找到起点道路节点，使用快速传送")

                                    move_duration = 1500
                                    self.visualization_widget.move_machine_to_field(machine_id, field_id, index, len(machines), move_duration)
                                    QTimer.singleShot(move_duration + 100, lambda mid=machine_id, fid=field_id, dur_hours=estimated_time, start_time=adjusted_start_time, tt=task_type:
                                                     self._start_work_animation_phase(mid, fid, dur_hours, start_time, tt))
                            else:
                                logger.warning(f"无法计算地块 {field_id} 的入口点，使用快速传送")

                                move_duration = 1500
                                self.visualization_widget.move_machine_to_field(machine_id, field_id, index, len(machines), move_duration)
                                QTimer.singleShot(move_duration + 100, lambda mid=machine_id, fid=field_id, dur_hours=estimated_time, start_time=adjusted_start_time, tt=task_type:
                                                 self._start_work_animation_phase(mid, fid, dur_hours, start_time, tt))
                        else:
                            logger.warning(f"FieldEntryManager 未初始化，使用快速传送")

                            move_duration = 1500
                            self.visualization_widget.move_machine_to_field(machine_id, field_id, index, len(machines), move_duration)
                            QTimer.singleShot(move_duration + 100, lambda mid=machine_id, fid=field_id, dur_hours=estimated_time, start_time=adjusted_start_time, tt=task_type:
                                             self._start_work_animation_phase(mid, fid, dur_hours, start_time, tt))
                    else:
                        move_duration = 1500
                        self.visualization_widget.move_machine_to_field(machine_id, field_id, index, len(machines), move_duration)

                        QTimer.singleShot(move_duration + 100, lambda mid=machine_id, fid=field_id, dur_hours=estimated_time, start_time=adjusted_start_time, tt=task_type:
                                         self._start_work_animation_phase(mid, fid, dur_hours, start_time, tt))

                except Exception as e:
                    logger.error(f"移动农机具{machine_id}到地块{field_id}失败: {e}")
                    import traceback
                    traceback.print_exc()

                if machine_id in self.machine_states and isinstance(self.machine_states[machine_id], dict):
                    try:
                        self.machine_states[machine_id]['status'] = '作业中'
                        self.machine_states[machine_id]['field_id'] = field_id
                        self.machine_states[machine_id]['current_task'] = self._format_current_task(task_type, field_id) if task_type else f'地块{field_id}作业'
                        self.machine_states[machine_id]['estimated_completion_time'] = completion_time
                        self.machine_states[machine_id]['remaining_time'] = estimated_time
                        self.machine_states[machine_id]['duration'] = estimated_time
                        if task_type:
                            self.machine_states[machine_id]['task_type'] = task_type

                        if hasattr(self, 'plot_completion_status') and field_id in self.plot_completion_status:
                            task_name_to_type = {
                                'tillage': 'tillage',
                                'fertilization': 'fertilization',
                                'sowing': 'sowing',
                                'pest_control': 'pest_control'
                            }

                            actual_task_type = task_name_to_type.get(task_type, task_type)

                            status = self.plot_completion_status[field_id]
                            if 'tasks' in status and actual_task_type in status['tasks']:
                                task_status = status['tasks'][actual_task_type]
                                task_status['in_progress'] = True
                                task_status['paused'] = False
                                logger.debug(f"  [状态更新] 地块{field_id}的{actual_task_type}任务开始作业，in_progress=True, paused=False")
                    except Exception as e:
                        logger.error(f"更新农机具{machine_id}状态失败: {e}")

            QTimer.singleShot(0, lambda: self.info_panel.update_field_status(self.field_states.copy()))

            if self.dispatch_active:
                QTimer.singleShot(0, lambda: self.info_panel.update_machine_status(self.machine_states.copy()))

            try:
                machines_str = ', '.join(str(m) for m in machines)
                self.info_panel.append_log(
                    f"[{event_time:.2f}h] 地块{field_id}分配成功: {machines_str}, "
                    f"预计{estimated_time:.2f}小时"
                )
            except Exception as e:
                logger.error(f"添加分配日志失败: {e}")

        except Exception as e:
            logger.error(f"_safe_update_ui_after_allocation发生错误: {e}")

    def _calculate_work_animation_duration(self, work_time_hours: float) -> int:
        speed_multiplier = 60
        if hasattr(self, 'animation_controller') and self.animation_controller:
            speed_multiplier = self.animation_controller.speed_multiplier

        animation_duration_hours = work_time_hours / speed_multiplier
        animation_duration_ms = int(animation_duration_hours * 60 * 60 * 1000)

        min_duration = 5000
        max_duration = 600000

        animation_duration_ms = max(min_duration, min(animation_duration_ms, max_duration))

        return animation_duration_ms

    def _start_work_animation_phase(self, machine_id: str, field_id: int,
                                   work_duration_hours: float, work_start_time: float,
                                   task_type: str):

        try:
            pass

            start_progress = 0.0
            field_state = None

            if hasattr(self, 'field_states') and field_id in self.field_states:
                field_state = self.field_states[field_id]
                start_progress = field_state.get('completed_progress', 0.0)

                if field_state.get('paused') and field_state.get('paused_machine_id') == machine_id:
                    field_state['paused'] = False
                    field_state['paused_machine_id'] = None
                    logger.debug(f"农机{machine_id}从进度{start_progress:.2%}处恢复地块{field_id}的作业")

                field_state['task_type'] = task_type

            if hasattr(self.visualization_widget, 'machine_items') and machine_id in self.visualization_widget.machine_items:
                machine_item = self.visualization_widget.machine_items[machine_id]
                machine_item.clear_trail()

            if hasattr(self.visualization_widget, 'trail_items') and machine_id in self.visualization_widget.trail_items:
                trail_item = self.visualization_widget.trail_items[machine_id]
                trail_item.update_trail([])

            remaining_duration = work_duration_hours * (1.0 - start_progress)

            self.visualization_widget.start_field_work_animation(
                machine_id=machine_id,
                field_id=field_id,
                work_duration_hours=remaining_duration,
                work_start_time=work_start_time,
                task_type=task_type,
                start_progress=start_progress,
                on_completed=lambda: self._on_work_animation_completed(machine_id, field_id)
            )

            self.sync_field_machine_states()

        except Exception as e:
            logger.error(f"启动工作动画失败: {e}")
            import traceback
            traceback.print_exc()

    def _on_work_animation_completed(self, machine_id: str, field_id: int):
        if machine_id in self.machine_states and hasattr(self, 'plot_completion_status'):
            current_task = self.machine_states[machine_id].get('current_task', '')
            machine_type = self.machine_states[machine_id].get('type', '')

            if current_task and field_id in self.plot_completion_status:
                task_name_to_type = {
                    '旋耕起垄': 'tillage',
                    '施肥': 'fertilization',
                    '播种': 'sowing',
                    '植保': 'pest_control'
                }

                task_type_to_cn_name = {
                    'tillage': '旋耕起垄',
                    'fertilization': '施肥',
                    'sowing': '播种',
                    'pest_control': '植保'
                }

                from scheduling.tillage_algorithm import get_all_task_types_for_machine_type

                all_task_types = get_all_task_types_for_machine_type(machine_type)
                is_composite = len(all_task_types) > 1

                if is_composite:
                    for task_type in all_task_types:
                        if task_type in task_name_to_type.values() and field_id in self.plot_completion_status:
                            status = self.plot_completion_status[field_id]
                            if 'tasks' in status and task_type in status['tasks']:
                                task_status = status['tasks'][task_type]

                                if not task_status.get('completed', False):
                                    total_area = task_status.get('total_area', 0.0)
                                    remaining_area_before = task_status.get('remaining_area', total_area)
                                    completed_area_before = task_status.get('completed_area', 0.0)

                                    area_completed_this_time = remaining_area_before

                                    task_status['completed_area'] = completed_area_before + area_completed_this_time
                                    task_status['remaining_area'] = 0.0

                                    current_time = 0.0
                                    if hasattr(self, 'animation_controller') and hasattr(self.animation_controller, 'current_time'):
                                        current_time = self.animation_controller.current_time

                                    task_status['completed'] = True
                                    task_status['in_progress'] = False
                                    task_status['process_started'] = False
                                    task_status['assigned'] = False
                                    task_status['end_time'] = current_time
                                    task_status['machine_materials'] = None

                                    cn_name = task_type_to_cn_name.get(task_type, task_type)
                                    logger.debug(f"[状态更新] 地块{field_id}的{cn_name}任务标记为已完成")
                                    logger.debug(f"[状态更新] 地块{field_id}的{task_type}任务状态: completed=True, in_progress=False, process_started=False")

                                    log_msg = f"[面积更新] 地块{field_id}的{cn_name}任务: " \
                                             f"已完成面积 {completed_area_before:.2f}亩 → {task_status['completed_area']:.2f}亩, " \
                                             f"剩余面积 {remaining_area_before:.2f}亩 → {task_status['remaining_area']:.2f}亩"
                                    logger.debug("%s", log_msg)
                                    self.info_panel.append_log(log_msg)
                else:
                    task_type = None
                    for task_name, ttype in task_name_to_type.items():
                        if task_name in current_task:
                            task_type = ttype
                            break

                    if task_type:
                        status = self.plot_completion_status[field_id]
                        if 'tasks' in status and task_type in status['tasks']:
                            task_status = status['tasks'][task_type]

                            if not task_status.get('completed', False):
                                total_area = task_status.get('total_area', 0.0)
                                remaining_area_before = task_status.get('remaining_area', total_area)
                                completed_area_before = task_status.get('completed_area', 0.0)

                                area_completed_this_time = remaining_area_before

                                task_status['completed_area'] = completed_area_before + area_completed_this_time
                                task_status['remaining_area'] = 0.0

                                current_time = 0.0
                                if hasattr(self, 'animation_controller') and hasattr(self.animation_controller, 'current_time'):
                                    current_time = self.animation_controller.current_time

                                task_status['completed'] = True
                                task_status['in_progress'] = False
                                task_status['process_started'] = False
                                task_status['assigned'] = False
                                task_status['end_time'] = current_time
                                task_status['machine_materials'] = None

                                logger.debug(f"[状态更新] 地块{field_id}的{current_task}任务标记为已完成")
                                logger.debug(f"[状态更新] 地块{field_id}的{task_type}任务状态: completed=True, in_progress=False, process_started=False")

                                cn_name = task_type_to_cn_name.get(task_type, task_type)
                                log_msg = f"[面积更新] 地块{field_id}的{cn_name}任务: " \
                                         f"已完成面积 {completed_area_before:.2f}亩 → {task_status['completed_area']:.2f}亩, " \
                                         f"剩余面积 {remaining_area_before:.2f}亩 → {task_status['remaining_area']:.2f}亩"
                                logger.debug("%s", log_msg)
                                self.info_panel.append_log(log_msg)

        if hasattr(self, 'plot_completion_status') and field_id in self.plot_completion_status:
            status = self.plot_completion_status[field_id]

            all_completed = True
            if 'tasks' in status:
                for task_name, task_info in status['tasks'].items():
                    if task_info.get('required', False) and not task_info.get('completed', False):
                        all_completed = False
                        break

            if all_completed:
                if hasattr(self, 'allocated_plots'):
                    self.allocated_plots.discard(field_id)
                    logger.debug(f"[状态更新] 地块{field_id}从 allocated_plots 移除（已完成）")

                if hasattr(self, 'waiting_to_start_plots'):
                    self.waiting_to_start_plots.discard(field_id)
                    logger.debug(f"[状态更新] 地块{field_id}从 waiting_to_start_plots 移除（已完成）")

                if hasattr(self, 'completed_plots'):
                    self.completed_plots.add(field_id)
                    logger.debug(f"[状态更新] 地块{field_id}加入 completed_plots")

                if field_id in self.field_states:
                    self.field_states[field_id]['status'] = '已完成'
                    self.field_states[field_id]['progress'] = 100.0

                    self.field_states[field_id]['machines'] = []
                    logger.debug(f"[状态更新] 地块{field_id}完全完成，清空machines字段")

        if machine_id in self.machine_states:
            try:
                work_duration = 0.0
                if 'start_time' in self.machine_states[machine_id]:
                    start_time = self.machine_states[machine_id].get('start_time', 0.0)

                    current_time = 0.0
                    if hasattr(self, 'animation_controller') and hasattr(self.animation_controller, 'current_time'):
                        current_time = self.animation_controller.current_time

                    work_duration = current_time - start_time

                current_oil = self.machine_states[machine_id].get('oil_left', 0.0)

                log_msg = f"[INFO] 农机{machine_id}完成地块{field_id}作业，作业时长={work_duration:.2f}h，剩余油量={current_oil:.1f}L"
                logger.debug("%s", log_msg)
                self.info_panel.append_log(log_msg)

            except Exception as e:
                logger.error(f"输出农机{machine_id}作业完成信息时发生错误: {e}")

        if machine_id in self.machine_states:
            old_status = self.machine_states[machine_id].get('status', '')

            if hasattr(self.visualization_widget, 'machine_items') and machine_id in self.visualization_widget.machine_items:
                machine_item = self.visualization_widget.machine_items[machine_id]

                current_pos = machine_item.pos()

                final_position = (current_pos.x(), current_pos.y())

                if not hasattr(self, 'machine_realtime_positions'):
                    self.machine_realtime_positions = {}
                self.machine_realtime_positions[machine_id] = final_position
            else:
                logger.warning(f"无法获取农机{machine_id}的位置，visualization_widget或machine_items不存在")

            self.machine_states[machine_id]['status'] = '空闲'
            self.machine_states[machine_id]['field_id'] = None
            self.machine_states[machine_id]['current_task'] = '无'
            self.machine_states[machine_id]['estimated_completion_time'] = None
            self.machine_states[machine_id]['remaining_time'] = 0.0

            logger.debug(f"农机 {machine_id} 状态: {old_status} -> 空闲 (地块{field_id}作业完成)")

            if field_id in self.field_states:
                machines = self.field_states[field_id].get('machines', [])
                if machine_id in machines:
                    machines.remove(machine_id)
                    self.field_states[field_id]['machines'] = machines
                    logger.debug(f"[状态更新] 农机{machine_id}从地块{field_id}的machines中移除, 剩余农机={machines}")

            self.sync_field_machine_states()

        try:
            if self.realtime_mode:
                pre_scanned_waiting_plots = set()

                if hasattr(self, 'allocated_plots') and hasattr(self, 'plot_completion_status'):
                    for plot_idx in list(self.allocated_plots):
                        if plot_idx in self.plot_completion_status and 'tasks' in self.plot_completion_status[plot_idx]:
                            missing_tasks = self.get_missing_task_types(plot_idx)
                            if missing_tasks:
                                pre_scanned_waiting_plots.add(plot_idx)
                                task_names_cn = {
                                    'tillage': '旋耕起垄',
                                    'fertilization': '施肥',
                                    'sowing': '播种'
                                }
                                missing_names_cn = [task_names_cn.get(t, t) for t in missing_tasks]

                idle_machines = self.count_idle_machines()
                waiting_plots = self.get_waiting_plots()

                if pre_scanned_waiting_plots:
                    for plot_idx in pre_scanned_waiting_plots:
                        if plot_idx not in waiting_plots:
                            waiting_plots.append(plot_idx)

                logger.debug(f"\n{'='*60}")
                logger.debug(f"[重新分配检查] 农机{machine_id}完成地块{field_id}作业")
                logger.debug(f"  当前状态：{idle_machines}台空闲农机，{len(waiting_plots)}个等待地块")
                logger.debug(f"  等待地块列表：{sorted(waiting_plots) if waiting_plots else '无'}")

                if self._finalize_realtime_dispatch_if_complete(
                    waiting_plots=waiting_plots,
                    reason=f"农机{machine_id}完成地块{field_id}作业"
                ):
                    logger.debug(f"{'='*60}\n")
                    return

                if idle_machines > 0 and waiting_plots:
                    current_time = 0.0
                    if hasattr(self, 'animation_controller') and hasattr(self.animation_controller, 'current_time'):
                        current_time = self.animation_controller.current_time

                    logger.debug(f"  当前回放时间：{current_time:.2f}小时")

                    idle_machine_list = [k for k, v in self.machine_states.items() if v.get('status') == '空闲']
                    if idle_machine_list:
                        logger.debug(f"  空闲农机详情：")
                        for mid in idle_machine_list:
                            machine_info = self.machine_states.get(mid, {})
                            machine_name = machine_info.get('name', mid)
                            logger.debug(f"    - {machine_name} (ID: {mid})")

                    logger.debug(f"\n[INFO] ✅ 满足重新分配条件，即将触发...")
                    logger.debug(f"触发原因：农机作业完成自动触发")
                    logger.debug(f"后续流程：")
                    logger.debug(f"  1. 调用ALNS算法重新计算最优分配方案")
                    logger.debug(f"  2. 规划农机从当前位置到新地块的路径")
                    logger.debug(f"  3. 显示路径规划可视化（虚线）")
                    logger.debug(f"  4. 启动农机移动和作业动画")
                    logger.debug(f"{'='*60}\n")

                    from PyQt5.QtCore import QTimer

                    self.trigger_reallocation(reason="农机作业完成自动触发")
                else:
                    if idle_machines == 0:
                        logger.debug(f"❌ 不满足重新分配条件：没有空闲农机")

                        logger.debug(f"❌ 不满足重新分配条件：没有空闲农机")
                    elif not waiting_plots:
                        logger.debug(f"❌ 不满足重新分配条件：没有等待分配的地块")
                    logger.debug(f"{'='*60}\n")
        except Exception as e:
            logger.error(f"自动触发重新分配失败: {e}")
            import traceback
            traceback.print_exc()

    def _handle_field_completed_event(self, event_time: float, event_data: dict):
        try:
            field_id = event_data.get('field_id')

            if field_id is None:
                logger.error(f"地块完成事件缺少field_id: {event_data}")
                return

            if field_id not in self.field_states:
                logger.error(f"地块{field_id}不在field_states中，跳过更新")
                return

            if not isinstance(self.field_states[field_id], dict):
                logger.error(f"field_states[{field_id}]不是字典类型")
                return

            try:
                self.field_states[field_id]['status'] = '已完成'
                self.field_states[field_id]['progress'] = 1.0
            except Exception as e:
                logger.error(f"更新地块{field_id}完成状态失败: {e}")
                return

            self._safe_update_ui_after_field_completion(field_id)

        except Exception as e:
            logger.error(f"_handle_field_completed_event发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _safe_update_ui_after_field_completion(self, field_id):
        try:
            if not hasattr(self, 'visualization_widget') or not self.visualization_widget:
                return

            if not hasattr(self, 'info_panel') or not self.info_panel:
                return

            try:
                self.visualization_widget.set_field_status(field_id, '已完成')
                self.visualization_widget.set_field_progress(field_id, 1.0)
            except Exception as e:
                logger.error(f"更新地块{field_id}完成可视化失败: {e}")

            if field_id in self.field_states and isinstance(self.field_states[field_id], dict):
                machines = self.field_states[field_id].get('machines', [])
                if isinstance(machines, list):
                    for machine_id in machines:
                        if machine_id in self.machine_states and isinstance(self.machine_states[machine_id], dict):
                            try:
                                try:
                                    field_entry_manager = None
                                    if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                                        field_entry_manager = self.field_marking_widget.get_field_entry_manager()

                                    if field_entry_manager:
                                        if machine_id in self.visualization_widget.machine_items:
                                            machine_item = self.visualization_widget.machine_items[machine_id]
                                            machine_position = machine_item.pos()

                                            exit_point = field_entry_manager.get_or_compute_exit(field_id, machine_position)

                                            if exit_point:
                                                if hasattr(self.visualization_widget, 'draw_field_exit_marker'):
                                                    self.visualization_widget.draw_field_exit_marker(field_id, exit_point)
                                                    logger.debug(f"地块 {field_id} 边界出口点: ({exit_point.x():.1f}, {exit_point.y():.1f})")
                                except Exception as e:
                                    logger.error(f"显示地块{field_id}出口点失败: {e}")

                                next_allocation = self._find_next_allocation_for_machine(machine_id)

                                if next_allocation:
                                    logger.debug(f"农机 {machine_id} 完成地块 {field_id}，即将前往下一地块")

                                    self.machine_states[machine_id]['field_id'] = None
                                    self.machine_states[machine_id]['estimated_completion_time'] = None
                                    self.machine_states[machine_id]['remaining_time'] = 0.0
                                else:
                                    logger.debug(f"农机 {machine_id} 完成所有任务，返回机库")

                                    self._return_to_warehouse(machine_id)

                            except Exception as e:
                                logger.error(f"处理农机{machine_id}完成后逻辑失败: {e}")

            QTimer.singleShot(0, lambda: self.info_panel.update_field_status(self.field_states.copy()))

            if self.dispatch_active:
                QTimer.singleShot(0, lambda: self.info_panel.update_machine_status(self.machine_states.copy()))

            try:
                self.info_panel.append_log(f"地块{field_id}作业完成")
            except Exception as e:
                logger.error(f"添加地块{field_id}完成日志失败: {e}")

        except Exception as e:
            logger.error(f"_safe_update_ui_after_field_completion发生错误: {e}")

    def _find_next_allocation_for_machine(self, machine_id: str) -> Optional[Dict]:
        if not hasattr(self, 'animation_controller') or not self.animation_controller:
            return None

        current_time = self.animation_controller.current_time

        for event in self.animation_controller.events:
            event_time, event_type, event_data = event

            if event_time <= current_time:
                continue

            if event_type == 'allocation':
                machines = event_data.get('machines', [])
                if machine_id in machines:
                    return {
                        'time': event_time,
                        'field_id': event_data.get('field_id'),
                        'machines': machines,
                        'estimated_time': event_data.get('estimated_time', 0.0)
                    }

        return None

    def _transition_to_next_field(self, machine_id: str, next_allocation: Dict):
        allocation = next_allocation['allocation']
        next_field_id = allocation.get('field_id')
        next_event_time = next_allocation['time']

        self.machine_states[machine_id]['status'] = '前往下一地块'
        self.machine_states[machine_id]['target_field'] = next_field_id

        index = 0
        machines = [allocation]

        self._safe_update_ui_after_allocation(
            machines,
            index,
            next_field_id,
            next_event_time,
            allocation.get('task_type', '未知'),
            allocation.get('estimated_time', 0)
        )

        logger.debug(f"农机 {machine_id} 从当前地块直接前往地块 {next_field_id}")

    def _return_to_warehouse(self, machine_id: str):
        field_id = self.machine_states[machine_id].get('field_id')

        if field_id and hasattr(self, 'field_marking_widget') and self.field_marking_widget:
            field_entry_manager = self.field_marking_widget.get_field_entry_manager()

            if field_entry_manager and hasattr(self.visualization_widget, 'road_graph') and self.visualization_widget.road_graph:
                if machine_id in self.visualization_widget.machine_items:
                    machine_item = self.visualization_widget.machine_items[machine_id]
                    machine_position = machine_item.pos()

                    exit_point = field_entry_manager.get_or_compute_exit(field_id, machine_position)

                    if exit_point:
                        warehouse = self.field_marking_widget.get_warehouse()
                        if warehouse:
                            temp_exit_node_id = f"temp_field_{field_id}_exit_{id(exit_point)}"
                            from scheduling.road_planning import GraphNode, GraphEdge, ScaleCalculator

                            road_graph = self.visualization_widget.road_graph
                            temp_node = GraphNode(temp_exit_node_id, exit_point, "temp_exit")
                            road_graph.add_node(temp_node)

                            closest_road_id = field_entry_manager._find_closest_road_node(exit_point)
                            if closest_road_id:
                                dist = field_entry_manager._distance(exit_point, road_graph.nodes[closest_road_id].position)
                                pixels_per_meter = self.field_marking_widget.get_scale_config().get('pixels_per_meter', 1.0)
                                meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, pixels_per_meter)
                                edge = GraphEdge(
                                    temp_exit_node_id, closest_road_id, meter_dist,
                                    [exit_point, road_graph.nodes[closest_road_id].position]
                                )
                                road_graph.add_edge(edge)

                            path_planner = self.field_marking_widget.get_path_planner()
                            path_info = path_planner.find_shortest_path(temp_exit_node_id, "warehouse")

                            road_graph.remove_node(temp_exit_node_id)

                            if path_info:
                                machine_type = None
                                if hasattr(self, 'schedule_data') and self.schedule_data:
                                    if machine_id in self.schedule_data.initial_machines:
                                        machine_info = self.schedule_data.initial_machines[machine_id]
                                        if hasattr(machine_info, 'machine_type'):
                                            machine_type = machine_info.machine_type

                                if not machine_type and hasattr(self.visualization_widget, 'machine_types'):
                                    machine_type = self.visualization_widget.machine_types.get(machine_id)

                                def on_return_completed(mid=machine_id):
                                    if mid in self.machine_states:
                                        self.machine_states[mid]['status'] = '空闲'
                                        self.machine_states[mid]['field_id'] = None
                                        self.machine_states[mid]['current_task'] = '无'
                                        self.machine_states[mid]['estimated_completion_time'] = None
                                        self.machine_states[mid]['remaining_time'] = 0.0
                                        self.machine_states[mid]['duration'] = None
                                        self.machine_states[mid]['start_time'] = None

                                        if hasattr(self, 'visualization_widget') and self.visualization_widget:
                                            self.visualization_widget.set_machine_status(mid, '空闲')

                                        if self.dispatch_active:
                                            self.info_panel.update_machine_status(self.machine_states)

                                        self.info_panel.append_log(f"[INFO] 农机具{mid}已返回仓库，状态变为空闲")

                                logger.debug(f"农机 {machine_id} 从地块 {field_id} 返回仓库")

                                current_time = self.animation_controller.get_current_time() if self.animation_controller else 0.0
                                self.visualization_widget.start_road_travel_animation(
                                    machine_id,
                                    travel_start_time=current_time,
                                    machine_type=machine_type,
                                    custom_path_points=path_info['path_points'],
                                    custom_distance_meters=path_info['distance'],
                                    on_completed=on_return_completed
                                )
                                return

        logger.debug(f"农机 {machine_id} 直接设置为空闲（无返回动画）")
        self.machine_states[machine_id]['status'] = '空闲'
        self.machine_states[machine_id]['field_id'] = None
        self.machine_states[machine_id]['current_task'] = '无'
        self.machine_states[machine_id]['estimated_completion_time'] = None
        self.machine_states[machine_id]['remaining_time'] = 0.0
        self.machine_states[machine_id]['duration'] = None
        self.machine_states[machine_id]['start_time'] = None

        if hasattr(self, 'visualization_widget') and self.visualization_widget:
            try:
                self.visualization_widget.set_machine_status(machine_id, '空闲')
            except Exception as e:
                logger.error(f"更新农机具{machine_id}可视化状态失败: {e}")

        if self.dispatch_active:
            self.info_panel.update_machine_status(self.machine_states)

        self.info_panel.append_log(f"[INFO] 农机具{machine_id}任务完成，状态变为空闲")

    def on_machine_task_completed(self, machine_id: str, task_data: Optional[Dict[str, Any]] = None):
        try:
            if machine_id not in self.machine_states:
                logger.error(f"农机具{machine_id}不在machine_states中")
                return

            logger.debug(f"农机 {machine_id} 完成任务")

            current_field = self.machine_states[machine_id].get('current_field')
            current_task = self.machine_states[machine_id].get('current_task')

            if current_field and current_task and hasattr(self, 'plot_completion_status'):
                machine_type = self.machine_states[machine_id].get('type', '')

                from scheduling.tillage_algorithm import get_all_task_types_for_machine_type
                all_task_types = get_all_task_types_for_machine_type(machine_type)
                is_composite = len(all_task_types) > 1

                if current_field in self.plot_completion_status:
                    status = self.plot_completion_status[current_field]

                    if 'tasks' in status:
                        updated_tasks = []
                        for task_type in all_task_types:
                            if task_type in status['tasks']:
                                task_status = status['tasks'][task_type]

                                if not task_status.get('completed', False):
                                    task_status['completed'] = True
                                    task_status['in_progress'] = False
                                    task_status['process_started'] = False
                                    task_status['assigned'] = False
                                    task_status['end_time'] = getattr(self.animation_controller, 'current_time', 0.0)
                                    task_status['machine_materials'] = None
                                    updated_tasks.append(task_type)

                                    logger.debug(f"[状态更新] 地块{current_field}的{task_type}任务标记为已完成")

                        if updated_tasks:
                            logger.debug(f"[状态更新] 地块{current_field}已完成任务: {updated_tasks}")
                    else:
                        logger.warning(f"地块{current_field}的plot_completion_status中没有tasks字段")

            self.machine_states[machine_id]['status'] = '空闲'
            self.machine_states[machine_id]['current_task'] = '无'

            if self._check_and_trigger_refuel(machine_id):
                return

            if self.realtime_mode:
                waiting_plots = self.get_waiting_plots()
                if waiting_plots:
                    logger.debug(f"检测到 {len(waiting_plots)} 个等待地块，触发重新分配")
                    self.trigger_reallocation(f"农机{machine_id}任务完成")
                else:
                    logger.debug(f"无等待地块，农机{machine_id}返回仓库")
                    self._return_to_warehouse(machine_id)
            else:
                next_allocation = self._find_next_allocation_for_machine(machine_id)

                if next_allocation:
                    logger.debug(f"农机 {machine_id} 有下一个任务，直接前往下一个地块")
                    self._transition_to_next_field(machine_id, next_allocation)
                else:
                    logger.debug(f"农机 {machine_id} 无下一个任务，返回仓库")
                    self._return_to_warehouse(machine_id)

            self._check_all_tasks_completed()

        except Exception as e:
            logger.error(f"on_machine_task_completed发生错误: {e}")
            import traceback
            traceback.print_exc()

    def on_machine_task_completed(self, machine_id: str, task_data: Optional[Dict[str, Any]] = None):
        try:
            if machine_id not in self.machine_states:
                logger.error(f"农机{machine_id}不在machine_states中")
                return

            completion_context = self._resolve_machine_task_context(machine_id, event_data=task_data)
            if self._is_task_completion_processed(machine_id, completion_context):
                self._clear_pending_task_completion(machine_id)
                return
            if not self._is_task_completion_confirmed(machine_id, completion_context):
                warning_msg = (
                    f"[WARNING] 忽略农机{machine_id}的完成判定："
                    f"任务未达到100%或任务上下文不完整，context={completion_context}"
                )
                logger.debug("%s", warning_msg)
                if hasattr(self, 'info_panel'):
                    self.info_panel.append_log(warning_msg)
                return

            logger.debug(f"农机 {machine_id} 完成任务")

            current_time = getattr(self.animation_controller, 'current_time', 0.0)
            updated_tasks = self._mark_task_context_completed(
                machine_id,
                completion_context,
                end_time=current_time
            )
            if updated_tasks:
                logger.debug(f"[状态更新] 地块{completion_context.get('field_id')}已完成任务: {updated_tasks}")

            self._clear_pending_task_completion(machine_id)
            self._mark_task_completion_processed(machine_id, completion_context)
            self.machine_states[machine_id]['status'] = '空闲'
            self._clear_machine_task_runtime_state(machine_id, clear_refuel_context=True)

            if self._check_and_trigger_refuel(machine_id):
                return

            if self.realtime_mode:
                waiting_plots = self.get_waiting_plots()
                if waiting_plots:
                    logger.debug(f"检测到 {len(waiting_plots)} 个等待地块，触发重新分配")
                    self.trigger_reallocation(f"农机{machine_id}任务完成")
                else:
                    logger.debug(f"无等待地块，农机{machine_id}返回仓库")
                    self._return_to_warehouse(machine_id)
            else:
                next_allocation = self._find_next_allocation_for_machine(machine_id)
                if next_allocation:
                    logger.debug(f"农机 {machine_id} 有下一个任务，直接前往下一地块")
                    self._transition_to_next_field(machine_id, next_allocation)
                else:
                    logger.debug(f"农机 {machine_id} 无下一个任务，返回仓库")
                    self._return_to_warehouse(machine_id)

            self._check_all_tasks_completed()

        except Exception as e:
            logger.error(f"on_machine_task_completed发生错误: {e}")
            import traceback
            traceback.print_exc()

    def on_machine_returned_to_warehouse(self, machine_id: str):
        try:
            if machine_id not in self.machine_states:
                logger.warning(f"农机 {machine_id} 不在 machine_states 中")
                return

            self.machine_states[machine_id]['status'] = '空闲'
            self.machine_states[machine_id]['current_task'] = '无'

            if self.dispatch_active:
                self.info_panel.update_machine_status(self.machine_states)

            logger.debug(f"农机 {machine_id} 已返回机库，状态更新为空闲")

        except Exception as e:
            logger.error(f"on_machine_returned_to_warehouse发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _check_all_tasks_completed(self):
        try:
            if getattr(self, '_dispatch_completion_handled', False):
                return

            if not self.dispatch_active:
                return

            all_idle = True
            for machine_id, state in self.machine_states.items():
                status = state.get('status', '空闲')
                if status not in ['空闲', '待命']:
                    all_idle = False
                    break

            if not all_idle:
                return

            has_pending_tasks = False

            if hasattr(self, 'plot_completion_status') and self.plot_completion_status:
                for plot_id, status in self.plot_completion_status.items():
                    if 'tasks' in status:
                        for task_type, task_status in status['tasks'].items():
                            if not task_status.get('completed', False):
                                has_pending_tasks = True
                                break
                    if has_pending_tasks:
                        break

            elif hasattr(self, 'schedule_data') and self.schedule_data:
                if hasattr(self, 'animation_controller') and self.animation_controller:
                    current_time = self.animation_controller.current_time
                    for event_time, event_type, event_data in self.animation_controller.events:
                        if event_type == 'allocation' and event_time > current_time:
                            has_pending_tasks = True
                            break

            if not has_pending_tasks:
                if getattr(self, 'realtime_mode', False) and self._finalize_realtime_dispatch_if_complete(
                    waiting_plots=[],
                    reason="全部任务完成检查"
                ):
                    return
                logger.debug(f"所有任务已完成，所有农机都处于空闲状态，结束调度回放")
                if hasattr(self, 'animation_controller') and self.animation_controller:
                    self.animation_controller.trigger_completion()

        except Exception as e:
            logger.error(f"_check_all_tasks_completed发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _normalize_task_types(self, task_value: Any) -> List[str]:
        task_name_to_type = {
            '旋耕起垄': 'tillage',
            '施肥': 'fertilization',
            '播种': 'sowing',
            '植保': 'pest_control',
            'tillage': 'tillage',
            'fertilization': 'fertilization',
            'sowing': 'sowing',
            'pest_control': 'pest_control',
        }

        if task_value is None:
            return []

        if isinstance(task_value, dict):
            return self._normalize_task_types(task_value.get('task_type'))

        if isinstance(task_value, (list, tuple, set)):
            normalized = []
            for item in task_value:
                for task_type in self._normalize_task_types(item):
                    if task_type not in normalized:
                        normalized.append(task_type)
            return normalized

        if not isinstance(task_value, str):
            task_value = str(task_value)

        text = task_value.strip()
        if not text or text in {'无', 'None', 'none', 'null', 'NULL', '[]'}:
            return []

        if text.startswith('[') and text.endswith(']'):
            try:
                return self._normalize_task_types(json.loads(text))
            except Exception:
                pass

        normalized = []
        for raw_part in re.split(r'[,，;/|]+', text):
            part = raw_part.strip()
            if not part:
                continue

            mapped = task_name_to_type.get(part)
            if not mapped:
                for candidate, task_type in task_name_to_type.items():
                    if candidate in part:
                        mapped = task_type
                        break

            if mapped and mapped not in normalized:
                normalized.append(mapped)

        return normalized

    def _get_machine_binding_tokens(self, machine_id: str) -> List[str]:
        machine_state = getattr(self, 'machine_states', {}).get(machine_id, {})
        tokens = [machine_id, machine_state.get('name'), machine_state.get('machine_name')]

        normalized = []
        for token in tokens:
            token_text = str(token or '').strip()
            if token_text and token_text not in normalized:
                normalized.append(token_text)
        return normalized

    def _has_active_task_binding(self, task_status: Optional[Dict[str, Any]]) -> bool:
        if not isinstance(task_status, dict):
            return False
        if not task_status.get('required', False):
            return False
        if task_status.get('completed', False):
            return False
        if task_status.get('paused', False):
            return False
        if task_status.get('in_progress', False) or task_status.get('assigned', False):
            return True
        return bool(str(task_status.get('machine_materials') or '').strip())

    def _cloud_status_has_task_context(self, cloud_status: Optional[Dict[str, Any]]) -> bool:
        if not isinstance(cloud_status, dict):
            return False

        current_task = cloud_status.get('current_task')
        if isinstance(current_task, dict):
            if current_task.get('plot_id') is not None:
                return True
            if current_task.get('task_id'):
                return True
            if self._normalize_task_types(current_task.get('task_type')):
                return True

        if cloud_status.get('current_plot_id') is not None:
            return True
        if cloud_status.get('current_task_id'):
            return True
        if self._normalize_task_types(cloud_status.get('task_type')):
            return True
        if self._normalize_task_types(current_task):
            return True
        return False

    def _get_bound_task_types_for_machine(self, machine_id: str, field_id: Optional[int] = None) -> List[str]:
        if not hasattr(self, 'plot_completion_status') or not self.plot_completion_status:
            return []

        binding_tokens = set(self._get_machine_binding_tokens(machine_id))
        bound_task_types = []

        for plot_id, plot_status in self.plot_completion_status.items():
            if field_id is not None and plot_id != field_id:
                continue

            for task_type, task_status in plot_status.get('tasks', {}).items():
                if not self._has_active_task_binding(task_status):
                    continue

                assigned_machine = str(task_status.get('machine_materials') or '').strip()
                if assigned_machine and assigned_machine in binding_tokens and task_type not in bound_task_types:
                    bound_task_types.append(task_type)

        return bound_task_types

    def _resolve_machine_task_context(self,
                                      machine_id: str,
                                      event_data: Optional[Dict[str, Any]] = None,
                                      cloud_status: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:

        payload: Dict[str, Any] = {}

        if isinstance(event_data, dict):
            nested_task_info = event_data.get('task_info')
            if isinstance(nested_task_info, dict):
                payload.update(nested_task_info)

            nested_current_task = event_data.get('current_task')
            if isinstance(nested_current_task, dict):
                payload.setdefault('task_id', nested_current_task.get('task_id'))
                payload.setdefault('plot_id', nested_current_task.get('plot_id'))
                payload.setdefault('task_type', nested_current_task.get('task_type'))

            for key, value in event_data.items():
                if key in {'task_info', 'current_task'}:
                    continue
                if value is not None:
                    payload[key] = value

        if isinstance(cloud_status, dict):
            cloud_current_task = cloud_status.get('current_task')
            if isinstance(cloud_current_task, dict):
                payload.setdefault('task_id', cloud_current_task.get('task_id'))
                payload.setdefault('plot_id', cloud_current_task.get('plot_id'))
                payload.setdefault('task_type', cloud_current_task.get('task_type'))

            payload.setdefault('plot_id', cloud_status.get('current_plot_id'))
            payload.setdefault('task_type', cloud_status.get('task_type'))
            payload.setdefault('progress', cloud_status.get('progress'))
            payload.setdefault('machine_type', cloud_status.get('machine_type'))
            payload.setdefault('status', cloud_status.get('status'))

        machine_state = getattr(self, 'machine_states', {}).get(machine_id, {})
        explicit_idle_without_task_context = (
            isinstance(cloud_status, dict)
            and str(cloud_status.get('status') or payload.get('status') or '').strip() in {'空闲', 'idle'}
            and not self._cloud_status_has_task_context(cloud_status)
        )

        field_id = payload.get('plot_id') or payload.get('field_id') or payload.get('current_plot_id')
        if field_id is None and not explicit_idle_without_task_context:
            field_id = machine_state.get('current_field') or machine_state.get('field_id')

        try:
            field_id = int(field_id) if field_id is not None else None
        except (TypeError, ValueError):
            field_id = None

        task_types = self._normalize_task_types(payload.get('task_type'))
        if not task_types:
            task_types = self._normalize_task_types(payload.get('current_task'))
        if not task_types and not explicit_idle_without_task_context:
            task_types = self._normalize_task_types(machine_state.get('current_task'))

        bound_task_types = self._get_bound_task_types_for_machine(machine_id, field_id)
        if not field_id and hasattr(self, 'plot_completion_status'):
            bound_fields = []
            binding_tokens = set(self._get_machine_binding_tokens(machine_id))
            for plot_id, plot_status in self.plot_completion_status.items():
                for task_status in plot_status.get('tasks', {}).values():
                    if not self._has_active_task_binding(task_status):
                        continue
                    assigned_machine = str(task_status.get('machine_materials') or '').strip()
                    if assigned_machine and assigned_machine in binding_tokens and plot_id not in bound_fields:
                        bound_fields.append(plot_id)
            if len(bound_fields) == 1:
                field_id = bound_fields[0]
                bound_task_types = self._get_bound_task_types_for_machine(machine_id, field_id)

        if bound_task_types:
            if task_types:
                intersection = [task_type for task_type in task_types if task_type in bound_task_types]
                if intersection:
                    task_types = intersection
            else:
                task_types = bound_task_types.copy()

        progress = payload.get('progress')
        if progress is None and not explicit_idle_without_task_context:
            progress = machine_state.get('progress')
        try:
            progress = float(progress) if progress is not None else None
        except (TypeError, ValueError):
            progress = None

        return {
            'machine_id': machine_id,
            'field_id': field_id,
            'task_id': payload.get('task_id') if payload.get('task_id') is not None else (
                None if explicit_idle_without_task_context else machine_state.get('current_task_id')
            ),
            'task_types': task_types,
            'bound_task_types': bound_task_types,
            'machine_type': payload.get('machine_type') or machine_state.get('type') or machine_state.get('machine_type'),
            'progress': 0.0 if explicit_idle_without_task_context else progress,
            'raw_event_data': event_data,
            'raw_cloud_status': cloud_status,
        }

    def _is_task_completion_confirmed(self, machine_id: str, context: Optional[Dict[str, Any]]) -> bool:
        if not context:
            return False

        field_id = context.get('field_id')
        task_types = context.get('task_types') or context.get('bound_task_types') or []
        if field_id is None or not task_types:
            return False

        progress = context.get('progress')
        if progress is not None:
            return float(progress) >= 100.0

        if not hasattr(self, 'plot_completion_status') or field_id not in self.plot_completion_status:
            return False

        plot_status = self.plot_completion_status[field_id]
        tasks = plot_status.get('tasks', {})
        if not tasks:
            return False

        confirmed_types = [task_type for task_type in task_types if task_type in tasks]
        if not confirmed_types:
            return False

        for task_type in confirmed_types:
            task_status = tasks[task_type]
            remaining_area = task_status.get('remaining_area')
            try:
                remaining_area = float(remaining_area) if remaining_area is not None else None
            except (TypeError, ValueError):
                remaining_area = None

            if task_status.get('completed', False):
                continue
            if remaining_area is not None and remaining_area <= 1e-6:
                continue
            return False

        return True

    def _machine_has_unfinished_bound_task(self, machine_id: str) -> bool:
        if not hasattr(self, 'plot_completion_status') or not self.plot_completion_status:
            return False

        machine_state = getattr(self, 'machine_states', {}).get(machine_id, {})
        current_field = machine_state.get('current_field') or machine_state.get('field_id')
        current_tasks = set(self._normalize_task_types(machine_state.get('current_task')))
        binding_tokens = set(self._get_machine_binding_tokens(machine_id))

        for plot_id, plot_status in self.plot_completion_status.items():
            for task_type, task_status in plot_status.get('tasks', {}).items():
                if not self._has_active_task_binding(task_status):
                    continue

                assigned_machine = str(task_status.get('machine_materials') or '').strip()
                machine_match = assigned_machine in binding_tokens if assigned_machine else False
                local_match = bool(current_tasks) and current_field == plot_id and task_type in current_tasks

                if machine_match or local_match:
                    return True

        return False

    def _mark_task_context_completed(self,
                                     machine_id: str,
                                     context: Dict[str, Any],
                                     end_time: Optional[float] = None) -> List[str]:

        field_id = context.get('field_id')
        if not hasattr(self, 'plot_completion_status') or field_id not in self.plot_completion_status:
            return []

        plot_status = self.plot_completion_status[field_id]
        tasks = plot_status.get('tasks', {})
        task_types = context.get('task_types') or context.get('bound_task_types') or []

        updated_tasks = []
        for task_type in task_types:
            if task_type not in tasks:
                continue

            task_status = tasks[task_type]
            if task_status.get('completed', False):
                continue

            total_area = float(task_status.get('total_area') or plot_status.get('plot_area') or 0.0)
            task_status['completed'] = True
            task_status['in_progress'] = False
            task_status['process_started'] = False
            task_status['assigned'] = False
            task_status['paused'] = False
            task_status['remaining_area'] = 0.0
            task_status['completed_area'] = total_area
            task_status['end_time'] = end_time
            task_status['machine_materials'] = None
            updated_tasks.append(task_type)

        required_tasks = [
            task_info for task_info in tasks.values()
            if task_info.get('required', False)
        ]
        if required_tasks and all(task_info.get('completed', False) for task_info in required_tasks):
            plot_status['all_tasks_completed'] = True
            plot_status['completed_progress'] = 1.0
            if hasattr(self, 'allocated_plots'):
                self.allocated_plots.discard(field_id)
            if hasattr(self, 'waiting_to_start_plots'):
                self.waiting_to_start_plots.discard(field_id)
            if hasattr(self, 'completed_plots'):
                self.completed_plots.add(field_id)
            if hasattr(self, 'field_states') and field_id in self.field_states:
                self.field_states[field_id]['status'] = '已完成'
                self.field_states[field_id]['progress'] = 100.0
                self.field_states[field_id]['completed_progress'] = 1.0
                self.field_states[field_id]['machines'] = []

        if hasattr(self, 'field_states') and field_id in self.field_states:
            machines = self.field_states[field_id].get('machines', [])
            if machine_id in machines:
                machines = [mid for mid in machines if mid != machine_id]
                self.field_states[field_id]['machines'] = machines

        return updated_tasks

    def _build_task_completion_signature(self,
                                         machine_id: str,
                                         context: Optional[Dict[str, Any]]) -> Optional[str]:

        if not context:
            return None

        field_id = context.get('field_id')
        task_types = context.get('task_types') or context.get('bound_task_types') or []
        normalized_task_types = sorted(set(self._normalize_task_types(task_types)))
        if field_id is None or not normalized_task_types:
            return None

        task_id = str(context.get('task_id') or '')
        return f"{machine_id}|{field_id}|{task_id}|{','.join(normalized_task_types)}"

    def _remember_pending_task_completion(self,
                                          machine_id: str,
                                          context: Optional[Dict[str, Any]]) -> Optional[str]:
        pending_context = dict(context or {})
        signature = self._build_task_completion_signature(machine_id, pending_context)
        if signature:
            pending_context['_completion_signature'] = signature
        self._pending_completion_wait[machine_id] = pending_context
        return signature

    def _get_pending_task_completion(self, machine_id: str) -> Optional[Dict[str, Any]]:
        pending_map = getattr(self, '_pending_completion_wait', {})
        return pending_map.get(machine_id)

    def _clear_pending_task_completion(self, machine_id: str) -> Optional[Dict[str, Any]]:
        pending_map = getattr(self, '_pending_completion_wait', {})
        return pending_map.pop(machine_id, None)

    def _is_waiting_for_task_completion(self, machine_id: str) -> bool:
        return bool(self._get_pending_task_completion(machine_id))

    def _is_task_completion_processed(self,
                                      machine_id: str,
                                      context: Optional[Dict[str, Any]]) -> bool:
        signature = self._build_task_completion_signature(machine_id, context)
        if not signature:
            return False
        return signature in getattr(self, '_processed_completion_signatures', set())

    def _mark_task_completion_processed(self,
                                        machine_id: str,
                                        context: Optional[Dict[str, Any]]) -> Optional[str]:
        signature = self._build_task_completion_signature(machine_id, context)
        if signature:
            self._processed_completion_signatures.add(signature)
        return signature

    def _clear_machine_task_runtime_state(self,
                                          machine_id: str,
                                          clear_refuel_context: bool = False) -> None:
        if machine_id not in self.machine_states:
            return

        machine_state = self.machine_states[machine_id]
        machine_state['current_task'] = None
        machine_state['current_field'] = None
        machine_state['field_id'] = None
        machine_state['current_task_id'] = None
        machine_state['task_type'] = None
        machine_state['progress'] = 0.0
        machine_state['current_path_point'] = 0
        machine_state['total_path_points'] = 0
        machine_state['remaining_time'] = None
        if clear_refuel_context:
            machine_state.pop('_refuel_context', None)

    def _is_idle_machine_status(self, status: str) -> bool:
        normalized_status = str(status or '').strip().lower()
        return normalized_status in {'空闲', '待命', 'idle'}

    def _are_all_machines_idle(self, machine_statuses=None) -> bool:
        status_source = machine_statuses
        if status_source is None:
            status_source = getattr(self, 'machine_states', None)

        if not status_source:
            return False

        if isinstance(status_source, dict):
            status_values = status_source.values()
        else:
            status_values = status_source

        has_machine = False
        for machine_status in status_values:
            if isinstance(machine_status, dict):
                status = machine_status.get('status', '')
            else:
                status = machine_status

            has_machine = True
            if not self._is_idle_machine_status(status):
                return False

        return has_machine

    def _ensure_dispatch_active_machine_ids(self) -> set:
        active_ids = getattr(self, '_dispatch_active_machine_ids', None)
        if isinstance(active_ids, set):
            return active_ids

        active_ids = set(active_ids or [])
        self._dispatch_active_machine_ids = active_ids
        return active_ids

    def _register_dispatch_machine(self, machine_id: Any) -> None:
        normalized_machine_id = str(machine_id or '').strip()
        if not normalized_machine_id:
            return

        self._ensure_dispatch_active_machine_ids().add(normalized_machine_id)

    def _register_dispatch_machines_from_allocation(self, allocation_result: Any) -> None:
        if not isinstance(allocation_result, dict):
            return

        self._dispatch_visits = {}
        for plot, tasks in allocation_result.items():
            for task, row in tasks.items():
                if row.get("visit_tasks", [None])[0] != task:
                    continue
                for mid in [row["machine_id"], *row.get("support_machine_ids", [])]:
                    self._register_dispatch_machine(mid)
                    self._dispatch_visits[str(plot), str(mid)] = row

    def _set_event_polling_enabled(self, enabled: bool) -> None:
        self._event_polling_enabled = bool(enabled)

        timer = getattr(self, 'event_poll_timer', None)
        if not timer:
            return

        if enabled:
            interval_ms = int(getattr(self, '_event_poll_interval_ms', 2000) or 2000)
            start_timer = getattr(timer, 'start', None)
            if callable(start_timer):
                try:
                    start_timer(interval_ms)
                except TypeError:
                    start_timer()
        else:
            stop_timer = getattr(timer, 'stop', None)
            if callable(stop_timer):
                stop_timer()

    def _discard_pending_idle_events(self,
                                     note: str = "ignored_after_dispatch_completion",
                                     machine_ids: Optional[List[str]] = None) -> int:

        cloud_client = getattr(self, 'cloud_client', None)
        discard_pending_events = getattr(cloud_client, 'discard_pending_events', None)
        if not callable(discard_pending_events):
            return 0

        normalized_machine_ids = None
        if machine_ids is None:
            active_machine_ids = sorted(
                str(machine_id or '').strip()
                for machine_id in self._ensure_dispatch_active_machine_ids()
                if str(machine_id or '').strip()
            )
            if active_machine_ids:
                normalized_machine_ids = active_machine_ids
        else:
            normalized_machine_ids = [
                str(machine_id or '').strip()
                for machine_id in machine_ids
                if str(machine_id or '').strip()
            ] or None

        try:
            discarded_count = discard_pending_events(
                event_types=['machine_idle'],
                machine_ids=normalized_machine_ids,
                note=note
            )
            if discarded_count > 0:
                message = f"[INFO] 已忽略 {discarded_count} 条残留农机空闲事件"
                logger.debug("已忽略 %d 条残留农机空闲事件", discarded_count)
                if hasattr(self, 'info_panel'):
                    self.info_panel.append_log(message)
            return discarded_count
        except Exception as e:
            logger.error(f"清理残留农机空闲事件失败: {e}")
            return 0

    def _finalize_realtime_dispatch_if_complete(self,
                                                waiting_plots=None,
                                                machine_statuses=None,
                                                reason: str = "") -> bool:

        try:
            if getattr(self, '_dispatch_completion_handled', False):
                return True

            if not getattr(self, 'dispatch_active', False):
                return False

            if not getattr(self, 'realtime_mode', False):
                return False

            if waiting_plots is None:
                waiting_plots = self.get_waiting_plots() if hasattr(self, 'get_waiting_plots') else []

            if waiting_plots:
                return False

            active_machine_ids = {
                machine_id
                for machine_id in self._ensure_dispatch_active_machine_ids()
                if str(machine_id or '').strip()
            }

            status_sources = []
            if isinstance(machine_statuses, dict):
                status_sources.append(machine_statuses)

            local_machine_states = getattr(self, 'machine_states', None)
            if isinstance(local_machine_states, dict):
                status_sources.append(local_machine_states)

            def resolve_machine_status(machine_id: str):
                for status_source in status_sources:
                    if machine_id in status_source and status_source[machine_id] is not None:
                        return status_source[machine_id]
                return None

            def extract_status_text(machine_status: Any) -> str:
                if isinstance(machine_status, dict):
                    return str(machine_status.get('status', '') or '').strip()
                return str(machine_status or '').strip()

            relevant_machine_statuses = {}
            unresolved_active_machine_ids = []

            if active_machine_ids:
                for machine_id in sorted(active_machine_ids):
                    machine_status = resolve_machine_status(machine_id)
                    if machine_status is None:
                        unresolved_active_machine_ids.append(machine_id)
                        continue

                    normalized_status = extract_status_text(machine_status).lower()
                    if normalized_status in {'离线', 'offline'}:
                        continue

                    relevant_machine_statuses[machine_id] = machine_status

            if unresolved_active_machine_ids:
                logger.debug(
                    "当天任务未结束，等待活跃农机状态同步: "
                    f"{unresolved_active_machine_ids}"
                )
                return False

            if not relevant_machine_statuses:
                fallback_source = machine_statuses if isinstance(machine_statuses, dict) else {}
                if not fallback_source and isinstance(local_machine_states, dict):
                    fallback_source = local_machine_states

                for machine_id, machine_status in fallback_source.items():
                    normalized_status = extract_status_text(machine_status).lower()
                    if normalized_status in {'离线', 'offline'}:
                        continue

                    relevant_machine_statuses[str(machine_id)] = machine_status

            if not relevant_machine_statuses and not active_machine_ids:
                return False

            blocking_machine_statuses = {}
            for machine_id, machine_status in relevant_machine_statuses.items():
                status_text = extract_status_text(machine_status)
                if not self._is_idle_machine_status(status_text):
                    blocking_machine_statuses[machine_id] = status_text or '未知'

            if blocking_machine_statuses:
                logger.debug(
                    "当天任务未结束，仍有活跃农机未空闲: "
                    f"{blocking_machine_statuses}"
                )
                return False

            reason_text = f" ({reason})" if reason else ""
            message = f"[INFO] 当天任务完成，退出调度分配{reason_text}"
            logger.debug("当天任务完成，退出调度分配%s", reason_text)
            if hasattr(self, 'info_panel'):
                self.info_panel.append_log(message)

            self._dispatch_completion_handled = True
            self._completion_dialog_title = "Task Complete"
            self._completion_dialog_message = "Today task is complete. Scheduling has ended."
            self.realtime_mode = False
            self._rescheduling_requested_while_running = False
            self._set_event_polling_enabled(False)
            self._discard_pending_idle_events()

            if hasattr(self, 'status_label'):
                self.status_label.setText("Task Complete")

            if hasattr(self, 'animation_controller') and self.animation_controller:
                self.animation_controller.trigger_completion()
            else:
                self.on_dispatch_completed()

            return True

        except Exception as e:
            logger.error(f"_finalize_realtime_dispatch_if_complete发生错误: {e}")
            import traceback
            traceback.print_exc()
            return False

    def _send_task_commands_to_clients(self, field_id: int, machines: list, event_time: float, estimated_time: float):
        if len(machines) > 1:
            for member in machines:
                self._send_task_commands_to_clients(field_id, [member], event_time, estimated_time)
            return
        try:
            field_info = None

            if hasattr(self, 'field_states') and field_id in self.field_states:
                field_data = self.field_states[field_id]

                class SimpleFieldInfo:
                    def __init__(self, data):
                        self.area = data.get('area', 0.0)
                        self.tasks = data.get('tasks', ['tillage'])
                field_info = SimpleFieldInfo(field_data)

            elif hasattr(self, 'schedule_data') and self.schedule_data and field_id in self.schedule_data.fields:
                field_info = self.schedule_data.fields[field_id]
            else:
                logger.error(f"地块{field_id}不存在于 field_states 或 schedule_data 中")
                return

            field_position = self._get_field_position(field_id)
            if not field_position:
                field_position = (0, 0)

            task_type = field_info.tasks[0] if field_info.tasks else 'tillage'

            initial_completed_progress = _get_field_initial_completed_progress(self, field_id)
            path_points_list = None
            path_progress_meta = _build_task_progress_metadata(0, 0, initial_completed_progress)
            try:
                complete_path_found = False
                for current_machine_id in machines:
                    if current_machine_id in self.machine_states and 'complete_path' in self.machine_states[current_machine_id]:
                        complete_path_info = self.machine_states[current_machine_id]['complete_path']
                        if complete_path_info and 'path_points' in complete_path_info:
                            path_points_list = complete_path_info['path_points']
                            path_progress_meta = _build_task_progress_metadata(
                                complete_path_info.get('road_segment_count',
                                                       max(complete_path_info.get('road_points_count', 0) - 1, 0)),
                                complete_path_info.get('work_segment_count',
                                                       max(complete_path_info.get('field_points_count', 0), 0)),
                                initial_completed_progress
                            )
                            complete_path_found = True
                            logger.debug(f"✅ 使用已保存的完整路径: {len(path_points_list)}个点")
                            logger.debug(f"  - 道路+入口点: {complete_path_info.get('road_points_count', 0)}个")
                            logger.debug(f"  - 地块内作业: {complete_path_info.get('field_points_count', 0)}个")
                            logger.debug(f"  - 总距离: {complete_path_info.get('distance', 0):.1f}米")
                            break

                if not complete_path_found:
                    logger.warning(f"未找到完整路径，使用降级方案生成路径")
                    if hasattr(self, 'visualization_widget') and self.visualization_widget:
                        if field_id not in self.visualization_widget.field_items:
                            logger.warning(f"地块{field_id}未加载到可视化组件，无法生成详细路径")

                            path_points_list = [[field_position[0], field_position[1]]]
                            path_progress_meta = _build_task_progress_metadata(0, 0, initial_completed_progress)
                            logger.debug(f"使用地块中心作为路径点")
                        else:
                            path_qpoints = self.visualization_widget.generate_field_work_path(field_id, work_width=10.0)

                            if path_qpoints and len(path_qpoints) > 0:
                                field_work_path = [[p.x(), p.y()] for p in path_qpoints]

                                road_path = None
                                for current_machine_id in machines:
                                    if current_machine_id in self.machine_states and 'next_path' in self.machine_states[current_machine_id]:
                                        road_path_info = self.machine_states[current_machine_id]['next_path']
                                        if road_path_info and 'path_points' in road_path_info:
                                            road_path = road_path_info['path_points']
                                            break

                                if road_path and field_work_path:
                                    road_last_point = road_path[-1]
                                    field_first_point = field_work_path[0]

                                    dist = ((road_last_point[0] - field_first_point[0])**2 +
                                           (road_last_point[1] - field_first_point[1])**2)**0.5

                                    if dist < 1.0:
                                        path_points_list = road_path + field_work_path[1:]
                                    else:
                                        path_points_list = road_path + field_work_path

                                    road_segment_count = max(len(road_path) - 1, 0)
                                    work_segment_count = max(len(path_points_list) - 1 - road_segment_count, 0)
                                    path_progress_meta = _build_task_progress_metadata(
                                        road_segment_count,
                                        work_segment_count,
                                        initial_completed_progress
                                    )

                                    logger.debug(f"✅ 完整路径起点: {path_points_list[0]}")
                                    logger.debug(f"✅ 完整路径终点: {path_points_list[-1]}")
                                    logger.debug(f"✅ 完整路径总点数: {len(path_points_list)}")
                                else:
                                    path_points_list = field_work_path
                                    path_progress_meta = _build_task_progress_metadata(
                                        0,
                                        max(len(field_work_path) - 1, 0),
                                        initial_completed_progress
                                    )
                                    if not road_path:
                                        logger.warning(f"⚠️ 无道路路径，仅发送地块内作业路径: {len(path_points_list)}个点")

                                logger.debug(f"✅ 为地块{field_id}生成路径规划: {len(path_points_list)} 个路径点")
                            else:
                                logger.warning(f"⚠️ 地块{field_id}路径生成返回空列表")

                                path_points_list = [[field_position[0], field_position[1]]]
                                path_progress_meta = _build_task_progress_metadata(0, 0, initial_completed_progress)
                                logger.debug(f"使用地块中心作为路径点")
                    else:
                        logger.debug("[WARN] visualization_widget未初始化，无法生成路径")

                        path_points_list = [[field_position[0], field_position[1]]]
                        path_progress_meta = _build_task_progress_metadata(0, 0, initial_completed_progress)
                        logger.debug(f"使用地块中心作为路径点")
            except Exception as e:
                logger.error(f"❌ 生成路径规划失败: {e}")
                import traceback
                traceback.print_exc()

                path_points_list = [[field_position[0], field_position[1]]]
                path_progress_meta = _build_task_progress_metadata(0, 0, initial_completed_progress)
                logger.debug(f"使用地块中心作为备用路径点")

            for machine_id in machines:
                try:
                    visit = getattr(self, "_dispatch_visits", {}).get((str(field_id), str(machine_id)))
                    if not visit or not visit.get("shared_state_id"):
                        continue
                    task_types_to_send = visit["visit_tasks"]
                    _resolved_task_id = visit["task_id"]
                    _op_type_for_task = visit.get("task_operation_type") or getattr(self, "captured_operation_type", "")

                    task_info = {
                        'task_id': _resolved_task_id,
                        'plot_id': field_id,
                        'task_type': task_types_to_send,
                        'plot_area': field_info.area,
                        'estimated_time': estimated_time,
                        'operation_type': _op_type_for_task
                    }

                    field_position_gps = None
                    path_points_gps = None

                    if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                        transformer = self.field_marking_widget.get_coordinate_transformer()
                        if transformer and transformer.is_calibrated:
                            try:
                                lon, lat = transformer.pixel_to_gps(field_position[0], field_position[1])
                                field_position_gps = {'lon': lon, 'lat': lat}

                                if path_points_list:
                                    path_points_gps = []
                                    for point in path_points_list:
                                        lon, lat = transformer.pixel_to_gps(point[0], point[1])
                                        path_points_gps.append([lon, lat])

                                logger.debug(f"已将坐标转换为GPS格式: 地块位置={field_position_gps}, 路径点数={len(path_points_gps) if path_points_gps else 0}")
                            except Exception as e:
                                logger.error(f"GPS坐标转换失败: {e}")

                                continue
                        else:
                            logger.error(f"坐标转换器未标定，无法发送GPS坐标")

                            continue

                    if hasattr(self, 'cloud_client') and self.cloud_client:
                        success = self.cloud_client.send_goto_plot_command(
                            machine_id=machine_id,
                            plot_id=field_id,
                            task_type=task_types_to_send,
                            road_segment_count=path_progress_meta['road_segment_count'],
                            work_segment_count=path_progress_meta['work_segment_count'],
                            initial_completed_progress=path_progress_meta['initial_completed_progress'],
                            plot_position_gps=field_position_gps,
                            plot_area=field_info.area,
                            priority=0,
                            path_points_gps=path_points_gps,
                            task_id=task_info['task_id'],
                            shared_state_id=visit['shared_state_id'],
                            operation_type=task_info.get('operation_type') or None
                        )

                        if success:
                            logger.debug(f"已发送任务指令: {machine_id} → 地块{field_id}")
                            if hasattr(self, 'info_panel'):
                                self.info_panel.append_log(f"[指令] {machine_id} → 地块{field_id}")
                        else:
                            logger.error(f"发送任务指令失败: {machine_id} → 地块{field_id}")
                    else:
                        logger.debug("[WARN] cloud_client未初始化，无法发送指令")

                except Exception as e:
                    logger.error(f"为农机{machine_id}发送指令失败: {e}")
                    continue

        except Exception as e:
            logger.error(f"_send_task_commands_to_clients发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _check_and_trigger_refuel(self, machine_id: str) -> bool:
        try:
            if machine_id not in self.machine_states:
                return False

            machine_state = self.machine_states[machine_id]
            oil_left = machine_state.get('oil_left', 100.0)
            safe_threshold = machine_state.get('safe_oil_threshold', 20.0)

            if oil_left <= safe_threshold:
                log_msg = f"[INFO] 农机{machine_id}油量不足（{oil_left:.1f}L <= {safe_threshold:.1f}L），触发加油流程"
                logger.debug("%s", log_msg)
                self.info_panel.append_log(log_msg)
                self._trigger_refuel_process(machine_id)
                return True

            return False

        except Exception as e:
            logger.error(f"检查农机{machine_id}油量时发生错误: {e}")
            import traceback
            traceback.print_exc()
            return False

    def _trigger_refuel_process(self, machine_id: str):
        try:
            if machine_id not in self.machine_states:
                logger.error(f"农机{machine_id}不在machine_states中")
                return

            machine_state = self.machine_states[machine_id]

            current_field_id = machine_state.get('field_id')
            current_field_center = None

            if current_field_id:
                machine_state['_refuel_plot_idx'] = current_field_id

                field_state = None
                if hasattr(self, 'field_states') and current_field_id in self.field_states:
                    field_state = self.field_states[current_field_id]

                    if 'center' in field_state:
                        current_field_center = field_state['center']
                    elif 'position' in field_state:
                        current_field_center = field_state['position']
                    elif 'polygon' in field_state and field_state['polygon']:
                        polygon = field_state['polygon']
                        if len(polygon) > 0:
                            center_x = sum(p[0] for p in polygon) / len(polygon)
                            center_y = sum(p[1] for p in polygon) / len(polygon)
                            current_field_center = (center_x, center_y)

                machine_state['_refuel_field_center'] = current_field_center

                work_progress_percent = 0.0
                work_progress_ratio = 0.0
                work_position = None
                current_segment_index = None
                work_path_points = []

                if hasattr(self.visualization_widget, 'machine_items') and machine_id in self.visualization_widget.machine_items:
                    machine_item = self.visualization_widget.machine_items[machine_id]
                    field_work_percent = self._get_machine_field_work_progress_percent(
                        machine_id,
                        current_field_id,
                        prefer_visualization=True
                    )
                    if field_work_percent is not None:
                        work_progress_percent = field_work_percent
                    else:
                        work_progress_percent = _normalize_progress_percent(getattr(machine_item, 'work_progress', 0.0))
                    work_progress_ratio = _normalize_progress_ratio(work_progress_percent)
                    current_segment_index = getattr(machine_item, 'current_segment_index', None)
                    work_path_points = getattr(machine_item, 'work_path_points', []) or []

                    rect = machine_item.boundingRect()
                    work_position = (
                        machine_item.pos().x() + rect.width() / 2.0,
                        machine_item.pos().y() + rect.height() / 2.0
                    )

                machine_state['_refuel_context'] = {
                    'field_id': current_field_id,
                    'task_type': field_state.get('task_type') if field_state else None,
                    'work_progress': work_progress_ratio,
                    'work_position': work_position,
                    'work_path': field_state.get('work_path', []) if field_state else [],
                    'work_path_points': work_path_points,
                    'current_segment_index': current_segment_index,
                }

                if field_state:
                    field_state['paused'] = True
                    field_state['paused_machine_id'] = machine_id
                    field_state['progress'] = work_progress_ratio
                    field_state['completed_progress'] = work_progress_ratio
                    field_state['last_work_position'] = work_position

                    current_machines = field_state.get('machines', [])
                    if machine_id in current_machines:
                        field_state['machines'] = [m for m in current_machines if m != machine_id]

                    log_msg = f"[INFO] 保存农机{machine_id}的作业上下文: 地块ID={current_field_id}, 作业类型={field_state.get('task_type')}, 进度={work_progress_ratio:.2%}, 位置={work_position}"
                    logger.debug("%s", log_msg)
                    self.info_panel.append_log(log_msg)
                else:
                    log_msg = f"[INFO] 保存农机{machine_id}的作业地块信息:地块ID={current_field_id}, 中心坐标={current_field_center}"
                    logger.debug("%s", log_msg)
                    self.info_panel.append_log(log_msg)

                if hasattr(self, 'plot_completion_status') and current_field_id in self.plot_completion_status:
                    plot_status = self.plot_completion_status[current_field_id]

                    current_time = 0.0
                    if hasattr(self, 'animation_controller') and hasattr(self.animation_controller, 'current_time'):
                        current_time = self.animation_controller.current_time

                    start_time = machine_state.get('start_time', current_time)
                    actual_work_time = current_time - start_time

                    machine_type = machine_state.get('machine_type', '')
                    if not machine_type:
                        import re
                        machine_type = re.sub(r'\d+$', '', machine_id)

                    CHINESE_NAME_TO_CONFIG_KEY = {
                        '旋耕起垄施肥一体机': 'cf_machine',
                        '旋耕起垄施肥播种一体机': 'cfs_machine',
                        '旋耕起垄机': 'cultivator_machine',
                        '施肥机': 'fertilizer_machine',
                        '施肥播种一体机': 'fs_machine',
                        '播种机': 'seeder_machine',
                        '植保机': 'zb_machine',
                        '无人机': 'wrj_machine',
                        '运输车': 'yun_machine',
                        '移栽机': 'yz_machine',
                        '收获机': 'harvester_n_machine',
                        '带存储装置收获机': 'harvester_machine',
                    }

                    config_key = CHINESE_NAME_TO_CONFIG_KEY.get(machine_type, machine_type)

                    from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG
                    machine_config = MACHINE_CAPACITY_CONFIG.get(config_key, {})
                    work_speed_range = machine_config.get('work_speed_range', [5.0])
                    work_speed = work_speed_range[0] if work_speed_range else 5.0

                    area_completed_this_time = actual_work_time * work_speed

                    task_type_to_cn_name = {
                        'tillage': '旋耕起垄',
                        'fertilization': '施肥',
                        'sowing': '播种',
                        'pest_control': '植保'
                    }

                    if 'tasks' in plot_status:
                        current_task = machine_state.get('current_task', '')
                        for task_type, task_info in plot_status['tasks'].items():
                            if task_info.get('in_progress', False) or task_info.get('machine_materials') == machine_id:
                                if not task_info.get('completed', False):
                                    total_area = task_info.get('total_area', 0.0)
                                    remaining_area_before = task_info.get('remaining_area', total_area)
                                    completed_area_before = task_info.get('completed_area', 0.0)

                                    new_completed_area = min(completed_area_before + area_completed_this_time, total_area)
                                    new_remaining_area = max(0.0, total_area - new_completed_area)

                                    task_info['completed_area'] = new_completed_area
                                    task_info['remaining_area'] = new_remaining_area

                                    task_info['paused'] = True
                                    task_info['in_progress'] = False
                                    task_info['assigned'] = False
                                    task_info['machine_materials'] = None

                                    cn_name = task_type_to_cn_name.get(task_type, task_type)
                                    log_msg = f"[面积更新] 地块{current_field_id}的{cn_name}任务因加油而暂停: " \
                                             f"已完成面积 {completed_area_before:.2f}亩 → {new_completed_area:.2f}亩, " \
                                             f"剩余面积 {remaining_area_before:.2f}亩 → {new_remaining_area:.2f}亩 " \
                                             f"(作业时间: {actual_work_time:.2f}h, 工作速度: {work_speed:.2f}亩/h)"
                                    logger.debug("%s", log_msg)
                                    self.info_panel.append_log(log_msg)

            old_status = machine_state.get('status', '')
            machine_state['status'] = '加油中'

            machine_state['current_task'] = ''
            machine_state['current_field'] = None
            machine_state['field_id'] = None
            machine_state['current_task_id'] = None
            machine_state['progress'] = 0.0
            machine_state['current_path_point'] = 0
            machine_state['total_path_points'] = 0
            machine_state['remaining_time'] = None
            if 'task_type' in machine_state:
                machine_state['task_type'] = None

            machine_state['refuel_completion_triggered'] = False

            log_msg = f"[INFO] 农机{machine_id}状态: {old_status} -> 加油中"
            logger.debug("%s", log_msg)
            self.info_panel.append_log(log_msg)

            if hasattr(self, 'visualization_widget') and self.visualization_widget:
                if hasattr(self.visualization_widget, 'machine_items') and machine_id in self.visualization_widget.machine_items:
                    machine_item = self.visualization_widget.machine_items[machine_id]
                    machine_item.pause_work_animation()
                    log_msg = f"[INFO] 农机{machine_id}的作业动画已暂停"
                    logger.debug("%s", log_msg)
                    self.info_panel.append_log(log_msg)

            return_path = None
            if hasattr(self, 'visualization_widget') and machine_id in self.visualization_widget.machine_items:
                machine_item = self.visualization_widget.machine_items[machine_id]
                machine_position = (machine_item.pos().x(), machine_item.pos().y())

                warehouse_pos = None
                if hasattr(self, 'warehouse_position') and self.warehouse_position:
                    warehouse_pos = self.warehouse_position
                elif hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                    warehouse = self.field_marking_widget.get_warehouse()
                    if warehouse:
                        warehouse_pos = (warehouse.point.x(), warehouse.point.y())

                if warehouse_pos:
                    path_info = self.plan_path_for_machine(machine_id, machine_position, warehouse_pos)
                    if path_info and path_info.get('path_points'):
                        return_path = path_info['path_points']
                        log_msg = f"[INFO] 已为农机{machine_id}规划返回仓库路径: {len(return_path)}个路径点, 距离{path_info.get('distance', 0):.2f}米"
                        logger.debug("%s", log_msg)
                        self.info_panel.append_log(log_msg)
                    else:
                        log_msg = f"[WARNING] 农机{machine_id}路径规划失败，将使用简单路径"
                        logger.debug("%s", log_msg)
                        self.info_panel.append_log(log_msg)

            machine_state['_refuel_return_path'] = return_path

            if hasattr(self, 'cloud_client') and self.cloud_client and warehouse_pos:
                try:
                    success = self.cloud_client.send_return_refuel_command(
                        machine_id=machine_id,
                        depot_position=warehouse_pos,
                        return_path=return_path,
                        priority=10
                    )
                    if success:
                        log_msg = f"[INFO] ✅ 已发送返回加油指令到云服务器: {machine_id}, 路径点数={len(return_path) if return_path else 0}"
                        logger.debug("%s", log_msg)
                        self.info_panel.append_log(log_msg)
                    else:
                        log_msg = f"[ERROR] ❌ 发送返回加油指令失败: {machine_id}"
                        logger.debug("%s", log_msg)
                        self.info_panel.append_log(log_msg)
                except Exception as e:
                    log_msg = f"[ERROR] 发送返回加油指令异常: {machine_id}, 错误: {e}"
                    logger.debug("%s", log_msg)
                    self.info_panel.append_log(log_msg)
            else:
                log_msg = f"[WARNING] cloud_client未初始化或仓库位置未设置，无法发送返回加油指令"
                logger.debug("%s", log_msg)
                self.info_panel.append_log(log_msg)

            self._play_refuel_animation(machine_id)

        except Exception as e:
            logger.error(f"触发农机{machine_id}加油流程时发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _play_refuel_animation(self, machine_id: str):
        try:
            if machine_id not in self.machine_states:
                return

            machine_state = self.machine_states[machine_id]

            field_id = machine_state.get('field_id')

            warehouse_pos = None
            if hasattr(self, 'warehouse_position'):
                warehouse_pos = self.warehouse_position
            elif hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                warehouse = self.field_marking_widget.get_warehouse()
                if warehouse:
                    warehouse_pos = (warehouse.point.x(), warehouse.point.y())

            if not warehouse_pos:
                logger.warning(f"仓库位置未设置，无法播放加油流程，恢复农机状态")
                self._complete_refuel(machine_id)
                return

            current_sim_time = 0.0
            if hasattr(self, 'animation_controller') and hasattr(self.animation_controller, 'current_time'):
                current_sim_time = self.animation_controller.current_time

            path_planned = False
            if field_id and hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                field_entry_manager = self.field_marking_widget.get_field_entry_manager()

                if field_entry_manager and hasattr(self.visualization_widget, 'road_graph') and self.visualization_widget.road_graph:
                    if machine_id in self.visualization_widget.machine_items:
                        machine_item = self.visualization_widget.machine_items[machine_id]
                        machine_position = machine_item.pos()

                        exit_point = field_entry_manager.get_or_compute_exit(field_id, machine_position)

                        if exit_point:
                            temp_exit_node_id = f"temp_field_{field_id}_exit_{id(exit_point)}"
                            from scheduling.road_planning import GraphNode, GraphEdge, ScaleCalculator

                            road_graph = self.visualization_widget.road_graph
                            temp_node = GraphNode(temp_exit_node_id, exit_point, "temp_exit")
                            road_graph.add_node(temp_node)

                            closest_road_id = field_entry_manager._find_closest_road_node(exit_point)
                            if closest_road_id:
                                dist = field_entry_manager._distance(exit_point, road_graph.nodes[closest_road_id].position)
                                pixels_per_meter = self.field_marking_widget.get_scale_config().get('pixels_per_meter', 1.0)
                                meter_dist = ScaleCalculator.pixel_distance_to_meters(dist, pixels_per_meter)
                                edge = GraphEdge(
                                    temp_exit_node_id, closest_road_id, meter_dist,
                                    [exit_point, road_graph.nodes[closest_road_id].position]
                                )
                                road_graph.add_edge(edge)

                            path_planner = self.field_marking_widget.get_path_planner()
                            path_info = path_planner.find_shortest_path(temp_exit_node_id, "warehouse")

                            road_graph.remove_node(temp_exit_node_id)

                            if path_info:
                                distance_m = path_info['distance']
                                road_speed = machine_state.get('road_speed', 25.0)
                                return_time_hours = (distance_m / 1000.0) / road_speed

                                log_msg = f"[INFO] 农机{machine_id}返回仓库: 距离={distance_m:.1f}m, 时间={return_time_hours:.2f}h"
                                logger.debug("%s", log_msg)
                                self.info_panel.append_log(log_msg)

                                refuel_time = machine_state.get('refuel_time', 0.5)
                                total_time = return_time_hours + refuel_time
                                refuel_complete_time = current_sim_time + total_time

                                machine_state['refuel_complete_time'] = refuel_complete_time
                                machine_state['remaining_time'] = refuel_complete_time

                                log_msg1 = f"[INFO] 农机{machine_id}加油: 返回={return_time_hours:.2f}h, 加油={refuel_time:.2f}h, 总计={total_time:.2f}h"
                                log_msg2 = f"[INFO] 预计加油完成时间: {refuel_complete_time:.2f}h (当前时间: {current_sim_time:.2f}h)"
                                logger.debug("%s", log_msg1)
                                logger.debug("%s", log_msg2)
                                self.info_panel.append_log(log_msg1)
                                self.info_panel.append_log(log_msg2)

                                machine_type = None
                                if hasattr(self, 'schedule_data') and self.schedule_data:
                                    if machine_id in self.schedule_data.initial_machines:
                                        machine_info = self.schedule_data.initial_machines[machine_id]
                                        if hasattr(machine_info, 'machine_type'):
                                            machine_type = machine_info.machine_type

                                if not machine_type and hasattr(self.visualization_widget, 'machine_types'):
                                    machine_type = self.visualization_widget.machine_types.get(machine_id)

                                def on_return_completed(mid=machine_id):
                                    if mid in self.machine_states:
                                        ms = self.machine_states[mid]
                                        ms['current_position'] = warehouse_pos

                                        refuel_wait_time = ms.get('refuel_time', 0.5)
                                        current_time = self.animation_controller.current_time if self.animation_controller else 0.0
                                        refuel_end_time = current_time + refuel_wait_time

                                        log_msg = f"[INFO] 农机{mid}已到达仓库，开始加油等待 {refuel_wait_time:.2f}h"
                                        logger.debug("%s", log_msg)
                                        self.info_panel.append_log(log_msg)

                                        if hasattr(self, 'animation_controller'):
                                            self.animation_controller.add_event(refuel_end_time, 'refuel_complete', {'machine_id': mid})
                                            log_msg = f"[INFO] 已注册农机{mid}加油完成事件，时间={refuel_end_time:.2f}h"
                                            logger.debug("%s", log_msg)
                                            self.info_panel.append_log(log_msg)

                                logger.debug(f"农机 {machine_id} 从地块 {field_id} 沿路径返回仓库")
                                self.visualization_widget.start_road_travel_animation(
                                    machine_id,
                                    travel_start_time=current_sim_time,
                                    machine_type=machine_type,
                                    custom_path_points=path_info['path_points'],
                                    custom_distance_meters=path_info['distance'],
                                    on_completed=on_return_completed
                                )

                                path_planned = True

            if not path_planned:
                logger.warning(f"农机{machine_id}无法使用路径规划，使用降级方案（直线返回）")

                current_position = machine_state.get('current_position')
                refuel_field_center = machine_state.get('_refuel_field_center')

                distance_m = 0.0
                if machine_id in self.visualization_widget.machine_items:
                    machine_item = self.visualization_widget.machine_items[machine_id]
                    current_pos = machine_item.pos()
                    current_position = (current_pos.x(), current_pos.y())
                    distance_m = self._calculate_distance(current_position, warehouse_pos)
                elif current_position:
                    distance_m = self._calculate_distance(current_position, warehouse_pos)
                elif refuel_field_center:
                    distance_m = self._calculate_distance(refuel_field_center, warehouse_pos)

                road_speed = machine_state.get('road_speed', 25.0)
                return_time_hours = (distance_m / 1000.0) / road_speed if distance_m > 0 else 0.1

                log_msg = f"[INFO] 农机{machine_id}返回仓库(降级): 距离={distance_m:.1f}m, 时间={return_time_hours:.2f}h"
                logger.debug("%s", log_msg)
                self.info_panel.append_log(log_msg)

                refuel_time = machine_state.get('refuel_time', 0.5)
                total_time = return_time_hours + refuel_time
                refuel_complete_time = current_sim_time + total_time

                machine_state['refuel_complete_time'] = refuel_complete_time
                machine_state['remaining_time'] = refuel_complete_time

                log_msg1 = f"[INFO] 农机{machine_id}加油: 返回={return_time_hours:.2f}h, 加油={refuel_time:.2f}h, 总计={total_time:.2f}h"
                log_msg2 = f"[INFO] 预计加油完成时间: {refuel_complete_time:.2f}h (当前时间: {current_sim_time:.2f}h)"
                logger.debug("%s", log_msg1)
                logger.debug("%s", log_msg2)
                self.info_panel.append_log(log_msg1)
                self.info_panel.append_log(log_msg2)

                if hasattr(self, 'animation_controller'):
                    self.animation_controller.add_event(refuel_complete_time, 'refuel_complete', {'machine_id': machine_id})

                if hasattr(self, 'visualization_widget') and machine_id in self.visualization_widget.machine_items:
                    machine_item = self.visualization_widget.machine_items[machine_id]
                    current_pos = machine_item.pos()

                    from PyQt5.QtCore import QVariantAnimation, QPointF, QEasingCurve

                    animation_duration_ms = min(int(return_time_hours * 3600000 / 60), 3000)
                    animation_duration_ms = max(animation_duration_ms, 1000)

                    rect = machine_item.boundingRect()
                    offset_x = rect.width() / 2.0
                    offset_y = rect.height() / 2.0

                    animation = QVariantAnimation()
                    animation.setDuration(animation_duration_ms)
                    animation.setStartValue(current_pos)
                    animation.setEndValue(QPointF(warehouse_pos[0] - offset_x, warehouse_pos[1] - offset_y))
                    animation.setEasingCurve(QEasingCurve.Linear)
                    animation.valueChanged.connect(machine_item.setPos)

                    def on_animation_finished():
                        machine_state['current_position'] = warehouse_pos

                    animation.finished.connect(on_animation_finished)
                    animation.start()
                    machine_item._refuel_animation = animation

        except Exception as e:
            logger.error(f"播放农机{machine_id}加油动画时发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _check_refuel_completion(self, current_time: float):
        for machine_id, machine_state in self.machine_states.items():
            if machine_state.get('status') == '加油中':
                refuel_complete_time = machine_state.get('refuel_complete_time')
                if refuel_complete_time and current_time >= refuel_complete_time:
                    if not machine_state.get('refuel_completion_triggered', False):
                        logger.debug(f"检测到农机{machine_id}加油时间已到({refuel_complete_time:.2f}h)，触发完成（备用机制）")

                        self._complete_refuel(machine_id)

    def _complete_refuel(self, machine_id: str):
        try:
            if machine_id not in self.machine_states:
                return

            machine_state = self.machine_states[machine_id]

            if machine_state.get('refuel_completion_triggered', False):
                return

            current_status = machine_state.get('status', '')
            if current_status != '加油中':
                return

            machine_state['refuel_completion_triggered'] = True

            oil_capacity = machine_state.get('oil_capacity', 100.0)
            old_oil = machine_state.get('oil_left', 0.0)
            machine_state['oil_left'] = oil_capacity
            log_msg = f"[INFO] 农机{machine_id}加油完成: 油量 {old_oil:.1f}L -> {oil_capacity:.1f}L"
            logger.debug("%s", log_msg)
            self.info_panel.append_log(log_msg)

            if hasattr(self, 'warehouse_position'):
                machine_state['current_position'] = self.warehouse_position

                if hasattr(self, 'visualization_widget') and self.visualization_widget:
                    if hasattr(self.visualization_widget, 'machine_items') and machine_id in self.visualization_widget.machine_items:
                        machine_item = self.visualization_widget.machine_items[machine_id]
                        warehouse_pos = self.warehouse_position

                        rect = machine_item.boundingRect()
                        offset_x = rect.width() / 2.0
                        offset_y = rect.height() / 2.0
                        machine_item.setPos(warehouse_pos[0] - offset_x, warehouse_pos[1] - offset_y)

                if hasattr(self, 'machine_realtime_positions'):
                    self.machine_realtime_positions[machine_id] = self.warehouse_position

            refuel_plot_idx = machine_state.get('_refuel_plot_idx')
            refuel_field_center = machine_state.get('_refuel_field_center')
            refuel_context = machine_state.get('_refuel_context')

            has_unfinished_task = False
            if refuel_plot_idx:
                if hasattr(self, 'field_states') and refuel_plot_idx in self.field_states:
                    field_state = self.field_states[refuel_plot_idx]
                    field_state['status'] = '空闲'

                    if refuel_context:
                        log_msg = f"[INFO] 保留地块{refuel_plot_idx}的作业进度: {field_state.get('completed_progress', 0.0):.2%}"
                        logger.debug("%s", log_msg)
                        self.info_panel.append_log(log_msg)

                if hasattr(self, 'plot_completion_status') and refuel_plot_idx in self.plot_completion_status:
                    plot_status = self.plot_completion_status[refuel_plot_idx]
                    if 'tasks' in plot_status:
                        for task_type, task_info in plot_status['tasks'].items():
                            if task_info.get('required', False) and not task_info.get('completed', False):
                                has_unfinished_task = True
                                logger.debug(f"地块{refuel_plot_idx}还有未完成的{task_type}任务")

            machine_state['_refuel_plot_idx'] = None
            machine_state['_refuel_field_center'] = None
            machine_state['_refuel_context'] = None

            old_status = machine_state.get('status', '')
            machine_state['status'] = '空闲'
            machine_state['current_task'] = '无'

            machine_state['refuel_complete_time'] = None

            machine_state['remaining_time'] = None

            if has_unfinished_task:
                log_msg = f"[INFO] 农机{machine_id}状态: {old_status} -> 空闲（等待重新分配到地块{refuel_plot_idx}）"
            else:
                log_msg = f"[INFO] 农机{machine_id}状态: {old_status} -> 空闲"
            logger.debug("%s", log_msg)
            self.info_panel.append_log(log_msg)

            if self.dispatch_active:
                self.info_panel.update_machine_status(self.machine_states)

            if hasattr(self, 'visualization_widget') and self.visualization_widget:
                try:
                    self.visualization_widget.set_machine_status(machine_id, '空闲')
                except Exception as e:
                    logger.error(f"更新农机{machine_id}可视化状态失败: {e}")

            if self.realtime_mode and has_unfinished_task:
                log_msg = f"[INFO] 农机{machine_id}加油完成，触发重新分配以继续作业"
                logger.debug("%s", log_msg)
                self.info_panel.append_log(log_msg)
                self.trigger_reallocation(f"农机{machine_id}加油完成")
            elif has_unfinished_task:
                logger.debug(f"农机{machine_id}加油完成，有未完成任务，触发重新分配")
                self.trigger_reallocation(f"农机{machine_id}加油完成")

        except Exception as e:
            logger.error(f"完成农机{machine_id}加油时发生错误: {e}")
            import traceback
            traceback.print_exc()

    def _calculate_distance(self, pos1: tuple, pos2: tuple) -> float:
        try:
            import math
            dx = pos2[0] - pos1[0]
            dy = pos2[1] - pos1[1]
            return math.sqrt(dx * dx + dy * dy)
        except Exception as e:
            logger.error(f"计算距离时发生错误: {e}")
            return 0.0

    def update_fuel_consumption(self, time_delta_hours: float):
        """Only the local playback clock accounts for work fuel. Travel uses distance."""
        if self.client_driven_mode or not math.isfinite(time_delta_hours) or time_delta_hours <= 0:
            return
        now = self.last_update_time
        for machine_id, machine in self.machine_states.items():
            if machine.get("status") != "作业中" or machine.get("paused"):
                continue
            field = self.field_states.get(machine.get("field_id"), {})
            if field.get("paused"):
                continue
            try:
                rate = float(machine["work_fuel"])
                oil = float(machine["oil_left"])
                hours = time_delta_hours
                if now is not None:
                    start = machine.get("start_time")
                    end = machine.get("estimated_completion_time")
                    if start is None and end is not None and machine.get("duration") is not None:
                        start = float(end) - float(machine["duration"])
                    left = max(now - hours, float(start)) if start is not None else now - hours
                    right = min(now, float(end)) if end is not None else now
                    hours = max(0.0, right - left)
                if math.isfinite(rate) and math.isfinite(oil) and rate > 0 and hours > 0:
                    machine["oil_left"] = max(0.0, oil - rate * hours)
            except (KeyError, ValueError, TypeError):
                logger.warning("农机 %s 缺少有效的作业油耗或时间参数", machine_id)

    def _calculate_travel_fuel_consumption(self, machine_id: str, distance_m: float) -> float:
        try:
            if machine_id not in self.machine_states:
                return 0.0

            machine_state = self.machine_states[machine_id]
            road_speed = machine_state.get('road_speed', 25.0)
            road_fuel = machine_state.get('road_fuel', 8.0)

            if distance_m <= 0:
                return 0.0

            distance_km = distance_m / 1000.0
            travel_time_h = distance_km / road_speed if road_speed > 0 else 0

            travel_oil = travel_time_h * road_fuel

            return max(0, travel_oil)

        except Exception as e:
            logger.error(f"计算农机{machine_id}行驶油耗时发生错误: {e}")
            return 0.0

    def _consume_travel_fuel(self, machine_id: str, distance_m: float):
        if self.client_driven_mode:
            return
        try:
            travel_oil = self._calculate_travel_fuel_consumption(machine_id, distance_m)

            if travel_oil > 0 and machine_id in self.machine_states:
                machine_state = self.machine_states[machine_id]
                current_oil = machine_state.get('oil_left', 100.0)
                new_oil = max(0.0, current_oil - travel_oil)
                machine_state['oil_left'] = new_oil

                logger.debug(f"农机{machine_id}行驶{distance_m:.1f}m，油耗{travel_oil:.2f}L，剩余油量: {current_oil:.1f}L -> {new_oil:.1f}L")

                safe_threshold = machine_state.get('safe_oil_threshold', 20.0)
                if new_oil <= safe_threshold:
                    logger.warning(f"农机{machine_id}移动后油量不足（{new_oil:.1f}L <= {safe_threshold:.1f}L），建议加油")

        except Exception as e:
            logger.error(f"消耗农机{machine_id}行驶油量时发生错误: {e}")

    def _get_field_position(self, field_id: str) -> Optional[tuple]:
        try:
            if hasattr(self, 'field_states') and field_id in self.field_states:
                field_data = self.field_states[field_id]

                if 'center' in field_data:
                    return field_data['center']
                elif 'position' in field_data:
                    return field_data['position']
                elif 'polygon' in field_data and field_data['polygon']:
                    polygon = field_data['polygon']
                    if len(polygon) > 0:
                        center_x = sum(p[0] for p in polygon) / len(polygon)
                        center_y = sum(p[1] for p in polygon) / len(polygon)
                        return (center_x, center_y)

            if hasattr(self, 'visualization_widget') and self.visualization_widget:
                if hasattr(self.visualization_widget, 'field_items') and field_id in self.visualization_widget.field_items:
                    field_item = self.visualization_widget.field_items[field_id]
                    pos = field_item.pos()
                    return (pos.x(), pos.y())

            return None

        except Exception as e:
            logger.error(f"获取地块{field_id}位置时发生错误: {e}")
            return None

    def _get_machine_current_position(self, machine_id: str) -> Optional[tuple]:
        try:
            if machine_id in self.machine_states:
                current_pos = self.machine_states[machine_id].get('current_position')
                if current_pos:
                    return current_pos

            if hasattr(self, 'visualization_widget') and self.visualization_widget:
                if hasattr(self.visualization_widget, 'machine_items') and machine_id in self.visualization_widget.machine_items:
                    machine_item = self.visualization_widget.machine_items[machine_id]
                    pos = machine_item.pos()
                    return (pos.x(), pos.y())

            if hasattr(self, 'warehouse_position'):
                return self.warehouse_position

            return None

        except Exception as e:
            logger.error(f"获取农机{machine_id}当前位置时发生错误: {e}")
            return None

    def check_fuel_for_task(self, machine_id: str, field_id: str,
                            estimated_time: float) -> tuple[bool, float]:

        try:
            if machine_id not in self.machine_states:
                logger.warning(f"农机{machine_id}不在machine_states中，无法检查油量")
                return True, 0.0

            machine_state = self.machine_states[machine_id]
            oil_left = machine_state.get('oil_left', 100.0)
            safe_threshold = machine_state.get('safe_oil_threshold', 20.0)
            work_fuel = machine_state.get('work_fuel', 5.0)

            work_oil = work_fuel * estimated_time

            travel_oil = 0.0
            return_oil = 0.0

            start_pos = self._get_machine_current_position(machine_id)
            end_pos = self._get_field_position(field_id)

            if start_pos and end_pos:
                distance_to = self._calculate_distance(start_pos, end_pos)
                travel_oil = self._calculate_travel_fuel_consumption(machine_id, distance_to)

                if hasattr(self, 'warehouse_position') and self.warehouse_position:
                    distance_return = self._calculate_distance(end_pos, self.warehouse_position)
                    return_oil = self._calculate_travel_fuel_consumption(machine_id, distance_return)

            total_oil_needed = work_oil + travel_oil + return_oil

            expected_remaining = oil_left - total_oil_needed

            is_sufficient = expected_remaining >= safe_threshold

            if not is_sufficient:
                logger.warning(f"农机{machine_id}油量不足以完成任务:")
                logger.debug(f"  - 当前油量: {oil_left:.1f}L")
                logger.debug(f"  - 作业油耗: {work_oil:.2f}L")
                logger.debug(f"  - 去程油耗: {travel_oil:.2f}L")
                logger.debug(f"  - 返程油耗: {return_oil:.2f}L")
                logger.debug(f"  - 总计需求: {total_oil_needed:.2f}L")
                logger.debug(f"  - 预计剩余: {expected_remaining:.1f}L < 安全阈值{safe_threshold:.1f}L")
            else:
                logger.debug(f"农机{machine_id}油量检查通过: 当前{oil_left:.1f}L, 预计剩余{expected_remaining:.1f}L")

            return is_sufficient, expected_remaining

        except Exception as e:
            logger.error(f"检查农机{machine_id}油量时发生错误: {e}")
            import traceback
            traceback.print_exc()
            return True, 0.0

    def initialize_path_planner(self, road_network_data: Optional[Dict] = None):
        try:
            if road_network_data and 'road_graph' in road_network_data:
                self.road_graph = RoadGraph.from_dict(road_network_data['road_graph'])
                self.path_planner = PathPlanner(self.road_graph)
                logger.debug(f"路径规划器初始化成功，节点数: {len(self.road_graph.nodes)}")
            else:
                logger.warning("未提供道路网络数据，路径规划功能将不可用")
                self.road_graph = None
                self.path_planner = None

            if road_network_data and 'plot_positions' in road_network_data:
                self.plot_positions = road_network_data['plot_positions']
                logger.debug(f"加载了 {len(self.plot_positions)} 个地块位置")

            if road_network_data and 'warehouse_position' in road_network_data:
                self.warehouse_position = road_network_data['warehouse_position']
                logger.debug(f"仓库位置: {self.warehouse_position}")

        except Exception as e:
            logger.error(f"初始化路径规划器失败: {e}")
            import traceback
            traceback.print_exc()

    def load_warehouse_position(self) -> bool:
        try:
            if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                warehouse = self.field_marking_widget.get_warehouse()
                if warehouse:
                    self.warehouse_position = (warehouse.point.x(), warehouse.point.y())
                    logger.debug(f"已加载仓库位置: {self.warehouse_position}")
                    return True
                else:
                    logger.warning("仓库未标定，请在地块标定选项卡中标定仓库位置")
                    return False
            else:
                logger.warning("无法访问地块标定组件")
                return False
        except Exception as e:
            logger.error(f"加载仓库位置失败: {e}")
            return False

    def calculate_machine_current_position(self, machine_id: str) -> Optional[Tuple[float, float]]:
        try:
            if machine_id in self.machine_realtime_positions:
                return self.machine_realtime_positions[machine_id]

            if machine_id in self.machine_states:
                machine_state = self.machine_states[machine_id]
                if 'current_position' in machine_state:
                    pos = machine_state['current_position']
                    if pos:
                        return pos

                field_id = machine_state.get('field_id')
                status = machine_state.get('status')

                if field_id and status == '作业中':
                    if field_id in self.plot_positions:
                        return self.plot_positions[field_id]
                    elif self.field_marking_widget:
                        field_data = self.field_marking_widget.get_field_data(field_id)
                        if field_data and 'polygon' in field_data:
                            polygon = field_data['polygon']
                            center_x = sum(p.x() for p in polygon) / len(polygon)
                            center_y = sum(p.y() for p in polygon) / len(polygon)
                            return (center_x, center_y)

                elif status == '空闲':
                    if self.warehouse_position:
                        return self.warehouse_position
                    else:
                        logger.warning(f"仓库位置未初始化，农机 {machine_id} 的位置设为 None")

            if self.warehouse_position:
                return self.warehouse_position
            else:
                logger.warning(f"仓库位置未初始化，农机 {machine_id} 的位置设为 None")
                return None

        except Exception as e:
            logger.error(f"计算农机{machine_id}当前位置失败: {e}")
            if self.warehouse_position:
                return self.warehouse_position
            else:
                logger.warning(f"仓库位置未初始化，农机 {machine_id} 的位置设为 None")
                return None

    def calculate_field_entrance_position(self, field_id: int,
                                         from_position: Optional[Tuple[float, float]] = None) -> Optional[Tuple[float, float]]:

        try:
            if field_id in self.field_entry_points:
                return self.field_entry_points[field_id]

            if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                field_data = self.field_marking_widget.get_field_data(field_id)
                if field_data:
                    if 'entry_point' in field_data and field_data['entry_point'] is not None:
                        entry_point = field_data['entry_point']
                        return (entry_point.x(), entry_point.y())

                    if 'polygon' in field_data:
                        polygon = field_data['polygon']
                        if from_position and len(polygon) > 0:
                            from_qpoint = QPointF(from_position[0], from_position[1])
                            min_dist = float('inf')
                            closest_point = polygon[0]

                            for point in polygon:
                                dist = (point.x() - from_qpoint.x())**2 + (point.y() - from_qpoint.y())**2
                                if dist < min_dist:
                                    min_dist = dist
                                    closest_point = point

                            entry_pos = (closest_point.x(), closest_point.y())
                            self.field_entry_points[field_id] = entry_pos
                            return entry_pos

                        if polygon:
                            return (polygon[0].x(), polygon[0].y())

            if field_id in self.plot_positions:
                return self.plot_positions[field_id]

            return None

        except Exception as e:
            logger.error(f"计算地块{field_id}入口坐标失败: {e}")
            return None

    def plan_path_for_machine(self, machine_id: str,
                             from_position: Tuple[float, float],
                             to_position: Tuple[float, float]) -> Optional[Dict]:

        try:
            road_speed = self._get_machine_road_speed(machine_id)

            if not self.path_planner or not self.road_graph:
                distance = calculate_distance(from_position, to_position)
                estimated_time = distance / (road_speed * 1000)

                return {
                    'distance': distance,
                    'estimated_time': estimated_time,
                    'path_points': [from_position, to_position],
                    'from_position': from_position,
                    'to_position': to_position,
                    'path_type': 'straight'
                }

            from_point = QPointF(from_position[0], from_position[1])
            to_point = QPointF(to_position[0], to_position[1])

            from_node_id = self._find_closest_road_node(from_point)
            to_node_id = self._find_closest_road_node(to_point)

            if not from_node_id or not to_node_id:
                distance = calculate_distance(from_position, to_position)
                estimated_time = distance / (road_speed * 1000)

                return {
                    'distance': distance,
                    'estimated_time': estimated_time,
                    'path_points': [from_position, to_position],
                    'from_position': from_position,
                    'to_position': to_position,
                    'path_type': 'straight'
                }

            path_info = self.path_planner.find_shortest_path(from_node_id, to_node_id)

            if not path_info or 'path_points' not in path_info:
                distance = calculate_distance(from_position, to_position)
                estimated_time = distance / (road_speed * 1000)

                return {
                    'distance': distance,
                    'estimated_time': estimated_time,
                    'path_points': [from_position, to_position],
                    'from_position': from_position,
                    'to_position': to_position,
                    'path_type': 'straight'
                }

            full_path_points = [from_position]

            for point in path_info['path_points']:
                full_path_points.append((point.x(), point.y()))

            full_path_points.append(to_position)

            pixels_per_meter = 1.0
            if hasattr(self, 'field_marking_widget') and self.field_marking_widget:
                scale_config = self.field_marking_widget.get_scale_config()
                if scale_config:
                    pixels_per_meter = scale_config.get('pixels_per_meter', 1.0)

            if len(path_info['path_points']) > 0:
                first_road_point = path_info['path_points'][0]
                extra_dist_start = self._calculate_point_distance(from_point, first_road_point)
                extra_dist_start_meters = extra_dist_start / pixels_per_meter if pixels_per_meter > 0 else extra_dist_start

                last_road_point = path_info['path_points'][-1]
                extra_dist_end = self._calculate_point_distance(last_road_point, to_point)
                extra_dist_end_meters = extra_dist_end / pixels_per_meter if pixels_per_meter > 0 else extra_dist_end
            else:
                extra_dist_start_meters = 0
                extra_dist_end_meters = 0

            total_distance = path_info['distance'] + extra_dist_start_meters + extra_dist_end_meters

            estimated_time = total_distance / (road_speed * 1000)

            return {
                'distance': total_distance,
                'estimated_time': estimated_time,
                'path_points': full_path_points,
                'from_position': from_position,
                'to_position': to_position,
                'path_type': 'road_network'
            }

        except Exception as e:
            logger.error(f"为农机{machine_id}规划路径失败: {e}")
            import traceback
            traceback.print_exc()

            try:
                road_speed = self._get_machine_road_speed(machine_id)
                distance = calculate_distance(from_position, to_position)
                estimated_time = distance / (road_speed * 1000)

                return {
                    'distance': distance,
                    'estimated_time': estimated_time,
                    'path_points': [from_position, to_position],
                    'from_position': from_position,
                    'to_position': to_position,
                    'path_type': 'straight'
                }
            except:
                return None

    def _get_machine_road_speed(self, machine_id: str) -> float:
        try:
            if self.schedule_data and machine_id in self.schedule_data.initial_machines:
                machine_info = self.schedule_data.initial_machines[machine_id]
                return machine_info.get('road_speed', 20)

            return 20.0
        except Exception as e:
            return 20.0

    def _find_closest_road_node(self, position: QPointF) -> Optional[str]:
        try:
            if not self.road_graph or not self.road_graph.nodes:
                return None

            min_distance = float('inf')
            closest_node_id = None

            for node_id, node in self.road_graph.nodes.items():
                dx = node.position.x() - position.x()
                dy = node.position.y() - position.y()
                distance = (dx * dx + dy * dy) ** 0.5

                if distance < min_distance:
                    min_distance = distance
                    closest_node_id = node_id

            return closest_node_id

        except Exception as e:
            logger.error(f"查找最近道路节点失败: {e}")
            return None

    def _calculate_point_distance(self, p1: QPointF, p2: QPointF) -> float:
        dx = p1.x() - p2.x()
        dy = p1.y() - p2.y()
        return (dx * dx + dy * dy) ** 0.5

    @staticmethod
    def _format_current_task(task_type_en, field_id: int) -> str:
        task_type_mapping = {
            'tillage': '旋耕起垄',
            'fertilization': '施肥',
            'sowing': '播种',
            'pest_control': '植保'
        }

        if isinstance(task_type_en, list):
            task_names = [task_type_mapping.get(t, t) for t in task_type_en]
            task_name_cn = '、'.join(task_names)
        else:
            task_name_cn = task_type_mapping.get(task_type_en, task_type_en)

        return f'{task_name_cn}(地块{field_id})' if field_id is not None else task_name_cn

    @staticmethod
    def _infer_task_type_from_machine(machine_id: str) -> str:
        machine_to_task = {
            '旋耕起垄': 'tillage',
            '旋耕': 'tillage',
            '施肥': 'fertilization',
            '播种': 'sowing',
            '植保': 'pest_control'
        }

        for keyword, task_type in machine_to_task.items():
            if keyword in machine_id:
                return task_type

        return None

    def scan_allocated_plots_for_missing_tasks(self) -> List[int]:
        plots_with_missing_tasks = []

        if not hasattr(self, 'allocated_plots') or not self.allocated_plots:
            return plots_with_missing_tasks

        for plot_idx in list(self.allocated_plots):
            missing_tasks = self.get_missing_task_types(plot_idx)

            if missing_tasks:
                plots_with_missing_tasks.append(plot_idx)
                logger.debug(f"[扫描] 地块{plot_idx}在已分配列表中但缺少任务: {missing_tasks}")

        return plots_with_missing_tasks

    def get_missing_task_types(self, plot_idx: int) -> List[str]:
        if not hasattr(self, 'plot_completion_status') or not self.plot_completion_status:
            return []

        if plot_idx not in self.plot_completion_status:
            return []

        status = self.plot_completion_status[plot_idx]
        missing_tasks = []

        if 'tasks' in status:
            working_machines_capabilities = set()
            if hasattr(self, 'machine_states'):
                for machine_id, machine_state in self.machine_states.items():
                    current_field = machine_state.get('current_field')
                    field_id = machine_state.get('field_id')
                    status_val = machine_state.get('status')

                    is_working_on_plot = False
                    if status_val in ['作业中', '移动中']:
                        if current_field == plot_idx or field_id == plot_idx:
                            is_working_on_plot = True

                    if is_working_on_plot:
                        machine_type = machine_state.get('type', '')
                        capabilities = get_machine_capabilities(machine_type)
                        if capabilities:
                            for task_type, can_do in capabilities.items():
                                if can_do and task_type in ['tillage', 'fertilization', 'sowing', 'pest_control']:
                                    working_machines_capabilities.add(task_type)

            for task_type, task_info in status['tasks'].items():
                if task_info.get('required', False) and not task_info.get('completed', False):
                    if task_info.get('paused', False):
                        missing_tasks.append(task_type)
                        continue

                    if task_info.get('in_progress', False):
                        continue

                    if task_type in working_machines_capabilities:
                        continue

                    missing_tasks.append(task_type)

        return missing_tasks

    def get_waiting_plots(self) -> List[int]:
        waiting_plots = set()

        if self.field_states:
            for field_id, field_state in self.field_states.items():
                status = field_state.get('status', '')
                machines = field_state.get('machines', [])

                if status == '等待':
                    waiting_plots.add(field_id)

                elif hasattr(self, 'waiting_to_start_plots') and field_id in self.waiting_to_start_plots:
                    waiting_plots.add(field_id)

                elif status == '作业中':
                    missing_tasks = self.get_missing_task_types(field_id)
                    if missing_tasks:
                        waiting_plots.add(field_id)

                elif status == '空闲' and machines:
                    missing_tasks = self.get_missing_task_types(field_id)
                    if missing_tasks:
                        waiting_plots.add(field_id)

                elif status in ['未分配', ''] or (not field_state.get('machines') and status != '已完成'):
                    waiting_plots.add(field_id)

        elif hasattr(self, 'allocated_plots') and hasattr(self, 'plot_completion_status'):
            for plot_idx in list(self.allocated_plots):
                if plot_idx in self.plot_completion_status and 'tasks' in self.plot_completion_status[plot_idx]:
                    missing_tasks = self.get_missing_task_types(plot_idx)
                    if missing_tasks:
                        waiting_plots.add(plot_idx)
        return sorted(list(waiting_plots))

    def sync_field_machine_states(self):
        if not hasattr(self, 'field_states') or not self.field_states:
            return

        if not hasattr(self, 'machine_states') or not self.machine_states:
            return

        field_to_machines = {}
        for machine_id, machine_state in self.machine_states.items():
            status = machine_state.get('status')
            if status in ['作业中', '移动中']:
                field_id = machine_state.get('current_field') or machine_state.get('field_id')
                if field_id:
                    if field_id not in field_to_machines:
                        field_to_machines[field_id] = []
                    field_to_machines[field_id].append(machine_id)

        inconsistencies = []
        for field_id, field_state in self.field_states.items():
            field_status = field_state.get('status', '')
            field_machines = field_state.get('machines', [])

            working_machines = field_to_machines.get(field_id, [])

            if working_machines and field_status != '作业中':
                inconsistencies.append({
                    'field_id': field_id,
                    'issue': f"地块状态为'{field_status}'，但有农机{working_machines}正在作业",
                    'fix': '更新地块状态为"作业中"'
                })
                field_state['status'] = '作业中'
                logger.debug(f"[SYNC] 地块{field_id}: 状态 '{field_status}' -> '作业中' (有农机{working_machines}作业)")

            elif field_status == '作业中' and not working_machines:
                missing_tasks = self.get_missing_task_types(field_id)
                if missing_tasks:
                    inconsistencies.append({
                        'field_id': field_id,
                        'issue': f"地块状态为'作业中'，但没有农机作业，且有缺失任务{missing_tasks}",
                        'fix': '更新地块状态为"空闲"'
                    })
                    field_state['status'] = '空闲'
                    logger.debug(f"[SYNC] 地块{field_id}: 状态 '作业中' -> '空闲' (无农机作业，有缺失任务{missing_tasks})")
                else:
                    inconsistencies.append({
                        'field_id': field_id,
                        'issue': f"地块状态为'作业中'，但没有农机作业，且无缺失任务",
                        'fix': '更新地块状态为"已完成"'
                    })
                    field_state['status'] = '已完成'
                    logger.debug(f"[SYNC] 地块{field_id}: 状态 '作业中' -> '已完成' (无农机作业，无缺失任务)")

            if set(field_machines) != set(working_machines):
                if working_machines:
                    field_state['machines'] = working_machines
                    logger.debug(f"[SYNC] 地块{field_id}: 更新农机列表 {field_machines} -> {working_machines}")

        if inconsistencies:
            logger.debug(f"[SYNC] 发现 {len(inconsistencies)} 个状态不一致问题，已自动修复")
        else:
            logger.debug(f"[SYNC] 状态检查完成，未发现不一致")

        if hasattr(self, 'plot_completion_status') and self.plot_completion_status:
            for field_id, machines in field_to_machines.items():
                if field_id in self.plot_completion_status:
                    status = self.plot_completion_status[field_id]
                    if 'tasks' in status:
                        working_capabilities = set()
                        for machine_id in machines:
                            task_types = self._get_task_types_for_machine_id(machine_id)
                            working_capabilities.update(task_types)

                        for task_type in ['tillage', 'fertilization', 'sowing']:
                            if task_type in status['tasks']:
                                task_info = status['tasks'][task_type]

                                if not task_info.get('completed', False):
                                    should_be_in_progress = task_type in working_capabilities
                                    current_in_progress = task_info.get('in_progress', False)

                                    if should_be_in_progress != current_in_progress:
                                        task_info['in_progress'] = should_be_in_progress
                                        task_name_cn = {'tillage': '旋耕起垄', 'fertilization': '施肥', 'sowing': '播种'}
                                        logger.debug(f"[SYNC] 地块{field_id}的{task_name_cn.get(task_type, task_type)}任务: "
                                              f"in_progress {current_in_progress} -> {should_be_in_progress} "
                                              f"(农机{machines}能力: {working_capabilities})")

    def count_idle_machines(self) -> int:
        idle_count = 0

        if self.machine_states:
            for machine_state in self.machine_states.values():
                status = machine_state.get('status', '')
                if status == '空闲':
                    idle_count += 1

        return idle_count

    def sync_machine_status_from_cloud(self):
        import farm_inputs.farm_resources_config as frc

        existing_types = {
            state.get('type', '') for state in self.machine_states.values()
        }

        for config_key, machine_config in frc.MACHINE_CAPACITY_CONFIG.items():
            machine_name = machine_config.get('name', '')
            if not machine_name:
                continue

            capacity = machine_config.get('capacity', 0)
            if capacity <= 0:
                continue

            if machine_name in existing_types:
                continue

            oil_capacity = machine_config.get('oil_capacity') or 100.0
            road_fuel = machine_config.get('road_fuel')
            road_speed = machine_config.get('road_speed')
            work_fuel = machine_config.get('work_fuel')
            work_speed = machine_config.get('work_speed_range', [5.0])[0]
            safe_oil_threshold = machine_config.get('safe_oil_threshold') or 20.0
            refuel_time = machine_config.get('refuel_time') or 0.5

            for i in range(1, capacity + 1):
                machine_id = f"{machine_name}{i}"
                if machine_id in self.machine_states:
                    continue

                self.machine_states[machine_id] = {
                    'name': machine_id,
                    'model': machine_name,
                    'type': machine_name,
                    'status': '空闲',
                    'current_task': '无',
                    'field_id': None,
                    'remaining_time': 0.0,
                    'estimated_completion_time': None,
                    'duration': None,
                    'start_time': None,
                    'next_field': None,
                    'next_task': None,
                    'next_path': None,
                    'oil_left': oil_capacity,
                    'oil_capacity': oil_capacity,
                    'safe_oil_threshold': safe_oil_threshold,
                    'refuel_time': refuel_time,
                    'road_fuel': road_fuel,
                    'road_speed': road_speed,
                    'work_fuel': work_fuel,
                    'work_speed': work_speed,
                    'current_position': None,
                    '_refuel_plot_idx': None,
                    '_refuel_field_center': None,
                }
                logger.debug(f"sync_machine_status_from_cloud: 从配置补充农机 {machine_id} ({machine_name})")

    def get_available_machines(self) -> Dict[str, List]:
        available_machines = {}

        if not self.machine_states:
            return available_machines

        for machine_id, machine_state in self.machine_states.items():
            status = machine_state.get('status', '')

            machine_name = machine_state.get('name', machine_id)

            if status in ['空闲', '作业中', '加油中']:
                machine_type = machine_state.get('type')

                if not machine_type:
                    if '旋耕起垄施肥播种一体机' in machine_name:
                        machine_type = '旋耕起垄施肥播种一体机'
                    elif '旋耕起垄施肥一体机' in machine_name:
                        machine_type = '旋耕起垄施肥一体机'
                    elif '施肥播种一体机' in machine_name:
                        machine_type = '施肥播种一体机'
                    elif '旋耕起垄机' in machine_name:
                        machine_type = '旋耕起垄机'
                    elif '施肥机' in machine_name:
                        machine_type = '施肥机'
                    elif '播种机' in machine_name:
                        machine_type = '播种机'
                    elif '无人机' in machine_name:
                        machine_type = '无人机'
                    elif '植保机' in machine_name:
                        machine_type = '植保机'
                    elif '带存储装置收获机' in machine_name:
                        machine_type = '带存储装置收获机'
                    elif '收获机' in machine_name:
                        machine_type = '收获机'
                    else:
                        continue

                if machine_type not in available_machines:
                    available_machines[machine_type] = []

                main_window_self = self

                def get_default_work_speed(machine_type_name):
                    type_to_config_key = {
                        '旋耕起垄施肥播种一体机': 'cfs_machine',
                        '旋耕起垄施肥一体机': 'cf_machine',
                        '施肥播种一体机': 'fs_machine',
                        '旋耕起垄机': 'cultivator_machine',
                        '施肥机': 'fertilizer_machine',
                        '播种机': 'seeder_machine',
                        '无人机': 'wrj_machine',
                        '植保机': 'zb_machine',
                        '收获机': 'harvester_n_machine',
                        '带存储装置收获机': 'harvester_machine',
                    }
                    config_key = type_to_config_key.get(machine_type_name)
                    if config_key and config_key in farm_resources_config.MACHINE_CAPACITY_CONFIG:
                        config = farm_resources_config.MACHINE_CAPACITY_CONFIG[config_key]
                        work_speed_range = config.get('work_speed_range', [5.0])
                        return work_speed_range[0]
                    return 5.0

                class SimpleMachine:
                    def __init__(self, machine_id, machine_name, machine_state):
                        self.machine_id = machine_id
                        self.name1 = machine_name
                        self.ID = machine_type

                        if status == '作业中':
                            self.status = MACHINE_STATUS_WORKING
                        elif status == '加油中':
                            self.status = MACHINE_STATUS_REFUELING
                        else:
                            self.status = MACHINE_STATUS_IDLE
                        self.current_position = main_window_self.calculate_machine_current_position(machine_id)

                        default_work_speed = get_default_work_speed(machine_type)
                        self.work_speed = machine_state.get('work_speed', default_work_speed)
                        self.road_speed = machine_state.get('road_speed', 20)
                        self.oil_left = machine_state.get('oil_left', 20.0)
                        self.oil_max = machine_state.get('oil_max', 20.0)

                        if 'current_task' in machine_state and machine_state['current_task']:
                            raw_current_task = machine_state['current_task']
                            plot_idx = machine_state.get('field_id')

                            def _to_hashable_keys(value):
                                if value is None:
                                    return []
                                if isinstance(value, (list, tuple)):
                                    keys = []
                                    for item in value:
                                        keys.extend(_to_hashable_keys(item))
                                    return keys
                                return [str(value)]

                            if isinstance(raw_current_task, dict):
                                plot_idx = raw_current_task.get('plot_id', machine_state.get('field_id'))
                                task_keys = _to_hashable_keys(raw_current_task.get('task_type'))
                            else:
                                task_keys = _to_hashable_keys(raw_current_task)

                            if not task_keys:
                                task_keys = ['unknown']

                            self.current_tasks = {
                                tk: {
                                    'plot_idx': plot_idx,
                                    'remaining_time': machine_state.get('remaining_time', 0)
                                }
                                for tk in task_keys
                            }
                        else:
                            self.current_tasks = {}

                        self.remaining_time = machine_state.get('remaining_time')

                        if self.remaining_time is None and self.current_tasks:
                            for task_info in self.current_tasks.values():
                                if 'completion_time' in task_info:
                                    self.remaining_time = task_info['completion_time']
                                    break

                                elif 'start_time' in task_info and 'work_time' in task_info:
                                    self.remaining_time = task_info['start_time'] + task_info['work_time']
                                    break

                        if status == '加油中':
                            self.refuel_complete_time = machine_state.get('refuel_complete_time')

                            if self.refuel_complete_time is not None:
                                self.remaining_time = self.refuel_complete_time

                available_machines[machine_type].append(SimpleMachine(machine_id, machine_name, machine_state))
        return available_machines

    def trigger_reallocation(self, reason: str = "手动触发"):
        try:
            if getattr(self, '_dispatch_completion_handled', False):
                logger.debug(f"当天任务已完成，忽略重新分配触发: {reason}")
                return

            if not self.realtime_mode:
                logger.debug(f"实时调度模式未启用，跳过重新分配 ({reason})")
                return

            if not hasattr(self, 'plot_completion_status'):
                logger.warning("self.plot_completion_status不存在，可能未执行初始调度")
                logger.debug("[HINT] 请先执行初始调度（实时调度），或检查plot_completion_status的初始化")
                return

            if not self.plot_completion_status:
                logger.warning("self.plot_completion_status为空字典，无法进行重新分配")
                logger.debug("[HINT] 请先执行初始调度（实时调度），或检查plot_completion_status的初始化")
                return

            if len(self.plot_completion_status) <= 10:
                for plot_id in sorted(self.plot_completion_status.keys()):
                    status = self.plot_completion_status[plot_id]
                    if 'tasks' in status:
                        missing = []
                        for task_type, task_info in status['tasks'].items():
                            if task_info.get('required') and not task_info.get('completed'):
                                if not task_info.get('in_progress'):
                                    missing.append(task_type)
                        if missing:
                            logger.debug(f"  - 地块{plot_id}: 缺失任务={missing}")

            logger.debug(f"  - self.schedule_data 存在: {hasattr(self, 'schedule_data')}")
            if hasattr(self, 'schedule_data') and self.schedule_data:
                logger.debug(f"  - self.schedule_data.fields 数量: {len(self.schedule_data.fields)}")
            logger.debug(f"  - self.field_states 存在: {hasattr(self, 'field_states')}")
            if hasattr(self, 'field_states') and self.field_states:
                logger.debug(f"  - self.field_states 数量: {len(self.field_states)}")
            logger.debug(f"  - self.plot_completion_status 存在: {hasattr(self, 'plot_completion_status')}")
            if hasattr(self, 'plot_completion_status') and self.plot_completion_status:
                logger.debug(f"  - self.plot_completion_status 数量: {len(self.plot_completion_status)}")

            self.sync_field_machine_states()

            logger.debug(f"\n{'='*60}")
            logger.debug(f"触发重新调度分配 - 原因: {reason}")
            logger.debug(f"{'='*60}")

            available_machines = self.get_available_machines()
            waiting_plots = self.get_waiting_plots()

            plots_with_missing_tasks = self.scan_allocated_plots_for_missing_tasks()
            if plots_with_missing_tasks:
                logger.debug(f"[扫描] 发现 {len(plots_with_missing_tasks)} 个已分配地块有缺失任务: {plots_with_missing_tasks}")

                for plot_idx in plots_with_missing_tasks:
                    if plot_idx not in waiting_plots:
                        waiting_plots.append(plot_idx)
                        logger.debug(f"  → 地块{plot_idx}加入等待队列")

            if not waiting_plots:
                if self._finalize_realtime_dispatch_if_complete(
                    waiting_plots=waiting_plots,
                    reason=reason
                ):
                    return
                logger.debug("[INFO] 没有等待分配的地块，无需重新调度")
                return

            if not available_machines:
                logger.debug("[INFO] 没有可用的农机，无法进行调度")
                return

            logger.debug(f"当前状态：")
            logger.debug(f"  - 等待地块数: {len(waiting_plots)} - {waiting_plots}")
            logger.debug(f"  - 可用农机类型数: {len(available_machines)}")
            for machine_type, machines in available_machines.items():
                logger.debug(f"    * {machine_type}: {len(machines)}台")

            plot_areas = []

            if self.field_states:
                max_field_id = max(self.field_states.keys()) if self.field_states else 0

                plot_areas = [0.0] * (max_field_id + 1)

                for field_id in range(1, max_field_id + 1):
                    if field_id in self.field_states:
                        field_state = self.field_states[field_id]
                        base_area = field_state.get('area', 0.0)

                        if hasattr(self, 'plot_completion_status') and \
                           field_id in self.plot_completion_status and \
                           'tasks' in self.plot_completion_status[field_id]:
                            missing_tasks = self.get_missing_task_types(field_id)

                            if missing_tasks:
                                remaining_areas = []
                                for task_type in missing_tasks:
                                    if task_type in self.plot_completion_status[field_id]['tasks']:
                                        task_info = self.plot_completion_status[field_id]['tasks'][task_type]
                                        remaining_area = task_info.get('remaining_area', base_area)
                                        remaining_areas.append(remaining_area)

                                if remaining_areas:
                                    max_remaining = max(remaining_areas)
                                    plot_areas[field_id] = max_remaining
                                    task_names = {'fertilization': '施肥', 'sowing': '播种', 'tillage': '旋耕起垄', 'pest_control': '植保'}

                                    logger.debug(f"  [面积修正] 地块{field_id}: ")
                                    for task_type in missing_tasks:
                                        if task_type in self.plot_completion_status[field_id]['tasks']:
                                            task_info = self.plot_completion_status[field_id]['tasks'][task_type]
                                            remaining_area = task_info.get('remaining_area', base_area)
                                            task_name = task_names.get(task_type, task_type)
                                            logger.debug(f"    {task_name}： {base_area}亩 → {remaining_area:.2f}亩")

                                    missing_names = [task_names.get(t, t) for t in missing_tasks]
                                    logger.debug(f"    （缺失：{missing_names}）")
                                else:
                                    plot_areas[field_id] = base_area
                            else:
                                plot_areas[field_id] = base_area
                        else:
                            plot_areas[field_id] = base_area
                    else:
                        logger.warning(f"地块{field_id}不在field_states中，设置为0")
                        plot_areas[field_id] = 0.0

            elif self.schedule_data:
                max_field_id = max(self.schedule_data.fields.keys()) if self.schedule_data.fields else 0

                plot_areas = [0.0] * (max_field_id + 1)

                for field_id in range(1, max_field_id + 1):
                    if field_id in self.schedule_data.fields:
                        field_info = self.schedule_data.fields[field_id]

                        if hasattr(self, 'plot_completion_status') and \
                           field_id in self.plot_completion_status and \
                           'tasks' in self.plot_completion_status[field_id]:
                            missing_tasks = self.get_missing_task_types(field_id)

                            if missing_tasks:
                                remaining_areas = []
                                for task_type in missing_tasks:
                                    if task_type in self.plot_completion_status[field_id]['tasks']:
                                        task_info = self.plot_completion_status[field_id]['tasks'][task_type]
                                        remaining_area = task_info.get('remaining_area', field_info.area)
                                        remaining_areas.append(remaining_area)

                                if remaining_areas:
                                    max_remaining = max(remaining_areas)
                                    plot_areas[field_id] = max_remaining

                                    task_names = {'fertilization': '施肥', 'sowing': '播种', 'tillage': '旋耕起垄', 'pest_control': '植保'}
                                    logger.debug(f"  [面积修正] 地块{field_id}: ")
                                    for task_type in missing_tasks:
                                        if task_type in self.plot_completion_status[field_id]['tasks']:
                                            task_info = self.plot_completion_status[field_id]['tasks'][task_type]
                                            remaining_area = task_info.get('remaining_area', field_info.area)
                                            task_name = task_names.get(task_type, task_type)
                                            logger.debug(f"    {task_name}： {field_info.area}亩 → {remaining_area:.2f}亩")

                                    missing_names = [task_names.get(t, t) for t in missing_tasks]
                                    logger.debug(f"    （缺失：{missing_names}）")
                                else:
                                    plot_areas[field_id] = field_info.area
                            else:
                                plot_areas[field_id] = field_info.area
                        else:
                            plot_areas[field_id] = field_info.area
                    else:
                        logger.warning(f"地块{field_id}不在schedule_data.fields中，设置为0")
                        plot_areas[field_id] = 0.0
            else:
                logger.debug("[ERROR] field_states和schedule_data都未初始化，无法构建plot_areas")
                return

            current_time = 0.0
            if hasattr(self.animation_controller, 'current_time'):
                current_time = self.animation_controller.current_time

            logger.debug(f"当前回放时间: {current_time:.2f}小时")

            logger.debug(f"调用ALNS算法计算调度方案...")

            all_machines_dict = {}
            if self.schedule_data and hasattr(self.schedule_data, 'all_machines'):
                for machine_type, machines in self.schedule_data.all_machines.items():
                    all_machines_dict[machine_type] = machines
            else:
                all_machines_dict = available_machines

            waiting_to_start_plots = []
            if hasattr(self, 'waiting_to_start_plots'):
                waiting_to_start_plots = list(self.waiting_to_start_plots)

            _ma_state_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Agents", "master_agent_state.json")
            _operation_scenario = 'routine'
            try:
                _ma_state = read_json_dict(_ma_state_file)
                if _ma_state:
                    _operation_scenario = _ma_state.get('operation_scenario', 'routine')
            except Exception:
                pass
            logger.debug(f"重新调度：使用作业场景 '{_operation_scenario}'（来自 master agent 自主判断）")

            current_phase = getattr(self, 'current_dispatch_phase', 'tillage_sowing')
            if current_phase == 'field_management':
                logger.debug("[INFO] 重新调度：当前为田间管理阶段，使用 guan_algorithm")
                allocation_result = plan_ui_horizon(get_guan_allocation_result,
                    available_machines=available_machines,
                    waiting_plots=waiting_plots,
                    plot_areas=plot_areas,
                    current_time=current_time,
                    plot_positions=self.plot_positions,
                    plot_completion_status=getattr(self, 'plot_completion_status', None),
                    verbose=True,
                    enable_reallocation=True,
                    waiting_to_start_plots=waiting_to_start_plots if waiting_to_start_plots else None,
                    all_machines_dict=all_machines_dict,
                    operation_scenario=_operation_scenario
                )
                if not allocation_result:
                    logger.warning("guan_algorithm未返回分配方案")
                    return
                logger.debug(f"guan_algorithm完成，分配了 {len(allocation_result)} 个地块")
            elif current_phase == 'harvest':
                logger.debug("[INFO] 重新调度：当前为采收阶段，使用 shou_algorithm")
                allocation_result = plan_ui_horizon(get_shou_allocation_result,
                    available_machines=available_machines,
                    waiting_plots=waiting_plots,
                    plot_areas=plot_areas,
                    current_time=current_time,
                    plot_positions=self.plot_positions,
                    plot_completion_status=getattr(self, 'plot_completion_status', None),
                    verbose=True,
                    enable_reallocation=True,
                    waiting_to_start_plots=waiting_to_start_plots if waiting_to_start_plots else None,
                    all_machines_dict=all_machines_dict,
                    operation_scenario=_operation_scenario
                )
                if not allocation_result:
                    logger.warning("shou_algorithm未返回分配方案")
                    return
                logger.debug(f"shou_algorithm完成，分配了 {len(allocation_result)} 个地块")
            else:
                logger.debug("[INFO] 重新调度：当前为耕整播种阶段，使用 tillage_algorithm")
                allocation_result = plan_ui_horizon(get_tillage_allocation_result,
                    available_machines=available_machines,
                    waiting_plots=waiting_plots,
                    plot_areas=plot_areas,
                    current_time=current_time,
                    plot_positions=self.plot_positions,
                    plot_completion_status=getattr(self, 'plot_completion_status', None),
                    verbose=True,
                    enable_reallocation=True,
                    waiting_to_start_plots=waiting_to_start_plots if waiting_to_start_plots else None,
                    all_machines_dict=all_machines_dict,
                    operation_scenario=_operation_scenario
                )
                if not allocation_result:
                    logger.warning("ALNS算法未返回分配方案")
                    return
                logger.debug(f"ALNS算法完成，分配了 {len(allocation_result)} 个地块")

            self._apply_allocation_result(allocation_result)

            self._start_realtime_animations(allocation_result)

            logger.debug(f"重新调度分配完成")
            logger.debug(f"{'='*60}\n")

        except Exception as e:
            logger.error(f"触发重新调度分配失败: {e}")
            import traceback
            traceback.print_exc()

    def _apply_allocation_result(self, allocation_result: Dict):
        logger.debug(f"\n{'='*60}")
        logger.debug(f"开始应用ALNS算法分配结果...")
        logger.debug(f"需要应用分配的地块数量: {len(allocation_result)}")

        involved_machines = set()
        total_tasks = 0
        for plot_id, tasks in allocation_result.items():
            for task_type, task_info in tasks.items():
                machine = task_info.get('machine_materials')
                if machine:
                    machine_name = getattr(machine, 'name1', '未知农机')
                    involved_machines.add(machine_name)
                total_tasks += 1

        logger.debug(f"涉及的农机数量: {len(involved_machines)}")
        logger.debug(f"涉及的农机: {', '.join(sorted(involved_machines))}")
        logger.debug(f"总任务数量: {total_tasks}")
        logger.debug(f"{'='*60}\n")
        self._register_dispatch_machines_from_allocation(allocation_result)

        try:
            for plot_id, tasks in allocation_result.items():
                logger.debug(f"\n[地块{plot_id}] 应用分配方案:")

                for task_type, task_info in tasks.items():
                    machine = task_info.get('machine_materials')
                    machine_id = task_info.get('machine_id')
                    machine_name = task_info.get('machine_name', '未知')

                    logger.debug(f"  任务: {task_info.get('task_name_cn', task_type)}")
                    logger.debug(f"    农机ID: {machine_id}")
                    logger.debug(f"    农机名称: {machine_name}")
                    logger.debug(f"    开始时间: {task_info.get('start_time', 0):.2f}h")
                    logger.debug(f"    完成时间: {task_info.get('completion_time', 0):.2f}h")

                    if not machine_id:
                        if machine and hasattr(machine, 'machine_id'):
                            machine_id = machine.machine_id
                        elif machine and hasattr(machine, 'name1'):
                            machine_id = machine.name1
                        else:
                            logger.debug(f"    [WARNING] 无法获取农机ID，跳过任务")
                            continue

                    from_position = self.calculate_machine_current_position(machine_id)

                    to_position = None

                    if hasattr(self, 'field_marking_widget') and self.field_marking_widget and \
                       hasattr(self.field_marking_widget, 'field_entry_manager') and \
                       self.field_marking_widget.field_entry_manager:
                        try:
                            entry_result = self.field_marking_widget.field_entry_manager.get_or_compute_entry(
                                plot_id,
                                QPointF(from_position[0], from_position[1]),
                                self.visualization_widget,
                                start_progress=0.0
                            )
                            if entry_result:
                                entry_point, road_point, work_start_point, segment_info = entry_result
                                to_position = (entry_point.x(), entry_point.y())
                                logger.debug(f"      - 道路入口点: ({road_point.x():.1f}, {road_point.y():.1f})")
                                logger.debug(f"      - 地块边界入口: ({entry_point.x():.1f}, {entry_point.y():.1f})")
                                logger.debug(f"      - 作业起点: ({work_start_point.x():.1f}, {work_start_point.y():.1f})")
                            else:
                                logger.debug(f"    [WARNING] FieldEntryManager 返回 None，使用回退方案")
                        except Exception as e:
                            logger.debug(f"    [WARNING] FieldEntryManager 计算失败: {e}，使用回退方案")

                    if to_position is None:
                        to_position = self.calculate_field_entrance_position(plot_id, from_position)

                    if from_position and to_position:
                        path_info = self.plan_path_for_machine(
                            machine_id, from_position, to_position
                        )

                        if path_info:
                            logger.debug(f"    路径距离: {path_info['distance']:.1f}米")
                            logger.debug(f"    预估时间: {path_info['estimated_time']*60:.1f}分钟")

                            if hasattr(self, 'visualization_widget'):
                                self.visualization_widget.show_planned_path(
                                    machine_id,
                                    path_info['path_points'],
                                    plot_id
                                )
                        else:
                            logger.debug(f"    [WARNING] path_info 为空")
                    else:
                        logger.debug(f"    [WARNING] from_position 或 to_position 为空")

                    if hasattr(self, 'machine_states') and machine_id in self.machine_states:
                        start_time = task_info.get('start_time', 0)
                        completion_time = task_info.get('completion_time', 0)
                        duration = completion_time - start_time if completion_time > start_time else 0.0

                        if 'type' not in self.machine_states[machine_id] or not self.machine_states[machine_id]['type']:
                            if machine and hasattr(machine, 'machine_type'):
                                self.machine_states[machine_id]['type'] = machine.machine_type
                                logger.debug(f"    [修复] 设置 machine_states[{machine_id}]['type'] = {machine.machine_type}")
                            elif machine and hasattr(machine, 'type'):
                                self.machine_states[machine_id]['type'] = machine.type
                                logger.debug(f"    [修复] 设置 machine_states[{machine_id}]['type'] = {machine.type}")

                        if duration == 0.0:
                            logger.debug(f"    [WARNING] 检测到 duration 为 0！任务类型={task_type}, start_time={start_time}, completion_time={completion_time}")

                            duration = task_info.get('work_time', 0.0)
                            if duration > 0:
                                logger.debug(f"    [INFO] 使用 work_time 作为 duration: {duration:.2f}h")
                            else:
                                logger.debug(f"    [ERROR] work_time 也为 0，将导致动画静止！")

                        self.machine_states[machine_id]['next_path'] = path_info if path_info else None
                        self.machine_states[machine_id]['next_field'] = plot_id
                        self.machine_states[machine_id]['next_task'] = task_type
                        self.machine_states[machine_id]['duration'] = duration

                        estimated_time = duration
                        if task_info["visit_tasks"][0] == task_type:
                            self._send_task_commands_to_clients(plot_id, [machine_id, *task_info.get("support_machine_ids", [])],
                                                                start_time, estimated_time)

                        if hasattr(self, 'field_states') and plot_id in self.field_states:
                            current_machines = self.field_states[plot_id].get('machines', [])
                            if machine_id not in current_machines:
                                self.field_states[plot_id]['machines'] = list(current_machines) + [machine_id]
                    else:
                        logger.debug(f"    [WARNING] machine_id '{machine_id}' 不在 machine_states 中")

                        if hasattr(self, 'machine_states') and self.machine_states:
                            start_time = task_info.get('start_time', 0)
                            completion_time = task_info.get('completion_time', 0)
                            duration = completion_time - start_time if completion_time > start_time else 0.0

                            for mid in list(self.machine_states.keys())[:10]:
                                if machine_name in str(mid) or str(mid) in machine_name:
                                    self.machine_states[mid]['next_path'] = path_info if path_info else None
                                    self.machine_states[mid]['next_field'] = plot_id
                                    self.machine_states[mid]['next_task'] = task_type
                                    self.machine_states[mid]['duration'] = duration

                                    self._send_task_commands_to_clients(plot_id, [mid], start_time, duration)

                                    if hasattr(self, 'field_states') and plot_id in self.field_states:
                                        current_machines = self.field_states[plot_id].get('machines', [])
                                        if mid not in current_machines:
                                            self.field_states[plot_id]['machines'] = list(current_machines) + [mid]
                                    break

            if hasattr(self, 'allocated_plots'):
                for plot_id in allocation_result.keys():
                    if plot_id not in self.allocated_plots:
                        self.allocated_plots.add(plot_id)
                        logger.debug(f"  [状态更新] 地块{plot_id} 加入 allocated_plots")

            if hasattr(self, 'waiting_to_start_plots'):
                for plot_id in allocation_result.keys():
                    if plot_id not in self.waiting_to_start_plots:
                        self.waiting_to_start_plots.add(plot_id)
                        logger.debug(f"  [状态更新] 地块{plot_id} 加入 waiting_to_start_plots")

            if hasattr(self, 'plot_completion_status') and self.plot_completion_status:
                for plot_id, tasks in allocation_result.items():
                    if plot_id in self.plot_completion_status:
                        status = self.plot_completion_status[plot_id]
                        if 'tasks' in status:
                            for task_type, task_info in tasks.items():
                                machine = task_info.get('machine_materials')
                                if machine and task_type in status['tasks']:
                                    task_status = status['tasks'][task_type]
                                    task_status['assigned'] = True
                                    task_status['machine_materials'] = machine.name1
                                    task_status['start_time'] = task_info.get('start_time')
                                    task_status['in_progress'] = True
                                    task_status['paused'] = False
                                    logger.debug(f"  [状态更新] 地块{plot_id}的{task_type}任务已分配给{machine.name1}，in_progress=True, paused=False")

                for plot_id in sorted(allocation_result.keys()):
                    if plot_id in self.plot_completion_status:
                        status = self.plot_completion_status[plot_id]
                        if 'tasks' in status:
                            tasks_summary = {}
                            for task_type, task_info in status['tasks'].items():
                                if task_info.get('required'):
                                    tasks_summary[task_type] = {
                                        'completed': task_info.get('completed', False),
                                        'assigned': task_info.get('assigned', False),
                                        'in_progress': task_info.get('in_progress', False),
                                        'machine_materials': task_info.get('machine_materials')
                                    }
                            logger.debug(f"    地块{plot_id}: {tasks_summary}")

        except Exception as e:
            logger.error(f"应用分配结果失败: {e}")
            import traceback
            traceback.print_exc()

    def _initialize_realtime_animation_states(self, task_data: Dict, allocation_result: Dict):
        try:
            if hasattr(self, 'visualization_widget'):
                viz_widget = self.visualization_widget

                for machine_id, machine_info in task_data.get('machines', {}).items():
                    if machine_id not in viz_widget.machine_items:
                        machine_type = machine_info.get('type', '未知')
                        machine_name = machine_info.get('name', machine_id)

                        if hasattr(self, 'warehouse_position') and self.warehouse_position:
                            start_pos = self.warehouse_position
                        else:
                            start_pos = (400, 300)

                        viz_widget.add_machine(
                            machine_id=machine_id,
                            x=start_pos[0],
                            y=start_pos[1],
                            machine_type=machine_type,
                            machine_name=machine_name
                        )
                        logger.debug(f"创建农机动画对象: ID={machine_id}, 名称={machine_name}, 位置={start_pos}")

                        if hasattr(self, 'machine_realtime_positions'):
                            self.machine_realtime_positions[machine_id] = start_pos

            if not hasattr(self, 'machine_states'):
                self.machine_states = {}

            for machine_id, machine_info in task_data.get('machines', {}).items():
                if machine_id in self.machine_states:
                    continue

                machine_type = machine_info.get('type', '未知')

                CHINESE_NAME_TO_CONFIG_KEY = {
                    '旋耕起垄施肥一体机': 'cf_machine',
                    '旋耕起垄施肥播种一体机': 'cfs_machine',
                    '旋耕起垄机': 'cultivator_machine',
                    '施肥机': 'fertilizer_machine',
                    '施肥播种一体机': 'fs_machine',
                    '播种机': 'seeder_machine',
                    '植保机': 'zb_machine',
                    '无人机': 'wrj_machine',
                    '运输车': 'yun_machine',
                    '移栽机': 'yz_machine',
                    '收获机': 'harvester_n_machine',
                    '带存储装置收获机': 'harvester_machine',
                }

                config_key = CHINESE_NAME_TO_CONFIG_KEY.get(machine_type, machine_type)

                from farm_inputs.farm_resources_config import MACHINE_CAPACITY_CONFIG
                machine_config = MACHINE_CAPACITY_CONFIG.get(config_key, {})

                oil_capacity = machine_config.get('oil_capacity') or 100.0
                road_fuel = machine_config.get('road_fuel')
                road_speed = machine_config.get('road_speed')
                work_fuel = machine_config.get('work_fuel')
                safe_oil_threshold = machine_config.get('safe_oil_threshold') or 20.0
                refuel_time = machine_config.get('refuel_time') or 0.5

                self.machine_states[machine_id] = {
                    'model': machine_type,
                    'type': machine_type,
                    'status': machine_info.get('status', '空闲'),
                    'current_task': '无',
                    'field_id': None,
                    'remaining_time': 0.0,
                    'estimated_completion_time': None,
                    'duration': None,
                    'start_time': None,
                    'next_field': None,
                    'next_task': None,
                    'next_path': None,

                    'oil_left': oil_capacity,
                    'oil_capacity': oil_capacity,
                    'safe_oil_threshold': safe_oil_threshold,
                    'refuel_time': refuel_time,
                    'road_fuel': road_fuel,
                    'road_speed': road_speed,
                    'work_fuel': work_fuel,
                    'current_position': None,
                    '_refuel_plot_idx': None,
                    '_refuel_field_center': None
                }

            for field_id, field_info in task_data.get('fields', {}).items():
                if field_id not in self.field_states:
                    self.field_states[field_id] = {
                        'status': '等待',
                        'machines': [],
                        'progress': 0.0,
                        'start_time': None,
                        'duration': None,
                        'tasks': field_info.get('tasks', []),
                        'area': field_info.get('area', 0.0),

                        'task_type': None,
                        'work_path': [],
                        'completed_progress': 0.0,
                        'last_work_position': None,
                        'paused': False,
                        'paused_machine_id': None,
                    }
                else:
                    self.field_states[field_id]['progress'] = 0.0
                    self.field_states[field_id]['status'] = '等待'
                    self.field_states[field_id]['machines'] = []

            logger.debug(f"实时调度动画状态初始化完成")

        except Exception as e:
            logger.error(f"初始化动画状态失败: {e}")
            import traceback
            traceback.print_exc()

    def _start_realtime_animations(self, allocation_result: Dict):
        total_tasks = sum(len(tasks) for tasks in allocation_result.values())

        try:
            if not hasattr(self, 'visualization_widget') or not self.visualization_widget:
                logger.debug("[ERROR] visualization_widget 不存在")
                return

            viz_widget = self.visualization_widget

            logger.debug(f"\n[INFO] ===== 开始启动实时调度动画 =====")

            required_machine_ids = set()
            for plot_id, tasks in allocation_result.items():
                for task_type, task_info in tasks.items():
                    machine_id = task_info.get('machine_id')
                    if machine_id:
                        required_machine_ids.add(machine_id)

            logger.debug(f"需要创建动画的农机数量: {len(required_machine_ids)}")
            logger.debug(f"农机ID列表: {list(required_machine_ids)}")

            for machine_id in required_machine_ids:
                if machine_id not in viz_widget.machine_items:
                    logger.warning(f"农机 {machine_id} 不存在于 machine_items，自动创建")

                    machine_type = None
                    machine_name = machine_id
                    if hasattr(self, 'machine_states') and machine_id in self.machine_states:
                        machine_type = self.machine_states[machine_id].get('machine_type')
                        machine_name = self.machine_states[machine_id].get('name', machine_id)

                        if not machine_type:
                            logger.warning(f"农机 {machine_id} 的 type 字段为空，machine_states 内容: {self.machine_states[machine_id]}")

                    start_pos = self.warehouse_position if hasattr(self, 'warehouse_position') else (400, 300)

                    viz_widget.add_machine(
                        machine_id=machine_id,
                        x=start_pos[0],
                        y=start_pos[1],
                        machine_type=machine_type,
                        machine_name=machine_name
                    )
                    logger.debug(f"已创建农机对象: ID={machine_id}, 名称={machine_name}, 类型={machine_type}, 位置={start_pos}")
                else:
                    logger.debug(f"农机 {machine_id} 已存在于 machine_items")

            animation_count = 0

            for plot_id, tasks in allocation_result.items():
                for task_type, task_info in tasks.items():
                    machine_id = task_info.get('machine_id')
                    machine_name = task_info.get('machine_name', '未知')
                    start_time = task_info.get('start_time', 0)

                    if not machine_id:
                        continue

                    if not (hasattr(self, 'machine_states') and machine_id in self.machine_states):
                        continue

                    machine_type = None
                    if hasattr(self, 'machine_states') and machine_id in self.machine_states:
                        machine_type = self.machine_states[machine_id].get('machine_type')
                    else:
                        continue

                    path_info = None
                    if hasattr(self, 'machine_states') and machine_id in self.machine_states:
                        path_info = self.machine_states[machine_id].get('next_path')
                        if path_info:
                            path_points_count = len(path_info.get('path_points', []))
                            distance = path_info.get('distance', 0)

                    current_time = 0.0
                    if hasattr(self, 'animation_controller') and hasattr(self.animation_controller, 'current_time'):
                        current_time = self.animation_controller.current_time

                    machine_status = '空闲'
                    if hasattr(self, 'machine_states') and machine_id in self.machine_states:
                        machine_status = self.machine_states[machine_id].get('status', '空闲')

                    if start_time > current_time:
                        wait_time = start_time - current_time
                        logger.debug(f"农机 {machine_id} 等待中: start_time={start_time:.2f}h > current_time={current_time:.2f}h")
                        continue

                    if machine_status in ['作业中', '加油中']:
                        logger.debug(f"农机 {machine_id} 当前状态为'{machine_status}'，暂不触发新任务动画")
                        continue

                    if path_info and path_info.get('path_points'):
                        operation_phase = self._determine_operation_phase(task_type)
                        viz_widget.add_work_effect(plot_id, task_type, machine_id=machine_id, operation_phase=operation_phase)

                        path_points = [QPointF(x, y) for x, y in path_info['path_points']]
                        distance = path_info.get('distance', 100)

                        logger.debug(f"启动农机 {machine_id} 移动动画 -> 地块{plot_id}")
                        animation_count += 1

                        viz_widget.start_road_travel_animation(
                            machine_id=machine_id,
                            from_node=None,
                            to_node=None,
                            travel_start_time=start_time,
                            machine_type=machine_type,
                            custom_path_points=path_points,
                            custom_distance_meters=distance,
                            on_completed=lambda mid=machine_id, pid=plot_id: self._on_machine_arrived_at_field(mid, pid)
                        )
                    else:
                        logger.warning(f"path_info 为空或没有 path_points，无法启动动画")

            visible_count = 0
            for machine_id in viz_widget.machine_items.keys():
                machine_item = viz_widget.machine_items[machine_id]

                if machine_item.work_in_progress:
                    machine_item.setVisible(True)
                    if hasattr(machine_item, 'label') and machine_item.label:
                        machine_item.label.setVisible(True)
                    visible_count += 1

            for machine_id, machine_item in viz_widget.machine_items.items():
                logger.debug(f"  - 可见性: {machine_item.isVisible()}")
                logger.debug(f"  - 位置: {machine_item.pos()}")
                logger.debug(f"  - work_in_progress: {machine_item.work_in_progress}")
                logger.debug(f"  - 在场景中: {machine_item.scene() is not None}")
                logger.debug(f"  - Z值: {machine_item.zValue()}")

            if hasattr(self, 'animation_controller'):
                max_completion_time = 0.0
                for plot_id, tasks in allocation_result.items():
                    for task_type, task_info in tasks.items():
                        completion_time = task_info.get('completion_time', 0)
                        max_completion_time = max(max_completion_time, completion_time)

                existing_events = self.animation_controller.events.copy()
                logger.debug(f"保留 {len(existing_events)} 个现有事件（包括加油完成事件）")

                if max_completion_time > 0:
                    horizon_event = (max_completion_time, 'horizon_end', {})

                    all_events = existing_events + [horizon_event]
                    self.animation_controller.set_events(all_events)
                    logger.debug(f"动画控制器总时长设置为: {max_completion_time:.2f}h ({max_completion_time*60:.2f}分钟)")
                else:
                    horizon_event = (10.0, 'horizon_end', {})

                    all_events = existing_events + [horizon_event]
                    self.animation_controller.set_events(all_events)
                    logger.warning(f"无法计算总时长，使用默认值10小时")

                if not self.animation_controller.is_playing():
                    self.animation_controller.play()
                    logger.debug(f"动画控制器已启动")

        except Exception as e:
            logger.error(f"启动实时动画失败: {e}")
            import traceback
            traceback.print_exc()

    def _get_task_types_for_machine_id(self, machine_id: str) -> List[str]:
        from typing import List

        machine_name = machine_id
        machine_type = None
        if hasattr(self, 'machine_states') and machine_id in self.machine_states:
            machine_name = self.machine_states[machine_id].get('name', machine_id)
            machine_type = self.machine_states[machine_id].get('type')

        task_types = []

        if machine_type:
            if machine_type == '施肥播种一体机':
                task_types = ['fertilization', 'sowing']
            elif machine_type == '旋耕起垄施肥播种一体机':
                task_types = ['tillage', 'fertilization', 'sowing']
            elif machine_type == '旋耕起垄施肥一体机':
                task_types = ['tillage', 'fertilization']
            elif machine_type == '旋耕起垄机':
                task_types = ['tillage']
            elif machine_type == '施肥机':
                task_types = ['fertilization']
            elif machine_type == '播种机':
                task_types = ['sowing']
        else:
            if '施肥播种一体机' in machine_name and '旋耕' not in machine_name:
                task_types = ['fertilization', 'sowing']
            elif '旋耕起垄施肥播种一体机' in machine_name or '全功能一体机' in machine_name:
                task_types = ['tillage', 'fertilization', 'sowing']
            elif '旋耕起垄施肥一体机' in machine_name:
                task_types = ['tillage', 'fertilization']
            elif '旋耕起垄机' in machine_name:
                task_types = ['tillage']
            elif '施肥机' in machine_name and '播种' not in machine_name:
                task_types = ['fertilization']
            elif '播种机' in machine_name and '施肥' not in machine_name:
                task_types = ['sowing']

        return task_types

    def _on_machine_arrived_at_field(self, machine_id: str, field_id: int):
        try:
            logger.debug(f"农机 {machine_id} 到达地块 {field_id}")

            if hasattr(self, 'visualization_widget'):
                viz_widget = self.visualization_widget

                task_type = None
                if machine_id in self.machine_states:
                    task_type = self.machine_states[machine_id].get('next_task')

                work_duration_hours = 0.0
                if machine_id in self.machine_states:
                    work_duration_hours = self.machine_states[machine_id].get('duration') or 0.0

                if work_duration_hours == 0.0 and field_id in self.field_states:
                    work_duration_hours = self.field_states[field_id].get('duration') or 0.0

                work_start_time = self.animation_controller.current_time if hasattr(self.animation_controller, 'current_time') else 0.0

                start_progress = 0.0
                if field_id in self.field_states:
                    field_state = self.field_states[field_id]
                    start_progress = field_state.get('completed_progress', 0.0)

                    if start_progress > 0:
                        work_duration_hours = work_duration_hours * (1.0 - start_progress)
                        logger.debug(f"地块{field_id}已完成{start_progress:.2%}，剩余时长{work_duration_hours:.2f}h")

                    if field_state.get('paused') and field_state.get('paused_machine_id') == machine_id:
                        field_state['paused'] = False
                        field_state['paused_machine_id'] = None
                        logger.debug(f"农机{machine_id}从进度{start_progress:.2%}处恢复地块{field_id}的作业")

                viz_widget.start_field_work_animation(
                    machine_id=machine_id,
                    field_id=field_id,
                    work_duration_hours=work_duration_hours,
                    work_start_time=work_start_time,
                    task_type=task_type,
                    start_progress=start_progress,
                    on_completed=lambda: self._on_work_animation_completed(machine_id, field_id)
                )

                logger.debug(f"启动农机 {machine_id} 在地块 {field_id} 的作业动画，时长 {work_duration_hours:.2f}h")

                if machine_id in self.machine_states:
                    old_status = self.machine_states[machine_id].get('status', '')

                    if old_status == '空闲':
                        self.machine_states[machine_id]['status'] = '作业中'
                        logger.debug(f"农机 {machine_id} 状态: {old_status} -> 作业中")
                    else:
                        logger.debug(f"农机 {machine_id} 状态保持: {old_status}（已是作业中）")
                    self.machine_states[machine_id]['field_id'] = field_id

                    self.machine_states[machine_id]['current_task'] = self._format_current_task(task_type, field_id) if task_type else '未知'
                    self.machine_states[machine_id]['start_time'] = work_start_time
                    self.machine_states[machine_id]['remaining_time'] = work_duration_hours

                if field_id in self.field_states:
                    old_field_status = self.field_states[field_id].get('status', '')
                    self.field_states[field_id]['status'] = '作业中'

                    machines = self.field_states[field_id].get('machines', [])
                    if machine_id not in machines:
                        machines.append(machine_id)
                        self.field_states[field_id]['machines'] = machines
                        logger.debug(f"地块{field_id}添加农机{machine_id}到machines列表")

                    self.field_states[field_id]['start_time'] = work_start_time
                    self.field_states[field_id]['duration'] = work_duration_hours
                    logger.debug(f"地块 {field_id} 状态: {old_field_status} -> 作业中, machines={self.field_states[field_id]['machines']}")

                    if hasattr(self, 'waiting_to_start_plots') and field_id in self.waiting_to_start_plots:
                        self.waiting_to_start_plots.remove(field_id)
                        logger.debug(f"[状态更新] 地块{field_id}从waiting_to_start_plots移除（农机已开始作业）")

                if hasattr(self, 'plot_completion_status') and field_id in self.plot_completion_status:
                    status = self.plot_completion_status[field_id]
                    if 'tasks' in status:
                        task_types_for_machine = self._get_task_types_for_machine_id(machine_id)

                        task_name_cn = {
                            'tillage': '旋耕起垄',
                            'fertilization': '施肥',
                            'sowing': '播种'
                        }

                        for task_type in task_types_for_machine:
                            if task_type in status['tasks']:
                                task_info = status['tasks'][task_type]

                                if not task_info.get('completed', False):
                                    old_in_progress = task_info.get('in_progress', False)
                                    task_info['in_progress'] = True
                                    task_info['paused'] = False
                                    task_info['process_started'] = True
                                    if not old_in_progress:
                                        task_name = task_name_cn.get(task_type, task_type)
                                        logger.debug(f"[状态更新] 地块{field_id}的{task_name}任务状态: in_progress=True, paused=False（农机{machine_id}开始作业）")

        except Exception as e:
            logger.error(f"处理农机到达地块失败: {e}")
            import traceback
            traceback.print_exc()

    def on_reallocation_triggered(self):
        self.trigger_reallocation("手动触发")

    def on_refuel_completed(self, machine_id: str):
        try:
            logger.debug(f"农机 {machine_id} 加油完成")

            if machine_id in self.machine_states:
                old_status = self.machine_states[machine_id].get('status', '')
                self.machine_states[machine_id]['status'] = '空闲'
                self.machine_states[machine_id]['current_task'] = '无'
                self.machine_states[machine_id]['oil_left'] = self.machine_states[machine_id].get('oil_max', 20.0)

                logger.debug(f"农机 {machine_id} 状态: {old_status} -> 空闲")

                waiting_plots = self.get_waiting_plots()
                if waiting_plots:
                    logger.debug(f"检测到 {len(waiting_plots)} 个等待地块，触发重新分配")
                    self.trigger_reallocation(f"农机{machine_id}加油完成")

        except Exception as e:
            logger.error(f"处理加油完成事件失败: {e}")
            import traceback
            traceback.print_exc()

    def on_load_task_file_clicked(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                "Select Task File",
                "",
                "Text Files (*.txt);;All Files (*)"
            )

            if file_path:
                file_name = os.path.basename(file_path)
                self._set_task_source(file_path=file_path, source_name=file_name)
                self.update_schedule_data_status(False)

                logger.debug(f"任务文件已加载: {file_path}")
                QMessageBox.information(self, "Success", f"Task file loaded\n{file_name}")
        except Exception as e:
            logger.error(f"加载任务文件失败: {e}")
            QMessageBox.critical(self, "Error", f"Failed to load task file:\n{str(e)}")

    def parse_task_file(self, file_path: str) -> Dict:
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
            return self._parse_task_content(content)

        except Exception as e:
            logger.error(f"解析任务文件失败: {e}")
            import traceback
            traceback.print_exc()
            return {}

    def on_realtime_dispatch_clicked(self):
        try:
            if not self._has_loaded_task_source():
                QMessageBox.warning(self, "Warning", "Load a task file or wait for auto-captured task data first.")
                return

            source_name = self.task_file_source_name or (
                os.path.basename(self.task_file_path) if self.task_file_path else "自动捕获的Geng_Zhong输出"
            )
            self.info_panel.append_log(f"[INFO] 开始解析任务数据: {source_name}")
            task_data = self._get_loaded_task_data(force_reload=bool(self.task_file_path))

            if not task_data or not task_data['fields']:
                QMessageBox.warning(self, "Warning", "Task file parsing failed or the file format is invalid.")
                return

            current_operation_type = ''
            try:
                op_state = self.get_current_work_status()
                current_operation_type = op_state.get('operation_type', '')
            except Exception as e:
                logger.warning(f"读取作业阶段失败: {e}")
                pass

            if '田间管理' in current_operation_type:
                self.info_panel.append_log(f"[INFO] 当前阶段：田间管理，使用田间管理调度算法")
                self.perform_field_management_dispatch(task_data, auto_mode=False)
            elif '采收' in current_operation_type:
                self.info_panel.append_log(f"[INFO] 当前阶段：作物采收，使用作物采收调度算法")
                self.perform_harvest_dispatch(task_data, auto_mode=False)
            else:
                self.info_panel.append_log(f"[INFO] 当前阶段：耕整播种，使用耕整播种调度算法")
                self.perform_realtime_dispatch(task_data, auto_mode=False)

        except Exception as e:
            logger.error(f"实时调度失败: {e}")
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, "Error", f"Real-time scheduling failed:\n{str(e)}")

    def perform_realtime_dispatch(self, task_data: Dict, auto_mode: bool = False):
        try:
            self.info_panel.append_log("[INFO] 开始执行实时调度...")
            previous_dispatch_machine_ids = sorted(
                str(machine_id or '').strip()
                for machine_id in self._ensure_dispatch_active_machine_ids()
                if str(machine_id or '').strip()
            )
            self._set_event_polling_enabled(False)
            self._discard_pending_idle_events(
                note="ignored_before_realtime_dispatch_restart",
                machine_ids=previous_dispatch_machine_ids or None
            )
            self._dispatch_completion_handled = False
            self._pending_completion_wait = {}
            self._processed_completion_signatures = set()
            self._dispatch_active_machine_ids = set()
            self._rescheduling_in_progress = False
            self._rescheduling_requested_while_running = False
            self._completion_dialog_title = "Done"
            self._completion_dialog_message = "Schedule playback finished."

            self.load_warehouse_position()

            waiting_plots = list(task_data['fields'].keys())

            max_field_id = max(waiting_plots) if waiting_plots else 0
            plot_areas = [0.0] * (max_field_id + 1)

            for field_id in waiting_plots:
                if field_id <= max_field_id:
                    plot_areas[field_id] = task_data['fields'][field_id]['area']

            logger.debug(f"等待调度地块: {waiting_plots}")
            logger.debug(f"地块面积: {plot_areas}")

            all_tasks_empty = all(
                len(task_data['fields'][fid].get('tasks', [])) == 0
                for fid in waiting_plots
            )
            if all_tasks_empty:
                logger.debug(f"所有地块任务列表均为空，跳过耕整播种调度")
                self.info_panel.append_log("[INFO] 耕整播种：所有地块无需作业（任务列表为空），调度已跳过")

                self.notify_animation_completion()
                self.info_panel.append_log("[INFO] 当天任务完成，调度已结束!")
                return True

            logger.debug(f"正在从云服务器同步农机状态...")
            self.sync_machine_status_from_cloud()

            available_machines = self.get_available_machines()

            if not available_machines:
                logger.warning(f"没有可用的在线农机！")
                self.info_panel.append_log("[WARNING] 没有可用的在线农机，实时调度未启动")
                if not auto_mode:
                    QMessageBox.warning(
                        self,
                        "Unable to Schedule",
                        "No available online machines.\n\nStart the machine_materials client first and ensure the machine_materials is connected to the cloud server."
                    )
                return False

            logger.debug(f"可用在线农机类型数: {len(available_machines)}")
            for mtype, machines in available_machines.items():
                machine_names = [m.name1 for m in machines]
                logger.debug(f"  - {mtype}: {len(machines)}台 -> {machine_names}")

            plot_completion_status = {}
            task_name_to_type = {
                '旋耕起垄': 'tillage',
                '施肥': 'fertilization',
                '播种': 'sowing'
            }

            for field_id, field_info in task_data['fields'].items():
                task_names = field_info.get('tasks', [])
                plot_area = field_info.get('area', 0.0)

                completed_progress = 0.0
                if hasattr(self, 'field_states') and field_id in self.field_states:
                    field_state = self.field_states[field_id]
                    completed_progress = field_state.get('completed_progress', 0.0)
                    if completed_progress > 0:
                        logger.debug(f"地块{field_id}已有作业进度: {completed_progress:.2%}")

                status = {
                    'tasks': {},
                    'active_machines': {},
                    'plot_area': plot_area,
                    'all_tasks_completed': False,
                    'completed_progress': completed_progress
                }

                for task_type in ['tillage', 'fertilization', 'sowing']:
                    is_required = False
                    for task_name in task_names:
                        base_task = task_name.split('（')[0].split('(')[0].strip()
                        if task_name_to_type.get(base_task) == task_type:
                            is_required = True
                            break

                    total_area = plot_area if is_required else 0
                    completed_area = total_area * completed_progress
                    remaining_area = total_area - completed_area

                    status['tasks'][task_type] = {
                        'required': is_required,
                        'completed': False if remaining_area > 0 else True,
                        'in_progress': False,
                        'paused': False,
                        'process_started': False,
                        'remaining_area': remaining_area,
                        'completed_area': completed_area,
                        'total_area': total_area,
                        'machine_materials': None,
                        'assigned': False,
                        'start_time': None,
                        'end_time': None,
                        'worked_time': 0.0,
                        'dependencies_met': task_type == 'tillage'
                    }

                plot_completion_status[field_id] = status

            logger.debug(f"构建地块完成状态: {len(plot_completion_status)}个地块")
            for field_id, status in plot_completion_status.items():
                tasks = status.get('tasks', {})
                required_tasks = [tt for tt, tinfo in tasks.items() if tinfo.get('required')]
                logger.debug(f"  - 地块{field_id}: {required_tasks}")

            current_time = 0.0
            if hasattr(self.animation_controller, 'current_time'):
                current_time = self.animation_controller.current_time

            self.info_panel.append_log("[INFO] 调用ALNS算法计算调度方案...")

            _ma_state_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Agents", "master_agent_state.json")
            _operation_scenario = 'routine'
            try:
                _ma_state = read_json_dict(_ma_state_file)
                if _ma_state:
                    _operation_scenario = _ma_state.get('operation_scenario', 'routine')
            except Exception:
                pass
            self.info_panel.append_log(f"[INFO] 耕整播种调度：使用作业场景 '{_operation_scenario}'（来自 master agent 自主判断）")

            allocation_result = plan_ui_horizon(get_tillage_allocation_result,
                available_machines=available_machines,
                waiting_plots=waiting_plots,
                plot_areas=plot_areas,
                current_time=current_time,
                plot_positions=self.plot_positions,
                plot_completion_status=plot_completion_status,
                verbose=True,
                operation_scenario=_operation_scenario
            )

            if not allocation_result:
                self.info_panel.append_log("[WARNING] ALNS算法未返回调度方案")
                if not auto_mode:
                    QMessageBox.warning(self, "Warning", "ALNS found no feasible assignment.")
                return False

            self.info_panel.append_log(f"[INFO] 调度完成，分配了 {len(allocation_result)} 个地块")

            self.realtime_mode = True
            self.dispatch_active = True
            self.info_panel.set_field_monitoring_active(True)
            self.info_panel.append_log("[INFO] 实时调度模式已启用")
            self.info_panel.append_log("[INFO] 油量监控已启用")

            self.info_panel.append_log("[INFO] 初始化动画状态...")
            self._initialize_realtime_animation_states(task_data, allocation_result)

            self.plot_completion_status = plot_completion_status
            self.current_dispatch_phase = 'tillage_sowing'
            self.info_panel.append_log(f"[INFO] 已保存地块完成状态到self.plot_completion_status: {len(self.plot_completion_status)}个地块")

            self._apply_allocation_result(allocation_result)

            if len(self.plot_completion_status) <= 10:
                for field_id, status in self.plot_completion_status.items():
                    if 'tasks' in status:
                        tasks_info = {}
                        for task_type, task_info in status['tasks'].items():
                            if task_info.get('required'):
                                tasks_info[task_type] = {
                                    'completed': task_info.get('completed', False),
                                    'assigned': task_info.get('assigned', False),
                                    'in_progress': task_info.get('in_progress', False)
                                }
                        if tasks_info:
                            task_names = ', '.join([f"{t}({'完成' if info['completed'] else '未完成'})" for t, info in tasks_info.items()])
                            self.info_panel.append_log(f"  - 地块{field_id}: {task_names}")

            self.info_panel.append_log("[INFO] 启动农机动画...")
            self._start_realtime_animations(allocation_result)
            self._set_event_polling_enabled(True)

            if auto_mode:
                self.info_panel.append_log(
                    f"[INFO] 自动模式实时调度已启动: 分配地块数={len(allocation_result)}, 农机类型数={len(available_machines)}"
                )
            else:
                QMessageBox.information(
                    self,
                    "Scheduling Complete",
                    f"Real-time scheduling completed.\n\nAssigned Fields: {len(allocation_result)}\nMachine Types: {len(available_machines)}\n\nAnimation has started. Check the visualization view."
                )

            return True

        except Exception as e:
            logger.error(f"执行实时调度失败: {e}")
            import traceback
            traceback.print_exc()
            self.info_panel.append_log(f"[ERROR] 执行实时调度失败: {e}")
            if not auto_mode:
                QMessageBox.critical(self, "Error", f"Real-time scheduling failed:\n{str(e)}")
            return False

    def perform_field_management_dispatch(self, task_data: Dict, auto_mode: bool = False):
        try:
            self.info_panel.append_log("[INFO] 开始执行田间管理阶段实时调度...")
            previous_dispatch_machine_ids = sorted(
                str(machine_id or '').strip()
                for machine_id in self._ensure_dispatch_active_machine_ids()
                if str(machine_id or '').strip()
            )
            self._set_event_polling_enabled(False)
            self._discard_pending_idle_events(
                note="ignored_before_field_management_dispatch_restart",
                machine_ids=previous_dispatch_machine_ids or None
            )
            self._dispatch_completion_handled = False
            self._pending_completion_wait = {}
            self._processed_completion_signatures = set()
            self._dispatch_active_machine_ids = set()
            self._rescheduling_in_progress = False
            self._rescheduling_requested_while_running = False
            self._completion_dialog_title = "Done"
            self._completion_dialog_message = "Field management playback finished."

            self.load_warehouse_position()

            waiting_plots = list(task_data['fields'].keys())

            max_field_id = max(waiting_plots) if waiting_plots else 0
            plot_areas = [0.0] * (max_field_id + 1)

            for field_id in waiting_plots:
                if field_id <= max_field_id:
                    plot_areas[field_id] = task_data['fields'][field_id]['area']

            logger.debug(f"田间管理 - 等待调度地块: {waiting_plots}")
            logger.debug(f"田间管理 - 地块面积: {plot_areas}")

            all_tasks_empty = all(
                len(task_data['fields'][fid].get('tasks', [])) == 0
                for fid in waiting_plots
            )
            if all_tasks_empty:
                logger.debug(f"所有地块任务列表均为空（Guan.py判断无需施肥/植保），跳过田间管理调度")
                self.info_panel.append_log("[INFO] 田间管理：所有地块无需作业（任务列表为空），调度已跳过")

                self.notify_animation_completion()
                self.info_panel.append_log("[INFO] 当天任务完成，调度已结束!")
                return True

            logger.debug(f"正在从云服务器同步农机状态...")
            self.sync_machine_status_from_cloud()

            available_machines = self.get_available_machines()

            field_mgmt_machine_types = {'施肥机', '植保机', '无人机'}
            field_mgmt_machines = {
                mtype: mlist
                for mtype, mlist in available_machines.items()
                if any(mtype.startswith(t) or t in mtype for t in field_mgmt_machine_types)
            }

            if not field_mgmt_machines:
                logger.warning(f"没有可用的田间管理农机（施肥机/植保机/无人机）！")
                self.info_panel.append_log("[WARNING] 没有可用的田间管理农机，实时调度未启动")
                if not auto_mode:
                    QMessageBox.warning(
                        self,
                        "Unable to Schedule",
                        "No available field management machines (fertilizer applicator / plant protection machine_materials / UAV).\n\nStart the machine_materials client first and ensure the machine_materials is connected to the cloud server."
                    )
                return False

            logger.debug(f"可用田间管理农机类型数: {len(field_mgmt_machines)}")
            for mtype, machines in field_mgmt_machines.items():
                machine_names = [m.name1 for m in machines]
                logger.debug(f"  - {mtype}: {len(machines)}台 -> {machine_names}")

            plot_completion_status = {}
            task_name_to_type = {
                '施肥': 'fertilization',
                '植保': 'pest_control',
            }

            for field_id, field_info in task_data['fields'].items():
                task_names = field_info.get('tasks', [])
                plot_area = field_info.get('area', 0.0)

                completed_progress = 0.0
                if hasattr(self, 'field_states') and field_id in self.field_states:
                    field_state = self.field_states[field_id]
                    completed_progress = field_state.get('completed_progress', 0.0)
                    if completed_progress > 0:
                        logger.debug(f"地块{field_id}已有作业进度: {completed_progress:.2%}")

                status = {
                    'tasks': {},
                    'active_machines': {},
                    'plot_area': plot_area,
                    'all_tasks_completed': False,
                    'completed_progress': completed_progress
                }

                for task_type in ['fertilization', 'pest_control']:
                    is_required = False
                    for task_name in task_names:
                        base_task = task_name.split('（')[0].split('(')[0].strip()
                        if task_name_to_type.get(base_task) == task_type:
                            is_required = True
                            break

                    total_area = plot_area if is_required else 0
                    completed_area = total_area * completed_progress
                    remaining_area = total_area - completed_area

                    status['tasks'][task_type] = {
                        'required': is_required,
                        'completed': False if remaining_area > 0 else True,
                        'in_progress': False,
                        'paused': False,
                        'process_started': False,
                        'remaining_area': remaining_area,
                        'completed_area': completed_area,
                        'total_area': total_area,
                        'machine_materials': None,
                        'assigned': False,
                        'start_time': None,
                        'end_time': None,
                        'worked_time': 0.0,
                        'dependencies_met': True
                    }

                plot_completion_status[field_id] = status

            logger.debug(f"构建田间管理地块完成状态: {len(plot_completion_status)}个地块")
            for field_id, status in plot_completion_status.items():
                tasks = status.get('tasks', {})
                required_tasks = [tt for tt, tinfo in tasks.items() if tinfo.get('required')]
                logger.debug(f"  - 地块{field_id}: {required_tasks}")

            current_time = 0.0
            if hasattr(self.animation_controller, 'current_time'):
                current_time = self.animation_controller.current_time

            plot_soil_conditions = {}
            try:
                from farm_inputs.farm_resources_config import ZD_OPERATION_CONFIG
                for field_id in waiting_plots:
                    plot_soil_conditions[field_id] = {
                        'combo': [],
                        'thresholds': [],
                        'zd_operation_config': ZD_OPERATION_CONFIG,
                        'material_requirements': {}
                    }
            except ImportError:
                pass

            self.info_panel.append_log("[INFO] 调用田间管理调度算法计算调度方案...")

            _ma_state_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Agents", "master_agent_state.json")
            _operation_scenario = 'routine'
            try:
                _ma_state = read_json_dict(_ma_state_file)
                if _ma_state:
                    _operation_scenario = _ma_state.get('operation_scenario', 'routine')
            except Exception:
                pass
            self.info_panel.append_log(f"[INFO] 田间管理调度：使用作业场景 '{_operation_scenario}'（来自 master agent 自主判断）")

            allocation_result = plan_ui_horizon(get_guan_allocation_result,
                available_machines=field_mgmt_machines,
                waiting_plots=waiting_plots,
                plot_areas=plot_areas,
                current_time=current_time,
                plot_soil_conditions=plot_soil_conditions if plot_soil_conditions else None,
                plot_positions=self.plot_positions,
                plot_completion_status=plot_completion_status,
                verbose=True,
                operation_scenario=_operation_scenario
            )

            if not allocation_result:
                self.info_panel.append_log("[WARNING] 田间管理调度算法未返回调度方案")
                if not auto_mode:
                    QMessageBox.warning(self, "Warning", "The field management scheduling algorithm returned no schedule.")
                return False

            self.info_panel.append_log(f"[INFO] 田间管理调度完成，分配了 {len(allocation_result)} 个地块")

            self.realtime_mode = True
            self.dispatch_active = True
            self.info_panel.set_field_monitoring_active(True)
            self.info_panel.append_log("[INFO] 田间管理实时调度模式已启用")

            self.info_panel.append_log("[INFO] 初始化动画状态...")
            self._initialize_realtime_animation_states(task_data, allocation_result)

            self.plot_completion_status = plot_completion_status
            self.current_dispatch_phase = 'field_management'
            self.info_panel.append_log(
                f"[INFO] 已保存地块完成状态到self.plot_completion_status: {len(self.plot_completion_status)}个地块"
            )

            self._apply_allocation_result(allocation_result)

            self.info_panel.append_log("[INFO] 启动田间管理农机动画...")
            self._start_realtime_animations(allocation_result)
            self._set_event_polling_enabled(True)

            if auto_mode:
                self.info_panel.append_log(
                    f"[INFO] 自动模式田间管理实时调度已启动: 分配地块数={len(allocation_result)}, "
                    f"农机类型数={len(field_mgmt_machines)}"
                )
            else:
                QMessageBox.information(
                    self,
                    "Scheduling Complete",
                    f"Field management real-time scheduling completed.\n\nAssigned Fields: {len(allocation_result)}\n"
                    f"Machine Types: {len(field_mgmt_machines)}\n\nAnimation has started. Check the visualization view."
                )

            return True

        except Exception as e:
            logger.error(f"执行田间管理实时调度失败: {e}")
            import traceback
            traceback.print_exc()
            self.info_panel.append_log(f"[ERROR] 执行田间管理实时调度失败: {e}")
            if not auto_mode:
                QMessageBox.critical(self, "Error", f"Field management real-time scheduling failed:\n{str(e)}")
            return False

    def perform_harvest_dispatch(self, task_data: Dict, auto_mode: bool = False):
        try:
            self.info_panel.append_log("[INFO] 开始执行采收阶段实时调度...")
            previous_dispatch_machine_ids = sorted(
                str(machine_id or '').strip()
                for machine_id in self._ensure_dispatch_active_machine_ids()
                if str(machine_id or '').strip()
            )
            self._set_event_polling_enabled(False)
            self._discard_pending_idle_events(
                note="ignored_before_harvest_dispatch_restart",
                machine_ids=previous_dispatch_machine_ids or None
            )
            self._dispatch_completion_handled = False
            self._pending_completion_wait = {}
            self._processed_completion_signatures = set()
            self._dispatch_active_machine_ids = set()
            self._rescheduling_in_progress = False
            self._rescheduling_requested_while_running = False
            self._completion_dialog_title = "Done"
            self._completion_dialog_message = "Harvest schedule playback finished."

            self.load_warehouse_position()

            waiting_plots = list(task_data['fields'].keys())

            max_field_id = max(waiting_plots) if waiting_plots else 0
            plot_areas = [0.0] * (max_field_id + 1)

            for field_id in waiting_plots:
                if field_id <= max_field_id:
                    plot_areas[field_id] = task_data['fields'][field_id]['area']

            logger.debug(f"采收 - 等待调度地块: {waiting_plots}")
            logger.debug(f"采收 - 地块面积: {plot_areas}")

            logger.debug(f"正在从云服务器同步农机状态...")
            self.sync_machine_status_from_cloud()

            available_machines = self.get_available_machines()

            harvest_machine_types = {'带存储装置收获机', '收获机', '运输车'}
            harvest_machines = {
                mtype: mlist
                for mtype, mlist in available_machines.items()
                if any(mtype.startswith(t) or t in mtype for t in harvest_machine_types)
            }

            if not harvest_machines:
                logger.warning(f"没有可用的采收农机（带存储装置收获机/收获机/运输车）！")
                self.info_panel.append_log("[WARNING] 没有可用的采收农机，实时调度未启动")
                if not auto_mode:
                    QMessageBox.warning(
                        self,
                        "Unable to Schedule",
                        "No available harvest machines (harvester with storage / harvester / transport vehicle).\n\nStart the machine_materials client first and ensure the machine_materials is connected to the cloud server."
                    )
                return False

            logger.debug(f"可用采收农机类型数: {len(harvest_machines)}")
            for mtype, machines in harvest_machines.items():
                machine_names = [m.name1 for m in machines]
                logger.debug(f"  - {mtype}: {len(machines)}台 -> {machine_names}")

            plot_completion_status = {}
            task_name_to_type = {
                '收获': 'harvest',
            }

            for field_id, field_info in task_data['fields'].items():
                task_names = field_info.get('tasks', [])
                plot_area = field_info.get('area', 0.0)

                completed_progress = 0.0
                if hasattr(self, 'field_states') and field_id in self.field_states:
                    field_state = self.field_states[field_id]
                    completed_progress = field_state.get('completed_progress', 0.0)
                    if completed_progress > 0:
                        logger.debug(f"地块{field_id}已有作业进度: {completed_progress:.2%}")

                status = {
                    'tasks': {},
                    'active_machines': {},
                    'plot_area': plot_area,
                    'all_tasks_completed': False,
                    'completed_progress': completed_progress
                }

                for task_type in ['harvest']:
                    is_required = False
                    for task_name in task_names:
                        base_task = task_name.split('（')[0].split('(')[0].strip()
                        if task_name_to_type.get(base_task) == task_type:
                            is_required = True
                            break

                    if not task_names:
                        is_required = True

                    total_area = plot_area if is_required else 0
                    completed_area = total_area * completed_progress
                    remaining_area = total_area - completed_area

                    status['tasks'][task_type] = {
                        'required': is_required,
                        'completed': False if remaining_area > 0 else True,
                        'in_progress': False,
                        'paused': False,
                        'process_started': False,
                        'remaining_area': remaining_area,
                        'completed_area': completed_area,
                        'total_area': total_area,
                        'machine_materials': None,
                        'assigned': False,
                        'start_time': None,
                        'end_time': None,
                        'worked_time': 0.0,
                        'dependencies_met': True
                    }

                plot_completion_status[field_id] = status

            logger.debug(f"构建采收地块完成状态: {len(plot_completion_status)}个地块")
            for field_id, status in plot_completion_status.items():
                tasks = status.get('tasks', {})
                required_tasks = [tt for tt, tinfo in tasks.items() if tinfo.get('required')]
                logger.debug(f"  - 地块{field_id}: {required_tasks}")

            current_time = 0.0
            if hasattr(self.animation_controller, 'current_time'):
                current_time = self.animation_controller.current_time

            self.info_panel.append_log("[INFO] 调用采收调度算法计算调度方案...")

            _ma_state_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Agents", "master_agent_state.json")
            _operation_scenario = 'routine'
            try:
                _ma_state = read_json_dict(_ma_state_file)
                if _ma_state:
                    _operation_scenario = _ma_state.get('operation_scenario', 'routine')
            except Exception:
                pass
            self.info_panel.append_log(f"[INFO] 采收调度：使用作业场景 '{_operation_scenario}'（来自 master agent 自主判断）")

            allocation_result = plan_ui_horizon(get_shou_allocation_result,
                available_machines=harvest_machines,
                waiting_plots=waiting_plots,
                plot_areas=plot_areas,
                current_time=current_time,
                plot_positions=self.plot_positions,
                plot_completion_status=plot_completion_status,
                verbose=True,
                operation_scenario=_operation_scenario
            )

            if not allocation_result:
                self.info_panel.append_log("[WARNING] 采收调度算法未返回调度方案")
                if not auto_mode:
                    QMessageBox.warning(self, "Warning", "The harvest scheduling algorithm returned no schedule.")
                return False

            self.info_panel.append_log(f"[INFO] 采收调度完成，分配了 {len(allocation_result)} 个地块")

            self.realtime_mode = True
            self.dispatch_active = True
            self.info_panel.set_field_monitoring_active(True)
            self.info_panel.append_log("[INFO] 采收实时调度模式已启用")

            self.info_panel.append_log("[INFO] 初始化动画状态...")
            self._initialize_realtime_animation_states(task_data, allocation_result)

            self.plot_completion_status = plot_completion_status
            self.current_dispatch_phase = 'harvest'
            self.info_panel.append_log(
                f"[INFO] 已保存地块完成状态到self.plot_completion_status: {len(self.plot_completion_status)}个地块"
            )

            self._apply_allocation_result(allocation_result)

            self.info_panel.append_log("[INFO] 启动采收农机动画...")
            self._start_realtime_animations(allocation_result)
            self._set_event_polling_enabled(True)

            if auto_mode:
                self.info_panel.append_log(
                    f"[INFO] 自动模式采收实时调度已启动: 分配地块数={len(allocation_result)}, "
                    f"农机类型数={len(harvest_machines)}"
                )
            else:
                QMessageBox.information(
                    self,
                    "Scheduling Complete",
                    f"Harvest real-time scheduling completed.\n\nAssigned Fields: {len(allocation_result)}\n"
                    f"Machine Types: {len(harvest_machines)}\n\nAnimation has started. Check the visualization view."
                )

            return True

        except Exception as e:
            logger.error(f"执行采收实时调度失败: {e}")
            import traceback
            traceback.print_exc()
            self.info_panel.append_log(f"[ERROR] 执行采收实时调度失败: {e}")
            if not auto_mode:
                QMessageBox.critical(self, "Error", f"Harvest real-time scheduling failed:\n{str(e)}")
            return False

    def on_animation_state_changed(self, state: PlayState):
        self.pause_playback_btn.setText("Resume" if state == PlayState.PAUSED else "Pause")
        self.pause_playback_btn.setEnabled(state != PlayState.STOPPED and not self.client_driven_mode)
        for bar in self.info_panel.countdown_bars.values():
            if state == PlayState.PLAYING:
                bar.start_countdown()
            elif state == PlayState.PAUSED:
                bar.pause_countdown()
            else:
                bar.stop_countdown()

    def on_dispatch_completed(self):
        self._set_event_polling_enabled(False)

        if getattr(self, '_dispatch_completion_handled', False):
            self.info_panel.append_log("[INFO] 当天任务完成，调度已结束!")
        else:
            self.info_panel.append_log("[INFO] 调度回放已结束")

        for tab_index in list(self.flashing_timers.keys()):
            self.stop_icon_flashing(tab_index)

        self.notify_animation_completion()

        self.dispatch_active = False
        self.realtime_mode = False

        self.info_panel.append_log("[INFO] 开始清理调度会话...")

        if hasattr(self, 'animation_controller') and self.animation_controller:
            self.animation_controller.stop()
            self.info_panel.append_log("[INFO] 动画控制器已停止")

        self.last_update_time = None

        self.info_panel.update_machine_status({})
        self.info_panel.append_log("[INFO] 农机状态监控已清空")

        self.info_panel.set_field_monitoring_active(False)
        self.info_panel.update_field_status({})
        self.info_panel.append_log("[INFO] 地块状态监控已清空")

        if hasattr(self, 'visualization_widget') and self.visualization_widget:
            self.visualization_widget.clear_animations_only()
            self.info_panel.append_log("[INFO] 可视化动画已清空")

        self.field_states = {}
        self.machine_states = {}
        self.waiting_to_start_plots = set()
        self.plot_completion_status = {}
        self._dispatch_active_machine_ids = set()
        self._pending_completion_wait = {}
        self._processed_completion_signatures = set()
        if hasattr(self, 'allocated_plots'):
            self.allocated_plots.clear()
        self.info_panel.append_log("[INFO] 状态数据已清空")

        self.current_time_label.setText("Current Time: 0.00h")
        self.time_slider.setValue(0)

        self.pause_playback_btn.setEnabled(False)
        self.pause_playback_btn.setText("Pause")
        self._dispatch_completion_handled = False
        self._dispatch_active_machine_ids = set()
        self._pending_completion_wait = {}
        self._processed_completion_signatures = set()
        self._rescheduling_in_progress = False
        self._rescheduling_requested_while_running = False
        self._completion_dialog_title = "Done"
        self._completion_dialog_message = "Schedule playback finished."

        self.info_panel.append_log("[INFO] 已重置调度视图")
        self.info_panel.append_log("=" * 60)

    def notify_animation_completion(self):
        import os
        try:
            current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            wait_flag_path = os.path.join(current_dir, "wait_for_animation.flag")
            completed_flag_path = os.path.join(current_dir, "animation_completed.flag")

            if os.path.exists(wait_flag_path):
                with open(completed_flag_path, 'w', encoding='utf-8') as f:
                    f.write(f"动画完成\n完成时间: {time_manager.get_current_time().strftime('%Y-%m-%d %H:%M:%S')}")

                self.info_panel.append_log("[INFO] 已通知Master Agent动画完成")

        except Exception as e:
            logger.error(f"通知动画完成失败: {e}")

    def on_slider_pressed(self):
        self._resume_after_seek = self.animation_controller.is_playing()
        if self._resume_after_seek:
            self.animation_controller.pause()

    def on_slider_released(self):
        progress = self.time_slider.value() / 1000.0
        target_time = progress * self.animation_controller.get_total_duration()
        self.animation_controller.seek(target_time)

        if getattr(self, "_resume_after_seek", False):
            self.animation_controller.play()
        self._resume_after_seek = False

    def _extract_suggested_date(self, summary_text):
        try:
            import re

            patterns = [
                r'建议作业日期[:：]\s*第\d+天\((\d{4}-\d{2}-\d{2})\)',
                r'建议作业日期[：:]\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?)',
                r'建议作业时间[：:]\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?)',
                r'推荐作业日期[：:]\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?)'
            ]

            for pattern in patterns:
                match = re.search(pattern, summary_text)
                if match:
                    return match.group(1)

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取建议作业日期失败: {e}")
            return None

    def _extract_planting_date(self, summary_text):
        try:
            import re

            patterns = [
                r'定植日期[：:]\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?)',
                r'种植日期[：:]\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?)',
                r'播种日期[：:]\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?)'
            ]

            for pattern in patterns:
                match = re.search(pattern, summary_text)
                if match:
                    return match.group(1)

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取定植日期失败: {e}")
            return None

    def _extract_planting_days(self, summary_text):
        try:
            import re

            patterns = [
                r'定植天数[：:]\s*(\d+)\s*天',
                r'种植天数[：:]\s*(\d+)\s*天',
                r'播种后天数[：:]\s*(\d+)\s*天',
                r'第(\d+)天'
            ]

            for pattern in patterns:
                match = re.search(pattern, summary_text)
                if match:
                    return f"{match.group(1)}天"

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取定植天数失败: {e}")
            return None

    def _extract_operation_progress(self, summary_text):
        try:
            import re

            patterns = [
                r'作业进度[：:]\s*(\d+(?:\.\d+)?)\s*%',
                r'完成进度[：:]\s*(\d+(?:\.\d+)?)\s*%',
                r'进度[：:]\s*(\d+(?:\.\d+)?)\s*%',
                r'已完成\s*(\d+(?:\.\d+)?)\s*%'
            ]

            for pattern in patterns:
                match = re.search(pattern, summary_text)
                if match:
                    return f"{match.group(1)}%"

            text_patterns = [
                r'作业状态[：:]\s*([^。\n]+)',
                r'进度描述[：:]\s*([^。\n]+)',
                r'当前状态[：:]\s*([^。\n]+)'
            ]

            for pattern in text_patterns:
                match = re.search(pattern, summary_text)
                if match:
                    progress_desc = match.group(1).strip()
                    if any(keyword in progress_desc for keyword in ['进行中', '等待中', '已完成', '未完成', '暂停', '取消']):
                        return progress_desc

            return None
        except Exception as e:
            self.append_log(f"[ERROR] 提取作业进度失败: {e}")
            return None

    def sync_client_positions(self):
        try:
            if not hasattr(self, 'cloud_client') or not self.cloud_client:
                return

            all_status = self.cloud_client.get_all_machine_status()

            for machine_id, status_data in all_status.items():
                position = status_data.get('position', (0, 0))
                x, y = position

                status = status_data.get('status', '')

                if hasattr(self, 'visualization_widget') and self.visualization_widget:
                    if machine_id in self.visualization_widget.machine_items:
                        machine_item = self.visualization_widget.machine_items[machine_id]
                        machine_item.client_driven_mode = self.client_driven_mode

                    self.visualization_widget.update_machine_position_from_client(
                        machine_id, x, y, smooth=True
                    )

                    if status == '作业中':
                        current_task = status_data.get('current_task')

                        if current_task:
                            plot_id = current_task.get('plot_id')
                            task_type = current_task.get('task_type')

                            if plot_id and task_type:
                                operation_phase = self._determine_operation_phase(task_type)

                                self.visualization_widget.update_work_effect(
                                    plot_id, task_type, machine_id, operation_phase
                                )
        except Exception as e:
            logger.error(f"同步客户端位置失败: {e}")

    def poll_system_events(self):
        try:
            if not getattr(self, '_event_polling_enabled', True):
                return

            if getattr(self, '_dispatch_completion_handled', False):
                return

            if not getattr(self, 'dispatch_active', False):
                return

            if not getattr(self, 'realtime_mode', False):
                return

            if hasattr(self, 'cloud_client') and self.cloud_client:
                processed_count = self.cloud_client.poll_and_process_events(limit=50)
                if hasattr(self, 'sync_machine_status_from_cloud'):
                    self.sync_machine_status_from_cloud()
                if processed_count > 0:
                    logger.debug(f"处理了 {processed_count} 个系统事件")

        except Exception as e:
            logger.error(f"轮询系统事件失败: {e}")

    def set_client_driven_mode(self, enabled: bool):
        try:
            self.client_driven_mode = enabled

            if enabled:
                if hasattr(self, 'animation_controller') and self.animation_controller:
                    self.animation_controller.pause()

                if hasattr(self, 'info_panel'):
                    self.info_panel.append_log("[系统] 已切换到客户端驱动模式")
            else:
                if hasattr(self, 'animation_controller') and self.animation_controller:
                    self.animation_controller.play()

                if hasattr(self, 'info_panel'):
                    self.info_panel.append_log("[系统] 已切换到本地路径回放，位置按计划路径计算")

        except Exception as e:
            import traceback
            traceback.print_exc()

add_event_driven_methods_to_mainwindow(MainWindow)


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')

    window = MainWindow()
    window.show()

    sys.exit(app.exec_())

if __name__ == '__main__':
    main()
