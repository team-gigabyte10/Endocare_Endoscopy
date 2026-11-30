"""
Drawing Board with Captured Images (Endoscopy Annotation Workstation)
=====================================================================
Faithfully reproduces the Endocare / Hisoft 2.42 clinical drawing board.
Features crisp vector tool icons, classic 2-column MS Paint toolbox layout,
line thickness & fill style selectors, responsive 1:1 medical canvas,
and compact height (<560px) to prevent laptop screen overflow.
"""

import os
import math
import datetime
from typing import Optional, Dict, Any, List

import cv2
import numpy as np

from PySide6.QtCore import Qt, QPoint, QRect, QSize, Signal
from PySide6.QtGui import (
    QColor, QImage, QPixmap, QPainter, QPen, QBrush, QFont,
    QKeySequence, QPolygon
)
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QFrame, QScrollArea, QMenuBar,
    QMessageBox, QInputDialog, QSizePolicy, QApplication
)

from app.services.database import DatabaseService


class PaintToolButton(QPushButton):
    """Classic Windows MS Paint / Hisoft styled tool button with crisp vector QPainter icon."""
    def __init__(self, tool_id: str, tooltip: str, parent=None):
        super().__init__(parent)
        self.tool_id = tool_id
        self.setToolTip(tooltip)
        self.setFixedSize(25, 23)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QPushButton {
                background-color: #E2E8F0;
                border-top: 1.5px solid #FFFFFF;
                border-left: 1.5px solid #FFFFFF;
                border-right: 1.5px solid #71717A;
                border-bottom: 1.5px solid #71717A;
                border-radius: 1px;
            }
            QPushButton:hover {
                background-color: #CBD5E1;
            }
            QPushButton:checked {
                background-color: #CBD5E1;
                border-top: 1.5px solid #3F3F46;
                border-left: 1.5px solid #3F3F46;
                border-right: 1px solid #FFFFFF;
                border-bottom: 1px solid #FFFFFF;
            }
        """)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()

        # Visual offset when checked/pressed
        dx = 1 if self.isChecked() else 0
        dy = 1 if self.isChecked() else 0

        p.translate(dx, dy)
        pen_dark = QPen(QColor("#0F172A"), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen_dark)

        tid = self.tool_id
        if tid == "select_free":
            p.setPen(QPen(QColor("#1E293B"), 1, Qt.DashLine))
            p.drawEllipse(4, 3, w - 8, h - 7)
        elif tid == "select_rect":
            p.setPen(QPen(QColor("#1E293B"), 1, Qt.DashLine))
            p.drawRect(4, 3, w - 9, h - 7)
        elif tid == "eraser":
            p.setBrush(QBrush(QColor("#F472B6")))
            p.drawPolygon([QPoint(5, 17), QPoint(11, 17), QPoint(18, 9), QPoint(12, 9)])
            p.setBrush(QBrush(QColor("#F1F5F9")))
            p.drawPolygon([QPoint(12, 9), QPoint(18, 9), QPoint(15, 4), QPoint(9, 4)])
        elif tid == "fill":
            p.drawLine(5, 10, 13, 17)
            p.drawLine(13, 17, 18, 12)
            p.drawLine(18, 12, 10, 5)
            p.drawLine(10, 5, 5, 10)
            p.setBrush(QBrush(QColor("#DC2626")))
            p.drawEllipse(4, 15, 3, 3)
        elif tid == "dropper":
            p.drawLine(5, 17, 8, 14)
            p.drawLine(8, 14, 17, 5)
            p.drawEllipse(15, 3, 4, 4)
        elif tid == "magnifier":
            p.drawEllipse(4, 3, 10, 10)
            p.drawLine(12, 12, 19, 18)
        elif tid == "pencil":
            p.drawLine(4, 17, 17, 4)
            p.drawLine(6, 18, 18, 6)
            p.drawLine(4, 17, 6, 18)
        elif tid == "brush":
            p.drawLine(6, 16, 17, 5)
            p.setBrush(QBrush(QColor("#0F172A")))
            p.drawEllipse(4, 14, 4, 4)
        elif tid == "airbrush":
            p.drawRect(8, 8, 8, 10)
            p.drawRect(10, 4, 4, 4)
            p.drawPoint(4, 4); p.drawPoint(6, 6); p.drawPoint(3, 7)
        elif tid == "text":
            font = QFont("Arial", 11, QFont.Bold)
            p.setFont(font)
            p.drawText(QRect(0, 0, w, h), Qt.AlignCenter, "A")
        elif tid == "line":
            p.drawLine(4, 17, 19, 4)
        elif tid == "arrow":
            p.drawLine(4, 17, 17, 5)
            p.setBrush(QBrush(QColor("#0F172A")))
            p.drawPolygon([QPoint(17, 5), QPoint(10, 6), QPoint(16, 12)])
        elif tid == "rect":
            p.drawRect(4, 4, 16, 13)
        elif tid == "polygon":
            p.drawPolygon([QPoint(9, 3), QPoint(17, 6), QPoint(19, 16), QPoint(5, 16), QPoint(4, 9)])
        elif tid == "ellipse":
            p.drawEllipse(3, 4, 17, 13)
        elif tid == "round_rect":
            p.drawRoundedRect(4, 4, 16, 13, 3, 3)


class LineWidthSelector(QFrame):
    """Classic line thickness selector with 4 distinct stroke widths."""
    width_changed = Signal(int)

    def __init__(self, current_width: int = 3, parent=None):
        super().__init__(parent)
        self.current_width = current_width
        self.setFixedSize(50, 56)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QFrame {
                background-color: #CBD5E1;
                border-top: 1.5px solid #71717A;
                border-left: 1.5px solid #71717A;
                border-right: 1.5px solid #FFFFFF;
                border-bottom: 1.5px solid #FFFFFF;
            }
        """)

    def set_width(self, w: int):
        self.current_width = w
        self.update()
        self.width_changed.emit(w)

    def mousePressEvent(self, event):
        y = event.pos().y()
        # 4 slots: 0-14px -> 1, 14-28px -> 2, 28-42px -> 3, 42-56px -> 5
        if y < 14:
            self.set_width(1)
        elif y < 28:
            self.set_width(2)
        elif y < 42:
            self.set_width(3)
        else:
            self.set_width(5)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)

        widths = [(1, 7), (2, 21), (3, 35), (5, 49)]
        w_box = self.width()

        for w_val, y_pos in widths:
            if self.current_width == w_val:
                # Active selection highlight box
                p.setPen(QColor("#0284C7"))
                p.setBrush(QColor("#BAE6FD"))
                p.drawRect(2, y_pos - 6, w_box - 5, 12)

            p.setPen(QPen(QColor("#0F172A"), w_val))
            p.drawLine(8, y_pos, w_box - 9, y_pos)


class FillStyleSelector(QFrame):
    """Classic 3-tier shape fill style selector (Outline, Semi/Dual, Solid)."""
    style_changed = Signal(str)

    def __init__(self, current_style: str = "outline", parent=None):
        super().__init__(parent)
        self.current_style = current_style  # "outline", "semi", "solid"
        self.setFixedSize(50, 50)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QFrame {
                background-color: #CBD5E1;
                border-top: 1.5px solid #71717A;
                border-left: 1.5px solid #71717A;
                border-right: 1.5px solid #FFFFFF;
                border-bottom: 1.5px solid #FFFFFF;
            }
        """)

    def set_style(self, s: str):
        self.current_style = s
        self.update()
        self.style_changed.emit(s)

    def mousePressEvent(self, event):
        y = event.pos().y()
        if y < 17:
            self.set_style("outline")
        elif y < 34:
            self.set_style("semi")
        else:
            self.set_style("solid")

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)

        styles = [("outline", 2), ("semi", 18), ("solid", 34)]
        w_box = self.width()

        for s_val, y_pos in styles:
            if self.current_style == s_val:
                p.setPen(QColor("#0284C7"))
                p.setBrush(QColor("#BAE6FD"))
                p.drawRect(2, y_pos, w_box - 5, 14)

            # Draw preview box
            box_rect = QRect(8, y_pos + 2, w_box - 17, 10)
            if s_val == "outline":
                p.setPen(QPen(QColor("#0F172A"), 1))
                p.setBrush(Qt.NoBrush)
                p.drawRect(box_rect)
            elif s_val == "semi":
                p.setPen(QPen(QColor("#0F172A"), 1))
                p.setBrush(QBrush(QColor("#0284C7")))
                p.drawRect(box_rect)
            elif s_val == "solid":
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(QColor("#0284C7")))
                p.drawRect(box_rect)


class AnnotationCanvas(QWidget):
    """
    Responsive 1:1 square canvas.
    Maintains an internal 600x600 high-resolution diagnostic buffer,
    scaling dynamically to fit laptop viewports while mapping mouse coordinates accurately.
    """
    cursor_moved = Signal(int, int)
    tool_message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet("background-color: #000000;")

        # Internal high-resolution buffer (600x600 square)
        self._buf_w: int = 600
        self._buf_h: int = 600
        self._base_pixmap: Optional[QPixmap] = None
        self._current_pixmap: Optional[QPixmap] = None
        self._undo_stack: List[QPixmap] = []
        self._redo_stack: List[QPixmap] = []
        self._max_undo: int = 25

        # Drawing tool states
        self.active_tool: str = "ellipse"
        self.pen_color: QColor = QColor(220, 38, 38)  # Clinical Red default
        self.pen_width: int = 3
        self.fill_mode: str = "outline"  # "outline", "semi", "solid"

        # Interactive stroke tracking in internal image coordinates
        self._drawing: bool = False
        self._start_pos: QPoint = QPoint()
        self._last_pos: QPoint = QPoint()
        self._current_pos: QPoint = QPoint()

        # Target display size on screen (compact for laptops: ~420x420)
        self.setFixedSize(420, 420)

    def _to_img_coords(self, pos: QPoint) -> QPoint:
        """Maps display widget coordinates to internal 600x600 buffer coordinates."""
        dw = max(1, self.width())
        dh = max(1, self.height())
        ix = int(pos.x() * self._buf_w / dw)
        iy = int(pos.y() * self._buf_h / dh)
        return QPoint(max(0, min(self._buf_w - 1, ix)), max(0, min(self._buf_h - 1, iy)))

    def _to_disp_coords(self, pt: QPoint) -> QPoint:
        """Maps internal 600x600 buffer coordinates to display widget coordinates."""
        dw = max(1, self.width())
        dh = max(1, self.height())
        dx = int(pt.x() * dw / self._buf_w)
        dy = int(pt.y() * dh / self._buf_h)
        return QPoint(dx, dy)

    def set_image(self, pixmap: Optional[QPixmap]):
        """Sets base endoscopy image standardized to 600x600 square."""
        if pixmap and not pixmap.isNull():
            if pixmap.width() != self._buf_w or pixmap.height() != self._buf_h:
                scaled = pixmap.scaled(self._buf_w, self._buf_h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                cx = max(0, (scaled.width() - self._buf_w) // 2)
                cy = max(0, (scaled.height() - self._buf_h) // 2)
                self._base_pixmap = scaled.copy(cx, cy, self._buf_w, self._buf_h)
            else:
                self._base_pixmap = pixmap.copy()
            self._current_pixmap = self._base_pixmap.copy()
        else:
            img = QImage(self._buf_w, self._buf_h, QImage.Format_RGB32)
            img.fill(QColor("#000000"))
            self._base_pixmap = QPixmap.fromImage(img)
            self._current_pixmap = self._base_pixmap.copy()

        self._undo_stack.clear()
        self._redo_stack.clear()
        self._push_undo()
        self.update()

    def _push_undo(self):
        if self._current_pixmap:
            if len(self._undo_stack) >= self._max_undo:
                self._undo_stack.pop(0)
            self._undo_stack.append(self._current_pixmap.copy())
            self._redo_stack.clear()

    def undo(self):
        if len(self._undo_stack) > 1:
            self._redo_stack.append(self._undo_stack.pop())
            self._current_pixmap = self._undo_stack[-1].copy()
            self.update()

    def redo(self):
        if self._redo_stack:
            state = self._redo_stack.pop()
            self._undo_stack.append(state.copy())
            self._current_pixmap = state.copy()
            self.update()

    def reset_to_original(self):
        if self._base_pixmap:
            self._current_pixmap = self._base_pixmap.copy()
            self._push_undo()
            self.update()

    def clear_canvas(self):
        if self._current_pixmap:
            img = QImage(self._buf_w, self._buf_h, QImage.Format_RGB32)
            img.fill(QColor("#000000"))
            self._current_pixmap = QPixmap.fromImage(img)
            self._push_undo()
            self.update()

    def rotate_image(self, degrees: int):
        if not self._current_pixmap or self._current_pixmap.isNull():
            return
        from PySide6.QtGui import QTransform
        transform = QTransform().rotate(degrees)
        self._current_pixmap = self._current_pixmap.transformed(transform, Qt.SmoothTransformation)
        if self._base_pixmap:
            self._base_pixmap = self._base_pixmap.transformed(transform, Qt.SmoothTransformation)
        self._push_undo()
        self.update()

    def flip_image(self, horizontal: bool = True, vertical: bool = False):
        if not self._current_pixmap or self._current_pixmap.isNull():
            return
        qimg = self._current_pixmap.toImage().mirrored(horizontal, vertical)
        self._current_pixmap = QPixmap.fromImage(qimg)
        if self._base_pixmap:
            self._base_pixmap = QPixmap.fromImage(self._base_pixmap.toImage().mirrored(horizontal, vertical))
        self._push_undo()
        self.update()

    def apply_color_filter(self, filter_type: str):
        if not self._current_pixmap or self._current_pixmap.isNull():
            return
        qimg = self._current_pixmap.toImage().convertToFormat(QImage.Format_RGB888)
        w, h = qimg.width(), qimg.height()
        ptr = qimg.bits()
        arr = np.frombuffer(ptr, np.uint8).reshape((h, w, 3))

        if filter_type == "grayscale":
            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
            arr = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
        elif filter_type == "invert":
            arr = 255 - arr
        elif filter_type == "sharpen":
            kernel = np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]], dtype=np.float32)
            arr = cv2.filter2D(arr, -1, kernel)
        elif filter_type == "brightness":
            arr = cv2.convertScaleAbs(arr, alpha=1.0, beta=25)
        elif filter_type == "contrast":
            arr = cv2.convertScaleAbs(arr, alpha=1.2, beta=0)

        out_img = QImage(arr.data, w, h, 3 * w, QImage.Format_RGB888)
        self._current_pixmap = QPixmap.fromImage(out_img.copy())
        self._push_undo()
        self.update()

    def get_annotated_pixmap(self) -> QPixmap:
        """Returns the full 600x600 high-resolution composited pixmap."""
        if self._current_pixmap and not self._current_pixmap.isNull():
            return self._current_pixmap.copy()
        img = QImage(self._buf_w, self._buf_h, QImage.Format_RGB32)
        img.fill(QColor("#000000"))
        return QPixmap.fromImage(img)

    # -------------------------------------------------------------
    # Mouse Events
    # -------------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drawing = True
            pos_img = self._to_img_coords(event.pos())
            self._start_pos = pos_img
            self._last_pos = pos_img
            self._current_pos = pos_img

            if self.active_tool == "dropper":
                self._sample_color(pos_img)
                self._drawing = False
                return

            if self.active_tool == "text":
                self._drawing = False
                self._prompt_text_annotation(pos_img)
                return

            if self.active_tool in ("pencil", "brush", "airbrush", "eraser"):
                self._draw_segment(self._last_pos, self._last_pos)
                self.update()

    def mouseMoveEvent(self, event):
        pos_img = self._to_img_coords(event.pos())
        self.cursor_moved.emit(pos_img.x(), pos_img.y())
        if self._drawing:
            self._current_pos = pos_img
            if self.active_tool in ("pencil", "brush", "airbrush", "eraser"):
                self._draw_segment(self._last_pos, self._current_pos)
                self._last_pos = self._current_pos
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drawing:
            self._drawing = False
            self._current_pos = self._to_img_coords(event.pos())
            if self.active_tool in ("arrow", "ellipse", "rect", "line", "round_rect", "polygon"):
                self._commit_shape(self._start_pos, self._current_pos)
            self._push_undo()
            self.update()

    def _sample_color(self, pt: QPoint):
        if not self._current_pixmap:
            return
        img = self._current_pixmap.toImage()
        if 0 <= pt.x() < img.width() and 0 <= pt.y() < img.height():
            col = QColor(img.pixel(pt.x(), pt.y()))
            self.pen_color = col
            self.tool_message.emit(f"Color sampled: {col.name().upper()}")

    def _prompt_text_annotation(self, pt: QPoint):
        text, ok = QInputDialog.getText(
            self, "Add Clinical Text",
            "Enter finding label (e.g., 'Polyp 5mm', 'Ulcer', 'Bleeding'):"
        )
        if ok and text.strip():
            painter = QPainter(self._current_pixmap)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)

            font = QFont("Segoe UI", max(11, self.pen_width * 4), QFont.Bold)
            painter.setFont(font)

            fm = painter.fontMetrics()
            rect = fm.boundingRect(text.strip())
            rect.adjust(-5, -2, 5, 2)
            rect.moveTo(pt.x(), pt.y() - rect.height())

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 180))
            painter.drawRoundedRect(rect, 3, 3)

            painter.setPen(QPen(self.pen_color))
            painter.drawText(pt.x(), pt.y() - 3, text.strip())
            painter.end()

            self._push_undo()
            self.update()

    def _draw_segment(self, p1: QPoint, p2: QPoint):
        if not self._current_pixmap:
            return
        painter = QPainter(self._current_pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)

        pen = QPen()
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)

        if self.active_tool == "eraser":
            pen.setColor(QColor("#000000"))
            pen.setWidth(self.pen_width * 4)
        elif self.active_tool == "brush":
            pen.setColor(self.pen_color)
            pen.setWidth(self.pen_width * 3)
        elif self.active_tool == "airbrush":
            hl_color = QColor(self.pen_color)
            hl_color.setAlpha(90)
            pen.setColor(hl_color)
            pen.setWidth(self.pen_width * 4)
        else:
            # Pencil / Pen
            pen.setColor(self.pen_color)
            pen.setWidth(self.pen_width)

        painter.setPen(pen)
        painter.drawLine(p1, p2)
        painter.end()

    def _commit_shape(self, p1: QPoint, p2: QPoint):
        if not self._current_pixmap:
            return
        painter = QPainter(self._current_pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)

        pen = QPen(self.pen_color, self.pen_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)

        if self.fill_mode == "solid":
            painter.setBrush(QBrush(self.pen_color))
        elif self.fill_mode == "semi":
            semi_col = QColor(self.pen_color)
            semi_col.setAlpha(70)
            painter.setBrush(QBrush(semi_col))
        else:
            painter.setBrush(Qt.NoBrush)

        if self.active_tool == "ellipse":
            rect = QRect(p1, p2).normalized()
            painter.drawEllipse(rect)
        elif self.active_tool == "rect":
            rect = QRect(p1, p2).normalized()
            painter.drawRect(rect)
        elif self.active_tool == "round_rect":
            rect = QRect(p1, p2).normalized()
            painter.drawRoundedRect(rect, 8, 8)
        elif self.active_tool == "line":
            painter.drawLine(p1, p2)
        elif self.active_tool == "arrow":
            self._draw_arrow(painter, p1, p2)

        painter.end()

    def _draw_arrow(self, painter: QPainter, start: QPoint, end: QPoint):
        painter.drawLine(start, end)
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        length = math.hypot(dx, dy)
        if length < 5:
            return

        angle = math.atan2(dy, dx)
        arrow_size = max(14.0, self.pen_width * 4.5)

        p_wing1 = QPoint(
            int(end.x() - arrow_size * math.cos(angle - math.pi / 6)),
            int(end.y() - arrow_size * math.sin(angle - math.pi / 6))
        )
        p_wing2 = QPoint(
            int(end.x() - arrow_size * math.cos(angle + math.pi / 6)),
            int(end.y() - arrow_size * math.sin(angle + math.pi / 6))
        )

        painter.setBrush(QBrush(self.pen_color))
        painter.drawPolygon([end, p_wing1, p_wing2])

    def paintEvent(self, event):
        painter = QPainter(self)
        if self._current_pixmap and not self._current_pixmap.isNull():
            # Draw internal 600x600 buffer scaled to current display widget size
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawPixmap(0, 0, self.width(), self.height(), self._current_pixmap)
        else:
            painter.fillRect(self.rect(), QColor("#000000"))

        # Render live interactive preview during drag for shapes
        if self._drawing and self.active_tool in ("arrow", "ellipse", "rect", "line", "round_rect"):
            painter.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(self.pen_color, max(1, int(self.pen_width * self.width() / self._buf_w)), Qt.DashLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)

            if self.fill_mode == "solid":
                painter.setBrush(QBrush(self.pen_color))
            elif self.fill_mode == "semi":
                semi_col = QColor(self.pen_color)
                semi_col.setAlpha(70)
                painter.setBrush(QBrush(semi_col))
            else:
                painter.setBrush(Qt.NoBrush)

            dp1 = self._to_disp_coords(self._start_pos)
            dp2 = self._to_disp_coords(self._current_pos)

            if self.active_tool == "ellipse":
                painter.drawEllipse(QRect(dp1, dp2).normalized())
            elif self.active_tool == "rect":
                painter.drawRect(QRect(dp1, dp2).normalized())
            elif self.active_tool == "round_rect":
                painter.drawRoundedRect(QRect(dp1, dp2).normalized(), 6, 6)
            elif self.active_tool == "line":
                painter.drawLine(dp1, dp2)
            elif self.active_tool == "arrow":
                self._draw_arrow(painter, dp1, dp2)


class ThumbnailCard(QFrame):
    """Clickable thumbnail item in the right rail with green highlight."""
    clicked = Signal(str)

    def __init__(self, image_path: str, is_active: bool = False, parent=None):
        super().__init__(parent)
        self.image_path = image_path
        self.is_active = is_active
        self.setFixedSize(84, 64)
        self.setCursor(Qt.PointingHandCursor)
        self._init_ui()

    def _init_ui(self):
        self.setObjectName("thumbCard")
        self._update_style()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)

        self.lbl_img = QLabel()
        self.lbl_img.setAlignment(Qt.AlignCenter)
        self.lbl_img.setStyleSheet("background: #000000; border: none;")

        if self.image_path and os.path.exists(self.image_path):
            pix = QPixmap(self.image_path)
            if not pix.isNull():
                self.lbl_img.setPixmap(pix.scaled(80, 60, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lay.addWidget(self.lbl_img)

    def set_active(self, active: bool):
        self.is_active = active
        self._update_style()

    def _update_style(self):
        if self.is_active:
            self.setStyleSheet("""
                QFrame#thumbCard {
                    background-color: #000000;
                    border: 2.5px solid #22C55E;
                    border-radius: 2px;
                }
            """)
        else:
            self.setStyleSheet("""
                QFrame#thumbCard {
                    background-color: #1E293B;
                    border: 1px solid #475569;
                    border-radius: 2px;
                }
                QFrame#thumbCard:hover {
                    border: 1.5px solid #38BDF8;
                }
            """)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.image_path)


class DrawingBoardDialog(QDialog):
    """
    Main Clinical Drawing Board Workstation.
    Faithful to legacy Hisoft / Panorama 2.42 Medical Drawing Board.
    """
    def __init__(
        self,
        patient_auto_id: str,
        slot_index: int = 0,
        initial_image_path: Optional[str] = None,
        parent=None
    ):
        super().__init__(parent)
        self.setWindowTitle("Drawing Board with Captured Images")
        # Compact dimensions designed to fit any 768p or scaled laptop screen comfortably
        self.resize(960, 540)
        self.setMinimumSize(850, 470)
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setStyleSheet("""
            QDialog {
                background-color: #CBD5E1;
                color: #0F172A;
                font-family: 'Segoe UI', Arial, sans-serif;
            }
            QMenuBar {
                background-color: #F1F5F9;
                color: #0F172A;
                font-size: 11px;
                font-weight: 500;
                border-bottom: 1px solid #94A3B8;
            }
            QMenuBar::item {
                background: transparent;
                padding: 3px 8px;
            }
            QMenuBar::item:selected {
                background-color: #0284C7;
                color: #FFFFFF;
            }
            QMenu {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #94A3B8;
            }
            QMenu::item:selected {
                background-color: #0284C7;
                color: #FFFFFF;
            }
        """)

        self.patient_auto_id = patient_auto_id
        self.slot_index = slot_index
        self.current_image_path = initial_image_path
        self.action: str = "close"
        self.result_pixmap: Optional[QPixmap] = None

        self._db = DatabaseService.get_instance()
        self._thumb_cards: List[ThumbnailCard] = []

        self._init_menu_bar()
        self._init_ui()
        self._load_patient_thumbnails()
        self._load_initial_image()

    def _init_menu_bar(self):
        menubar = QMenuBar(self)

        # Edit Menu
        menu_edit = menubar.addMenu("Edit")
        act_undo = menu_edit.addAction("Undo")
        act_undo.setShortcut(QKeySequence.Undo)
        act_undo.triggered.connect(lambda: self.canvas.undo())

        act_redo = menu_edit.addAction("Redo")
        act_redo.setShortcut(QKeySequence.Redo)
        act_redo.triggered.connect(lambda: self.canvas.redo())

        menu_edit.addSeparator()
        act_clear = menu_edit.addAction("Clear Annotations (Reset to Base)")
        act_clear.triggered.connect(lambda: self.canvas.reset_to_original())

        act_blank = menu_edit.addAction("Clear Entire Canvas (Black)")
        act_blank.triggered.connect(lambda: self.canvas.clear_canvas())

        # Format Menu
        menu_fmt = menubar.addMenu("Format")
        for w in (1, 2, 3, 5):
            act_w = menu_fmt.addAction(f"Pen Width: {w}px")
            act_w.triggered.connect(lambda checked=False, val=w: self._set_pen_width(val))

        # Image Menu
        menu_img = menubar.addMenu("Image")
        act_r90 = menu_img.addAction("Rotate 90° Clockwise")
        act_r90.triggered.connect(lambda: self.canvas.rotate_image(90))

        act_r270 = menu_img.addAction("Rotate 90° Counter-Clockwise")
        act_r270.triggered.connect(lambda: self.canvas.rotate_image(-90))

        act_fliph = menu_img.addAction("Flip Horizontal")
        act_fliph.triggered.connect(lambda: self.canvas.flip_image(True, False))

        act_flipv = menu_img.addAction("Flip Vertical")
        act_flipv.triggered.connect(lambda: self.canvas.flip_image(False, True))

        # Color Filter Menu
        menu_flt = menubar.addMenu("Color Filter")
        act_gray = menu_flt.addAction("Grayscale")
        act_gray.triggered.connect(lambda: self.canvas.apply_color_filter("grayscale"))

        act_inv = menu_flt.addAction("Invert Colors")
        act_inv.triggered.connect(lambda: self.canvas.apply_color_filter("invert"))

        act_sharp = menu_flt.addAction("Sharpen")
        act_sharp.triggered.connect(lambda: self.canvas.apply_color_filter("sharpen"))

        act_brt = menu_flt.addAction("Brightness +10%")
        act_brt.triggered.connect(lambda: self.canvas.apply_color_filter("brightness"))

        act_cnt = menu_flt.addAction("Contrast +10%")
        act_cnt.triggered.connect(lambda: self.canvas.apply_color_filter("contrast"))

        # Extra Menus from reference
        menu_del = menubar.addMenu("Delete Selected Image(s)")
        menu_del.addAction("Delete Selected Capture").triggered.connect(self._handle_delete_image)

        menu_copy = menubar.addMenu("Copy Selected Image(s) to Another Patient")
        menu_copy.addAction("Copy to Patient...").triggered.connect(
            lambda: QMessageBox.information(self, "Copy Image", "Copy capture to target patient archive...")
        )

        self.layout_menu = menubar

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.setMenuBar(self.layout_menu)

        # Main Workspace: Left Retro Toolbox | Center Canvas | Right Thumbnails
        workspace = QWidget()
        ws_layout = QHBoxLayout(workspace)
        ws_layout.setContentsMargins(6, 6, 6, 6)
        ws_layout.setSpacing(8)

        # -------------------------------------------------------------
        # 1. LEFT RETRO TOOLBOX (Faithful to Reference Hisoft Image)
        # -------------------------------------------------------------
        toolbox_frame = QFrame()
        toolbox_frame.setFixedWidth(56)
        toolbox_frame.setStyleSheet("""
            QFrame {
                background-color: #CBD5E1;
                border-top: 1.5px solid #FFFFFF;
                border-left: 1.5px solid #FFFFFF;
                border-right: 1.5px solid #64748B;
                border-bottom: 1.5px solid #64748B;
            }
        """)
        tb_lay = QVBoxLayout(toolbox_frame)
        tb_lay.setContentsMargins(2, 4, 2, 4)
        tb_lay.setSpacing(4)

        # 8 Rows x 2 Columns of Classic Vector Tools
        tools_grid = QGridLayout()
        tools_grid.setContentsMargins(0, 0, 0, 0)
        tools_grid.setSpacing(1)

        tool_defs = [
            # Row 0: Freeform Select / Rectangular Select
            ("select_free", "Free-form Select"),
            ("select_rect", "Select Rectangle"),
            # Row 1: Eraser / Fill Bucket
            ("eraser", "Eraser / Color Eraser"),
            ("fill", "Fill with Color"),
            # Row 2: Dropper / Magnifier
            ("dropper", "Pick Color (Dropper)"),
            ("magnifier", "Magnifier"),
            # Row 3: Pencil / Brush
            ("pencil", "Pencil (Freehand Marker)"),
            ("brush", "Clinical Brush"),
            # Row 4: Airbrush / Text
            ("airbrush", "Airbrush (Fluorescent Tissue Highlighter)"),
            ("text", "Text Annotation"),
            # Row 5: Line / Directional Arrow
            ("line", "Line"),
            ("arrow", "Clinical Pointer Arrow (Identify Lesions)"),
            # Row 6: Rectangle / Polygon
            ("rect", "Rectangle"),
            ("polygon", "Polygon"),
            # Row 7: Ellipse / Rounded Rectangle
            ("ellipse", "Ellipse / Circle (Encircle Polyps & Findings)"),
            ("round_rect", "Rounded Rectangle"),
        ]

        self.tool_buttons: Dict[str, PaintToolButton] = {}
        for idx, (t_id, tip) in enumerate(tool_defs):
            r, c = idx // 2, idx % 2
            btn = PaintToolButton(t_id, tip)
            btn.clicked.connect(lambda checked=False, tid=t_id: self._select_tool(tid))
            tools_grid.addWidget(btn, r, c)
            self.tool_buttons[t_id] = btn

        tb_lay.addLayout(tools_grid)
        tb_lay.addSpacing(2)

        # Line Width Selector Box (4 Thicknesses)
        self.width_selector = LineWidthSelector(current_width=3, parent=self)
        self.width_selector.width_changed.connect(self._set_pen_width)
        tb_lay.addWidget(self.width_selector)
        tb_lay.addSpacing(2)

        # Fill Style Selector Box (Outline, Semi, Solid)
        self.fill_selector = FillStyleSelector(current_style="outline", parent=self)
        self.fill_selector.style_changed.connect(self._set_fill_mode)
        tb_lay.addWidget(self.fill_selector)
        tb_lay.addStretch()

        ws_layout.addWidget(toolbox_frame)

        # -------------------------------------------------------------
        # 2. CENTER CANVAS WORKSPACE (Compact & Centered)
        # -------------------------------------------------------------
        canvas_container = QWidget()
        canvas_container.setStyleSheet("background-color: #64748B;")
        c_lay = QVBoxLayout(canvas_container)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setAlignment(Qt.AlignCenter)

        self.canvas = AnnotationCanvas(self)
        self.canvas.cursor_moved.connect(self._update_coord_status)
        self.canvas.tool_message.connect(self._update_tool_message)
        c_lay.addWidget(self.canvas)
        ws_layout.addWidget(canvas_container, 1)

        # -------------------------------------------------------------
        # 3. RIGHT THUMBNAIL RAIL (Compact Tightly-Spaced Captures)
        # -------------------------------------------------------------
        right_panel = QFrame()
        right_panel.setFixedWidth(192)
        right_panel.setStyleSheet("""
            QFrame {
                background-color: #475569;
                border: 1px solid #334155;
            }
        """)
        rp_lay = QVBoxLayout(right_panel)
        rp_lay.setContentsMargins(3, 3, 3, 3)
        rp_lay.setSpacing(2)

        rp_title = QLabel("Captured Images")
        rp_title.setAlignment(Qt.AlignCenter)
        rp_title.setStyleSheet("font-size: 11px; font-weight: 700; color: #FFFFFF; border: none; background: transparent;")
        rp_lay.addWidget(rp_title)

        thumb_scroll = QScrollArea()
        thumb_scroll.setWidgetResizable(True)
        thumb_scroll.setStyleSheet("""
            QScrollArea { background-color: #334155; border: none; }
            QScrollBar:vertical {
                background: #1E293B;
                width: 8px;
                margin: 0;
            }
            QScrollBar::handle:vertical {
                background: #64748B;
                min-height: 20px;
                border-radius: 4px;
            }
        """)

        self.thumb_container = QWidget()
        self.thumb_container.setStyleSheet("background-color: #334155;")
        self.thumb_grid = QGridLayout(self.thumb_container)
        self.thumb_grid.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self.thumb_grid.setContentsMargins(2, 2, 2, 2)
        self.thumb_grid.setHorizontalSpacing(4)
        self.thumb_grid.setVerticalSpacing(4)

        thumb_scroll.setWidget(self.thumb_container)
        rp_lay.addWidget(thumb_scroll, 1)

        ws_layout.addWidget(right_panel)
        root.addWidget(workspace, 1)

        # -------------------------------------------------------------
        # 4. COMPACT BOTTOM BAR: Palette + Status + Actions (<46px)
        # -------------------------------------------------------------
        bottom_bar = QFrame()
        bottom_bar.setFixedHeight(46)
        bottom_bar.setStyleSheet("""
            QFrame {
                background-color: #CBD5E1;
                border-top: 1.5px solid #94A3B8;
            }
        """)
        bb_lay = QHBoxLayout(bottom_bar)
        bb_lay.setContentsMargins(6, 4, 6, 4)
        bb_lay.setSpacing(8)

        # Overlapping Foreground / Background Color Boxes (MS Paint style)
        color_box_frame = QFrame()
        color_box_frame.setFixedSize(36, 36)
        color_box_frame.setStyleSheet("background: transparent; border: none;")

        self.bg_swatch = QLabel(color_box_frame)
        self.bg_swatch.setGeometry(12, 12, 20, 20)
        self.bg_swatch.setStyleSheet("background-color: #FFFFFF; border: 1.5px solid #475569;")

        self.fg_swatch = QLabel(color_box_frame)
        self.fg_swatch.setGeometry(4, 4, 20, 20)
        self.fg_swatch.setStyleSheet("background-color: #DC2626; border: 1.5px solid #000000;")
        self.fg_swatch.setCursor(Qt.PointingHandCursor)
        self.fg_swatch.mousePressEvent = lambda e: self._choose_custom_color()

        bb_lay.addWidget(color_box_frame)

        # 28-Color Palette (2 rows x 14 columns, compact 13x13px swatches)
        palette_box = QWidget()
        palette_box.setStyleSheet("background: transparent; border: none;")
        pal_grid = QGridLayout(palette_box)
        pal_grid.setContentsMargins(0, 0, 0, 0)
        pal_grid.setSpacing(1)

        colors_row1 = [
            "#000000", "#78716C", "#7F1D1D", "#DC2626", "#EA580C", "#D97706",
            "#CA8A04", "#16A34A", "#0D9488", "#0284C7", "#2563EB", "#7C3AED",
            "#9333EA", "#C026D3"
        ]
        colors_row2 = [
            "#FFFFFF", "#D6D3D1", "#B91C1C", "#F87171", "#FB923C", "#FBBF24",
            "#FACC15", "#4ADE80", "#2DD4BF", "#38BDF8", "#60A5FA", "#A78BFA",
            "#C084FC", "#F472B6"
        ]

        for c_idx, hex_col in enumerate(colors_row1):
            btn = self._make_color_button(hex_col)
            pal_grid.addWidget(btn, 0, c_idx)
        for c_idx, hex_col in enumerate(colors_row2):
            btn = self._make_color_button(hex_col)
            pal_grid.addWidget(btn, 1, c_idx)

        bb_lay.addWidget(palette_box)

        # Status text
        self.lbl_status = QLabel("Draws an ellips with the selected outline width and fill style")
        self.lbl_status.setStyleSheet("color: #1E293B; font-size: 11px; font-weight: 500; border: none; background: transparent;")
        bb_lay.addWidget(self.lbl_status, 1)

        # Action Buttons (matching reference UI)
        btn_close = QPushButton("CLOSE")
        btn_close.setFixedSize(76, 30)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet("""
            QPushButton {
                background-color: #831843;
                color: #FFFFFF;
                font-weight: 700;
                font-size: 11px;
                border: 1px solid #701A75;
                border-radius: 2px;
            }
            QPushButton:hover { background-color: #9D174D; }
        """)
        btn_close.clicked.connect(self.reject)
        bb_lay.addWidget(btn_close)

        btn_blank = QPushButton("Leave Blank")
        btn_blank.setFixedSize(88, 30)
        btn_blank.setCursor(Qt.PointingHandCursor)
        btn_blank.setStyleSheet("""
            QPushButton {
                background-color: #FFFFFF;
                color: #0F172A;
                font-weight: 700;
                font-size: 11px;
                border: 1.5px solid #0284C7;
                border-radius: 2px;
            }
            QPushButton:hover { background-color: #E0F2FE; }
        """)
        btn_blank.clicked.connect(self._handle_leave_blank)
        bb_lay.addWidget(btn_blank)

        btn_add = QPushButton("Add This Image")
        btn_add.setFixedSize(108, 30)
        btn_add.setCursor(Qt.PointingHandCursor)
        btn_add.setStyleSheet("""
            QPushButton {
                background-color: #0284C7;
                color: #FFFFFF;
                font-weight: 700;
                font-size: 11px;
                border: 1px solid #0369A1;
                border-radius: 2px;
            }
            QPushButton:hover { background-color: #0369A1; }
        """)
        btn_add.clicked.connect(self._handle_add_image)
        bb_lay.addWidget(btn_add)

        # Coordinates readout at far right
        self.lbl_coords = QLabel("375,200")
        self.lbl_coords.setFixedWidth(64)
        self.lbl_coords.setAlignment(Qt.AlignCenter)
        self.lbl_coords.setStyleSheet("color: #475569; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        bb_lay.addWidget(self.lbl_coords)

        root.addWidget(bottom_bar)

        # Default tool selections
        self._select_tool("ellipse")
        self._set_pen_width(3)
        self._set_fill_mode("outline")
        self._set_active_color(QColor(220, 38, 38))

    def _make_color_button(self, hex_col: str) -> QPushButton:
        btn = QPushButton()
        btn.setFixedSize(13, 13)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(hex_col)
        btn.setStyleSheet(f"background-color: {hex_col}; border: 1px solid #475569; border-radius: 0px;")
        btn.clicked.connect(lambda checked=False, col=hex_col: self._set_active_color(QColor(col)))
        return btn

    def _set_active_color(self, color: QColor):
        self.canvas.pen_color = color
        self.fg_swatch.setStyleSheet(f"background-color: {color.name()}; border: 1.5px solid #000000;")

    def _choose_custom_color(self):
        from PySide6.QtWidgets import QColorDialog
        col = QColorDialog.getColor(self.canvas.pen_color, self, "Select Annotation Color")
        if col.isValid():
            self._set_active_color(col)

    def _select_tool(self, tool_id: str):
        for tid, btn in self.tool_buttons.items():
            btn.setChecked(tid == tool_id)
        self.canvas.active_tool = tool_id

        tips = {
            "select_free": "Selects a free-form part of the picture with the specified shape",
            "select_rect": "Selects a rectangular part of the picture with the specified shape",
            "eraser": "Erases a portion of the picture, using the selected eraser shape",
            "fill": "Fills an area with the current drawing color",
            "dropper": "Picks up a color from the picture for drawing",
            "magnifier": "Changes the magnification",
            "pencil": "Draws a free-form line one pixel wide",
            "brush": "Draws using a brush with the selected shape and size",
            "airbrush": "Draws using an airbrush of the selected size",
            "text": "Inserts text into the picture",
            "line": "Draws a straight line with the selected line width",
            "arrow": "Draws a clinical pointer arrow to identify lesions and findings",
            "rect": "Draws a rectangle with the selected fill style",
            "polygon": "Draws a polygon with the selected fill style",
            "ellipse": "Draws an ellips with the selected outline width and fill style",
            "round_rect": "Draws a rounded rectangle with the selected fill style"
        }
        self.lbl_status.setText(tips.get(tool_id, ""))

    def _set_pen_width(self, width: int):
        self.canvas.pen_width = width
        self.width_selector.current_width = width
        self.width_selector.update()

    def _set_fill_mode(self, mode: str):
        self.canvas.fill_mode = mode
        self.fill_selector.current_style = mode
        self.fill_selector.update()

    def _update_coord_status(self, x: int, y: int):
        self.lbl_coords.setText(f"{x},{y}")

    def _update_tool_message(self, msg: str):
        self.lbl_status.setText(msg)

    # -------------------------------------------------------------
    # Thumbnail Rail & Image Switching
    # -------------------------------------------------------------
    def _load_patient_thumbnails(self):
        images = self._db.get_study_images(self.patient_auto_id) if self.patient_auto_id else []
        self._thumb_cards.clear()

        while self.thumb_grid.count():
            item = self.thumb_grid.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        if not images:
            lbl_empty = QLabel("No captures.")
            lbl_empty.setStyleSheet("color: #94A3B8; font-size: 11px;")
            self.thumb_grid.addWidget(lbl_empty, 0, 0, 1, 2)
            return

        col_count = 2
        for idx, rec in enumerate(images):
            p = rec.get("file_path", "")
            if not p or not os.path.exists(p):
                continue
            is_active = (p == self.current_image_path)
            card = ThumbnailCard(p, is_active=is_active, parent=self.thumb_container)
            card.clicked.connect(self._switch_canvas_image)
            self._thumb_cards.append(card)
            row, col = idx // col_count, idx % col_count
            self.thumb_grid.addWidget(card, row, col, Qt.AlignTop)

        # Keep all empty space strictly below the cards
        max_row = (len(self._thumb_cards) + 1) // col_count
        self.thumb_grid.setRowStretch(max_row + 1, 1)

    def _load_initial_image(self):
        if self.current_image_path and os.path.exists(self.current_image_path):
            pix = QPixmap(self.current_image_path)
            self.canvas.set_image(pix)
        elif self._thumb_cards:
            first_path = self._thumb_cards[0].image_path
            self._switch_canvas_image(first_path)
        else:
            self.canvas.set_image(None)

    def _switch_canvas_image(self, image_path: str):
        if not image_path or not os.path.exists(image_path):
            return
        self.current_image_path = image_path
        pix = QPixmap(image_path)
        self.canvas.set_image(pix)

        for card in self._thumb_cards:
            card.set_active(card.image_path == image_path)

    def _handle_delete_image(self):
        if not self.current_image_path or not os.path.exists(self.current_image_path):
            return
        ans = QMessageBox.question(
            self, "Confirm Delete",
            f"Permanently delete current capture from patient record?\n\n{os.path.basename(self.current_image_path)}",
            QMessageBox.Yes | QMessageBox.No
        )
        if ans == QMessageBox.Yes:
            try:
                if os.path.exists(self.current_image_path):
                    os.remove(self.current_image_path)
                self.current_image_path = None
                self._load_patient_thumbnails()
                self._load_initial_image()
            except Exception as e:
                QMessageBox.warning(self, "Delete Error", f"Unable to delete image: {e}")

    # -------------------------------------------------------------
    # Action Commits
    # -------------------------------------------------------------
    def _handle_leave_blank(self):
        self.action = "blank"
        self.result_pixmap = None
        self.accept()

    def _handle_add_image(self):
        self.action = "add"
        self.result_pixmap = self.canvas.get_annotated_pixmap()
        self.accept()
