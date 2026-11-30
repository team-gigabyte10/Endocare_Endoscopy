"""
Endocare 2.42 - Endoscopic Procedure Report Workstation
Full-Screen Clinical Reporting Page with Interactive Rich-Text Findings,
Patient Information Demographics, Multi-Slot Endoscopy Image Gallery,
and Clinical Export / Print Engine.
"""

import os
import sys
import datetime
from typing import Optional, Dict, Any, List

import cv2
import numpy as np

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QPushButton, QFrame, QTextEdit, QComboBox,
    QCheckBox, QMessageBox, QGraphicsDropShadowEffect,
    QApplication, QFileDialog, QFontDialog, QScrollArea,
    QSizePolicy, QDialog
)
from PySide6.QtCore import Qt, QDate, QRect, QPoint, QSize, Signal, QTimer, QMarginsF
from PySide6.QtGui import (
    QImage, QPixmap, QColor, QFont, QTextCursor, QTextListFormat,
    QTextBlockFormat, QTextCharFormat, QKeySequence, QShortcut,
    QPainter, QPen, QBrush, QLinearGradient, QRadialGradient,
    QIcon, QPalette, QPageSize, QPageLayout
)
from PySide6.QtPrintSupport import QPrinter, QPrintDialog, QPrintPreviewDialog

from app.services.database import DatabaseService
from app.core.paths import get_asset_path, get_captures_dir


class ClearCrossButton(QPushButton):
    """Circular red button with crisp white X for instantly clearing input fields."""
    def __init__(self, size: int = 18, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Clear / Reset Selection")
        r = size // 2
        f_size = 9 if size <= 18 else 11
        self.setStyleSheet(f"""
            QPushButton {{
                background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.35, fy:0.35,
                    stop:0 #EF4444, stop:0.7 #DC2626, stop:1 #991B1B);
                border: 1px solid #7F1D1D;
                border-radius: {r}px;
                color: #FFFFFF;
                font-size: {f_size}px;
                font-weight: 900;
                padding: 0px;
            }}
            QPushButton:hover {{
                background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.35, fy:0.35,
                    stop:0 #F87171, stop:0.7 #EF4444, stop:1 #B91C1C);
                border: 1px solid #991B1B;
            }}
            QPushButton:pressed {{
                background: #7F1D1D;
            }}
        """)
        self.setText("✕")


class CircularPresetButton(QPushButton):
    """
    Circular 3D Preset Button matching the [4] Green and [6] Red buttons in reference image.
    """
    def __init__(self, number: int, color_theme: str = "green", parent=None):
        super().__init__(parent)
        self.number = number
        self.color_theme = color_theme
        self.setFixedSize(54, 54)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"Switch to {number}-Image Layout")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        r = min(w, h) / 2.0 - 2.0

        # Outer silver beveled metallic ring
        ring_grad = QLinearGradient(0, 0, w, h)
        if self.isDown():
            ring_grad.setColorAt(0.0, QColor("#4B5563"))
            ring_grad.setColorAt(1.0, QColor("#9CA3AF"))
        elif self.underMouse():
            ring_grad.setColorAt(0.0, QColor("#FFFFFF"))
            ring_grad.setColorAt(1.0, QColor("#94A3B8"))
        else:
            ring_grad.setColorAt(0.0, QColor("#E2E8F0"))
            ring_grad.setColorAt(0.5, QColor("#94A3B8"))
            ring_grad.setColorAt(1.0, QColor("#475569"))

        painter.setPen(QPen(QColor("#1E293B"), 1))
        painter.setBrush(QBrush(ring_grad))
        painter.drawEllipse(QPoint(int(cx), int(cy)), int(r), int(r))

        # Inner colored circle with glossy radial gradient
        inner_r = r - 4.0
        color_grad = QRadialGradient(cx - 3, cy - 3, inner_r)
        if self.color_theme == "cyan":
            color_grad.setColorAt(0.0, QColor("#38BDF8"))
            color_grad.setColorAt(0.6, QColor("#0284C7"))
            color_grad.setColorAt(1.0, QColor("#0369A1"))
        elif self.color_theme == "green":
            color_grad.setColorAt(0.0, QColor("#34D399"))
            color_grad.setColorAt(0.6, QColor("#059669"))
            color_grad.setColorAt(1.0, QColor("#064E3B"))
        else:  # red
            color_grad.setColorAt(0.0, QColor("#F87171"))
            color_grad.setColorAt(0.6, QColor("#DC2626"))
            color_grad.setColorAt(1.0, QColor("#7F1D1D"))

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color_grad))
        painter.drawEllipse(QPoint(int(cx), int(cy)), int(inner_r), int(inner_r))

        # Left side: Large bold number (5, 4, or 6)
        painter.setPen(QPen(QColor("#FFFFFF")))
        font = QFont("Arial", 16, QFont.Bold)
        painter.setFont(font)
        painter.drawText(QRect(int(cx - 20), int(cy - 12), 18, 24), Qt.AlignCenter, str(self.number))

        # Right side: Grid mini squares graphic
        painter.setPen(QPen(QColor("rgba(255, 255, 255, 0.85)"), 1))
        painter.setBrush(QBrush(QColor("rgba(255, 255, 255, 0.35)")))
        if self.number == 5:
            # Reverse "L" graphic: 3 vertical on right + 2 horizontal on bottom
            painter.drawRect(int(cx + 6), int(cy - 12), 6, 5) # top right
            painter.drawRect(int(cx + 6), int(cy - 5), 6, 5)  # mid right
            painter.drawRect(int(cx + 6), int(cy + 2), 6, 5)  # bottom right
            painter.drawRect(int(cx - 1), int(cy + 2), 6, 5)  # bottom left
        elif self.number == 4:
            # 1x4 vertical mini bars
            for gy in range(4):
                rx = int(cx + 5)
                ry = int(cy - 13 + gy * 7)
                painter.drawRect(rx, ry, 7, 5)
        else:
            # 6: 3 top horizontal + 3 right vertical
            # 3 top mini squares
            painter.drawRect(int(cx - 2), int(cy - 12), 4, 3)
            painter.drawRect(int(cx + 4), int(cy - 12), 4, 3)
            painter.drawRect(int(cx + 10), int(cy - 12), 4, 3)
            # 3 right vertical mini squares
            painter.drawRect(int(cx + 10), int(cy - 6), 4, 3)
            painter.drawRect(int(cx + 10), int(cy - 1), 4, 3)
            painter.drawRect(int(cx + 10), int(cy + 4), 4, 3)


def auto_crop_endoscopy_image(file_path: str, crop_cfg: Optional[Dict[str, Any]] = None) -> Optional[QPixmap]:
    """
    Intelligently crops endoscopy captures for report presentation.
    1. If calibrated crop settings exist in SQLite and enabled, crops by normalized points.
    2. Otherwise, automatically detects circular or rectangular endoscopy active region by removing
       black borders, DirectShow letterboxing, or status banners.
    """
    if not file_path or not os.path.exists(file_path):
        return None
    try:
        # Load image with cv2 to perform high-quality spatial analysis
        bgr = cv2.imread(file_path)
        if bgr is None:
            pix = QPixmap(file_path)
            return pix if not pix.isNull() else None

        h, w = bgr.shape[:2]

        # 1. Check calibrated SQLite 2-point crop
        if crop_cfg and crop_cfg.get("enabled"):
            x1 = int(min(crop_cfg.get("x1", 0.0), crop_cfg.get("x2", 1.0)) * w)
            x2 = int(max(crop_cfg.get("x1", 0.0), crop_cfg.get("x2", 1.0)) * w)
            y1 = int(min(crop_cfg.get("y1", 0.0), crop_cfg.get("y2", 1.0)) * h)
            y2 = int(max(crop_cfg.get("y1", 0.0), crop_cfg.get("y2", 1.0)) * h)
            x1, x2 = max(0, min(w - 1, x1)), max(0, min(w, x2))
            y1, y2 = max(0, min(h - 1, y1)), max(0, min(h, y2))
            if (x2 - x1) >= 40 and (y2 - y1) >= 40:
                bgr = bgr[y1:y2, x1:x2]
                h, w = bgr.shape[:2]

        # 2. Automated black border / scope letterbox detection
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        # Threshold: any pixel brighter than 18 is tissue/content (not black border)
        mask = gray > 18
        if np.any(mask):
            rows = np.any(mask, axis=1)
            cols = np.any(mask, axis=0)
            ymin, ymax = np.where(rows)[0][[0, -1]]
            xmin, xmax = np.where(cols)[0][[0, -1]]

            # Ensure minimum margin and validity
            pad = 2
            ymin = max(0, ymin - pad)
            ymax = min(h, ymax + pad + 1)
            xmin = max(0, xmin - pad)
            xmax = min(w, xmax + pad + 1)

            # Only crop if black borders exceed at least 3% of the image
            if (ymax - ymin) < (h * 0.97) or (xmax - xmin) < (w * 0.97):
                if (xmax - xmin) >= 40 and (ymax - ymin) >= 40:
                    bgr = bgr[ymin:ymax, xmin:xmax]
                    h, w = bgr.shape[:2]

        # 3. Center-crop to 1:1 Square (600x600 ultra-clear endoscopic field)
        sq_size = min(h, w)
        if sq_size >= 40:
            sy = (h - sq_size) // 2
            sx = (w - sq_size) // 2
            bgr = bgr[sy:sy + sq_size, sx:sx + sq_size]

        # Resize to standard ultra-clear 600x600 for sharp A4 print and high-DPI displays
        bgr = cv2.resize(bgr, (600, 600), interpolation=cv2.INTER_AREA)

        # Convert back to QPixmap
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        fh, fw, ch = rgb.shape
        bytes_per_line = ch * fw
        qimg = QImage(rgb.data, fw, fh, bytes_per_line, QImage.Format_RGB888)
        return QPixmap.fromImage(qimg.copy())
    except Exception:
        pix = QPixmap(file_path)
        return pix if not pix.isNull() else None


class StudyImagePickerDialog(QDialog):
    """
    Modal picker displaying all captured images for the active patient.
    Allows clinicians to tap/click any thumbnail to replace the image slot.
    """
    def __init__(self, patient_auto_id: str, slot_index: int, current_path: Optional[str] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Select Image for Frame #{slot_index + 1}")
        self.setFixedSize(540, 420)
        self.setWindowFlags(Qt.Dialog | Qt.WindowCloseButtonHint)
        self.setStyleSheet("""
            QDialog {
                background-color: #1E293B;
                color: #FFFFFF;
                font-family: 'Segoe UI', Arial, sans-serif;
            }
            QLabel {
                color: #FFFFFF;
            }
            QPushButton {
                background: #334155;
                color: #FFFFFF;
                border: 1px solid #475569;
                border-radius: 4px;
                padding: 5px 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background: #0284C7;
                border-color: #38BDF8;
            }
        """)
        self.selected_path: Optional[str] = None
        self.action: str = "keep"  # "select", "clear", "keep"
        self._db = DatabaseService.get_instance()
        self._patient_auto_id = patient_auto_id
        self._slot_index = slot_index
        self._current_path = current_path
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        # Header Title
        hdr = QLabel(f"Tap any image to set Frame #{self._slot_index + 1}")
        hdr.setStyleSheet("font-size: 13px; font-weight: 700; color: #38BDF8;")
        layout.addWidget(hdr)

        # Scroll area for thumbnails
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: 1px solid #334155; background: #0F172A; }")
        
        container = QWidget()
        container.setStyleSheet("background: #0F172A;")
        grid = QGridLayout(container)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setSpacing(10)

        images = self._db.get_study_images(self._patient_auto_id) if self._patient_auto_id else []
        col_count = 3
        if images:
            for idx, img_rec in enumerate(images):
                p = img_rec.get("file_path", "")
                if not p or not os.path.exists(p):
                    continue
                row, col = idx // col_count, idx % col_count

                card = QFrame()
                card.setFixedSize(150, 145)
                card.setCursor(Qt.PointingHandCursor)
                is_cur = (p == self._current_path)
                border_col = "#10B981" if is_cur else "#334155"
                card.setStyleSheet(f"""
                    QFrame {{
                        background: #1E293B;
                        border: 2px solid {border_col};
                        border-radius: 6px;
                    }}
                    QFrame:hover {{
                        border-color: #38BDF8;
                        background: #253347;
                    }}
                """)
                card_lay = QVBoxLayout(card)
                card_lay.setContentsMargins(4, 4, 4, 4)
                card_lay.setSpacing(2)

                lbl_thumb = QLabel()
                lbl_thumb.setAlignment(Qt.AlignCenter)
                lbl_thumb.setFixedSize(140, 110)
                pix = QPixmap(p)
                if not pix.isNull():
                    lbl_thumb.setPixmap(pix.scaled(140, 110, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                card_lay.addWidget(lbl_thumb)

                frame_no = img_rec.get("frame_number", idx + 1)
                lbl_cap = QLabel(f"Frame #{frame_no}")
                lbl_cap.setAlignment(Qt.AlignCenter)
                lbl_cap.setStyleSheet("font-size: 11px; font-weight: bold; color: #CBD5E1;")
                card_lay.addWidget(lbl_cap)

                # Tap card handler
                def _make_handler(path_str):
                    return lambda e: self._on_image_picked(path_str)
                card.mousePressEvent = _make_handler(p)
                grid.addWidget(card, row, col)
        else:
            lbl_empty = QLabel("No captured images found for this patient in database.\nUse 'Browse Disk...' to select an external image.")
            lbl_empty.setAlignment(Qt.AlignCenter)
            lbl_empty.setStyleSheet("color: #94A3B8; font-size: 12px; padding: 30px;")
            grid.addWidget(lbl_empty, 0, 0, 1, col_count)

        scroll.setWidget(container)
        layout.addWidget(scroll, 1)

        # Bottom buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        btn_browse = QPushButton("📁 Browse Disk...")
        btn_browse.setCursor(Qt.PointingHandCursor)
        btn_browse.clicked.connect(self._on_browse_disk)
        btn_row.addWidget(btn_browse)

        btn_clear = QPushButton("🗑 Clear Frame")
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.setStyleSheet("background: #7F1D1D; border-color: #991B1B;")
        btn_clear.clicked.connect(self._on_clear_frame)
        btn_row.addWidget(btn_clear)

        btn_row.addStretch()

        btn_cancel = QPushButton("Cancel")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)

        layout.addLayout(btn_row)

    def _on_image_picked(self, path: str):
        self.selected_path = path
        self.action = "select"
        self.accept()

    def _on_browse_disk(self):
        f, _ = QFileDialog.getOpenFileName(self, "Select Image File", "", "Images (*.png *.jpg *.jpeg *.bmp)")
        if f and os.path.exists(f):
            self.selected_path = f
            self.action = "select"
            self.accept()

    def _on_clear_frame(self):
        self.selected_path = None
        self.action = "clear"
        self.accept()


class ImageSlotWidget(QFrame):
    """Individual Endoscopy Image Frame with auto-crop and clickable title."""
    image_selected = Signal(object)

    def __init__(self, index: int, parent=None):
        super().__init__(parent)
        self.index = index
        self.image_path: Optional[str] = None
        self.caption = f"Image {index + 1}"
        self._pixmap: Optional[QPixmap] = None
        self._crop_cfg = None
        self._init_ui()

    def _init_ui(self):
        self.setStyleSheet("""
            QFrame#imageSlotContainer {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 2px;
            }
        """)
        self.setObjectName("imageSlotContainer")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(152)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(1)

        # Image Display Area (Square 1:1)
        self.img_label = QLabel()
        self.img_label.setAlignment(Qt.AlignCenter)
        self.img_label.setStyleSheet("background-color: #000000; border-radius: 1px;")
        self.img_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.img_label.setCursor(Qt.PointingHandCursor)
        self.img_label.mousePressEvent = self._on_clicked
        layout.addWidget(self.img_label, 1)

        # Image Title at bottom
        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("(Image Title)")
        self.title_input.setAlignment(Qt.AlignCenter)
        self.title_input.setStyleSheet("""
            QLineEdit {
                background: #FFFFFF;
                border: none;
                color: #000000;
                font-size: 10px;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-weight: 600;
                padding: 1px 2px;
                height: 14px;
                margin: 0px;
            }
            QLineEdit:focus {
                background: #FFFFFF;
                border: 1px solid #0284C7;
                border-radius: 2px;
            }
        """)
        layout.addWidget(self.title_input)

    def set_image(self, file_path: Optional[str], caption: str = "", crop_cfg: Optional[Dict[str, Any]] = None):
        self.image_path = file_path
        self._crop_cfg = crop_cfg
        if caption and caption != "(Image Title)":
            self.caption = caption
            self.title_input.setText(caption)
        else:
            self.caption = ""
            self.title_input.clear()

        if file_path and os.path.exists(file_path):
            self._pixmap = auto_crop_endoscopy_image(file_path, crop_cfg=self._crop_cfg)
        else:
            self._pixmap = None
        self._refresh_pixmap()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_pixmap()

    def _refresh_pixmap(self):
        if self._pixmap and not self._pixmap.isNull():
            avail_w = max(40, self.img_label.width())
            avail_h = max(40, self.img_label.height())
            scaled = self._pixmap.scaled(avail_w, avail_h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            cx = max(0, (scaled.width() - avail_w) // 2)
            cy = max(0, (scaled.height() - avail_h) // 2)
            cropped = scaled.copy(cx, cy, avail_w, avail_h)
            self.img_label.setPixmap(cropped)
        else:
            self.img_label.clear()

    def set_annotated_pixmap(self, file_path: str, pixmap: QPixmap, caption: str = ""):
        """Sets directly composited annotated pixmap and persists path."""
        self.image_path = file_path
        if caption and caption != "(Image Title)":
            self.caption = caption
            self.title_input.setText(caption)
        self._pixmap = pixmap.copy()
        self._refresh_pixmap()

    def _on_clicked(self, event):
        # Find active patient auto_id from parent ProcedureReportWindow
        parent_report = self.window()
        patient_auto_id = ""
        if hasattr(parent_report, "patient_record") and parent_report.patient_record:
            patient_auto_id = str(parent_report.patient_record.get("auto_id", ""))
        elif hasattr(parent_report, "input_id") and parent_report.input_id:
            patient_auto_id = parent_report.input_id.text().strip().lstrip("0") or "0"

        from app.ui.dialogs.drawing_board_dialog import DrawingBoardDialog
        dlg = DrawingBoardDialog(
            patient_auto_id=patient_auto_id,
            slot_index=self.index,
            initial_image_path=self.image_path,
            parent=self
        )
        if dlg.exec() == QDialog.Accepted:
            if dlg.action == "add" and dlg.result_pixmap and not dlg.result_pixmap.isNull():
                from app.core.paths import get_captures_dir
                captures_dir = get_captures_dir()
                timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                filename = f"annotated_{patient_auto_id}_{timestamp}.png"
                annotated_path = os.path.join(captures_dir, filename)
                dlg.result_pixmap.save(annotated_path, "PNG")

                try:
                    db = DatabaseService.get_instance()
                    db.save_study_image(
                        patient_auto_id=patient_auto_id,
                        file_path=annotated_path,
                        frame_number=self.index + 1,
                        caption=self.title_input.text() or "Annotated Finding"
                    )
                except Exception:
                    pass

                self.set_annotated_pixmap(annotated_path, dlg.result_pixmap, caption=self.title_input.text())
            elif dlg.action == "blank":
                self.set_image(None, caption="", crop_cfg=self._crop_cfg)

        self.image_selected.emit(self)


class ProcedureReportWindow(QWidget):
    """
    Full-Screen Endoscopic Procedure Report Workstation.
    Faithfully implements the Endocare 2.42 Clinical Report Layout.
    """
    def __init__(self, patient_record: Optional[Dict[str, Any]] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Endocare 2.42 • Endoscopic Procedure Report")
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setObjectName("procedureReportWindow")
        self.setStyleSheet("""
            QWidget#procedureReportWindow {
                background-color: #2F3336;
            }
            QComboBox {
                background-color: #FFFFFF;
                color: #0F172A;
            }
            QComboBox QAbstractItemView {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1.5px solid #0284C7;
                border-radius: 4px;
                selection-background-color: #0284C7;
                selection-color: #FFFFFF;
                outline: none;
                padding: 2px;
            }
            QComboBox QAbstractItemView::item {
                background-color: #FFFFFF;
                color: #0F172A;
                min-height: 24px;
                padding: 4px 8px;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: #E0F2FE;
                color: #0284C7;
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: #0284C7;
                color: #FFFFFF;
            }
        """)

        self.db = DatabaseService.get_instance()
        self.patient_record = patient_record or self._get_fallback_patient()
        self._assets_dir = get_asset_path()
        self._captures_dir = get_captures_dir()
        
        self.current_layout_preset = 6  # Default to 6-image layout (3 Top Horizontal + 3 Right Vertical)
        self.image_slots: List[ImageSlotWidget] = []

        # Build full UI
        self._init_ui()
        self._setup_shortcuts()
        self._load_patient_data()
        self._load_patient_images()

    def _get_fallback_patient(self) -> Dict[str, Any]:
        """Provides default reference patient matching the reference image."""
        patients = self.db.get_patients(limit=10)
        if patients:
            return patients[0]
        return {
            "auto_id": "00000001",
            "mrn": "hhh",
            "name": "Adnan Shefat",
            "age": 18,
            "sex": "Male",
            "visit_date": "15-07-2026",
            "procedure_name": "COLONOSCOPY",
            "indication": "hjj",
            "history": "N/A",
            "doctor_name": "Dr. Sarah Jenkins",
            "referrer_name": "ffff",
            "town": "OPD"
        }

    def _setup_shortcuts(self):
        QShortcut(QKeySequence(Qt.Key_F11), self, self._toggle_fullscreen)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.close)

    def _apply_safe_geometry(self):
        """Strictly respects Windows desktop taskbar (bottom bar) geometry."""
        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        if avail:
            self.setGeometry(avail)
        self.showMaximized()

    def _toggle_fullscreen(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self._apply_safe_geometry()

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_geometry_applied", False):
            self._geometry_applied = True
            self._apply_safe_geometry()

    def _init_ui(self):
        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # =====================================================================
        # 1. CENTRAL WORKSPACE: Scrollable White Report Document
        # =====================================================================
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignCenter)
        scroll.setStyleSheet("""
            QScrollArea {
                background-color: #383C3F;
                border: none;
            }
            QScrollBar:vertical {
                background: #25282A;
                width: 12px;
                margin: 0;
            }
            QScrollBar::handle:vertical {
                background: #52585D;
                min-height: 24px;
                border-radius: 4px;
            }
        """)

        # Report Sheet Container
        sheet_container = QWidget()
        sheet_container_layout = QVBoxLayout(sheet_container)
        sheet_container_layout.setContentsMargins(20, 16, 20, 16)
        sheet_container_layout.setAlignment(Qt.AlignCenter)

        # The crisp white document sheet (Standard A4 Portrait Dimensions)
        self.report_sheet = QFrame()
        self.report_sheet.setObjectName("reportSheet")
        self.report_sheet.setFixedWidth(800)
        self.report_sheet.setMinimumHeight(1131)
        self.report_sheet.setStyleSheet("""
            QFrame#reportSheet {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 2px;
            }
            QLabel {
                color: #000000;
                font-family: 'Segoe UI', Arial, sans-serif;
            }
        """)

        # Subtle paper drop shadow
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(20)
        shadow.setColor(QColor(0, 0, 0, 130))
        shadow.setOffset(0, 4)
        self.report_sheet.setGraphicsEffect(shadow)

        sheet_layout = QVBoxLayout(self.report_sheet)
        sheet_layout.setContentsMargins(20, 14, 20, 14)
        sheet_layout.setSpacing(5)

        # -------------------------------------------------------------
        # A. Header Area (Left-Top Banner Toggle + Editable Text / Banner)
        # -------------------------------------------------------------
        clinic_cfg = self.db.get_clinic_settings()
        self._banner_path = clinic_cfg.get("banner_path", "")

        top_header_ctrl = QHBoxLayout()
        top_header_ctrl.setContentsMargins(0, 0, 0, 2)
        top_header_ctrl.setSpacing(8)

        self.chk_use_banner = QCheckBox("Show Clinic/Hospital Banner")
        self.chk_use_banner.setCursor(Qt.PointingHandCursor)
        self.chk_use_banner.setStyleSheet("""
            QCheckBox {
                font-size: 11px;
                font-weight: 600;
                color: #334155;
            }
        """)
        top_header_ctrl.addWidget(self.chk_use_banner)

        self.btn_choose_banner = QPushButton("Choose Banner Image...")
        self.btn_choose_banner.setCursor(Qt.PointingHandCursor)
        self.btn_choose_banner.setStyleSheet("""
            QPushButton {
                font-size: 11px;
                font-weight: 600;
                color: #0284C7;
                background: #F0F9FF;
                border: 1px solid #BAE6FD;
                border-radius: 3px;
                padding: 2px 8px;
            }
            QPushButton:hover {
                background: #E0F2FE;
            }
        """)
        self.btn_choose_banner.clicked.connect(self._choose_banner_image)
        top_header_ctrl.addWidget(self.btn_choose_banner)
        top_header_ctrl.addStretch()
        sheet_layout.addLayout(top_header_ctrl)

        # Editable Text Header Widget (shown when chk_use_banner is unchecked)
        self.text_header_widget = QWidget()
        header_box = QVBoxLayout(self.text_header_widget)
        header_box.setContentsMargins(0, 0, 0, 0)
        header_box.setSpacing(2)
        header_box.setAlignment(Qt.AlignCenter)

        self.input_hospital_name = QLineEdit(clinic_cfg.get("hospital_name", "Hospital/Clinic/Diagnostic Center Name"))
        self.input_hospital_name.setAlignment(Qt.AlignCenter)
        self.input_hospital_name.setPlaceholderText("Hospital/Clinic/Diagnostic Center Name")
        self.input_hospital_name.setStyleSheet("""
            QLineEdit {
                font-size: 22px;
                font-weight: 800;
                color: #000000;
                background: transparent;
                border: 1px solid transparent;
                border-radius: 3px;
                padding: 1px 6px;
            }
            QLineEdit:hover {
                border: 1px dashed #CBD5E1;
                background: #F8FAFC;
            }
            QLineEdit:focus {
                border: 1px solid #0284C7;
                background: #FFFFFF;
            }
        """)
        header_box.addWidget(self.input_hospital_name)

        addr_style = """
            QLineEdit {
                font-size: 13px;
                font-weight: 700;
                color: #000000;
                background: transparent;
                border: 1px solid transparent;
                border-radius: 3px;
                padding: 1px 6px;
            }
            QLineEdit:hover {
                border: 1px dashed #CBD5E1;
                background: #F8FAFC;
            }
            QLineEdit:focus {
                border: 1px solid #0284C7;
                background: #FFFFFF;
            }
        """

        self.input_address1 = QLineEdit(clinic_cfg.get("address_line1", "Address Line 1"))
        self.input_address1.setAlignment(Qt.AlignCenter)
        self.input_address1.setPlaceholderText("Address Line 1")
        self.input_address1.setStyleSheet(addr_style)
        header_box.addWidget(self.input_address1)

        self.input_address2 = QLineEdit(clinic_cfg.get("address_line2", "Address Line 2"))
        self.input_address2.setAlignment(Qt.AlignCenter)
        self.input_address2.setPlaceholderText("Address Line 2")
        self.input_address2.setStyleSheet(addr_style)
        header_box.addWidget(self.input_address2)

        self.lbl_disclaimer = QLabel("(This is Text Format area. Click to edit Center Name & Address)")
        self.lbl_disclaimer.setAlignment(Qt.AlignCenter)
        self.lbl_disclaimer.setStyleSheet("""
            QLabel {
                font-size: 10px;
                font-style: italic;
                color: #333333;
                margin-top: 1px;
                background: transparent;
                border: none;
            }
        """)
        header_box.addWidget(self.lbl_disclaimer)
        sheet_layout.addWidget(self.text_header_widget)

        # Clinic / Hospital Banner Widget (shown when chk_use_banner is checked)
        self.banner_header_widget = QFrame()
        self.banner_header_widget.setObjectName("clinicBannerFrame")
        self.banner_header_widget.setFixedHeight(96)
        self.banner_header_widget.setStyleSheet("""
            QFrame#clinicBannerFrame {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 #0F172A, stop:0.55 #0369A1, stop:1 #0284C7);
                border: 1px solid #0284C7;
                border-radius: 6px;
            }
        """)
        banner_lay = QHBoxLayout(self.banner_header_widget)
        banner_lay.setContentsMargins(18, 10, 18, 10)
        banner_lay.setSpacing(14)

        self.banner_custom_img = QLabel()
        self.banner_custom_img.setAlignment(Qt.AlignCenter)
        self.banner_custom_img.setVisible(False)
        banner_lay.addWidget(self.banner_custom_img, 1)

        self.banner_logo_lbl = QLabel()
        self.banner_logo_lbl.setFixedSize(60, 60)
        self.banner_logo_lbl.setAlignment(Qt.AlignCenter)
        self.banner_logo_lbl.setStyleSheet("background: rgba(255, 255, 255, 0.12); border-radius: 8px; border: none;")
        logo_p = get_asset_path("logo.png")
        if os.path.exists(logo_p):
            self.banner_logo_lbl.setPixmap(QPixmap(logo_p).scaled(48, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        banner_lay.addWidget(self.banner_logo_lbl)

        self.banner_text_col = QWidget()
        self.banner_text_col.setStyleSheet("background: transparent; border: none;")
        bt_lay = QVBoxLayout(self.banner_text_col)
        bt_lay.setContentsMargins(0, 0, 0, 0)
        bt_lay.setSpacing(2)
        bt_lay.setAlignment(Qt.AlignVCenter)

        self.banner_title_lbl = QLabel()
        self.banner_title_lbl.setStyleSheet("font-size: 20px; font-weight: 800; color: #FFFFFF; background: transparent; border: none;")
        bt_lay.addWidget(self.banner_title_lbl)

        self.banner_addr_lbl = QLabel()
        self.banner_addr_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #E0F2FE; background: transparent; border: none;")
        bt_lay.addWidget(self.banner_addr_lbl)

        banner_lay.addWidget(self.banner_text_col, 1)
        sheet_layout.addWidget(self.banner_header_widget)

        self._clinic_autosave_timer = QTimer(self)
        self._clinic_autosave_timer.setSingleShot(True)
        self._clinic_autosave_timer.setInterval(400)
        self._clinic_autosave_timer.timeout.connect(self._save_clinic_header_settings)

        for field in (self.input_hospital_name, self.input_address1, self.input_address2):
            field.textChanged.connect(self._on_clinic_text_changed)

        self.chk_use_banner.blockSignals(True)
        self.chk_use_banner.setChecked(bool(clinic_cfg.get("use_banner", False)))
        self.chk_use_banner.blockSignals(False)
        self.chk_use_banner.toggled.connect(self._toggle_banner_mode)

        self._refresh_banner_display()
        self._apply_banner_visibility(self.chk_use_banner.isChecked())
        sheet_layout.addSpacing(4)

        # -------------------------------------------------------------
        # B. Patient Demographic Information Grid
        # -------------------------------------------------------------
        patient_frame = QFrame()
        patient_frame.setStyleSheet("""
            QFrame {
                border: 1.5px solid #808894;
                background-color: #FFFFFF;
            }
        """)
        p_grid = QGridLayout(patient_frame)
        p_grid.setContentsMargins(0, 0, 0, 0)
        p_grid.setHorizontalSpacing(0)
        p_grid.setVerticalSpacing(0)

        # Helper to create styled table cells
        def make_hdr_cell(text: str, has_check: bool = False):
            box = QFrame()
            box.setFixedHeight(22)
            box.setStyleSheet("background-color: #E2E6EA; border: 1px solid #808894;")
            l = QHBoxLayout(box)
            l.setContentsMargins(6, 0, 6, 0)
            l.setSpacing(4)
            lbl = QLabel(text)
            lbl.setStyleSheet("font-weight: 700; font-size: 11px; color: #0F172A; border: none; background: transparent;")
            l.addWidget(lbl)
            if has_check:
                chk = QCheckBox()
                chk.setStyleSheet("border: none; background: transparent;")
                l.addWidget(chk)
            l.addStretch()
            return box

        def make_val_cell(widget: QWidget):
            box = QFrame()
            box.setFixedHeight(22)
            box.setStyleSheet("background-color: #FFFFFF; border: 1px solid #808894;")
            l = QHBoxLayout(box)
            l.setContentsMargins(4, 0, 4, 0)
            l.setSpacing(2)
            widget.setStyleSheet("border: none; background: transparent; font-size: 11px; color: #000000; padding: 0px 2px; height: 18px;")
            l.addWidget(widget)
            return box

        # Row 0: Identity No. | 00000001 | hhh | Visit Date | 15 July, 2026
        cell_id_hdr = make_hdr_cell("Identity No.", has_check=True)
        self.input_id = QLineEdit("00000001")
        self.input_id.setFixedWidth(80)
        self.input_id.setStyleSheet("border: none; background: transparent; font-size: 11px; color: #0F172A; padding: 0px 2px; height: 18px;")
        self.input_mrn = QLineEdit("hhh")
        self.input_mrn.setStyleSheet("border: none; background: transparent; font-size: 11px; color: #0F172A; padding: 0px 2px; height: 18px;")
        id_val_box = QFrame()
        id_val_box.setFixedHeight(22)
        id_val_box.setStyleSheet("background-color: #FFFFFF; border: 1px solid #808894;")
        id_l = QHBoxLayout(id_val_box)
        id_l.setContentsMargins(4, 0, 4, 0)
        id_l.setSpacing(6)
        id_l.addWidget(self.input_id)
        id_l.addWidget(self.input_mrn)
        id_l.addStretch()

        cell_date_hdr = make_hdr_cell("Visit Date")
        self.date_visit = QLineEdit("15    July    , 2026")
        self.date_visit.setCursor(Qt.PointingHandCursor)
        cell_date_val = make_val_cell(self.date_visit)

        p_grid.addWidget(cell_id_hdr, 0, 0)
        p_grid.addWidget(id_val_box, 0, 1)
        p_grid.addWidget(cell_date_hdr, 0, 2)
        p_grid.addWidget(cell_date_val, 0, 3)

        # Row 1: Patient Name | Adnan Shefat | Age / Sex | 18 / Male
        cell_name_hdr = make_hdr_cell("Patient Name")
        self.input_name = QLineEdit("Adnan Shefat")
        self.input_name.setStyleSheet("font-weight: 700; color: #0F172A; border: none; background: transparent; font-size: 11px; padding: 0px 2px; height: 18px;")
        cell_name_val = make_val_cell(self.input_name)

        cell_age_hdr = make_hdr_cell("Age / Sex")
        age_sex_box = QFrame()
        age_sex_box.setFixedHeight(22)
        age_sex_box.setStyleSheet("background-color: #FFFFFF; border: 1px solid #808894;")
        as_l = QHBoxLayout(age_sex_box)
        as_l.setContentsMargins(4, 0, 4, 0)
        as_l.setSpacing(4)
        self.input_age = QLineEdit("18")
        self.input_age.setFixedWidth(36)
        self.input_age.setStyleSheet("border: none; background: transparent; font-size: 11px; padding: 0px 2px; height: 18px;")
        slash_lbl = QLabel("/")
        slash_lbl.setStyleSheet("border: none; background: transparent; font-size: 11px; font-weight: bold;")
        self.input_sex = QLineEdit("Male")
        self.input_sex.setStyleSheet("border: none; background: transparent; font-size: 11px; padding: 0px 2px; height: 18px;")
        as_l.addWidget(self.input_age)
        as_l.addWidget(slash_lbl)
        as_l.addWidget(self.input_sex)
        as_l.addStretch()

        p_grid.addWidget(cell_name_hdr, 1, 0)
        p_grid.addWidget(cell_name_val, 1, 1)
        p_grid.addWidget(cell_age_hdr, 1, 2)
        p_grid.addWidget(age_sex_box, 1, 3)

        table_combo_style = """
            QComboBox {
                border: none;
                background-color: #FFFFFF;
                color: #0F172A;
                font-size: 11px;
                padding: 0px 2px;
                height: 18px;
                max-height: 18px;
            }
            QComboBox QLineEdit {
                border: none;
                background: transparent;
                padding: 0px 2px;
                font-size: 11px;
                color: #0F172A;
                height: 18px;
            }
            QComboBox QAbstractItemView {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1.5px solid #0284C7;
                border-radius: 4px;
                selection-background-color: #0284C7;
                selection-color: #FFFFFF;
                outline: none;
                padding: 2px;
            }
            QComboBox QAbstractItemView::item {
                background-color: #FFFFFF;
                color: #0F172A;
                min-height: 22px;
                padding: 3px 8px;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: #E0F2FE;
                color: #0284C7;
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: #0284C7;
                color: #FFFFFF;
            }
        """

        # Row 2: History | [N/A v] [X] | Instrument | [N/A v] [X]
        cell_hist_hdr = make_hdr_cell("History")
        hist_box = QFrame()
        hist_box.setFixedHeight(22)
        hist_box.setStyleSheet("background-color: #FFFFFF; border: 1px solid #808894;")
        h_l = QHBoxLayout(hist_box)
        h_l.setContentsMargins(4, 0, 4, 0)
        h_l.setSpacing(4)
        self.combo_history = QComboBox()
        self.combo_history.setEditable(True)
        self.combo_history.addItems(["N/A", "Prior Polypectomy", "GERD / Barrett's", "IBD Surveillance", "Family History of CRC", "Post-Surgical"])
        self.combo_history.setStyleSheet(table_combo_style)
        self.combo_history.view().setStyleSheet("background-color: #FFFFFF; color: #0F172A; selection-background-color: #0284C7; selection-color: #FFFFFF;")
        btn_clear_hist = ClearCrossButton(size=16)
        btn_clear_hist.clicked.connect(lambda: self.combo_history.setCurrentText("N/A"))
        h_l.addWidget(self.combo_history, 1)
        h_l.addWidget(btn_clear_hist)

        cell_inst_hdr = make_hdr_cell("Instrument")
        inst_box = QFrame()
        inst_box.setFixedHeight(22)
        inst_box.setStyleSheet("background-color: #FFFFFF; border: 1px solid #808894;")
        i_l = QHBoxLayout(inst_box)
        i_l.setContentsMargins(4, 0, 4, 0)
        i_l.setSpacing(4)
        self.combo_instrument = QComboBox()
        self.combo_instrument.setEditable(True)
        self.combo_instrument.addItems(["N/A", "Olympus CF-HQ190L (Colonoscope)", "Olympus GIF-H190 (Gastroscope)", "Pentax EC-3890Fi", "Fujinon EC-530HL"])
        self.combo_instrument.setStyleSheet(table_combo_style)
        self.combo_instrument.view().setStyleSheet("background-color: #FFFFFF; color: #0F172A; selection-background-color: #0284C7; selection-color: #FFFFFF;")
        btn_clear_inst = ClearCrossButton(size=16)
        btn_clear_inst.clicked.connect(lambda: self.combo_instrument.setCurrentText("N/A"))
        i_l.addWidget(self.combo_instrument, 1)
        i_l.addWidget(btn_clear_inst)

        # Row 2: History | [History Combo] | Instrument & Bed | [Instrument] [Bed: OPD]
        inst_bed_box = QFrame()
        inst_bed_box.setFixedHeight(22)
        inst_bed_box.setStyleSheet("background-color: transparent; border: none;")
        ib_lay = QHBoxLayout(inst_bed_box)
        ib_lay.setContentsMargins(0, 0, 0, 0)
        ib_lay.setSpacing(0)
        ib_lay.addWidget(inst_box, 1)

        # Bed label and field placed directly to the right of Instrument
        cell_bed_hdr = make_hdr_cell("Bed")
        cell_bed_hdr.setFixedWidth(36)
        ib_lay.addWidget(cell_bed_hdr)

        self.input_bed = QLineEdit("OPD")
        self.input_bed.setFixedWidth(54)
        cell_bed_val = make_val_cell(self.input_bed)
        cell_bed_val.setFixedWidth(58)
        ib_lay.addWidget(cell_bed_val)

        p_grid.addWidget(cell_hist_hdr, 2, 0)
        p_grid.addWidget(hist_box, 2, 1)
        p_grid.addWidget(cell_inst_hdr, 2, 2)
        p_grid.addWidget(inst_bed_box, 2, 3)

        # Row 3: Referrer (Single Full-Wide Row spanning columns 1 to 3)
        cell_ref_hdr = make_hdr_cell("Referrer")
        ref_box = QFrame()
        ref_box.setFixedHeight(22)
        ref_box.setStyleSheet("background-color: #FFFFFF; border: 1px solid #808894;")
        r_l = QHBoxLayout(ref_box)
        r_l.setContentsMargins(4, 0, 4, 0)
        r_l.setSpacing(4)
        self.combo_referrer = QComboBox()
        self.combo_referrer.setEditable(True)
        self.combo_referrer.addItems(["ffff", "Metropolitan Clinic", "Direct Clinical Intake", "Westside Family Practice", "St. Jude Internal Medicine"])
        self.combo_referrer.setStyleSheet(table_combo_style)
        self.combo_referrer.view().setStyleSheet("background-color: #FFFFFF; color: #0F172A; selection-background-color: #0284C7; selection-color: #FFFFFF;")
        btn_clear_ref = ClearCrossButton(size=16)
        btn_clear_ref.clicked.connect(lambda: self.combo_referrer.setCurrentText(""))
        r_l.addWidget(self.combo_referrer, 1)
        r_l.addWidget(btn_clear_ref)

        p_grid.addWidget(cell_ref_hdr, 3, 0)
        p_grid.addWidget(ref_box, 3, 1, 1, 3)

        p_grid.setColumnStretch(0, 14)
        p_grid.setColumnStretch(1, 36)
        p_grid.setColumnStretch(2, 14)
        p_grid.setColumnStretch(3, 36)

        sheet_layout.addWidget(patient_frame)
        sheet_layout.addSpacing(6)

        # -------------------------------------------------------------
        # C. Spaced Procedure Report Banner
        # -------------------------------------------------------------
        banner_row = QHBoxLayout()
        banner_row.setSpacing(4)

        btn_banner_e = QPushButton("E")
        btn_banner_e.setFixedSize(22, 24)
        btn_banner_e.setCursor(Qt.PointingHandCursor)
        btn_banner_e.setStyleSheet("""
            QPushButton {
                background: #E2E8F0;
                border: 1px solid #94A3B8;
                font-size: 11px;
                font-weight: bold;
                color: #1E293B;
            }
            QPushButton:hover { background: #CBD5E1; }
        """)

        banner_center = QFrame()
        banner_center.setFixedHeight(24)
        banner_center.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EBEFF3, stop:1 #D1D8E0);
                border: 1px solid #94A3B8;
            }
        """)
        b_c_l = QHBoxLayout(banner_center)
        b_c_l.setContentsMargins(0, 0, 0, 0)
        lbl_banner_title = QLabel("E N D O S C O P I C   P R O C E D U R E   R E P O R T")
        lbl_banner_title.setAlignment(Qt.AlignCenter)
        lbl_banner_title.setStyleSheet("font-size: 12px; font-weight: 800; color: #1E293B; letter-spacing: 2px;")
        b_c_l.addWidget(lbl_banner_title)

        btn_banner_u = QPushButton("U")
        btn_banner_u.setFixedSize(22, 24)
        btn_banner_u.setCursor(Qt.PointingHandCursor)
        btn_banner_u.setStyleSheet("""
            QPushButton {
                background: #E2E8F0;
                border: 1px solid #94A3B8;
                font-size: 11px;
                font-weight: bold;
                color: #1E293B;
            }
            QPushButton:hover { background: #CBD5E1; }
        """)

        banner_row.addWidget(btn_banner_e)
        banner_row.addWidget(banner_center, 1)
        banner_row.addWidget(btn_banner_u)
        sheet_layout.addLayout(banner_row)
        sheet_layout.addSpacing(6)

        # -------------------------------------------------------------
        # D. Dynamic Clinical Procedure Content Area (A4 Layout)
        # -------------------------------------------------------------
        # 1. Procedure Line
        proc_line = QHBoxLayout()
        proc_line.setSpacing(6)
        lbl_proc = QLabel("Procedure :")
        lbl_proc.setStyleSheet("font-weight: 800; font-size: 12px; color: #000000; background: transparent; border: none;")
        proc_line.addWidget(lbl_proc)

        self.combo_procedure = QComboBox()
        self.combo_procedure.setEditable(True)
        self.combo_procedure.addItems([
            "COLONOSCOPY", "GASTROSCOPY (OGD)", "SIGMOIDOSCOPY",
            "ERCP", "BRONCHOSCOPY", "CYSTOSCOPY", "ENTEROSCOPY"
        ])
        self.combo_procedure.setStyleSheet("""
            QComboBox {
                background-color: #FFFFFF;
                border: 1.5px solid #0284C7;
                border-radius: 2px;
                padding: 3px 6px;
                font-weight: 800;
                font-size: 12px;
                color: #0284C7;
            }
            QComboBox QAbstractItemView {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1.5px solid #0284C7;
                border-radius: 4px;
                selection-background-color: #0284C7;
                selection-color: #FFFFFF;
                outline: none;
                padding: 2px;
            }
            QComboBox QAbstractItemView::item {
                background-color: #FFFFFF;
                color: #0F172A;
                min-height: 24px;
                padding: 4px 8px;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: #E0F2FE;
                color: #0284C7;
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: #0284C7;
                color: #FFFFFF;
            }
        """)
        self.combo_procedure.view().setStyleSheet("background-color: #FFFFFF; color: #0F172A; selection-background-color: #0284C7; selection-color: #FFFFFF;")
        proc_line.addWidget(self.combo_procedure, 1)

        btn_clear_proc = ClearCrossButton()
        btn_clear_proc.clicked.connect(lambda: self.combo_procedure.setCurrentText(""))
        proc_line.addWidget(btn_clear_proc)

        # 2. Indication Line
        ind_line = QHBoxLayout()
        ind_line.setSpacing(6)
        lbl_ind = QLabel("Indication :")
        lbl_ind.setStyleSheet("font-weight: 800; font-size: 12px; color: #000000; background: transparent; border: none;")
        ind_line.addWidget(lbl_ind)

        self.input_indication = QLineEdit("hjj")
        self.input_indication.setStyleSheet("""
            QLineEdit {
                background-color: #FFFFFF;
                border: 1.5px solid #0284C7;
                border-radius: 2px;
                padding: 3px 6px;
                font-size: 12px;
                color: #0F172A;
            }
        """)
        ind_line.addWidget(self.input_indication, 1)

        # 3. Medication Line
        med_line = QHBoxLayout()
        med_line.setSpacing(6)
        lbl_med = QLabel("Medication :")
        lbl_med.setStyleSheet("font-weight: 800; font-size: 12px; color: #000000; background: transparent; border: none;")
        med_line.addWidget(lbl_med)

        self.combo_medication = QComboBox()
        self.combo_medication.setEditable(True)
        self.combo_medication.addItems([
            "N/A", "Midazolam 3mg IV", "Propofol 100mg IV Sedation",
            "Fentanyl 50mcg IV", "Lidocaine 10% Spray", "Hyoscine Butylbromide 20mg IV"
        ])
        self.combo_medication.setStyleSheet("""
            QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 2px;
                padding: 3px 6px;
                font-size: 11px;
                color: #0F172A;
            }
            QComboBox QAbstractItemView {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1.5px solid #0284C7;
                border-radius: 4px;
                selection-background-color: #0284C7;
                selection-color: #FFFFFF;
                outline: none;
                padding: 2px;
            }
            QComboBox QAbstractItemView::item {
                background-color: #FFFFFF;
                color: #0F172A;
                min-height: 24px;
                padding: 4px 8px;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: #E0F2FE;
                color: #0284C7;
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: #0284C7;
                color: #FFFFFF;
            }
        """)
        self.combo_medication.view().setStyleSheet("background-color: #FFFFFF; color: #0F172A; selection-background-color: #0284C7; selection-color: #FFFFFF;")
        med_line.addWidget(self.combo_medication, 1)

        btn_clear_med = ClearCrossButton()
        btn_clear_med.clicked.connect(lambda: self.combo_medication.setCurrentText("N/A"))
        med_line.addWidget(btn_clear_med)

        # Group Procedure, Indication, Medication into self.meta_widget
        self.meta_widget = QWidget()
        meta_lay = QVBoxLayout(self.meta_widget)
        meta_lay.setContentsMargins(0, 0, 0, 0)
        meta_lay.setSpacing(4)
        meta_lay.addLayout(proc_line)
        meta_lay.addLayout(ind_line)
        meta_lay.addLayout(med_line)

        # 4. Rich-Text Editor Toolbar
        self.toolbar_box = QFrame()
        self.toolbar_box.setStyleSheet("""
            QFrame {
                background-color: #F1F5F9;
                border: 1px solid #CBD5E1;
                border-radius: 3px;
                padding: 2px;
            }
            QPushButton {
                background: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 2px;
                font-size: 11px;
                padding: 3px 6px;
                color: #0F172A;
            }
            QPushButton:hover {
                background: #E2E8F0;
                border-color: #0284C7;
            }
            QPushButton:pressed {
                background: #CBD5E1;
            }
        """)
        tb_l = QHBoxLayout(self.toolbar_box)
        tb_l.setContentsMargins(4, 3, 4, 3)
        tb_l.setSpacing(3)

        btn_open = QPushButton("Open")
        btn_open.clicked.connect(self._handle_open_text)
        btn_save = QPushButton("Save")
        btn_save.clicked.connect(self._handle_save_text)
        btn_reset = QPushButton("Reset")
        btn_reset.clicked.connect(self._handle_reset_text)

        tb_l.addWidget(btn_open)
        tb_l.addWidget(btn_save)
        tb_l.addWidget(btn_reset)

        tb_sep = QFrame()
        tb_sep.setFrameShape(QFrame.VLine)
        tb_sep.setStyleSheet("background: #CBD5E1; max-width: 1px; margin: 0 2px;")
        tb_l.addWidget(tb_sep)

        self.btn_bold = QPushButton("B")
        self.btn_bold.setStyleSheet("font-weight: 900; font-family: 'Times New Roman', serif; min-width: 22px; font-size: 13px;")
        self.btn_bold.clicked.connect(self._toggle_bold)
        self.btn_italic = QPushButton("I")
        self.btn_italic.setStyleSheet("font-style: italic; font-family: 'Times New Roman', serif; min-width: 22px; font-size: 13px;")
        self.btn_italic.clicked.connect(self._toggle_italic)
        self.btn_underline = QPushButton("U")
        self.btn_underline.setStyleSheet("text-decoration: underline; font-family: 'Times New Roman', serif; min-width: 22px; font-size: 13px;")
        self.btn_underline.clicked.connect(self._toggle_underline)

        tb_l.addWidget(self.btn_bold)
        tb_l.addWidget(self.btn_italic)
        tb_l.addWidget(self.btn_underline)

        btn_bullet = QPushButton(":=")
        btn_bullet.setToolTip("Insert Bullet List")
        btn_bullet.clicked.connect(self._insert_bullet_list)
        tb_l.addWidget(btn_bullet)

        btn_align_left = QPushButton("Left")
        btn_align_left.setToolTip("Align Left")
        btn_align_left.clicked.connect(lambda: self.findings_edit.setAlignment(Qt.AlignLeft))
        btn_align_center = QPushButton("Center")
        btn_align_center.setToolTip("Align Center")
        btn_align_center.clicked.connect(lambda: self.findings_edit.setAlignment(Qt.AlignCenter))
        btn_align_right = QPushButton("Right")
        btn_align_right.setToolTip("Align Right")
        btn_align_right.clicked.connect(lambda: self.findings_edit.setAlignment(Qt.AlignRight))
        btn_align_just = QPushButton("Justify")
        btn_align_just.setToolTip("Justify")
        btn_align_just.clicked.connect(lambda: self.findings_edit.setAlignment(Qt.AlignJustify))

        tb_l.addWidget(btn_align_left)
        tb_l.addWidget(btn_align_center)
        tb_l.addWidget(btn_align_right)
        tb_l.addWidget(btn_align_just)

        self.combo_font_size = QComboBox()
        self.combo_font_size.addItems(["9", "10", "11", "12", "14", "16", "18", "20"])
        self.combo_font_size.setCurrentText("11")
        self.combo_font_size.setStyleSheet("""
            QComboBox {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 2px;
                padding: 2px 4px;
                font-size: 11px;
            }
            QComboBox QAbstractItemView {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1.5px solid #0284C7;
                selection-background-color: #0284C7;
                selection-color: #FFFFFF;
                outline: none;
                padding: 2px;
            }
            QComboBox QAbstractItemView::item {
                background-color: #FFFFFF;
                color: #0F172A;
                min-height: 20px;
                padding: 2px 6px;
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: #0284C7;
                color: #FFFFFF;
            }
        """)
        self.combo_font_size.view().setStyleSheet("background-color: #FFFFFF; color: #0F172A; selection-background-color: #0284C7; selection-color: #FFFFFF;")
        self.combo_font_size.currentTextChanged.connect(self._change_font_size)
        tb_l.addWidget(self.combo_font_size)

        btn_fonts = QPushButton("Fonts")
        btn_fonts.clicked.connect(self._open_font_dialog)
        tb_l.addWidget(btn_fonts)
        tb_l.addStretch()

        # 5. Large Findings Rich Text Editor
        self.findings_edit = QTextEdit()
        self.findings_edit.setStyleSheet("""
            QTextEdit {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 2px;
                padding: 6px;
                color: #0F172A;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 10.5pt;
            }
            QTextEdit:focus {
                border: 1.5px solid #0284C7;
            }
        """)
        self.findings_edit.setPlainText("N/A")
        self._report_autosave_timer = QTimer(self)
        self._report_autosave_timer.setSingleShot(True)
        self._report_autosave_timer.setInterval(400)
        self._report_autosave_timer.timeout.connect(self._save_findings_to_db)
        self.findings_edit.textChanged.connect(self._report_autosave_timer.start)

        # 6. Attending Endoscopist Signature Line
        self.sig_widget = QWidget()
        sig_lay = QHBoxLayout(self.sig_widget)
        sig_lay.setContentsMargins(0, 4, 4, 2)
        sig_lay.addStretch()
        sig_box = QVBoxLayout()
        sig_box.setSpacing(2)
        sig_line = QLabel("_______________________________________")
        sig_line.setStyleSheet("color: #64748B; font-weight: bold; font-size: 11px;")
        doc_name = self.patient_record.get("doctor_name", "Dr. Sarah Jenkins")
        self.lbl_sig_doc = QLabel(f"Attending Endoscopist: {doc_name}")
        self.lbl_sig_doc.setStyleSheet("color: #0F172A; font-weight: 700; font-size: 11px;")
        sig_box.addWidget(sig_line, 0, Qt.AlignRight)
        sig_box.addWidget(self.lbl_sig_doc, 0, Qt.AlignRight)
        sig_lay.addLayout(sig_box)

        # Assemble findings + toolbar + signature into self.findings_widget
        self.findings_widget = QWidget()
        findings_lay = QVBoxLayout(self.findings_widget)
        findings_lay.setContentsMargins(0, 0, 0, 0)
        findings_lay.setSpacing(4)
        findings_lay.addWidget(self.toolbar_box)
        findings_lay.addWidget(self.findings_edit, 1)
        findings_lay.addWidget(self.sig_widget)

        # Horizontal container for 2 images bottom of Medication (Reverse "L" horizontal arm)
        self.med_images_container = QWidget()
        self.med_images_layout = QHBoxLayout(self.med_images_container)
        self.med_images_layout.setContentsMargins(0, 2, 0, 2)
        self.med_images_layout.setSpacing(3)

        # Vertical container for 3 images on the right side (Reverse "L" vertical arm)
        self.right_images_container = QWidget()
        self.right_images_layout = QVBoxLayout(self.right_images_container)
        self.right_images_layout.setContentsMargins(0, 0, 0, 0)
        self.right_images_layout.setSpacing(3)

        # Container to host top 3 horizontal images (Apollo Imperial 6-image layout)
        self.top_three_images_container = QWidget()
        self.top_three_images_layout = QHBoxLayout(self.top_three_images_container)
        self.top_three_images_layout.setContentsMargins(0, 2, 0, 4)
        self.top_three_images_layout.setSpacing(4)

        # Container to host dynamic image slots with minimal gap (6-image grid fallback)
        self.images_container = QWidget()
        self.images_grid_layout = QGridLayout(self.images_container)
        self.images_grid_layout.setContentsMargins(0, 0, 0, 0)
        self.images_grid_layout.setHorizontalSpacing(3)
        self.images_grid_layout.setVerticalSpacing(3)

        # Central dynamic body container inside report sheet
        self.body_container = QWidget()
        self.body_layout = QVBoxLayout(self.body_container)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(6)
        sheet_layout.addWidget(self.body_container, 1)

        sheet_container_layout.addWidget(self.report_sheet)
        scroll.setWidget(sheet_container)
        root_layout.addWidget(scroll, 1)

        # =====================================================================
        # 2. RIGHT PERSISTENT WORKFLOW SIDEBAR PANEL
        # =====================================================================
        self._build_sidebar(root_layout)

        # Build initial image slots
        self._rebuild_image_layout(self.current_layout_preset)

    def _build_sidebar(self, parent_layout):
        sidebar = QFrame()
        sidebar.setObjectName("reportSidebar")
        sidebar.setFixedWidth(205)
        sidebar.setStyleSheet("""
            QFrame#reportSidebar {
                background-color: #373A3C;
                border-left: 1.5px solid #1E293B;
            }
        """)

        s_layout = QVBoxLayout(sidebar)
        s_layout.setContentsMargins(10, 10, 10, 10)
        s_layout.setSpacing(6)

        # --- Brand Header (Endocare Logo & Text) ---
        logo_label = QLabel()
        logo_label.setAlignment(Qt.AlignCenter)
        logo_path = os.path.join(self._assets_dir, "logo.png")
        if os.path.exists(logo_path):
            pix = QPixmap(logo_path).scaled(165, 48, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            logo_label.setPixmap(pix)
        else:
            logo_label.setText("EndoCare")
            logo_label.setStyleSheet("color: #38BDF8; font-size: 20px; font-weight: bold; background: transparent;")
        s_layout.addWidget(logo_label)

        subtitle = QLabel("All Solution of Endoscopy")
        subtitle.setAlignment(Qt.AlignCenter)
        subtitle.setStyleSheet("color: #94A3B8; font-size: 9px; font-weight: 600; margin-bottom: 4px; background: transparent;")
        s_layout.addWidget(subtitle)
        s_layout.addSpacing(4)

        # --- Primary Module Action Buttons (Beveled Style) ---
        btn_style_standard = """
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:0.5 #E2E8F0, stop:1 #CBD5E1);
                color: #003366;
                border: 1.5px solid #94A3B8;
                border-radius: 3px;
                font-weight: 800;
                font-size: 12px;
                padding: 6px 4px;
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #E0F2FE, stop:1 #BAE6FD);
                border-color: #0284C7;
                color: #0284C7;
            }
            QPushButton:pressed {
                background: #CBD5E1;
            }
        """

        btn_style_dimmed = """
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F1F5F9, stop:1 #CBD5E1);
                color: #93C5FD;
                border: 1px solid #64748B;
                border-radius: 3px;
                font-weight: 700;
                font-size: 12px;
                padding: 5px 4px;
            }
        """

        btn_new_pat = QPushButton("New Patient")
        btn_new_pat.setStyleSheet(btn_style_standard)
        btn_new_pat.setCursor(Qt.PointingHandCursor)
        btn_new_pat.clicked.connect(self._open_new_patient)
        s_layout.addWidget(btn_new_pat)

        btn_archive = QPushButton("Patients Archive")
        btn_archive.setStyleSheet(btn_style_standard)
        btn_archive.setCursor(Qt.PointingHandCursor)
        btn_archive.clicked.connect(self._open_archive)
        s_layout.addWidget(btn_archive)

        btn_doctors = QPushButton("Doctors")
        btn_doctors.setStyleSheet(btn_style_dimmed)
        btn_doctors.clicked.connect(self._open_doctors)
        s_layout.addWidget(btn_doctors)

        btn_referrers = QPushButton("Referrers")
        btn_referrers.setStyleSheet(btn_style_dimmed)
        btn_referrers.clicked.connect(self._open_referrers)
        s_layout.addWidget(btn_referrers)

        btn_templates = QPushButton("Templates")
        btn_templates.setStyleSheet(btn_style_dimmed)
        btn_templates.clicked.connect(self._open_templates)
        s_layout.addWidget(btn_templates)

        s_layout.addSpacing(4)

        # --- Circular Layout Preset Buttons: [4] Green, [6] Red ---
        preset_row = QHBoxLayout()
        preset_row.setAlignment(Qt.AlignCenter)
        preset_row.setSpacing(10)

        self.btn_preset_4 = CircularPresetButton(4, color_theme="green", parent=self)
        self.btn_preset_4.setToolTip("Switch to 4-Image Vertical Stack")
        self.btn_preset_4.clicked.connect(lambda: self._on_preset_clicked(4))

        self.btn_preset_6 = CircularPresetButton(6, color_theme="red", parent=self)
        self.btn_preset_6.setToolTip("Switch to 6-Image Layout (3 Top Horizontal + 3 Right Vertical)")
        self.btn_preset_6.clicked.connect(lambda: self._on_preset_clicked(6))

        preset_row.addWidget(self.btn_preset_4)
        preset_row.addWidget(self.btn_preset_6)
        s_layout.addLayout(preset_row)
        s_layout.addSpacing(4)

        # --- Glossy Red Image Plus Button ---
        btn_image_plus = QPushButton("Image Plus")
        btn_image_plus.setFixedHeight(34)
        btn_image_plus.setCursor(Qt.PointingHandCursor)
        btn_image_plus.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EF4444, stop:0.4 #DC2626, stop:1 #991B1B);
                color: #FFFFFF;
                border: 1.5px solid #FCA5A5;
                border-radius: 3px;
                font-family: 'Arial Black', Impact, sans-serif;
                font-style: italic;
                font-size: 15px;
                font-weight: 900;
                letter-spacing: 0.5px;
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F87171, stop:0.4 #EF4444, stop:1 #B91C1C);
            }
        """)
        btn_image_plus.clicked.connect(self._open_image_plus)
        s_layout.addWidget(btn_image_plus)

        # --- Report Workflow Buttons ---
        btn_back_capture = QPushButton("Back to Capture")
        btn_back_capture.setStyleSheet(btn_style_standard)
        btn_back_capture.setCursor(Qt.PointingHandCursor)
        btn_back_capture.clicked.connect(self._back_to_capture)
        s_layout.addWidget(btn_back_capture)

        # Update Report Checkbox / Button
        update_box = QFrame()
        update_box.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #E2E8F0);
                border: 1.5px solid #94A3B8;
                border-radius: 3px;
            }
        """)
        u_lay = QHBoxLayout(update_box)
        u_lay.setContentsMargins(6, 4, 6, 4)
        u_lay.setSpacing(6)

        self.chk_update_report = QCheckBox("Update Report")
        self.chk_update_report.setChecked(True)
        self.chk_update_report.setCursor(Qt.PointingHandCursor)
        self.chk_update_report.setStyleSheet("""
            QCheckBox {
                color: #003366;
                font-weight: 800;
                font-size: 12px;
                border: none;
                background: transparent;
            }
        """)
        btn_do_update = QPushButton("💾")
        btn_do_update.setFixedSize(22, 22)
        btn_do_update.setToolTip("Save all modifications to Database now")
        btn_do_update.setStyleSheet("background: #0284C7; color: white; border-radius: 2px; font-size: 11px;")
        btn_do_update.clicked.connect(self._save_report_to_database)

        u_lay.addWidget(self.chk_update_report, 1)
        u_lay.addWidget(btn_do_update)
        s_layout.addWidget(update_box)

        btn_print = QPushButton("Print Report")
        btn_print.setStyleSheet(btn_style_standard)
        btn_print.setCursor(Qt.PointingHandCursor)
        btn_print.clicked.connect(self._handle_print_report)
        s_layout.addWidget(btn_print)

        # Export Report Checkbox / Button
        export_box = QFrame()
        export_box.setStyleSheet("""
            QFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #E2E8F0);
                border: 1.5px solid #94A3B8;
                border-radius: 3px;
            }
        """)
        e_lay = QHBoxLayout(export_box)
        e_lay.setContentsMargins(6, 4, 6, 4)
        e_lay.setSpacing(6)

        self.chk_export_report = QCheckBox("Export Report")
        self.chk_export_report.setCursor(Qt.PointingHandCursor)
        self.chk_export_report.setStyleSheet("""
            QCheckBox {
                color: #003366;
                font-weight: 800;
                font-size: 12px;
                border: none;
                background: transparent;
            }
        """)
        btn_do_export = QPushButton("📄")
        btn_do_export.setFixedSize(22, 22)
        btn_do_export.setToolTip("Export report to PDF / Document")
        btn_do_export.setStyleSheet("background: #0F766E; color: white; border-radius: 2px; font-size: 11px;")
        btn_do_export.clicked.connect(self._handle_export_report)

        e_lay.addWidget(self.chk_export_report, 1)
        e_lay.addWidget(btn_do_export)
        s_layout.addWidget(export_box)

        btn_close = QPushButton("Close Report")
        btn_close.setStyleSheet(btn_style_standard)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.close)
        s_layout.addWidget(btn_close)

        s_layout.addStretch(1)

        # --- Bottom HOME & EXIT Controls ---
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        btn_home = QPushButton("HOME")
        btn_home.setFixedHeight(30)
        btn_home.setCursor(Qt.PointingHandCursor)
        btn_home.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #059669, stop:1 #047857);
                color: #FFFFFF;
                border: 1px solid #10B981;
                border-radius: 3px;
                font-weight: 800;
                font-size: 12px;
                letter-spacing: 1px;
            }
            QPushButton:hover { background: #10B981; }
        """)
        btn_home.clicked.connect(self._handle_home)
        bottom_row.addWidget(btn_home)

        btn_exit = QPushButton("EXIT")
        btn_exit.setFixedHeight(30)
        btn_exit.setCursor(Qt.PointingHandCursor)
        btn_exit.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #B91C1C, stop:1 #7F1D1D);
                color: #FFFFFF;
                border: 1px solid #EF4444;
                border-radius: 3px;
                font-weight: 800;
                font-size: 12px;
                letter-spacing: 1px;
            }
            QPushButton:hover { background: #DC2626; }
        """)
        btn_exit.clicked.connect(self._confirm_exit)
        bottom_row.addWidget(btn_exit)

        s_layout.addLayout(bottom_row)
        parent_layout.addWidget(sidebar)

    # =========================================================================
    # DYNAMIC IMAGE LAYOUT MANAGER (Reverse 'L', 4 Vertical, or 6 Grid)
    # =========================================================================

    def _apply_report_layout(self, slot_count: int):
        """
        Dynamically configures report body layout for standard A4 page:
        - Preset 5 (Reverse 'L'): 2 images bottom of medication horizontally + 3 images vertically on right side.
        - Preset 4 (or 2): 4 (or 2) images vertically stacked in 1 column on right side.
        - Preset 6: 6 images (2 cols x 3 vertical rows) on right side.
        """
        # Detach primary widgets from current parent/layout
        for w in (self.meta_widget, self.findings_widget, self.top_three_images_container, self.med_images_container, self.right_images_container, self.images_container):
            w.setParent(None)

        # Clear body layout
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        # Clear sub-layouts
        while self.top_three_images_layout.count():
            item = self.top_three_images_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        while self.med_images_layout.count():
            item = self.med_images_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        while self.right_images_layout.count():
            item = self.right_images_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        while self.images_grid_layout.count():
            item = self.images_grid_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)

        # Preserve any currently assigned images / captions across preset toggles
        existing_images = [(s.image_path, s.title_input.text()) for s in self.image_slots]
        auto_id = self.patient_record.get("auto_id", "")
        stored_images = self.db.get_study_images(auto_id) if auto_id else []
        crop_cfg = self.db.get_crop_settings()

        self.image_slots.clear()
        for idx in range(slot_count):
            slot = ImageSlotWidget(idx, parent=self)
            self.image_slots.append(slot)
            img_file = None
            caption = "(Image Title)"
            if idx < len(existing_images) and existing_images[idx][0]:
                img_file, caption = existing_images[idx]
            elif idx < len(stored_images):
                img_file = stored_images[idx].get("file_path")
                caption = stored_images[idx].get("caption") or "(Image Title)"
            slot.set_image(img_file, caption=caption, crop_cfg=crop_cfg)

        two_col = QWidget()
        two_col_lay = QHBoxLayout(two_col)
        two_col_lay.setContentsMargins(0, 0, 0, 0)
        two_col_lay.setSpacing(8)

        left_col = QVBoxLayout()
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(4)
        left_col.addWidget(self.meta_widget)

        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        if slot_count == 6:
            # Apollo Imperial Layout:
            # 1. Top row of 3 images placed directly below ENDOSCOPIC PROCEDURE REPORT header
            for idx in (0, 1, 2):
                self.top_three_images_layout.addWidget(self.image_slots[idx], 1)
            self.body_layout.addWidget(self.top_three_images_container)

            # 2. Right vertical column of 3 images placed beside Procedure / Findings text
            for idx in (3, 4, 5):
                self.right_images_layout.addWidget(self.image_slots[idx])
            right_col.addWidget(self.right_images_container)

            two_col_lay.addLayout(left_col, 67)
            two_col_lay.addLayout(right_col, 33)

            self.findings_edit.setMinimumHeight(240)
            self.findings_edit.setMaximumHeight(350)

        elif slot_count == 5:
            # Reverse "L" layout:
            # 1. 2 images horizontally directly bottom of Medication
            self.med_images_layout.addWidget(self.image_slots[0], 1)
            self.med_images_layout.addWidget(self.image_slots[1], 1)
            left_col.addWidget(self.med_images_container)

            # 2. 3 images vertically on the right side
            for idx in (2, 3, 4):
                self.right_images_layout.addWidget(self.image_slots[idx])
            right_col.addWidget(self.right_images_container)
            right_col.addStretch(1)

            two_col_lay.addLayout(left_col, 56)
            two_col_lay.addLayout(right_col, 44)

            self.findings_edit.setMinimumHeight(150)
            self.findings_edit.setMaximumHeight(230)

        else:
            # 4 (or 2) images vertically stacked in 1 column on right side
            for idx in range(slot_count):
                self.right_images_layout.addWidget(self.image_slots[idx])
            right_col.addWidget(self.right_images_container)
            right_col.addStretch(1)

            two_col_lay.addLayout(left_col, 56)
            two_col_lay.addLayout(right_col, 44)

            self.findings_edit.setMinimumHeight(280)
            self.findings_edit.setMaximumHeight(16777215)

        left_col.addWidget(self.findings_widget, 1)
        self.body_layout.addWidget(two_col)

    def _on_preset_clicked(self, slot_count: int):
        """Switches to requested preset (or toggles to 4 if clicked again)."""
        target = 4 if (slot_count == self.current_layout_preset and slot_count != 4) else slot_count
        self._rebuild_image_layout(target)

    def _rebuild_image_layout(self, slot_count: int):
        """Switches image presentation between Reverse 'L' (5), 4 (vertical stack), and 6."""
        self.current_layout_preset = slot_count
        self._apply_report_layout(slot_count)

    def _load_patient_data(self):
        """Populates patient header fields with current record details."""
        rec = self.patient_record
        if not rec:
            return

        aid = str(rec.get("auto_id", "00000001"))
        if aid.isdigit():
            self.input_id.setText(f"{int(aid):08d}")
        else:
            self.input_id.setText(aid)

        self.input_mrn.setText(str(rec.get("mrn") or "hhh"))
        self.input_name.setText(str(rec.get("name") or "Adnan Shefat"))
        self.input_age.setText(str(rec.get("age") or "18"))
        self.input_sex.setText(str(rec.get("sex") or "Male"))
        
        v_date = rec.get("visit_date") or rec.get("date") or "15-07-2026"
        self.date_visit.setText(v_date)

        hist = rec.get("history") or "N/A"
        self.combo_history.setCurrentText(hist)

        bed = rec.get("bed") or "OPD"
        if hasattr(self, "input_bed"):
            self.input_bed.setText(str(bed))

        ref = rec.get("referrer_name") or rec.get("referrer") or "ffff"
        self.combo_referrer.setCurrentText(ref)

        proc = rec.get("procedure_name") or rec.get("procedure") or "COLONOSCOPY"
        self.combo_procedure.setCurrentText(proc)

        ind = rec.get("indication") or "hjj"
        self.input_indication.setText(ind)

        doc_name = rec.get("doctor_name") or rec.get("doctor") or "Dr. Sarah Jenkins"
        if hasattr(self, "lbl_sig_doc"):
            self.lbl_sig_doc.setText(f"Attending Endoscopist: {doc_name}")

        # Load saved report contents from SQLite if available, else fallback
        saved_rep = self.db.get_patient_report(aid)
        self.findings_edit.blockSignals(True)
        try:
            if saved_rep.get("findings_html"):
                self.findings_edit.setHtml(saved_rep["findings_html"])
            elif saved_rep.get("findings"):
                self.findings_edit.setPlainText(saved_rep["findings"])
            else:
                findings = rec.get("findings")
                if not findings or findings == "N/A":
                    self.findings_edit.setPlainText(
                        "• Mucosa: Smooth, glistening, normal vascular pattern throughout explored segments.\n"
                        "• Lumen: Adequate distensibility with insufflation, clear luminal wash achieved.\n"
                        "• Findings: No ulceration, stricture, polyp, or active bleeding identified.\n"
                        "• Impression: Normal examination. Routine follow-up as clinically indicated."
                    )
                else:
                    self.findings_edit.setPlainText(findings)
        finally:
            self.findings_edit.blockSignals(False)

    def _load_patient_images(self):
        """Refreshes study images inside the slots."""
        self._rebuild_image_layout(self.current_layout_preset)

    # =========================================================================
    # RICH-TEXT FORMATTING ACTIONS
    # =========================================================================

    def _toggle_bold(self):
        cursor = self.findings_edit.textCursor()
        fmt = cursor.charFormat()
        weight = QFont.Normal if fmt.fontWeight() == QFont.Bold else QFont.Bold
        fmt.setFontWeight(weight)
        cursor.mergeCharFormat(fmt)

    def _toggle_italic(self):
        cursor = self.findings_edit.textCursor()
        fmt = cursor.charFormat()
        fmt.setFontItalic(not fmt.fontItalic())
        cursor.mergeCharFormat(fmt)

    def _toggle_underline(self):
        cursor = self.findings_edit.textCursor()
        fmt = cursor.charFormat()
        fmt.setFontUnderline(not fmt.fontUnderline())
        cursor.mergeCharFormat(fmt)

    def _insert_bullet_list(self):
        cursor = self.findings_edit.textCursor()
        cursor.insertText("• ")

    def _change_font_size(self, size_str: str):
        if size_str.isdigit():
            size = int(size_str)
            cursor = self.findings_edit.textCursor()
            fmt = cursor.charFormat()
            fmt.setFontPointSize(size)
            cursor.mergeCharFormat(fmt)

    def _open_font_dialog(self):
        ok, font = QFontDialog.getFont(self.findings_edit.currentFont(), self)
        if ok:
            cursor = self.findings_edit.textCursor()
            fmt = cursor.charFormat()
            fmt.setFont(font)
            cursor.mergeCharFormat(fmt)

    def _handle_open_text(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Findings File", "", "Text Files (*.txt);;All Files (*)")
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                self.findings_edit.setPlainText(f.read())

    def _handle_save_text(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save Findings Text", "Endoscopy_Findings.txt", "Text Files (*.txt)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.findings_edit.toPlainText())
            QMessageBox.information(self, "Saved", f"Findings successfully exported to:\n{path}")

    def _handle_reset_text(self):
        reply = QMessageBox.question(
            self, "Reset Findings",
            "Are you sure you want to reset the findings text to default?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            self.findings_edit.setPlainText("N/A")

    # =========================================================================
    # SIDEBAR WORKFLOW HANDLERS
    # =========================================================================

    def _on_clinic_text_changed(self):
        self._refresh_banner_display()
        self._clinic_autosave_timer.start()

    def _apply_banner_visibility(self, use_banner: bool):
        self.banner_header_widget.setVisible(use_banner)
        self.text_header_widget.setVisible(not use_banner)
        self.btn_choose_banner.setVisible(use_banner)

    def _toggle_banner_mode(self, checked: bool):
        self._apply_banner_visibility(checked)
        self._save_clinic_header_settings()

    def _choose_banner_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Clinic/Hospital Banner Image",
            "",
            "Image Files (*.png *.jpg *.jpeg *.bmp);;All Files (*)"
        )
        if path:
            self._banner_path = path
            self._refresh_banner_display()
            self._save_clinic_header_settings()

    def _refresh_banner_display(self):
        h_name = self.input_hospital_name.text().strip() or "Hospital/Clinic/Diagnostic Center Name"
        a1 = self.input_address1.text().strip()
        a2 = self.input_address2.text().strip()
        addr_joined = " • ".join([p for p in (a1, a2) if p])

        if self._banner_path and os.path.exists(self._banner_path):
            pix = QPixmap(self._banner_path)
            if not pix.isNull():
                self.banner_custom_img.setPixmap(pix.scaled(980, 84, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self.banner_custom_img.setVisible(True)
                self.banner_logo_lbl.setVisible(False)
                self.banner_text_col.setVisible(False)
                return

        self.banner_custom_img.setVisible(False)
        self.banner_logo_lbl.setVisible(True)
        self.banner_text_col.setVisible(True)
        self.banner_title_lbl.setText(h_name)
        self.banner_addr_lbl.setText(addr_joined)

    def _save_clinic_header_settings(self):
        if not hasattr(self, "input_hospital_name"):
            return
        try:
            self.db.save_clinic_settings({
                "hospital_name": self.input_hospital_name.text().strip() or "Hospital/Clinic/Diagnostic Center Name",
                "address_line1": self.input_address1.text().strip(),
                "address_line2": self.input_address2.text().strip(),
                "use_banner": self.chk_use_banner.isChecked(),
                "banner_path": getattr(self, "_banner_path", ""),
            })
        except Exception as e:
            print(f"[Warning] Failed to save clinic header settings: {e}")

    def _save_findings_to_db(self):
        """Persists current findings text and HTML to SQLite for future editing."""
        if not hasattr(self, "findings_edit"):
            return
        aid = self.input_id.text().strip() or str(self.patient_record.get("auto_id", ""))
        if not aid:
            return
        text_val = self.findings_edit.toPlainText()
        html_val = self.findings_edit.toHtml()
        self.patient_record["findings"] = text_val
        self.patient_record["findings_html"] = html_val
        try:
            self.db.save_patient_report(aid, text_val, html_val)
        except Exception as e:
            print(f"[Warning] Failed to save report findings: {e}")

    def _save_report_to_database(self):
        """Updates and persists the modified patient report and findings in SQLite."""
        aid = self.input_id.text().strip().lstrip("0") or self.input_id.text().strip()
        update_data = {
            "name": self.input_name.text().strip(),
            "mrn": self.input_mrn.text().strip(),
            "indication": self.input_indication.text().strip(),
            "procedure_name": self.combo_procedure.currentText().strip(),
            "history": self.combo_history.currentText().strip(),
            "referrer_name": self.combo_referrer.currentText().strip(),
            "visit_date": self.date_visit.text().strip(),
            "bed": self.input_bed.text().strip() if hasattr(self, "input_bed") else "OPD"
        }
        try:
            self.db.update_patient(aid, update_data)
            self.patient_record.update(update_data)
            self._save_findings_to_db()
            self._save_clinic_header_settings()
            QMessageBox.information(
                self, "Report Saved",
                f"✓ Examination Report for {self.patient_record.get('name')} saved successfully to SQLite database."
            )
        except Exception as e:
            QMessageBox.warning(self, "Save Error", f"Unable to update patient record: {e}")

    def _capture_clean_report_image(self) -> QImage:
        """Captures report_sheet at 2x resolution while hiding UI-only checkboxes, hint text, editing toolbars, and drop shadow."""
        ui_only_widgets = [
            w for w in (
                getattr(self, "chk_use_banner", None),
                getattr(self, "btn_choose_banner", None),
                getattr(self, "lbl_disclaimer", None),
                getattr(self, "toolbar_box", None),
            )
            if w is not None
        ]
        prev_hidden = [(w, w.isHidden()) for w in ui_only_widgets]
        empty_titles = []
        for slot in getattr(self, "image_slots", []):
            if hasattr(slot, "title_input") and not slot.title_input.text().strip():
                empty_titles.append(slot.title_input)
                slot.title_input.setVisible(False)

        effect = self.report_sheet.graphicsEffect()
        prev_effect_enabled = effect.isEnabled() if effect is not None else None
        try:
            if effect is not None:
                effect.setEnabled(False)
            for w in ui_only_widgets:
                w.setVisible(False)
            self.report_sheet.adjustSize()
            QApplication.processEvents()

            sheet_size = self.report_sheet.size()
            if sheet_size.width() <= 0 or sheet_size.height() <= 0:
                sheet_size = self.report_sheet.sizeHint()
                self.report_sheet.resize(sheet_size)

            scale_factor = 2.0
            img_w = max(1, int(sheet_size.width() * scale_factor))
            img_h = max(1, int(sheet_size.height() * scale_factor))
            sheet_img = QImage(img_w, img_h, QImage.Format_ARGB32)
            sheet_img.fill(QColor("#FFFFFF"))
            img_painter = QPainter(sheet_img)
            img_painter.setRenderHint(QPainter.Antialiasing, True)
            img_painter.setRenderHint(QPainter.TextAntialiasing, True)
            img_painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            img_painter.scale(scale_factor, scale_factor)
            self.report_sheet.render(img_painter, QPoint())
            img_painter.end()
            return sheet_img
        finally:
            if effect is not None and prev_effect_enabled is not None:
                effect.setEnabled(prev_effect_enabled)
            for w, was_hidden in prev_hidden:
                w.setVisible(not was_hidden)
            for t in empty_titles:
                t.setVisible(True)

    def _render_report_to_printer(self, printer: QPrinter, report_img: Optional[QImage] = None):
        """Renders the clean report image onto a QPrinter scaled to the A4 page rect."""
        sheet_img = report_img if report_img is not None else self._capture_clean_report_image()
        if sheet_img.isNull() or sheet_img.width() <= 0 or sheet_img.height() <= 0:
            return
        painter = QPainter(printer)
        if not painter.isActive():
            return
        try:
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            page_rect = printer.pageRect(QPrinter.DevicePixel)
            fit_scale = min(
                page_rect.width() / sheet_img.width(),
                page_rect.height() / sheet_img.height(),
            )
            target_w = int(sheet_img.width() * fit_scale)
            target_h = int(sheet_img.height() * fit_scale)
            x_off = int(page_rect.x() + (page_rect.width() - target_w) / 2.0)
            y_off = int(page_rect.y() + (page_rect.height() - target_h) / 2.0)
            painter.drawImage(QRect(x_off, y_off, target_w, target_h), sheet_img)
        finally:
            painter.end()

    def _handle_print_report(self):
        """Opens a live Print Preview of the clinical endoscopy report (A4) before printing."""
        self._save_findings_to_db()
        self._save_clinic_header_settings()
        report_img = self._capture_clean_report_image()
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageSize(QPageSize(QPageSize.A4))
        printer.setPageOrientation(QPageLayout.Portrait)
        printer.setPageMargins(QMarginsF(8, 8, 8, 8), QPageLayout.Millimeter)
        preview = QPrintPreviewDialog(printer, self)
        preview.setWindowTitle("Print Preview • Endoscopic Procedure Report (A4)")
        preview.paintRequested.connect(lambda p: self._render_report_to_printer(p, report_img))
        preview.showMaximized()
        preview.exec()

    def _handle_export_report(self):
        """Exports the procedure report as a clean A4 PDF document."""
        self._save_findings_to_db()
        self._save_clinic_header_settings()

        raw_id = self.input_id.text().strip().lstrip("0") or "0"
        safe_name = "_".join(
            "".join(c if c.isalnum() or c in ("-", "_", " ") else "_" for c in self.input_name.text()).split()
        ) or "Patient"
        default_name = f"Report_{raw_id}_{safe_name}.pdf"

        path, _ = QFileDialog.getSaveFileName(
            self, "Export Procedure Report",
            default_name,
            "PDF Documents (*.pdf);;All Files (*)"
        )
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"

        try:
            printer = QPrinter(QPrinter.HighResolution)
            printer.setOutputFormat(QPrinter.PdfFormat)
            printer.setPageSize(QPageSize(QPageSize.A4))
            printer.setPageOrientation(QPageLayout.Portrait)
            printer.setPageMargins(QMarginsF(8, 8, 8, 8), QPageLayout.Millimeter)
            printer.setOutputFileName(path)
            self._render_report_to_printer(printer)
            if os.path.exists(path) and os.path.getsize(path) > 0:
                QMessageBox.information(
                    self, "Export Complete",
                    f"✓ Endoscopic Procedure Report exported successfully:\n{path}"
                )
            else:
                QMessageBox.warning(self, "Export Error", "Failed to write PDF file.")
        except Exception as e:
            QMessageBox.warning(self, "Export Error", f"Unable to export report PDF: {e}")

    def _open_new_patient(self):
        from app.ui.dialogs.new_patient_dialog import NewPatientDialog
        dlg = NewPatientDialog(self)
        dlg.showMaximized()
        dlg.exec()

    def _open_archive(self):
        from app.ui.dialogs.archive_dialog import ArchiveDialog
        dlg = ArchiveDialog(parent=self)
        dlg.showMaximized()
        dlg.exec()

    def _open_doctors(self):
        from app.ui.dialogs.doctors_dialog import DoctorsDialog
        dlg = DoctorsDialog(parent=self)
        dlg.showMaximized()
        dlg.exec()

    def _open_referrers(self):
        from app.ui.dialogs.referrers_dialog import ReferrersDialog
        dlg = ReferrersDialog(parent=self)
        dlg.exec()

    def _open_templates(self):
        from app.ui.dialogs.templates_dialog import TemplatesDialog
        dlg = TemplatesDialog(parent=self)
        dlg.exec()

    def _open_image_plus(self):
        from app.ui.image_plus_window import ImagePlusWindow
        rec = getattr(self, "patient_record", None) or {
            "id": self.input_id.text(),
            "mrn": self.input_mrn.text(),
            "name": self.input_name.text(),
            "age": self.input_age.text(),
            "sex": self.input_sex.text(),
            "date": self.date_visit.text(),
        }
        self.image_plus_win = ImagePlusWindow(patient_record=rec, parent=None)
        self.image_plus_win.show_maximized_clean()

    def closeEvent(self, event):
        if hasattr(self, "_report_autosave_timer") and self._report_autosave_timer.isActive():
            self._report_autosave_timer.stop()
        if hasattr(self, "_clinic_autosave_timer") and self._clinic_autosave_timer.isActive():
            self._clinic_autosave_timer.stop()
        self._save_findings_to_db()
        self._save_clinic_header_settings()
        super().closeEvent(event)

    def _back_to_capture(self):
        """Closes report and returns to Capture Workstation for this patient."""
        self._save_findings_to_db()
        parent_w = self.parent()
        self.close()
        if parent_w is None or parent_w.__class__.__name__ != "CaptureWindow":
            from app.ui.capture_window import CaptureWindow
            cap = CaptureWindow(patient_data=self.patient_record, parent=None)
            cap.showMaximized()
            cap.exec()

    def _handle_home(self):
        self.close()

    def _confirm_exit(self):
        reply = QMessageBox.question(
            self, "Exit Endocare",
            "Are you sure you want to terminate the application?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            QApplication.quit()
