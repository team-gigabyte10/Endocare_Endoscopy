"""
Drawing Board with Captured Images (Endoscopy Annotation Workstation)
=====================================================================
Faithfully reproduces the Endocare / Hisoft 2.42 clinical drawing board.
Allows clinicians to annotate endoscopy captures with arrows, lesion circles,
freehand markers, and clinical text notes, choosing from all patient captures.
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
    QKeySequence, QShortcut, QAction, QCursor
)
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QToolButton, QFrame, QScrollArea,
    QMenuBar, QMenu, QStatusBar, QMessageBox, QInputDialog,
    QFileDialog, QSizePolicy, QApplication
)

from app.services.database import DatabaseService


class AnnotationCanvas(QWidget):
    """
    Interactive drawing canvas for clinical endoscopy annotations.
    Maintains base high-resolution image and active vector/bitmap drawing layer
    with multi-level Undo/Redo.
    """
    cursor_moved = Signal(int, int)
    tool_message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet("background-color: #E2E8F0;")

        self._base_pixmap: Optional[QPixmap] = None
        self._current_pixmap: Optional[QPixmap] = None
        self._undo_stack: List[QPixmap] = []
        self._redo_stack: List[QPixmap] = []
        self._max_undo: int = 25

        # Drawing tool states
        self.active_tool: str = "ellipse"  # "select", "pen", "brush", "eraser", "dropper", "arrow", "ellipse", "rect", "line", "text", "highlighter"
        self.pen_color: QColor = QColor(220, 38, 38)  # Default clinical red
        self.pen_width: int = 3
        self.fill_mode: str = "outline"  # "outline", "semi", "solid"

        # Interactive stroke tracking
        self._drawing: bool = False
        self._start_pos: QPoint = QPoint()
        self._last_pos: QPoint = QPoint()
        self._current_pos: QPoint = QPoint()

        # Canvas display scaling
        self._scale: float = 1.0

    def set_image(self, pixmap: Optional[QPixmap]):
        """Sets the working endoscopy image, scaling to 600x600 if needed."""
        if pixmap and not pixmap.isNull():
            # Standardize to 600x600 square medical format
            if pixmap.width() != 600 or pixmap.height() != 600:
                self._base_pixmap = pixmap.scaled(600, 600, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                # Center crop to exact 600x600
                cx = max(0, (self._base_pixmap.width() - 600) // 2)
                cy = max(0, (self._base_pixmap.height() - 600) // 2)
                self._base_pixmap = self._base_pixmap.copy(cx, cy, 600, 600)
            else:
                self._base_pixmap = pixmap.copy()
            self._current_pixmap = self._base_pixmap.copy()
        else:
            # Blank 600x600 white canvas
            img = QImage(600, 600, QImage.Format_RGB32)
            img.fill(QColor("#000000"))
            self._base_pixmap = QPixmap.fromImage(img)
            self._current_pixmap = self._base_pixmap.copy()

        self._undo_stack.clear()
        self._redo_stack.clear()
        self._push_undo()
        self.setFixedSize(600, 600)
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
            img = QImage(600, 600, QImage.Format_RGB32)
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
        """Returns high-resolution composited pixmap."""
        if self._current_pixmap and not self._current_pixmap.isNull():
            return self._current_pixmap.copy()
        img = QImage(600, 600, QImage.Format_RGB32)
        img.fill(QColor("#000000"))
        return QPixmap.fromImage(img)

    # -------------------------------------------------------------
    # Mouse & Drawing Events
    # -------------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drawing = True
            self._start_pos = event.pos()
            self._last_pos = event.pos()
            self._current_pos = event.pos()

            if self.active_tool == "dropper":
                self._sample_color(event.pos())
                self._drawing = False
                return

            if self.active_tool == "text":
                self._drawing = False
                self._prompt_text_annotation(event.pos())
                return

            if self.active_tool in ("pen", "brush", "highlighter", "eraser"):
                # Initial stroke dot
                self._draw_segment(self._last_pos, self._last_pos)
                self.update()

    def mouseMoveEvent(self, event):
        self.cursor_moved.emit(event.pos().x(), event.pos().y())
        if self._drawing:
            self._current_pos = event.pos()
            if self.active_tool in ("pen", "brush", "highlighter", "eraser"):
                self._draw_segment(self._last_pos, self._current_pos)
                self._last_pos = self._current_pos
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drawing:
            self._drawing = False
            self._current_pos = event.pos()
            if self.active_tool in ("arrow", "ellipse", "rect", "line"):
                self._commit_shape(self._start_pos, self._current_pos)
            self._push_undo()
            self.update()

    def _sample_color(self, pos: QPoint):
        if not self._current_pixmap:
            return
        img = self._current_pixmap.toImage()
        if 0 <= pos.x() < img.width() and 0 <= pos.y() < img.height():
            col = QColor(img.pixel(pos.x(), pos.y()))
            self.pen_color = col
            self.tool_message.emit(f"Color sampled: {col.name().upper()}")

    def _prompt_text_annotation(self, pos: QPoint):
        text, ok = QInputDialog.getText(
            self, "Add Clinical Text Annotation",
            "Enter finding label (e.g., 'Polyp 5mm', 'Ulcer', 'Bleeding'):"
        )
        if ok and text.strip():
            painter = QPainter(self._current_pixmap)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)

            font = QFont("Segoe UI", max(10, self.pen_width * 4), QFont.Bold)
            painter.setFont(font)

            # Draw background pill for high diagnostic contrast
            fm = painter.fontMetrics()
            rect = fm.boundingRect(text.strip())
            rect.adjust(-4, -2, 4, 2)
            rect.moveTo(pos.x(), pos.y() - rect.height())

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 180))
            painter.drawRoundedRect(rect, 3, 3)

            # Draw foreground text
            painter.setPen(QPen(self.pen_color))
            painter.drawText(pos.x(), pos.y() - 3, text.strip())
            painter.end()

            self._push_undo()
            self.update()

    def _draw_segment(self, p1: QPoint, p2: QPoint):
        """Draws continuous freehand marker stroke onto current pixmap."""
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
        elif self.active_tool == "highlighter":
            hl_color = QColor(self.pen_color)
            hl_color.setAlpha(90)
            pen.setColor(hl_color)
            pen.setWidth(self.pen_width * 4)
        else:
            # Regular Pen
            pen.setColor(self.pen_color)
            pen.setWidth(self.pen_width)

        painter.setPen(pen)
        painter.drawLine(p1, p2)
        painter.end()

    def _commit_shape(self, p1: QPoint, p2: QPoint):
        """Commits shape (Arrow, Ellipse, Rect, Line) permanently to pixmap."""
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
        elif self.active_tool == "line":
            painter.drawLine(p1, p2)
        elif self.active_tool == "arrow":
            self._draw_arrow(painter, p1, p2)

        painter.end()

    def _draw_arrow(self, painter: QPainter, start: QPoint, end: QPoint):
        """Draws crisp clinical arrow with angled pointer wings."""
        painter.drawLine(start, end)
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        length = math.hypot(dx, dy)
        if length < 5:
            return

        angle = math.atan2(dy, dx)
        arrow_size = max(12.0, self.pen_width * 4.0)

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
            painter.drawPixmap(0, 0, self._current_pixmap)
        else:
            painter.fillRect(self.rect(), QColor("#000000"))

        # Render live interactive preview during drag for shapes
        if self._drawing and self.active_tool in ("arrow", "ellipse", "rect", "line"):
            painter.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(self.pen_color, self.pen_width, Qt.DashLine, Qt.RoundCap, Qt.RoundJoin)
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
                painter.drawEllipse(QRect(self._start_pos, self._current_pos).normalized())
            elif self.active_tool == "rect":
                painter.drawRect(QRect(self._start_pos, self._current_pos).normalized())
            elif self.active_tool == "line":
                painter.drawLine(self._start_pos, self._current_pos)
            elif self.active_tool == "arrow":
                self._draw_arrow(painter, self._start_pos, self._current_pos)


class ThumbnailCard(QFrame):
    """Clickable thumbnail item in the right rail with green highlight."""
    clicked = Signal(str)

    def __init__(self, image_path: str, is_active: bool = False, parent=None):
        super().__init__(parent)
        self.image_path = image_path
        self.is_active = is_active
        self.setFixedSize(98, 76)
        self.setCursor(Qt.PointingHandCursor)
        self._init_ui()

    def _init_ui(self):
        self.setObjectName("thumbCard")
        self._update_style()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)

        self.lbl_img = QLabel()
        self.lbl_img.setAlignment(Qt.AlignCenter)
        self.lbl_img.setStyleSheet("background: #000000; border: none;")

        if self.image_path and os.path.exists(self.image_path):
            pix = QPixmap(self.image_path)
            if not pix.isNull():
                self.lbl_img.setPixmap(pix.scaled(90, 68, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lay.addWidget(self.lbl_img)

    def set_active(self, active: bool):
        self.is_active = active
        self._update_style()

    def _update_style(self):
        if self.is_active:
            self.setStyleSheet("""
                QFrame#thumbCard {
                    background-color: #000000;
                    border: 3px solid #16A34A;
                    border-radius: 3px;
                }
            """)
        else:
            self.setStyleSheet("""
                QFrame#thumbCard {
                    background-color: #1E293B;
                    border: 1px solid #475569;
                    border-radius: 3px;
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
        self.resize(1080, 750)
        self.setMinimumSize(980, 680)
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
                font-size: 12px;
                font-weight: 500;
                border-bottom: 1px solid #94A3B8;
            }
            QMenuBar::item {
                background: transparent;
                padding: 4px 10px;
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
            QStatusBar {
                background-color: #F1F5F9;
                color: #334155;
                font-size: 11px;
                border-top: 1px solid #94A3B8;
            }
        """)

        self.patient_auto_id = patient_auto_id
        self.slot_index = slot_index
        self.current_image_path = initial_image_path
        self.action: str = "close"  # "add", "blank", "close"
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
        for w in (1, 2, 4, 6):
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

        # Main Workspace: Left Tools | Center Canvas | Right Thumbnails
        workspace = QWidget()
        ws_layout = QHBoxLayout(workspace)
        ws_layout.setContentsMargins(8, 8, 8, 8)
        ws_layout.setSpacing(10)

        # 1. LEFT TOOLBOX
        toolbox_frame = QFrame()
        toolbox_frame.setFixedWidth(78)
        toolbox_frame.setStyleSheet("""
            QFrame {
                background-color: #E2E8F0;
                border: 1px solid #94A3B8;
                border-radius: 4px;
            }
        """)
        tb_lay = QVBoxLayout(toolbox_frame)
        tb_lay.setContentsMargins(4, 6, 4, 6)
        tb_lay.setSpacing(6)

        # 2-column grid of tools
        tools_grid = QGridLayout()
        tools_grid.setContentsMargins(0, 0, 0, 0)
        tools_grid.setSpacing(4)

        # Tool button definition: (id, glyph, tooltip)
        tool_defs = [
            ("select", "↖", "Selection Tool"),
            ("pen", "✎", "Freehand Marker Pen"),
            ("brush", "🖌", "Thick Clinical Brush"),
            ("eraser", "⌫", "Eraser"),
            ("dropper", "🧪", "Color Dropper"),
            ("zoom", "🔍", "Magnifier"),
            ("line", "╱", "Pointer Line"),
            ("arrow", "➔", "Directional Pointer Arrow"),
            ("ellipse", "○", "Draws an ellipse/circle to encircle lesions"),
            ("rect", "□", "Draws bounding rectangle"),
            ("text", "A", "Clinical Text Label"),
            ("highlighter", "🖍", "Fluorescent Tissue Highlighter"),
        ]

        self.tool_buttons: Dict[str, QPushButton] = {}
        for idx, (t_id, glyph, tip) in enumerate(tool_defs):
            r, c = idx // 2, idx % 2
            btn = QPushButton(glyph)
            btn.setFixedSize(32, 32)
            btn.setToolTip(tip)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet("""
                QPushButton {
                    background-color: #F8FAFC;
                    color: #0F172A;
                    border: 1px solid #CBD5E1;
                    border-radius: 3px;
                    font-size: 14px;
                    font-weight: bold;
                }
                QPushButton:hover {
                    background-color: #E0F2FE;
                    border-color: #0284C7;
                }
                QPushButton:checked {
                    background-color: #BAE6FD;
                    border: 2px solid #0284C7;
                    color: #0369A1;
                }
            """)
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked=False, tid=t_id: self._select_tool(tid))
            tools_grid.addWidget(btn, r, c)
            self.tool_buttons[t_id] = btn

        tb_lay.addLayout(tools_grid)
        tb_lay.addSpacing(6)

        # Stroke Width Selector (4 dots)
        width_box = QFrame()
        width_box.setStyleSheet("background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 3px;")
        w_lay = QVBoxLayout(width_box)
        w_lay.setContentsMargins(4, 4, 4, 4)
        w_lay.setSpacing(3)
        self.width_buttons: Dict[int, QPushButton] = {}
        for w_val, w_label in [(1, "•"), (2, "●"), (4, "⚫"), (6, "⬛")]:
            wb = QPushButton(w_label)
            wb.setFixedHeight(18)
            wb.setToolTip(f"Width: {w_val}px")
            wb.setCursor(Qt.PointingHandCursor)
            wb.setStyleSheet("""
                QPushButton {
                    background: transparent;
                    border: none;
                    color: #334155;
                    font-size: 11px;
                }
                QPushButton:hover {
                    background: #E2E8F0;
                }
                QPushButton:checked {
                    background: #0284C7;
                    color: #FFFFFF;
                    border-radius: 2px;
                }
            """)
            wb.setCheckable(True)
            wb.clicked.connect(lambda checked=False, val=w_val: self._set_pen_width(val))
            w_lay.addWidget(wb)
            self.width_buttons[w_val] = wb
        tb_lay.addWidget(width_box)

        # Fill Style Selector
        fill_box = QFrame()
        fill_box.setStyleSheet("background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 3px;")
        f_lay = QVBoxLayout(fill_box)
        f_lay.setContentsMargins(4, 4, 4, 4)
        f_lay.setSpacing(3)
        self.fill_buttons: Dict[str, QPushButton] = {}
        for f_val, f_label in [("outline", "Outline"), ("semi", "Semi"), ("solid", "Solid")]:
            fb = QPushButton(f_label)
            fb.setFixedHeight(18)
            fb.setToolTip(f"Fill Style: {f_label}")
            fb.setCursor(Qt.PointingHandCursor)
            fb.setStyleSheet("""
                QPushButton {
                    background: transparent;
                    border: none;
                    color: #334155;
                    font-size: 9px;
                    font-weight: 600;
                }
                QPushButton:hover {
                    background: #E2E8F0;
                }
                QPushButton:checked {
                    background: #0284C7;
                    color: #FFFFFF;
                    border-radius: 2px;
                }
            """)
            fb.setCheckable(True)
            fb.clicked.connect(lambda checked=False, fval=f_val: self._set_fill_mode(fval))
            f_lay.addWidget(fb)
            self.fill_buttons[f_val] = fb
        tb_lay.addWidget(fill_box)
        tb_lay.addStretch()

        ws_layout.addWidget(toolbox_frame)

        # 2. CENTER CANVAS WORKSPACE
        canvas_scroll = QScrollArea()
        canvas_scroll.setWidgetResizable(True)
        canvas_scroll.setAlignment(Qt.AlignCenter)
        canvas_scroll.setStyleSheet("QScrollArea { background-color: #64748B; border: 1px solid #475569; }")

        self.canvas = AnnotationCanvas(self)
        self.canvas.cursor_moved.connect(self._update_coord_status)
        self.canvas.tool_message.connect(self._update_tool_message)
        canvas_scroll.setWidget(self.canvas)
        ws_layout.addWidget(canvas_scroll, 1)

        # 3. RIGHT THUMBNAIL RAIL
        right_panel = QFrame()
        right_panel.setFixedWidth(230)
        right_panel.setStyleSheet("""
            QFrame {
                background-color: #475569;
                border: 1px solid #334155;
                border-radius: 4px;
            }
        """)
        rp_lay = QVBoxLayout(right_panel)
        rp_lay.setContentsMargins(6, 6, 6, 6)
        rp_lay.setSpacing(6)

        rp_title = QLabel("Captured Images")
        rp_title.setAlignment(Qt.AlignCenter)
        rp_title.setStyleSheet("font-size: 12px; font-weight: 700; color: #FFFFFF; border: none; background: transparent;")
        rp_lay.addWidget(rp_title)

        thumb_scroll = QScrollArea()
        thumb_scroll.setWidgetResizable(True)
        thumb_scroll.setStyleSheet("QScrollArea { background-color: #334155; border: none; }")

        self.thumb_container = QWidget()
        self.thumb_container.setStyleSheet("background-color: #334155;")
        self.thumb_grid = QGridLayout(self.thumb_container)
        self.thumb_grid.setContentsMargins(4, 4, 4, 4)
        self.thumb_grid.setSpacing(6)

        thumb_scroll.setWidget(self.thumb_container)
        rp_lay.addWidget(thumb_scroll, 1)

        ws_layout.addWidget(right_panel)
        root.addWidget(workspace, 1)

        # -------------------------------------------------------------
        # BOTTOM BAR: Color Swatch + Palette + Action Buttons
        # -------------------------------------------------------------
        bottom_bar = QFrame()
        bottom_bar.setFixedHeight(64)
        bottom_bar.setStyleSheet("""
            QFrame {
                background-color: #E2E8F0;
                border-top: 1.5px solid #94A3B8;
            }
        """)
        bb_lay = QHBoxLayout(bottom_bar)
        bb_lay.setContentsMargins(10, 6, 10, 6)
        bb_lay.setSpacing(12)

        # Active Color Swatch Indicator
        self.swatch_btn = QPushButton()
        self.swatch_btn.setFixedSize(38, 38)
        self.swatch_btn.setToolTip("Active Primary Color")
        self.swatch_btn.setCursor(Qt.PointingHandCursor)
        self.swatch_btn.clicked.connect(self._choose_custom_color)
        bb_lay.addWidget(self.swatch_btn)

        # 28-Color Palette
        palette_box = QWidget()
        palette_box.setStyleSheet("background: transparent; border: none;")
        pal_grid = QGridLayout(palette_box)
        pal_grid.setContentsMargins(0, 0, 0, 0)
        pal_grid.setSpacing(2)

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
        self.lbl_status = QLabel("Draws an ellipse with the selected outline width and fill style")
        self.lbl_status.setStyleSheet("color: #334155; font-size: 11px; font-weight: 500; border: none; background: transparent;")
        bb_lay.addWidget(self.lbl_status, 1)

        # Coordinates readout
        self.lbl_coords = QLabel("0, 0")
        self.lbl_coords.setFixedWidth(70)
        self.lbl_coords.setAlignment(Qt.AlignCenter)
        self.lbl_coords.setStyleSheet("color: #475569; font-size: 11px; font-weight: 600; border: none; background: transparent;")
        bb_lay.addWidget(self.lbl_coords)

        # 3 Action Buttons (matching reference UI)
        btn_close = QPushButton("CLOSE")
        btn_close.setFixedSize(90, 36)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet("""
            QPushButton {
                background-color: #831843;
                color: #FFFFFF;
                font-weight: 700;
                font-size: 12px;
                border: 1px solid #701A75;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #9D174D;
            }
        """)
        btn_close.clicked.connect(self.reject)
        bb_lay.addWidget(btn_close)

        btn_blank = QPushButton("Leave Blank")
        btn_blank.setFixedSize(100, 36)
        btn_blank.setCursor(Qt.PointingHandCursor)
        btn_blank.setStyleSheet("""
            QPushButton {
                background-color: #FFFFFF;
                color: #0F172A;
                font-weight: 700;
                font-size: 12px;
                border: 1.5px solid #0284C7;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #E0F2FE;
            }
        """)
        btn_blank.clicked.connect(self._handle_leave_blank)
        bb_lay.addWidget(btn_blank)

        btn_add = QPushButton("Add This Image")
        btn_add.setFixedSize(120, 36)
        btn_add.setCursor(Qt.PointingHandCursor)
        btn_add.setStyleSheet("""
            QPushButton {
                background-color: #0284C7;
                color: #FFFFFF;
                font-weight: 700;
                font-size: 12px;
                border: 1px solid #0369A1;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #0369A1;
            }
        """)
        btn_add.clicked.connect(self._handle_add_image)
        bb_lay.addWidget(btn_add)

        root.addWidget(bottom_bar)

        # Default tool selections
        self._select_tool("ellipse")
        self._set_pen_width(3)
        self._set_fill_mode("outline")
        self._set_active_color(QColor(220, 38, 38))

    def _make_color_button(self, hex_col: str) -> QPushButton:
        btn = QPushButton()
        btn.setFixedSize(16, 16)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(hex_col)
        btn.setStyleSheet(f"background-color: {hex_col}; border: 1px solid #64748B; border-radius: 1px;")
        btn.clicked.connect(lambda checked=False, col=hex_col: self._set_active_color(QColor(col)))
        return btn

    def _set_active_color(self, color: QColor):
        self.canvas.pen_color = color
        self.swatch_btn.setStyleSheet(f"background-color: {color.name()}; border: 2px solid #0F172A; border-radius: 3px;")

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
            "select": "Select or drag annotation elements",
            "pen": "Freehand marker pen for drawing contours and margins",
            "brush": "Thick clinical brush for tissue highlighting",
            "eraser": "Eraser tool to remove annotations",
            "dropper": "Sample color directly from patient image",
            "zoom": "Magnifier to inspect mucosal detail",
            "line": "Draws straight reference pointer line",
            "arrow": "Draws directional pointer arrow pointing to lesion/pathology",
            "ellipse": "Draws an ellipse or circle to encircle lesions and polyps",
            "rect": "Draws rectangular bounding frame around pathology",
            "text": "Add text finding note (e.g., 'Polyp 5mm', 'Ulcer')",
            "highlighter": "Semi-transparent fluorescent highlighter"
        }
        self.lbl_status.setText(tips.get(tool_id, ""))

    def _set_pen_width(self, width: int):
        self.canvas.pen_width = width
        for val, wb in self.width_buttons.items():
            wb.setChecked(val == width)

    def _set_fill_mode(self, mode: str):
        self.canvas.fill_mode = mode
        for m, fb in self.fill_buttons.items():
            fb.setChecked(m == mode)

    def _update_coord_status(self, x: int, y: int):
        self.lbl_coords.setText(f"{x}, {y}")

    def _update_tool_message(self, msg: str):
        self.lbl_status.setText(msg)

    # -------------------------------------------------------------
    # Thumbnail Rail & Image Switching
    # -------------------------------------------------------------
    def _load_patient_thumbnails(self):
        images = self._db.get_study_images(self.patient_auto_id) if self.patient_auto_id else []
        self._thumb_cards.clear()

        # Clear existing layout
        while self.thumb_grid.count():
            item = self.thumb_grid.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        if not images:
            lbl_empty = QLabel("No captures found for this patient.")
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
            self.thumb_grid.addWidget(card, row, col)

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
                # Remove file from disk
                if os.path.exists(self.current_image_path):
                    os.remove(self.current_image_path)
                # Refresh thumbnails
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
