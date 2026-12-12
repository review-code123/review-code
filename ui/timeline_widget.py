from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGraphicsView,
                             QGraphicsScene, QPushButton, QSlider, QLabel,
                             QScrollArea, QFrame)
from PyQt5.QtCore import Qt, QRectF, QPointF, pyqtSignal, QTimer, QEvent
from PyQt5.QtGui import QFont, QColor, QPen, QBrush, QPainter, QMouseEvent
from ui.flow_node import NodeItem, BranchItem
import re


class TimelineGraphicsView(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.timeline_widget = parent
        self._is_dragging = False
        self._drag_start_pos = None

    def wheelEvent(self, event):
        if self.timeline_widget and len(self.timeline_widget.nodes) == 0:
            event.ignore()
            return

        if event.angleDelta().y() > 0:
            factor = 1.15
        else:
            factor = 0.85

        if self.timeline_widget:
            new_scale = self.timeline_widget.scale_factor * factor

            if 0.5 <= new_scale <= 3.0:
                self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
                self.scale(factor, factor)
                self.timeline_widget.scale_factor = new_scale

        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            item = self.itemAt(event.pos())
            if item is None or not isinstance(item, (NodeItem, BranchItem)):
                self._is_dragging = True
                self._drag_start_pos = event.pos()
                self.setCursor(Qt.ClosedHandCursor)
                event.accept()
                return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._is_dragging and self._drag_start_pos:
            delta = event.pos() - self._drag_start_pos
            self._drag_start_pos = event.pos()

            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - delta.x()
            )
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() - delta.y()
            )
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._is_dragging:
            self._is_dragging = False
            self._drag_start_pos = None
            self.setCursor(Qt.ArrowCursor)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

class TimelineWidget(QWidget):
    node_clicked = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nodes = {}
        self.branches = []
        self.current_active_node = None
        self.master_nodes = []
        self.active_master_id = None
        self.node_positions = {}
        self.scale_factor = 1.0

        self.vertical_occupancy = {}
        self.agent_lanes = {}
        self.vertical_spacing = 180
        self.node_width = 240
        self.node_height = 80

        self.master_node_min_spacing = 300
        self.master_node_adaptive_margin = 100

        self.child_node_min_spacing = 200
        self.child_node_adaptive_margin = 80

        self.animation_timer = QTimer()
        self.animation_timer.timeout.connect(self.update_highlight_animation)
        self.highlight_animation_state = 0
        self.highlight_target_node = None

        self.auto_fit_timer = QTimer()
        self.auto_fit_timer.setSingleShot(True)
        self.auto_fit_timer.timeout.connect(self.fit_to_content)
        self.auto_fit_delay = 100

        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        control_panel = self.create_control_panel()
        layout.addWidget(control_panel)

        self.flowchart_area = self.create_flowchart_area()
        layout.addWidget(self.flowchart_area)

    def create_control_panel(self):
        panel = QFrame()

        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 5, 10, 5)


        reset_btn = QPushButton("Reset View")
        reset_btn.clicked.connect(self.reset_view)
        layout.addWidget(reset_btn)

        export_btn = QPushButton("Export Flowchart")
        export_btn.clicked.connect(self.export_timeline)
        layout.addWidget(export_btn)

        fit_btn = QPushButton("Fit to View")
        fit_btn.clicked.connect(self.fit_to_content)
        layout.addWidget(fit_btn)

        auto_scroll_btn = QPushButton("Scroll to Current")
        auto_scroll_btn.clicked.connect(self.auto_scroll_to_current)
        layout.addWidget(auto_scroll_btn)

        layout.addStretch()

        return panel

    def create_flowchart_area(self):
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setStyleSheet("""
            QScrollArea {
                border: 1px solid #bdc3c7;
                background-color: white;
                border-radius: 5px;
            }
        """)

        self.scene = QGraphicsScene()
        self.scene.setSceneRect(QRectF(0, 0, 600, 400))

        self.view = TimelineGraphicsView(self)
        self.view.setScene(self.scene)
        self.view.setRenderHint(QPainter.Antialiasing)
        self.view.setStyleSheet("""
            QGraphicsView {
                border: none;
                background-color: white;
            }
        """)

        scroll_area.setWidget(self.view)

        return scroll_area

    def _calculate_master_node_x_position(self, node_id, title, description):
        if len(self.master_nodes) == 0:
            return 50

        temp_node = NodeItem(node_id, title, description, "master")
        node_width = temp_node.boundingRect().width()

        prev_node = self.master_nodes[-1]
        prev_x = prev_node.pos().x()
        prev_width = prev_node.boundingRect().width()

        fixed_spacing = self.master_node_min_spacing
        adaptive_spacing = prev_width + self.master_node_adaptive_margin

        return prev_x + max(fixed_spacing, adaptive_spacing)

    def add_master_node(self, node_id, title, description=""):
        x = self._calculate_master_node_x_position(node_id, title, description)
        y = 100

        node = NodeItem(node_id, title, description, "master")
        node.setPos(x, y)
        node.signals.clicked.connect(self.on_node_clicked)

        self.scene.addItem(node)
        self.nodes[node_id] = node
        self.master_nodes.append(node)
        self.node_positions[node_id] = QPointF(x, y)

        self.show_node_with_animation(node)

        if len(self.master_nodes) > 1:
            prev_node = self.master_nodes[-2]
            branch = BranchItem(prev_node, node, "main", "main")
            self.scene.addItem(branch)
            self.branches.append(branch)

        self.schedule_auto_fit()

        return node

    def add_child_node(self, parent_id, node_id, title, description="", node_type="child"):
        if parent_id not in self.nodes:
            return None

        parent_node = self.nodes[parent_id]

        agent_name = self._extract_agent_name_from_title(title)
        is_first_step = self._is_agent_first_step(agent_name, parent_id)

        optimal_pos = self._calculate_optimal_position(parent_node, parent_id, agent_name, is_first_step)
        x = optimal_pos.x()
        y = optimal_pos.y()

        node = NodeItem(node_id, title, description, node_type)
        node.setPos(x, y)
        node.signals.clicked.connect(self.on_node_clicked)

        if not is_first_step:
            prev_node = self._find_last_agent_node(agent_name)
        else:
            prev_node = None

        self.scene.addItem(node)
        self.nodes[node_id] = node
        self.node_positions[node_id] = QPointF(x, y)

        self.show_node_with_animation(node)

        if is_first_step:
            branch = BranchItem(parent_node, node, "child", "first")
        else:
            if prev_node:
                branch = BranchItem(prev_node, node, "child", "sequential")
            else:
                branch = BranchItem(parent_node, node, "child", "first")
        self.scene.addItem(branch)
        self.branches.append(branch)

        self.schedule_auto_fit()

        return node

    def _extract_agent_name_from_title(self, title):
        if "Farm Agent" in title:
            return "Farm Agent"
        elif "Environment Agent" in title:
            return "Environment Agent"
        elif "Decision Agent" in title:
            return "Decision Agent"
        elif "Query Agent" in title:
            return "Query Agent"
        elif "Prompt Generation Agent" in title:
            return "Prompt Generation Agent"

        elif "任务触发Agent" in title:
            return "任务触发Agent"
        elif "环境数据Agent" in title:
            return "环境数据Agent"
        elif "预测决策Agent" in title:
            return "预测决策Agent"
        elif "资料查询Agent" in title:
            return "资料查询Agent"
        elif "数据拟合Agent" in title:
            return "数据拟合Agent"
        elif "任务规划总Agent" in title:
            return "任务规划总Agent"
        else:
            import re
            match = re.search(r'(\w+\s*Agent)', title)
            if match:
                return match.group(1)
            return ""

    def _calculate_optimal_position(self, parent_node, parent_id, agent_name, is_first_step):
        parent_pos = parent_node.pos()

        if is_first_step:
            if agent_name in self.agent_lanes:
                y = self.agent_lanes[agent_name]
            else:
                y = self._find_available_lane(parent_pos.y(), agent_name)
                self.agent_lanes[agent_name] = y

            existing_children = self._count_children_of_parent(parent_id)
            base_x = parent_pos.x() + 80
            horizontal_spacing = 320
            x = base_x + (existing_children * horizontal_spacing)

            return QPointF(x, y)
        else:
            prev_node = self._find_last_agent_node(agent_name)
            if prev_node:
                prev_pos = prev_node.pos()

                prev_width = prev_node.boundingRect().width()

                min_spacing = self.child_node_min_spacing
                adaptive_margin = self.child_node_adaptive_margin
                adaptive_spacing = prev_width + adaptive_margin

                x = prev_pos.x() + max(min_spacing, adaptive_spacing)
                y = prev_pos.y()
                return QPointF(x, y)
            else:
                return self._calculate_default_position(parent_node, parent_id)

    def _find_available_lane(self, parent_y, agent_name):
        search_positions = [
            parent_y + 150,
            parent_y - 150,
            parent_y + 300,
            parent_y - 300,
            parent_y + 450,
            parent_y - 450,
            parent_y + 600,
            parent_y - 600,
        ]

        for pos_y in search_positions:
            if self._is_position_available(pos_y):
                return pos_y

        if self.nodes:
            y_positions = [node.pos().y() for node in self.nodes.values()]
            min_y = min(y_positions)
            max_y = max(y_positions)

            candidate_positions = [
                max_y + self.vertical_spacing,
                min_y - self.vertical_spacing,
            ]

            for pos_y in candidate_positions:
                if self._is_position_available(pos_y):
                    return pos_y

        return parent_y + 150

    def _is_position_available(self, y_position):
        for node_id, node in self.nodes.items():
            node_y = node.pos().y()

            if abs(node_y - y_position) < self.vertical_spacing:
                return False
        return True

    def _calculate_default_position(self, parent_node, parent_id):
        parent_pos = parent_node.pos()
        existing_children = self._count_children_of_parent(parent_id)
        base_x = parent_pos.x() + 80
        y = parent_pos.y() + 150
        horizontal_spacing = 320
        x = base_x + (existing_children * horizontal_spacing)
        return QPointF(x, y)

    def _is_agent_first_step(self, agent_name, parent_id):
        if not agent_name:
            return True

        for node in self.nodes.values():
            if agent_name in node.title:
                for branch in self.branches:
                    if (branch.end_node == node and
                        branch.start_node.node_id == parent_id and
                        branch.connection_type == "first"):
                        return False
        return True

    def _find_last_agent_node(self, agent_name):
        last_node = None
        for node in self.nodes.values():
            if agent_name in node.title:
                last_node = node
        return last_node

    def _add_sequential_node(self, prev_node, node_id, title, description="", node_type="child"):
        prev_pos = prev_node.pos()
        x = prev_pos.x() + 250
        y = prev_pos.y()

        node = NodeItem(node_id, title, description, node_type)
        node.setPos(x, y)
        node.signals.clicked.connect(self.on_node_clicked)

        self.scene.addItem(node)
        self.nodes[node_id] = node
        self.node_positions[node_id] = QPointF(x, y)

        self.show_node_with_animation(node)

        branch = BranchItem(prev_node, node, "child", "sequential")
        self.scene.addItem(branch)
        self.branches.append(branch)

        return node

    def _count_children_of_parent(self, parent_id):
        if parent_id not in self.nodes:
            return 0

        count = 0
        for branch in self.branches:
            if hasattr(branch, 'start_node') and hasattr(branch, 'end_node'):
                if branch.start_node.node_id == parent_id:
                    count += 1
        return count

    def _find_parent_for_plan_agent(self, agent_name):
        try:
            if self.master_nodes:
                return self.active_master_id or self.master_nodes[-1].node_id

            if self.nodes:
                for node_id, node in self.nodes.items():
                    if "Master Agent" in node.title:
                        return node_id

                return list(self.nodes.keys())[0]

            return None

        except Exception as e:
            print(f"[ERROR] Exception in _find_parent_for_plan_agent: {e}")
            return None

    def set_active_node(self, node_id):
        self.animation_timer.stop()

        if self.current_active_node:
            self.current_active_node.set_status("completed")

        if node_id in self.nodes:
            node = self.nodes[node_id]
            if node in self.master_nodes:
                self.active_master_id = node_id
            node.set_status("active")
            self.current_active_node = node
            self.highlight_target_node = node

            self.highlight_animation_state = 0
            self.animation_timer.start(500)

            self.scroll_to_node(node)

    def update_highlight_animation(self):
        if not self.highlight_target_node:
            self.animation_timer.stop()
            return

        self.highlight_animation_state += 1

        if self.highlight_animation_state % 2 == 0:
            self.highlight_target_node.setPen(QPen(QColor(241, 196, 15), 4))
        else:
            self.highlight_target_node.update_style()

        if self.highlight_animation_state >= 10:
            self.animation_timer.stop()
            self.highlight_target_node.update_style()

    def update_node_output(self, node_id, content):
        if node_id in self.nodes:
            node = self.nodes[node_id]

            if node.output_content:
                node.set_output_content(node.output_content + content)
            else:
                node.set_output_content(content)

    def scroll_to_node(self, node):
        if node:
            node_rect = node.sceneBoundingRect()
            self.view.centerOn(node_rect.center())

            view_rect = self.view.mapToScene(self.view.viewport().rect()).boundingRect()
            if not view_rect.contains(node_rect):
                self.view.ensureVisible(node_rect, 50, 50)

    def auto_scroll_to_current(self):
        if self.current_active_node:
            self.scroll_to_node(self.current_active_node)

    def show_node_with_animation(self, node):
        try:
            node.setOpacity(0.0)

            animation_steps = 10
            current_step = [0]

            def animate_opacity():
                current_step[0] += 1
                opacity = current_step[0] / animation_steps
                node.setOpacity(opacity)

                if current_step[0] >= animation_steps:
                    timer.stop()

            timer = QTimer()
            timer.timeout.connect(animate_opacity)
            timer.start(30)

            if not hasattr(self, 'animation_timers'):
                self.animation_timers = []
            self.animation_timers.append(timer)

        except Exception as e:
            print(f"[ERROR] Exception in show_node_with_animation: {e}")

            node.setOpacity(1.0)

    def schedule_auto_fit(self):
        self.auto_fit_timer.stop()
        self.auto_fit_timer.start(self.auto_fit_delay)

    def fit_to_content(self):
        if self.nodes:
            min_x = min(node.pos().x() for node in self.nodes.values())
            max_x = max(node.pos().x() + node.boundingRect().width() for node in self.nodes.values())
            min_y = min(node.pos().y() for node in self.nodes.values())
            max_y = max(node.pos().y() + node.boundingRect().height() for node in self.nodes.values())

            margin = 50
            scene_rect = QRectF(min_x - margin, min_y - margin,
                              max_x - min_x + 2 * margin,
                              max_y - min_y + 2 * margin)

            self.scene.setSceneRect(scene_rect)
            self.view.fitInView(scene_rect, Qt.KeepAspectRatio)

    def on_node_clicked(self, node):
        self.set_active_node(node.node_id)

        self.node_clicked.emit(node)

    def reset_view(self):
        self.scale_factor = 1.0
        self.view.resetTransform()

        if self.master_nodes:
            first_node = self.master_nodes[0]
            self.scroll_to_node(first_node)

    def export_timeline(self):
        from PyQt5.QtWidgets import QFileDialog
        from PyQt5.QtGui import QPixmap

        visible_rect = self.view.mapToScene(self.view.viewport().rect()).boundingRect()

        pixmap = QPixmap(visible_rect.size().toSize())
        pixmap.fill(Qt.white)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)

        self.scene.render(painter, QRectF(pixmap.rect()), visible_rect)
        painter.end()

        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export Flowchart", "", "PNG Images (*.png);;PDF Files (*.pdf)"
        )

        if file_path:
            pixmap.save(file_path)

    def parse_and_add_step(self, output_text):
        if not output_text or not isinstance(output_text, str):
            return

        try:
            if not all(marker in output_text for marker in ["执行计划", "/", "==="]):
                return

            lines = output_text.strip().split('\n')
            for line in lines:
                if all(marker in line for marker in ["执行计划", "/", "==="]):
                        cleaned_line = line.replace("===", "").strip()

                        if ":" in cleaned_line:
                            step_info, description = cleaned_line.split(":", 1)
                            description = description.strip()
                        else:
                            step_info = cleaned_line
                            description = ""

                        parts = step_info.strip().split()
                        if len(parts) >= 2:
                            agent_name = parts[0].strip()
                            step_part = parts[1].strip()

                            if not agent_name or not step_part:
                                continue

                            if "/" in step_part:
                                step_parts = step_part.split("/")
                                if len(step_parts) >= 1:
                                    current_step = step_parts[0].strip()

                                    if not current_step.isdigit():
                                        continue
                                else:
                                    continue

                                node_id = f"{agent_name}_{current_step}"

                                if "Master Agent" in agent_name:
                                    if node_id not in self.nodes:
                                        self.add_master_node(node_id, f"{agent_name} 步骤 {current_step}", description)
                                else:
                                    parent_id = None

                                    if self.master_nodes:
                                        parent_id = self.master_nodes[-1].node_id

                                    if parent_id and node_id not in self.nodes:
                                        node_type = agent_name.lower().replace(" agent", "").replace(" ", "_")
                                        self.add_child_node(parent_id, node_id, f"{agent_name} 步骤 {current_step}", description, node_type)

        except (ValueError, IndexError, AttributeError) as e:
            print(f"[ERROR] Failed to parse step information: {e}")
        except Exception as e:
            print(f"[ERROR] Unexpected error in parse_and_add_step: {e}")
            import traceback
            traceback.print_exc()

    def pre_create_nodes(self, agent_name, steps, offset=0):
        try:
            for i, s in enumerate(steps, offset + 1):
                node_id = f"{agent_name}_{i}"
                desc = s.get('desc', s.get('step', ''))
                if node_id not in self.nodes:
                    if 'Master Agent' in agent_name:
                        self.add_master_node(node_id, f"{agent_name} 步骤 {i}", desc)
                    else:
                        parent_id = self._find_parent_for_plan_agent(agent_name)
                        if parent_id:
                            node_type = agent_name.lower().replace(' agent', '').replace(' ', '_')
                            self.add_child_node(
                                parent_id, node_id,
                                f"{agent_name} 步骤 {i}", desc, node_type)
        except Exception as e:
            print(f"[ERROR] Exception in pre_create_nodes: {e}")

    def parse_plan_phase(self, output_text):
        agent_steps = {}

        lines = output_text.strip().split('\n')
        for line in lines:
            if "Plan阶段结果:" in line:
                plan_pattern = r"(.+?)\s*Plan阶段结果:\s*\{([^}]*)\}"
                match = re.search(plan_pattern, line)

                if match:
                    agent_name = match.group(1).strip()
                    plan_content = match.group(2)

                    steps_pattern = r'"step":\s*"([^"]+)"'
                    step = re.search(steps_pattern, plan_content)

                    if step:
                        step_name = step.group(1)
                        if agent_name not in agent_steps:
                            agent_steps[agent_name] = []
                        agent_steps[agent_name].append(step_name)

        for agent_name, steps in agent_steps.items():
            if "Master Agent" in agent_name:
                for i, step_name in enumerate(steps):
                    node_id = f"{agent_name}_{i+1}"
                    step_title = f"{agent_name} 步骤 {i+1}"

                    if node_id not in self.nodes:
                        self.add_master_node(node_id, step_title, f"步骤: {step_name}")
            else:
                parent_id = self._find_parent_for_plan_agent(agent_name)
                if parent_id:
                    for i, step_name in enumerate(steps):
                        node_id = f"{agent_name}_{i+1}"
                        step_title = f"{agent_name} 步骤 {i+1}"
                        node_type = agent_name.lower().replace(" agent", "").replace(" ", "_")

                        if node_id not in self.nodes:
                            self.add_child_node(parent_id, node_id, step_title, f"步骤: {step_name}", node_type)

    def clear_timeline(self):
        self.active_master_id = None
        for node in self.nodes.values():
            self.scene.removeItem(node)
        for branch in self.branches:
            self.scene.removeItem(branch)

        self.nodes.clear()
        self.branches.clear()
        self.master_nodes.clear()
        self.node_positions.clear()
        self.current_active_node = None

    def mark_current_step(self, output_text):
        step_pattern = r"===\s*(.+?)\s*执行计划\s*(\d+)/(\d+):\s*(.+?)\s*==="
        match = re.search(step_pattern, output_text)

        if match:
            agent_name, current_step, total_steps, description = match.groups()
            node_id = f"{agent_name}_{current_step}"
            self.set_active_node(node_id)

            if node_id not in self.nodes:
                self.parse_and_add_step(output_text)
