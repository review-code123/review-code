from PyQt5.QtCore import Qt, QPoint, QRect, QSize
from PyQt5.QtWidgets import QLayout, QWidgetItem, QStyle, QSizePolicy


class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=-1, hspacing=-1, vspacing=-1):
        super().__init__(parent)
        self._item_list = []

        if margin >= 0:
            self.setContentsMargins(margin, margin, margin, margin)
        else:
            self.setContentsMargins(10, 10, 10, 10)

        self._hspacing = hspacing
        self._vspacing = vspacing

    def __del__(self):
        item = self.takeAt(0)
        while item:
            item = self.takeAt(0)

    def addItem(self, item):
        self._item_list.append(item)

    def horizontalSpacing(self):
        if self._hspacing >= 0:
            return self._hspacing
        else:
            return self.smartSpacing(QStyle.PM_LayoutHorizontalSpacing)

    def verticalSpacing(self):
        if self._vspacing >= 0:
            return self._vspacing
        else:
            return self.smartSpacing(QStyle.PM_LayoutVerticalSpacing)

    def count(self):
        return len(self._item_list)

    def itemAt(self, index):
        if 0 <= index < len(self._item_list):
            return self._item_list[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self._item_list):
            return self._item_list.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Horizontal | Qt.Vertical)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        height = self.doLayout(QRect(0, 0, width, 0), True)
        return height

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()

        for item in self._item_list:
            size = size.expandedTo(item.minimumSize())

        left, top, right, bottom = self.getContentsMargins()
        size += QSize(left + right, top + bottom)

        return size

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self.doLayout(rect, False)

    def doLayout(self, rect, testOnly=False):
        left, top, right, bottom = self.getContentsMargins()

        effective_rect = rect.adjusted(+left, +top, -right, -bottom)
        x = effective_rect.x()
        y = effective_rect.y()
        line_height = 0

        for item in self._item_list:
            widget = item.widget()

            size_x = item.sizeHint().width()
            size_y = item.sizeHint().height()

            spacing_x = self.horizontalSpacing()
            if spacing_x == -1:
                spacing_x = widget.style().layoutSpacing(
                    QSizePolicy.PushButton,
                    QSizePolicy.PushButton,
                    Qt.Horizontal
                )

            if x + size_x > effective_rect.right() and line_height > 0:
                x = effective_rect.x()
                y += line_height + self.verticalSpacing()
                line_height = 0

            if not testOnly:
                item.setGeometry(QRect(QPoint(x, y), QSize(size_x, size_y)))

            x += size_x + spacing_x
            line_height = max(line_height, size_y)

        return y + line_height - rect.y() + bottom

    def smartSpacing(self, pm):
        parent = self.parent()
        if not parent:
            return -1

        elif parent.isWidgetType():
            return parent.style().pixelMetric(pm, None, parent)

        else:
            return parent.spacing()
