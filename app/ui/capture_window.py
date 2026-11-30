"""
Endocare - Clinical Endoscopy Capture Workstation
Clinical High-Definition Live Capture and Diagnostic Workstation.

Features:
- Real-time DirectShow hardware video grabber (USB2 Video capture card) with background thread
- Seamless fallback to high-definition standby HUD or clinical tissue simulation
- Instant capture saving to database and disk with shutter flash animation
- Captured Images Tray on the left with frame selection, delete icon, and zoom preview
- Live Reporting side pane with full rich text toolbar, font sizing, and endoscopy templates popup
- Bottom adjustment bar with S-Video / Composite selector, 17-standard Video Type dropdown,
  Resolution selector, real-time Brightness, Contrast, Hue, Saturation sliders, and Reset Color
- Keyboard shortcuts: Space/Enter/F2 for Capture, F11 for Full Screen Preview, F9 for Vessel+, F8 for Vision X
"""

import os
import sys
import subprocess
import time
import math
import datetime
import threading
from typing import Optional, Dict, Any, List

import cv2
import numpy as np

from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QFrame, QCheckBox, QComboBox, QSlider, QScrollArea,
    QTextEdit, QToolButton, QMessageBox, QFileDialog, QApplication,
    QSizePolicy, QMenu, QScrollBar
)
import ctypes
import winsound

from PySide6.QtCore import Qt, QTimer, QTime, QRect, QPoint, QPointF, QRectF, QSize, Signal, QThread, QEvent, QObject, QEventLoop
from PySide6.QtGui import (
    QImage, QPixmap, QColor, QFont, QPainter, QPen, QBrush,
    QRadialGradient, QLinearGradient, QTextListFormat, QKeySequence,
    QShortcut, QIcon, QPolygon
)

from app.services.database import DatabaseService
from app.core.paths import get_asset_path, get_captures_dir
from app.services.device_manager import CaptureDeviceManager


class BronchoscopeEventFilter(QObject):
    """
    Application-level event filter that intercepts physical Bronchoscope remote capture pulses.
    Olympus and medical video scopes send a middle mouse button pulse (Qt.MiddleButton / VK_MBUTTON).
    """
    def __init__(self, trigger_callback, parent=None):
        super().__init__(parent)
        self.trigger_callback = trigger_callback

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress:
            if event.button() == Qt.MiddleButton:
                self.trigger_callback("qt_middle_click")
                return True  # Consume event to prevent Windows autoscroll circle
        return super().eventFilter(obj, event)


class HomeButton(QPushButton):
    """
    Custom 3D Metallic Circular Home Button.
    Faithfully renders the metallic beveled circular button with crisp white house icon
    from Demo/Screenshot 2026-09-20 003705.png.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(44, 44)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Return to Main Launcher (Close)")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        
        w = self.width()
        h = self.height()
        r = min(w, h) / 2.0 - 2.0
        cx = w / 2.0
        cy = h / 2.0

        # Outer silver beveled ring
        grad_ring = QLinearGradient(0, 0, w, h)
        if self.isDown():
            grad_ring.setColorAt(0.0, QColor("#505050"))
            grad_ring.setColorAt(1.0, QColor("#909090"))
        elif self.underMouse():
            grad_ring.setColorAt(0.0, QColor("#FFFFFF"))
            grad_ring.setColorAt(1.0, QColor("#708090"))
        else:
            grad_ring.setColorAt(0.0, QColor("#D0D0D0"))
            grad_ring.setColorAt(1.0, QColor("#606060"))

        painter.setPen(QPen(QColor("#202020"), 1))
        painter.setBrush(QBrush(grad_ring))
        painter.drawEllipse(QPoint(int(cx), int(cy)), int(r), int(r))

        # Inner dark gradient circle
        inner_r = r - 3.5
        grad_inner = QRadialGradient(cx - 2, cy - 2, inner_r)
        if self.isDown():
            grad_inner.setColorAt(0.0, QColor("#111111"))
            grad_inner.setColorAt(1.0, QColor("#000000"))
        elif self.underMouse():
            grad_inner.setColorAt(0.0, QColor("#334455"))
            grad_inner.setColorAt(1.0, QColor("#101824"))
        else:
            grad_inner.setColorAt(0.0, QColor("#444444"))
            grad_inner.setColorAt(0.8, QColor("#222222"))
            grad_inner.setColorAt(1.0, QColor("#151515"))

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(grad_inner))
        painter.drawEllipse(QPoint(int(cx), int(cy)), int(inner_r), int(inner_r))

        # House Icon
        painter.setPen(QPen(QColor("#FFFFFF"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)

        # Roof triangle
        roof = QPolygon([
            QPoint(int(cx), int(cy - 9)),
            QPoint(int(cx - 10), int(cy + 1)),
            QPoint(int(cx + 10), int(cy + 1))
        ])
        painter.drawPolyline(roof)

        # Chimney
        painter.drawLine(int(cx + 6), int(cy - 5), int(cx + 6), int(cy - 8))

        # House walls
        painter.drawLine(int(cx - 7), int(cy + 1), int(cx - 7), int(cy + 10))
        painter.drawLine(int(cx + 7), int(cy + 1), int(cx + 7), int(cy + 10))
        painter.drawLine(int(cx - 7), int(cy + 10), int(cx + 7), int(cy + 10))

        # Door
        painter.drawLine(int(cx - 2), int(cy + 10), int(cx - 2), int(cy + 5))
        painter.drawLine(int(cx - 2), int(cy + 5), int(cx + 2), int(cy + 5))
        painter.drawLine(int(cx + 2), int(cy + 5), int(cx + 2), int(cy + 10))


class VideoCaptureThread(QThread):
    """
    Background worker thread polling DirectShow video frames or playing video files.
    Prevents any UI stutter and cleanly handles connect/disconnect, seeking, and pause/play.
    """
    frame_ready = Signal(np.ndarray)
    playback_progress = Signal(int, int)  # current_frame, total_frames

    def __init__(self, device_index=0, video_path: Optional[str] = None, parent=None):
        super().__init__(parent)
        self.device_index = device_index
        self.video_path = video_path
        self._running = False
        self._paused = False
        self._seek_target: Optional[int] = None
        self._cap = None
        self.target_width = 1920
        self.target_height = 1080
        self.target_fps = 24
        self.total_frames = 0
        self.current_frame_idx = 0
        self._reconfig_pending = False

    def set_format(self, width: int, height: int, fps: int):
        self.target_width = int(width)
        self.target_height = int(height)
        self.target_fps = int(fps)
        self._reconfig_pending = True

    def seek(self, frame_idx: int):
        self._seek_target = max(0, int(frame_idx))

    def toggle_pause(self) -> bool:
        self._paused = not self._paused
        return self._paused

    def is_paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool):
        self._paused = paused

    def _apply_capture_props(self):
        if self._cap and self._cap.isOpened():
            self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.target_width)
            self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.target_height)
            self._cap.set(cv2.CAP_PROP_FPS, self.target_fps)
        self._reconfig_pending = False

    def run(self):
        self._running = True
        is_file = bool(self.video_path)
        if not is_file:
            CaptureDeviceManager.device_in_use = True
        delay_ms = 33
        try:
            if is_file:
                self._cap = cv2.VideoCapture(self.video_path)
                if self._cap.isOpened():
                    fps = self._cap.get(cv2.CAP_PROP_FPS)
                    if not fps or fps <= 0 or fps > 60:
                        fps = 30.0
                    delay_ms = max(15, int(1000.0 / fps))
                    self.total_frames = int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT))
            else:
                self._cap = cv2.VideoCapture(self.device_index, cv2.CAP_DSHOW)
                self._apply_capture_props()
        except Exception as e:
            print(f"Error opening video source: {e}")

        while self._running:
            if not is_file and self._reconfig_pending:
                try:
                    self._apply_capture_props()
                except Exception:
                    self._reconfig_pending = False

            if self._cap and self._cap.isOpened():
                if is_file and self._seek_target is not None:
                    try:
                        self._cap.set(cv2.CAP_PROP_POS_FRAMES, self._seek_target)
                        self.current_frame_idx = self._seek_target
                    except Exception:
                        pass
                    self._seek_target = None

                if is_file and self._paused:
                    self.msleep(30)
                    continue

                ret, frame = self._cap.read()
                if ret and frame is not None:
                    if not is_file and (frame.shape[1] != self.target_width or frame.shape[0] != self.target_height):
                        frame = cv2.resize(frame, (self.target_width, self.target_height), interpolation=cv2.INTER_AREA)
                    if is_file:
                        self.current_frame_idx = int(self._cap.get(cv2.CAP_PROP_POS_FRAMES))
                        self.playback_progress.emit(self.current_frame_idx, max(1, self.total_frames))
                    self.frame_ready.emit(frame)
                    if is_file:
                        self.msleep(delay_ms)
                else:
                    if is_file:
                        # Loop video playback
                        self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        self.current_frame_idx = 0
                        self.msleep(delay_ms)
                    else:
                        self.msleep(30)
            else:
                self.msleep(50)

        if not is_file:
            CaptureDeviceManager.device_in_use = False
        if self._cap:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None

    def stop(self):
        self._running = False
        CaptureDeviceManager.device_in_use = False
        self.wait(400)


class LiveVideoViewport(QLabel):
    """
    High-performance live endoscopic viewport.
    Renders live DirectShow grabber frames from the physical USB2 Video card,
    with authentic fallback to clinical standby HUD or clinical tissue simulation.
    """
    frame_captured = Signal(QImage)
    scope_middle_click_signal = Signal()
    crop_points_changed = Signal(float, float, float, float)  # (x1, y1, x2, y2)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("liveViewport")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(480, 320)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet("background-color: #000000; border: none;")
        self.setMouseTracking(True)

        self._assets_dir = get_asset_path()
        
        # Color adjustment parameters (0 to 100, default 50)
        self.brightness = 50
        self.contrast = 50
        self.hue = 50
        self.saturation = 50
        self.video_standard = "PAL (B) Standard"
        self.target_width = 1920
        self.target_height = 1080
        self.target_fps = 24

        # Filter states
        self.filter_vessel_plus = False   # (F9) Vessel+ NBI cyan/green boost
        self.filter_vision_x = False      # (F8) Vision X contrast/sharpness
        self.filter_crop_onthefly = False  # OnTheFly cropping (unchecked default)
        self.filter_invert_gray = False    # GrayScale-Pixels Inverter (unchecked default)

        # 2-Point Normalized Crop Frame Coordinates (0.0 to 1.0 relative to video area)
        self.crop_p1: Optional[QPointF] = QPointF(0.048, 0.20)
        self.crop_p2: Optional[QPointF] = QPointF(0.73, 0.82)
        self.is_setting_points = False
        self.active_point_step = 0  # 0: inactive, 1: waiting for point 1, 2: waiting for point 2
        self.hover_pos: Optional[QPoint] = None
        self.dragging_point: Optional[int] = None  # 1 for p1, 2 for p2, None
        self._last_video_rect = QRect()

        # Hardware feed state
        self._sim_tick = 0
        self._is_recording = False
        self._is_playing_file = False
        self._record_writer = None
        self._record_path = None
        self._record_w = 1280
        self._record_h = 720
        self._frames_written = 0
        self._patient_info = {}

        # Last received camera frame
        self._latest_cv_frame = None

        # Flash animation on capture
        self._flash_opacity = 0.0
        self._flash_timer = QTimer(self)
        self._flash_timer.timeout.connect(self._decay_flash)

        # Hardware capture thread (started explicitly when CaptureWindow is opened)
        self._cap_thread = VideoCaptureThread(device_index=0, parent=self)
        self._cap_thread.frame_ready.connect(self._on_new_camera_frame)

        # OSD Toast notification on capture (Phase 2)
        self._osd_text = ""
        self._osd_timer = QTimer(self)
        self._osd_timer.setSingleShot(True)
        self._osd_timer.timeout.connect(self._clear_osd)

        # 30-40 FPS Render loop (started with camera)
        self._render_timer = QTimer(self)
        self._render_timer.timeout.connect(self._on_tick)

    def set_crop_points(self, x1: float, y1: float, x2: float, y2: float):
        """Sets normalized crop coordinates (0.0 to 1.0)."""
        self.crop_p1 = QPointF(min(max(0.0, x1), 1.0), min(max(0.0, y1), 1.0))
        self.crop_p2 = QPointF(min(max(0.0, x2), 1.0), min(max(0.0, y2), 1.0))
        self.update()

    def start_point_selection(self):
        """Activates interactive 2-point image frame selection."""
        self.is_setting_points = True
        self.active_point_step = 1
        self.crop_p1 = None
        self.crop_p2 = None
        self.setCursor(Qt.CrossCursor)
        self.show_osd("Select Point 1: Click Top-Left corner", 3000)
        self.update()

    def reset_crop_frame(self):
        """Resets the crop frame back to full viewport / default markers."""
        self.crop_p1 = QPointF(0.048, 0.20)
        self.crop_p2 = QPointF(0.73, 0.82)
        self.is_setting_points = False
        self.active_point_step = 0
        self.dragging_point = None
        self.setCursor(Qt.ArrowCursor)
        self.crop_points_changed.emit(0.048, 0.20, 0.73, 0.82)
        self.show_osd("Frame Reset to Default", 1500)
        self.update()

    def _get_active_video_rect(self) -> QRect:
        """Returns the QRect where video or standby content is rendered inside viewport."""
        w, h = self.width(), self.height()
        if self._latest_cv_frame is not None:
            fh, fw = self._latest_cv_frame.shape[:2]
        else:
            fw, fh = 16, 9
        # Calculate aspect-ratio fit rect
        scale = min(w / max(1, fw), h / max(1, fh))
        vw = int(fw * scale)
        vh = int(fh * scale)
        vx = (w - vw) // 2
        vy = (h - vh) // 2
        rect = QRect(vx, vy, vw, vh)
        self._last_video_rect = rect
        return rect

    def _apply_frame_adjustments(self, bgr_frame: np.ndarray) -> np.ndarray:
        """Applies 2-point crop, video standard pedestal, invert, brightness, contrast, hue, and saturation."""
        frame = bgr_frame.copy()

        if self.filter_crop_onthefly and self.crop_p1 is not None and self.crop_p2 is not None:
            fh, fw = frame.shape[:2]
            x1 = int(min(self.crop_p1.x(), self.crop_p2.x()) * fw)
            x2 = int(max(self.crop_p1.x(), self.crop_p2.x()) * fw)
            y1 = int(min(self.crop_p1.y(), self.crop_p2.y()) * fh)
            y2 = int(max(self.crop_p1.y(), self.crop_p2.y()) * fh)
            x1 = max(0, min(fw - 1, x1))
            x2 = max(0, min(fw, x2))
            y1 = max(0, min(fh - 1, y1))
            y2 = max(0, min(fh, y2))
            if (x2 - x1) >= 20 and (y2 - y1) >= 20:
                frame = frame[y1:y2, x1:x2]

        if "7.5 IRE" in self.video_standard:
            # 7.5 IRE NTSC setup pedestal lift (maps [0..255] -> [16..255])
            frame = np.clip(frame.astype(np.float32) * (239.0 / 255.0) + 16.0, 0, 255).astype(np.uint8)

        if self.filter_invert_gray:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            inv = cv2.bitwise_not(gray)
            frame = cv2.cvtColor(inv, cv2.COLOR_GRAY2BGR)

        if self.brightness != 50 or self.contrast != 50:
            alpha = self.contrast / 50.0
            beta = (self.brightness - 50) * 2.55
            frame = np.clip(alpha * (frame.astype(np.float32) - 128.0) + 128.0 + beta, 0, 255).astype(np.uint8)

        if self.hue != 50 or self.saturation != 50:
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            if self.hue != 50:
                h_shift = int(round((self.hue - 50) * 1.8))
                hsv[:, :, 0] = ((hsv[:, :, 0].astype(np.int16) + h_shift) % 180).astype(np.uint8)
            if self.saturation != 50:
                s_scale = self.saturation / 50.0
                hsv[:, :, 1] = np.clip(hsv[:, :, 1].astype(np.float32) * s_scale, 0, 255).astype(np.uint8)
            frame = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)

        return frame

    def _on_new_camera_frame(self, frame: np.ndarray):
        self._latest_cv_frame = frame
        if self._is_recording and self._record_writer is not None:
            try:
                rec_frame = self._apply_frame_adjustments(frame)
                if rec_frame.shape[1] != self._record_w or rec_frame.shape[0] != self._record_h:
                    rec_frame = cv2.resize(rec_frame, (self._record_w, self._record_h))
                self._record_writer.write(rec_frame)
                self._frames_written += 1
            except Exception:
                pass

    def closeEvent(self, event):
        self.stop_camera()
        super().closeEvent(event)

    def start_camera(self):
        self._is_playing_file = False
        if not hasattr(self, '_cap_thread') or self._cap_thread is None or self._cap_thread.video_path is not None:
            if hasattr(self, '_cap_thread') and self._cap_thread and self._cap_thread.isRunning():
                self._cap_thread.stop()
                self._cap_thread.wait(1000)
            self._cap_thread = VideoCaptureThread(device_index=0, parent=self)
            self._cap_thread.set_format(self.target_width, self.target_height, self.target_fps)
            self._cap_thread.frame_ready.connect(self._on_new_camera_frame)
        if not self._cap_thread.isRunning():
            self._cap_thread.start()
        if hasattr(self, '_render_timer') and not self._render_timer.isActive():
            self._render_timer.start(33)

    def start_video_file(self, video_path: str):
        """Plays a recorded video file in the viewport without activating the camera hardware."""
        self.stop_camera()
        self._is_playing_file = True
        self._cap_thread = VideoCaptureThread(video_path=video_path, parent=self)
        self._cap_thread.frame_ready.connect(self._on_new_camera_frame)
        self._cap_thread.start()
        if hasattr(self, '_render_timer') and not self._render_timer.isActive():
            self._render_timer.start(33)

    def seek_video_frame(self, frame_idx: int):
        if hasattr(self, '_cap_thread') and self._cap_thread and self._is_playing_file:
            self._cap_thread.seek(frame_idx)

    def toggle_video_pause(self) -> bool:
        if hasattr(self, '_cap_thread') and self._cap_thread and self._is_playing_file:
            return self._cap_thread.toggle_pause()
        return False

    def is_video_paused(self) -> bool:
        if hasattr(self, '_cap_thread') and self._cap_thread and self._is_playing_file:
            return self._cap_thread.is_paused()
        return False

    def stop_camera(self):
        if hasattr(self, '_render_timer') and self._render_timer.isActive():
            self._render_timer.stop()
        if hasattr(self, '_flash_timer') and self._flash_timer.isActive():
            self._flash_timer.stop()
        if hasattr(self, '_cap_thread') and self._cap_thread:
            if self._cap_thread.isRunning():
                self._cap_thread.stop()
                self._cap_thread.wait(1000)
        self._is_playing_file = False
        CaptureDeviceManager.device_in_use = False
        self._latest_cv_frame = None
        if self._record_writer:
            try:
                self._record_writer.release()
            except Exception:
                pass
            self._record_writer = None
        self.update()

    def set_patient_info(self, info: dict):
        self._patient_info = info
        self.update()

    def set_video_standard(self, standard: str, fps: Optional[int] = None):
        self.video_standard = standard
        if fps is not None:
            self.target_fps = fps
            if hasattr(self, '_cap_thread') and self._cap_thread:
                self._cap_thread.set_format(self.target_width, self.target_height, self.target_fps)
        self.update()

    def set_resolution(self, width: int, height: int, fps: int):
        self.target_width = width
        self.target_height = height
        self.target_fps = fps
        if hasattr(self, '_cap_thread') and self._cap_thread:
            self._cap_thread.set_format(width, height, fps)
        self.update()

    def set_adjustments(self, brightness: int, contrast: int, hue: int, saturation: int):
        self.brightness = brightness
        self.contrast = contrast
        self.hue = hue
        self.saturation = saturation
        self.update()

    def set_filters(self, vessel_plus: bool, vision_x: bool, crop: bool, invert_gray: bool):
        self.filter_vessel_plus = vessel_plus
        self.filter_vision_x = vision_x
        self.filter_crop_onthefly = crop
        self.filter_invert_gray = invert_gray
        self.update()

    def trigger_capture_flash(self):
        """Flash effect disabled per clinical workflow requirement."""
        self._flash_opacity = 0.0
        if hasattr(self, '_flash_timer') and self._flash_timer.isActive():
            self._flash_timer.stop()

    def show_osd(self, text: str, duration_ms: int = 1500):
        """Displays temporary glowing HUD pill on the video screen."""
        self._osd_text = text
        self._osd_timer.start(duration_ms)
        self.update()

    def _clear_osd(self):
        self._osd_text = ""
        self.update()

    def _pos_to_normalized(self, pos: QPoint) -> QPointF:
        """Converts widget pixel position to normalized 0.0-1.0 coordinate inside video rect."""
        v_rect = self._get_active_video_rect()
        nx = (pos.x() - v_rect.x()) / max(1.0, float(v_rect.width()))
        ny = (pos.y() - v_rect.y()) / max(1.0, float(v_rect.height()))
        return QPointF(min(max(0.0, nx), 1.0), min(max(0.0, ny), 1.0))

    def _normalized_to_pos(self, pt: QPointF) -> QPoint:
        """Converts normalized 0.0-1.0 coordinate to widget pixel position."""
        v_rect = self._get_active_video_rect()
        px = int(v_rect.x() + pt.x() * v_rect.width())
        py = int(v_rect.y() + pt.y() * v_rect.height())
        return QPoint(px, py)

    def mousePressEvent(self, event):
        """Handles 2-point image frame selection, corner dragging, right-click reset, and middle click."""
        if event.button() == Qt.MiddleButton:
            self.scope_middle_click_signal.emit()
            event.accept()
            return

        if event.button() == Qt.RightButton:
            # Right click cancels active point selection or opens quick reset menu
            if self.is_setting_points:
                self.is_setting_points = False
                self.active_point_step = 0
                self.setCursor(Qt.ArrowCursor)
                self.show_osd("Point selection cancelled", 1500)
                self.update()
                event.accept()
                return

        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            norm_pt = self._pos_to_normalized(pos)

            if self.is_setting_points:
                if self.active_point_step == 1:
                    # Set Point 1 (Top-Left corner)
                    self.crop_p1 = norm_pt
                    self.active_point_step = 2
                    self.show_osd("Point 1 Set. Click Point 2 (Bottom-Right corner)", 3000)
                    self.update()
                    event.accept()
                    return
                elif self.active_point_step == 2:
                    # Set Point 2 (Bottom-Right corner)
                    self.crop_p2 = norm_pt
                    self.active_point_step = 0
                    self.is_setting_points = False
                    self.setCursor(Qt.ArrowCursor)
                    x1 = min(self.crop_p1.x(), self.crop_p2.x())
                    y1 = min(self.crop_p1.y(), self.crop_p2.y())
                    x2 = max(self.crop_p1.x(), self.crop_p2.x())
                    y2 = max(self.crop_p1.y(), self.crop_p2.y())
                    self.crop_p1 = QPointF(x1, y1)
                    self.crop_p2 = QPointF(x2, y2)
                    self.crop_points_changed.emit(x1, y1, x2, y2)
                    self.show_osd("Image Frame Selected & Saved", 2000)
                    self.update()
                    event.accept()
                    return

            # Check if user clicked near existing P1 or P2 to drag
            if self.crop_p1 and self.crop_p2 and not self.filter_crop_onthefly:
                p1_px = self._normalized_to_pos(self.crop_p1)
                p2_px = self._normalized_to_pos(self.crop_p2)
                d1 = (pos - p1_px).manhattanLength()
                d2 = (pos - p2_px).manhattanLength()
                if d1 <= 15:
                    self.dragging_point = 1
                    event.accept()
                    return
                elif d2 <= 15:
                    self.dragging_point = 2
                    event.accept()
                    return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        self.hover_pos = pos

        if self.is_setting_points:
            self.setCursor(Qt.CrossCursor)
            self.update()
            event.accept()
            return

        if self.dragging_point in (1, 2):
            norm_pt = self._pos_to_normalized(pos)
            if self.dragging_point == 1:
                self.crop_p1 = norm_pt
            else:
                self.crop_p2 = norm_pt
            self.update()
            event.accept()
            return

        # Cursor cue when hovering near handles
        if self.crop_p1 and self.crop_p2 and not self.filter_crop_onthefly:
            p1_px = self._normalized_to_pos(self.crop_p1)
            p2_px = self._normalized_to_pos(self.crop_p2)
            if (pos - p1_px).manhattanLength() <= 12 or (pos - p2_px).manhattanLength() <= 12:
                self.setCursor(Qt.SizeFDiagCursor)
            else:
                self.setCursor(Qt.ArrowCursor)

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.dragging_point is not None:
            self.dragging_point = None
            if self.crop_p1 and self.crop_p2:
                x1 = min(self.crop_p1.x(), self.crop_p2.x())
                y1 = min(self.crop_p1.y(), self.crop_p2.y())
                x2 = max(self.crop_p1.x(), self.crop_p2.x())
                y2 = max(self.crop_p1.y(), self.crop_p2.y())
                self.crop_p1 = QPointF(x1, y1)
                self.crop_p2 = QPointF(x2, y2)
                self.crop_points_changed.emit(x1, y1, x2, y2)
            self.setCursor(Qt.ArrowCursor)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _decay_flash(self):
        self._flash_opacity -= 0.14
        if self._flash_opacity <= 0.0:
            self._flash_opacity = 0.0
            self._flash_timer.stop()
        self.update()

    def _on_tick(self):
        self._sim_tick += 1
        if self._is_recording and self._record_writer is not None and self._latest_cv_frame is None:
            try:
                qimg = self.grab_current_frame()
                if not qimg.isNull():
                    if qimg.format() not in (QImage.Format_RGB32, QImage.Format_ARGB32):
                        qimg = qimg.convertToFormat(QImage.Format_RGB32)
                    arr = np.frombuffer(qimg.bits(), dtype=np.uint8).reshape((qimg.height(), qimg.width(), 4))
                    bgr_frame = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
                    if bgr_frame.shape[1] != self._record_w or bgr_frame.shape[0] != self._record_h:
                        bgr_frame = cv2.resize(bgr_frame, (self._record_w, self._record_h))
                    self._record_writer.write(bgr_frame)
                    self._frames_written += 1
            except Exception:
                pass
        self.update()

    def start_recording(self, output_path: str):
        self._record_path = output_path
        self._frames_written = 0

        # Match camera dimensions if available, or default to 1280x720 HD
        if self._latest_cv_frame is not None:
            h, w = self._latest_cv_frame.shape[:2]
        else:
            w, h = 1280, 720
        self._record_w = w
        self._record_h = h

        # Universally supported MJPG for .avi on Windows, or mp4v for .mp4
        if output_path.lower().endswith(".mp4"):
            fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        else:
            fourcc = cv2.VideoWriter_fourcc(*'MJPG')

        self._record_writer = cv2.VideoWriter(output_path, fourcc, 30.0, (w, h))
        self._is_recording = True

    def stop_recording(self) -> Optional[str]:
        self._is_recording = False
        if self._record_writer:
            if getattr(self, '_frames_written', 0) == 0:
                try:
                    qimg = self.grab_current_frame()
                    if not qimg.isNull():
                        if qimg.format() not in (QImage.Format_RGB32, QImage.Format_ARGB32):
                            qimg = qimg.convertToFormat(QImage.Format_RGB32)
                        arr = np.frombuffer(qimg.bits(), dtype=np.uint8).reshape((qimg.height(), qimg.width(), 4))
                        bgr_frame = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
                        if bgr_frame.shape[1] != self._record_w or bgr_frame.shape[0] != self._record_h:
                            bgr_frame = cv2.resize(bgr_frame, (self._record_w, self._record_h))
                        for _ in range(15):
                            self._record_writer.write(bgr_frame)
                except Exception:
                    pass
            try:
                self._record_writer.release()
            except Exception:
                pass
            self._record_writer = None
        return self._record_path

    def is_hardware_signal_active(self) -> bool:
        return self._latest_cv_frame is not None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        w = self.width()
        h = self.height()

        # 1. Base Black Video Screen
        painter.fillRect(0, 0, w, h, QColor("#000000"))

        has_active_signal = self.is_hardware_signal_active()

        # 2. Render Live Feed or Standby HUD
        if has_active_signal and self._latest_cv_frame is not None:
            frame = self._apply_frame_adjustments(self._latest_cv_frame)
            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

            fh, fw, ch = rgb_frame.shape
            bytes_per_line = ch * fw
            qimg = QImage(rgb_frame.data, fw, fh, bytes_per_line, QImage.Format_RGB888)
            pix = QPixmap.fromImage(qimg)
            scaled = pix.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            ox = (w - scaled.width()) // 2
            oy = (h - scaled.height()) // 2
            painter.drawPixmap(ox, oy, scaled)
        else:
            # Standby mode when no camera frame is received - Clean medical HUD, never dummy images
            painter.setFont(QFont("Segoe UI", 13, QFont.DemiBold))
            painter.setPen(QColor("#64748B"))
            painter.drawText(QRect(0, h // 2 - 25, w, 30), Qt.AlignCenter, "STANDBY • NO VIDEO SIGNAL")
            painter.setFont(QFont("Segoe UI", 9))
            painter.setPen(QColor("#475569"))
            painter.drawText(QRect(0, h // 2 + 10, w, 20), Qt.AlignCenter, "DirectShow USB2 Capture Device Ready")

        # 3. Filters
        if self.filter_vessel_plus:
            painter.fillRect(0, 0, w, h, QColor(0, 200, 140, 55))

        if self.filter_vision_x:
            painter.fillRect(0, 0, w, h, QColor(20, 170, 245, 45))

        # 4. Interactive 2-Point Frame Selection Overlay & Corner Markers
        v_rect = self._get_active_video_rect()

        if self.is_setting_points:
            # Active point picking overlay
            painter.save()
            painter.setFont(QFont("Segoe UI", 10, QFont.Bold))
            if self.active_point_step == 1:
                # Instruction HUD
                painter.setPen(QColor("#00FF66"))
                painter.drawText(v_rect.x() + 20, v_rect.y() + 40, "👉 CLICK 1: Set Top-Left Corner (Point 1)")
                if self.hover_pos:
                    # Crosshairs following cursor
                    painter.setPen(QPen(QColor(0, 255, 102, 160), 1, Qt.DashLine))
                    painter.drawLine(v_rect.x(), self.hover_pos.y(), v_rect.right(), self.hover_pos.y())
                    painter.drawLine(self.hover_pos.x(), v_rect.y(), self.hover_pos.x(), v_rect.bottom())
            elif self.active_point_step == 2 and self.crop_p1:
                p1_px = self._normalized_to_pos(self.crop_p1)
                # Draw P1 marker
                painter.fillRect(p1_px.x() - 4, p1_px.y() - 4, 8, 8, QColor("#00FF66"))
                painter.setPen(QColor("#00FF66"))
                painter.drawText(p1_px.x() + 8, p1_px.y() - 6, "P1 (Top-Left)")
                painter.drawText(v_rect.x() + 20, v_rect.y() + 40, "👉 CLICK 2: Set Bottom-Right Corner (Point 2)")

                # Rubber-band rectangle to current mouse hover
                if self.hover_pos:
                    hx, hy = self.hover_pos.x(), self.hover_pos.y()
                    rx = min(p1_px.x(), hx)
                    ry = min(p1_px.y(), hy)
                    rw = abs(hx - p1_px.x())
                    rh = abs(hy - p1_px.y())
                    painter.setPen(QPen(QColor(0, 255, 102, 220), 1.5, Qt.DashLine))
                    painter.setBrush(QBrush(QColor(0, 255, 102, 25)))
                    painter.drawRect(rx, ry, rw, rh)
            painter.restore()
        elif not self.filter_crop_onthefly and self.crop_p1 is not None and self.crop_p2 is not None:
            # When cropping is not actively zooming, show the calibrated 2 green point markers & frame
            p1_px = self._normalized_to_pos(self.crop_p1)
            p2_px = self._normalized_to_pos(self.crop_p2)
            
            rx = min(p1_px.x(), p2_px.x())
            ry = min(p1_px.y(), p2_px.y())
            rw = abs(p2_px.x() - p1_px.x())
            rh = abs(p2_px.y() - p1_px.y())

            # Draw medical green markers (Screenshot 003705.png authentic corner markers)
            painter.fillRect(p1_px.x() - 3, p1_px.y() - 3, 6, 6, QColor("#00FF66"))
            painter.fillRect(p2_px.x() - 3, p2_px.y() - 3, 6, 6, QColor("#00FF66"))

            # Clean subtle frame outline so user clearly sees the defined image frame
            painter.save()
            painter.setPen(QPen(QColor(0, 255, 102, 140), 1, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rx, ry, rw, rh)
            painter.restore()

        # 5. Top Left & Top Right Live HUD
        # Top-left HUD: Patient ID, Name, Date, Time
        painter.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
        painter.setPen(QColor("#E2E8F0"))
        curr_time = QTime.currentTime().toString("HH:mm:ss")
        curr_date = datetime.date.today().strftime("%d-%b-%Y")
        patient_id = self._patient_info.get('auto_id', '9')
        if str(patient_id).startswith("0000000"):
            patient_id = str(patient_id).replace("0000000", "")
        patient_name = self._patient_info.get('name', 'Nayem Islam')
        patient_str = f"ID: {patient_id}  |  {patient_name}  |  {curr_date} {curr_time}"
        painter.drawText(16, 24, patient_str)

        # Top-right HUD: Video status
        if self._is_recording:
            if (self._sim_tick // 15) % 2 == 0:
                painter.setPen(QColor("#EF4444"))
                painter.setBrush(QBrush(QColor("#EF4444")))
                painter.drawEllipse(w - 110, 14, 10, 10)
                painter.drawText(w - 95, 24, "REC ● LIVE")
        else:
            painter.setPen(QColor("#38BDF8"))
            if self._is_playing_file and self.is_hardware_signal_active():
                status_text = "VIDEO PLAYBACK"
            elif self.is_hardware_signal_active():
                status_text = "USB2 LIVE 60 FPS"
            else:
                status_text = "DIRECTSHOW STANDBY"
            painter.drawText(w - 150, 24, status_text)

        # 7. Shutter Flash Effect on Capture
        if self._flash_opacity > 0.0:
            alpha = int(self._flash_opacity * 255)
            painter.fillRect(0, 0, w, h, QColor(255, 255, 255, alpha))

        # 8. On-Screen Display (OSD) Toast Badge (Phase 2)
        if self._osd_text:
            painter.save()
            osd_font = QFont("Segoe UI", 12, QFont.Bold)
            painter.setFont(osd_font)
            metrics = painter.fontMetrics()
            text_w = metrics.horizontalAdvance(self._osd_text) + 38
            text_h = 36
            osd_rect = QRect((w - text_w) // 2, 22, text_w, text_h)

            # Capsule background
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(15, 23, 42, 225))
            painter.drawRoundedRect(osd_rect, 18, 18)

            # Emerald accent border
            painter.setPen(QPen(QColor("#10B981"), 1.8))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(osd_rect, 18, 18)

            # Glowing green dot
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#10B981"))
            painter.drawEllipse(osd_rect.x() + 14, osd_rect.y() + (text_h - 10) // 2, 10, 10)

            # Badge text
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(QRect(osd_rect.x() + 30, osd_rect.y(), text_w - 36, text_h), Qt.AlignVCenter | Qt.AlignLeft, self._osd_text)
            painter.restore()

    def grab_current_frame(self) -> QImage:
        """Captures the current viewport display as a clean, high-resolution QImage."""
        if self._latest_cv_frame is not None:
            frame = self._apply_frame_adjustments(self._latest_cv_frame)
            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            fh, fw, ch = rgb_frame.shape
            bytes_per_line = ch * fw
            qimg = QImage(rgb_frame.data, fw, fh, bytes_per_line, QImage.Format_RGB888)
            return qimg.copy()

        old_flash = self._flash_opacity
        self._flash_opacity = 0.0
        pix = self.grab()
        self._flash_opacity = old_flash
        return pix.toImage()


class CaptureWindow(QDialog):
    """
    Endocare 2.42 Live Capture Workstation.
    Clinical High-Definition Live Capture, Image Management, and Reporting Workstation.
    """
    def __init__(self, patient_data: Optional[Dict[str, Any]] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Endocare 2.42 • Live Capture Workstation")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        
        # State for dragging & window geometry restoration
        self._drag_pos = QPoint()
        self._is_dragging = False
        self._normal_geometry = None
        
        # Load patient
        self.db = DatabaseService.get_instance()
        self.patient_data = patient_data or self._get_fallback_patient()
        
        self._assets_dir = get_asset_path()
        self._captures_dir = get_captures_dir()
        
        self.captured_images: List[Dict[str, Any]] = []
        self._selected_card_widget = None
        self._manual_video_closed = False
        self._prev_still_gray = None
        self._still_since = None
        self._captured_for_current_still = False
        self._auto_capture_timer = QTimer(self)
        self._auto_capture_timer.timeout.connect(self._handle_auto_capture)

        self._apply_screen_geometry()
        self._init_ui()
        self._setup_shortcuts()
        self._load_patient_thumbnails()
        self._load_patient_report()

        # Connect Bronchoscope Remote Trigger (Middle Mouse Click Pulse)
        self._init_bronchoscope_trigger()

        # If window was already shown during _apply_screen_geometry(), ensure camera starts now
        if self.isVisible() and hasattr(self, 'viewport') and not self._manual_video_closed:
            self.viewport.start_camera()

    def _get_fallback_patient(self) -> Dict[str, Any]:
        """Returns the canonical patient from reference screenshot (Nayem Islam, ID 9)."""
        patients = self.db.get_patients(limit=15)
        for p in patients:
            if "nayem" in p.get("name", "").lower():
                return p
        return {
            "auto_id": "9",
            "name": "Nayem Islam",
            "mrn": "ENDO-0042",
            "age": 24,
            "sex": "Male",
            "proc": "UPPER GI ENDOSCOPY",
            "doctor": "Dr. Sarah Jenkins"
        }

    def _apply_screen_geometry(self):
        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        if avail:
            # Set comfortable floating movable dialog dimensions (~88% of screen)
            w = min(1500, int(avail.width() * 0.90))
            h = min(920, int(avail.height() * 0.90))
            x = avail.x() + (avail.width() - w) // 2
            y = avail.y() + (avail.height() - h) // 2
            self.setGeometry(x, y, w, h)
            self._normal_geometry = QRect(x, y, w, h)
        else:
            self.resize(1366, 768)

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, '_initial_show_done', False):
            self._initial_show_done = True
            if hasattr(self, '_normal_geometry') and self._normal_geometry:
                self.setGeometry(self._normal_geometry)
            if hasattr(self, 'btn_win_max'):
                self.btn_win_max.setText("🗖")
                self.btn_win_max.setToolTip("Full Screen")
        if hasattr(self, 'viewport') and not getattr(self, '_manual_video_closed', False) and not getattr(self.viewport, '_is_playing_file', False):
            self.viewport.start_camera()

    def _cleanup_camera_and_triggers(self):
        try:
            if hasattr(self, '_report_autosave_timer') and self._report_autosave_timer.isActive():
                self._report_autosave_timer.stop()
            self._save_live_report()
            if hasattr(self, '_auto_capture_timer') and self._auto_capture_timer.isActive():
                self._auto_capture_timer.stop()
            if hasattr(self, '_scope_poll_timer'):
                self._scope_poll_timer.stop()
            app_inst = QApplication.instance()
            if app_inst and hasattr(self, '_scope_event_filter'):
                app_inst.removeEventFilter(self._scope_event_filter)
            if hasattr(self, 'viewport'):
                if getattr(self.viewport, '_is_recording', False):
                    self._finalize_recording(open_explorer=False)
                self.viewport.stop_camera()
            CaptureDeviceManager.device_in_use = False
        except Exception:
            CaptureDeviceManager.device_in_use = False

    def closeEvent(self, event):
        self._cleanup_camera_and_triggers()
        super().closeEvent(event)

    def reject(self):
        self._cleanup_camera_and_triggers()
        super().reject()

    def done(self, result):
        self._cleanup_camera_and_triggers()
        super().done(result)

    def changeEvent(self, event):
        """Keep Full Screen / Restore button icon and tooltip synchronized with window state."""
        if event.type() == QEvent.WindowStateChange:
            if hasattr(self, 'btn_win_max'):
                if self.isFullScreen():
                    self.btn_win_max.setText("🗗")
                    self.btn_win_max.setToolTip("Restore Down")
                else:
                    self.btn_win_max.setText("🗖")
                    self.btn_win_max.setToolTip("Full Screen")
        super().changeEvent(event)

    def mousePressEvent(self, event):
        """Enable dragging the frameless window when in restored/normal mode."""
        if not self.isFullScreen() and event.button() == Qt.LeftButton:
            pos_y = event.position().y()
            # Allow dragging from custom title bar (or top 38px of dialog)
            if hasattr(self, 'title_bar') and pos_y <= (self.title_bar.height() + 4):
                self._is_dragging = True
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """Move the window while dragging title bar."""
        if self._is_dragging and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._is_dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        """Double clicking title bar toggles between Full Screen and Restored."""
        if hasattr(self, 'title_bar') and event.position().y() <= self.title_bar.height():
            if event.button() == Qt.LeftButton:
                self._toggle_fullscreen()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def _setup_shortcuts(self):
        QShortcut(QKeySequence(Qt.Key_Space), self, self._handle_capture_image)
        QShortcut(QKeySequence(Qt.Key_Return), self, self._handle_capture_image)
        QShortcut(QKeySequence(Qt.Key_F2), self, self._handle_capture_image)
        QShortcut(QKeySequence(Qt.Key_F11), self, self._toggle_fullscreen)
        QShortcut(QKeySequence(Qt.Key_F9), self, self._toggle_vessel_plus)
        QShortcut(QKeySequence(Qt.Key_F8), self, self._toggle_vision_x)

    def _init_ui(self):
        self.setObjectName("endocareCaptureRoot")
        check_icon_path = os.path.abspath(os.path.join(self._assets_dir, "checkbox_check.png")).replace("\\", "/")
        self.setStyleSheet(f"""
            QDialog#endocareCaptureRoot {{
                background-color: #262626;
                color: #FFFFFF;
                font-family: 'Segoe UI', Arial, sans-serif;
            }}
            QLabel {{
                color: #FFFFFF;
            }}
            QMessageBox {{
                background-color: #FFFFFF;
                color: #0F172A;
            }}
            QMessageBox QLabel {{
                color: #0F172A;
                font-size: 13px;
            }}
            QMessageBox QPushButton {{
                background-color: #F1F5F9;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 4px;
                padding: 5px 14px;
                min-width: 68px;
                font-weight: 600;
            }}
            QMessageBox QPushButton:hover {{
                background-color: #E2E8F0;
            }}
            QCheckBox {{
                color: #FFFFFF;
                font-size: 11px;
                font-weight: bold;
                spacing: 6px;
            }}
            QCheckBox::indicator {{
                width: 14px;
                height: 14px;
                border: 1px solid #000000;
                background: #FFFFFF;
                border-radius: 2px;
            }}
            QCheckBox::indicator:hover {{
                border: 1px solid #38BDF8;
            }}
            QCheckBox::indicator:checked {{
                background: #FFFFFF;
                border: 1px solid #000000;
                image: url("{check_icon_path}");
            }}
            QComboBox {{
                background: #FFFFFF;
                color: #000000;
                border: 1px solid #71717A;
                font-size: 11px;
                font-weight: bold;
                padding: 1px 3px;
            }}
            QComboBox QAbstractItemView {{
                background: #FFFFFF;
                color: #000000;
                selection-background-color: #0284C7;
                selection-color: #FFFFFF;
            }}
        """)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 2)
        main_layout.setSpacing(2)

        # 0. SLEEK CUSTOM TITLE BAR (Minimize, Full Screen/Restore, Close)
        self._build_title_bar(main_layout)

        # Clinical Workspace Body Container with side padding
        body_widget = QWidget()
        body_layout = QVBoxLayout(body_widget)
        body_layout.setContentsMargins(4, 0, 4, 0)
        body_layout.setSpacing(2)

        # 1. TOP CONTROL BAR
        self._build_top_control_bar(body_layout)

        # 2. PATIENT CONTEXT SUB-BAR
        self._build_patient_subbar(body_layout)

        # 3. CENTER SPLITTER (Tray | Live Viewport | Live Reporting)
        self._build_workspace_center(body_layout)

        # 4. BOTTOM VIDEO & COLOR ADJUSTMENT BAR
        self._build_bottom_adjustment_bar(body_layout)

        main_layout.addWidget(body_widget, 1)
        self._sync_filters()

    def _build_title_bar(self, parent_layout: QVBoxLayout):
        """
        Sleek clinical title bar containing window title, live patient status,
        and window controls: Minimize (—), Full Screen/Restore (🗖/🗗), Close (✕).
        Allows dragging anywhere on the title bar to move the dialog.
        """
        self.title_bar = QFrame()
        self.title_bar.setObjectName("captureTitleBar")
        self.title_bar.setFixedHeight(34)

        # Connect mouse events directly on title_bar to allow seamless dragging
        def _title_mouse_press(e):
            if not self.isFullScreen() and e.button() == Qt.LeftButton:
                self._is_dragging = True
                self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
                e.accept()
        def _title_mouse_move(e):
            if self._is_dragging and (e.buttons() & Qt.LeftButton):
                self.move(e.globalPosition().toPoint() - self._drag_pos)
                e.accept()
        def _title_mouse_release(e):
            self._is_dragging = False
            e.accept()
        def _title_mouse_double_click(e):
            if e.button() == Qt.LeftButton:
                self._toggle_fullscreen()
                e.accept()

        self.title_bar.mousePressEvent = _title_mouse_press
        self.title_bar.mouseMoveEvent = _title_mouse_move
        self.title_bar.mouseReleaseEvent = _title_mouse_release
        self.title_bar.mouseDoubleClickEvent = _title_mouse_double_click

        self.title_bar.setStyleSheet("""
            QFrame#captureTitleBar {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #25282C, stop:1 #16181B);
                border-bottom: 1px solid #33383F;
            }
            QLabel {
                color: #CBD5E1;
            }
            QPushButton[class="winCtrlBtn"] {
                background: transparent;
                color: #CBD5E1;
                border: none;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 13px;
                font-weight: 600;
                padding: 0px;
            }
            QPushButton[class="winCtrlBtn"]:hover {
                background-color: rgba(255, 255, 255, 0.15);
                color: #FFFFFF;
            }
            QPushButton[class="winCtrlBtn"]:pressed {
                background-color: rgba(255, 255, 255, 0.25);
            }
            QPushButton#winCtrlClose {
                background: transparent;
                color: #CBD5E1;
                border: none;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 13px;
                font-weight: bold;
                padding: 0px;
            }
            QPushButton#winCtrlClose:hover {
                background-color: #E81123;
                color: #FFFFFF;
            }
            QPushButton#winCtrlClose:pressed {
                background-color: #C42B1C;
                color: #FFFFFF;
            }
        """)

        title_lay = QHBoxLayout(self.title_bar)
        title_lay.setContentsMargins(10, 0, 0, 0)
        title_lay.setSpacing(8)

        # Brand Logo / Icon
        logo_icon = QLabel()
        logo_path = os.path.join(self._assets_dir, "logo.png")
        if os.path.exists(logo_path):
            pix = QPixmap(logo_path).scaled(18, 18, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            logo_icon.setPixmap(pix)
        title_lay.addWidget(logo_icon)

        # App & Window Title
        lbl_title = QLabel("Endocare 2.42  •  Live Capture Workstation")
        lbl_title.setStyleSheet("color: #F1F5F9; font-size: 12px; font-weight: 700; letter-spacing: 0.5px;")
        title_lay.addWidget(lbl_title)

        # Patient Info Tag
        pat_name = self.patient_data.get("name", "Nayem Islam")
        pat_id = str(self.patient_data.get("auto_id", "9")).replace("0000000", "")
        self.lbl_title_status = QLabel(f"● LIVE  [{pat_id}] {pat_name}")
        self.lbl_title_status.setStyleSheet(
            "color: #10B981; font-size: 11px; font-weight: 600; padding: 2px 8px; "
            "background: rgba(16, 185, 129, 0.12); border-radius: 4px; border: 1px solid rgba(16, 185, 129, 0.3);"
        )
        title_lay.addWidget(self.lbl_title_status)

        # Stretch to fill the middle draggable space
        title_lay.addStretch()

        # Window Controls: Minimize (—), Full Screen/Restore (🗖/🗗), Close (✕)
        ctrl_box = QHBoxLayout()
        ctrl_box.setSpacing(0)
        ctrl_box.setContentsMargins(0, 0, 0, 0)

        # 1. Minimize (—)
        self.btn_win_min = QPushButton("—")
        self.btn_win_min.setProperty("class", "winCtrlBtn")
        self.btn_win_min.setFixedSize(46, 33)
        self.btn_win_min.setToolTip("Minimize")
        self.btn_win_min.setCursor(Qt.PointingHandCursor)
        self.btn_win_min.clicked.connect(self.showMinimized)
        ctrl_box.addWidget(self.btn_win_min)

        # 2. Full Screen / Restore (🗖 / 🗗)
        is_fs = self.isFullScreen()
        self.btn_win_max = QPushButton("🗗" if is_fs else "🗖")
        self.btn_win_max.setProperty("class", "winCtrlBtn")
        self.btn_win_max.setFixedSize(46, 33)
        self.btn_win_max.setToolTip("Restore Down" if is_fs else "Full Screen")
        self.btn_win_max.setCursor(Qt.PointingHandCursor)
        self.btn_win_max.clicked.connect(self._toggle_fullscreen)
        ctrl_box.addWidget(self.btn_win_max)

        # 3. Close (✕)
        self.btn_win_close = QPushButton("✕")
        self.btn_win_close.setObjectName("winCtrlClose")
        self.btn_win_close.setFixedSize(48, 33)
        self.btn_win_close.setToolTip("Close (✕)")
        self.btn_win_close.setCursor(Qt.PointingHandCursor)
        self.btn_win_close.clicked.connect(self.close)
        ctrl_box.addWidget(self.btn_win_close)

        title_lay.addLayout(ctrl_box)
        parent_layout.addWidget(self.title_bar)

    def _build_top_control_bar(self, parent_layout: QVBoxLayout):
        top_bar = QFrame()
        top_bar.setObjectName("topControlBar")
        top_bar.setFixedHeight(66)
        top_bar.setStyleSheet("""
            QFrame#topControlBar {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #4E4E4E, stop:0.06 #323232, stop:0.5 #202020, stop:0.95 #121212, stop:1 #080808);
                border-top: 1px solid #707070;
                border-bottom: 1px solid #141414;
                border-left: 1px solid #404040;
                border-right: 1px solid #404040;
            }
        """)
        top_lay = QHBoxLayout(top_bar)
        top_lay.setContentsMargins(8, 4, 8, 4)
        top_lay.setSpacing(10)

        # === Group A: 3 Checkboxes & 2-Point Frame Selection ===
        chk_box = QVBoxLayout()
        chk_box.setSpacing(2)
        chk_box.setAlignment(Qt.AlignVCenter)

        crop_row = QHBoxLayout()
        crop_row.setSpacing(4)
        self.chk_crop = QCheckBox("OnTheFly Image Cropping")
        self.chk_crop.setChecked(False)
        self.chk_crop.toggled.connect(self._sync_filters)
        crop_row.addWidget(self.chk_crop)

        self.btn_set_frame = QPushButton("Select 2 Points")
        self.btn_set_frame.setToolTip("Click to select Top-Left Point 1 and Bottom-Right Point 2 to set image frame")
        self.btn_set_frame.setCursor(Qt.PointingHandCursor)
        self.btn_set_frame.setFixedHeight(18)
        self.btn_set_frame.setStyleSheet("""
            QPushButton {
                background: #1E293B;
                color: #00FF66;
                font-size: 10px;
                font-weight: 700;
                border: 1px solid #10B981;
                border-radius: 3px;
                padding: 1px 6px;
            }
            QPushButton:hover {
                background: #10B981;
                color: #000000;
            }
        """)
        self.btn_set_frame.clicked.connect(self._start_frame_selection)
        crop_row.addWidget(self.btn_set_frame)

        self.btn_reset_frame = QPushButton("↺")
        self.btn_reset_frame.setToolTip("Reset image frame to default")
        self.btn_reset_frame.setCursor(Qt.PointingHandCursor)
        self.btn_reset_frame.setFixedSize(18, 18)
        self.btn_reset_frame.setStyleSheet("""
            QPushButton {
                background: #1E293B;
                color: #CBD5E1;
                font-size: 11px;
                font-weight: bold;
                border: 1px solid #475569;
                border-radius: 3px;
            }
            QPushButton:hover {
                background: #334155;
                color: #FFFFFF;
            }
        """)
        self.btn_reset_frame.clicked.connect(self._reset_frame_selection)
        crop_row.addWidget(self.btn_reset_frame)

        chk_box.addLayout(crop_row)

        self.chk_invert = QCheckBox("GrayScale-Pixels Inverter")
        self.chk_invert.setChecked(False)
        self.chk_invert.toggled.connect(self._sync_filters)

        self.chk_auto_capture = QCheckBox("Automatic Image Capture")
        self.chk_auto_capture.setChecked(False)
        self.chk_auto_capture.toggled.connect(self._toggle_auto_capture)

        chk_box.addWidget(self.chk_invert)
        chk_box.addWidget(self.chk_auto_capture)
        top_lay.addLayout(chk_box)

        top_lay.addWidget(self._create_etched_sep())

        # === Group B: Mode Buttons (F9) Vessel + & (F8) Vision X ===
        vessel_box = QVBoxLayout()
        vessel_box.setSpacing(3)
        vessel_box.setAlignment(Qt.AlignVCenter)

        btn_style = """
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #000000;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid #333333;
                border-radius: 3px;
                padding: 3px 8px;
            }
            QPushButton:hover {
                background: #FFFFFF;
            }
            QPushButton:pressed, QPushButton:checked {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #C5D8E8, stop:1 #9BBFD8);
                border: 1px solid #0369A1;
            }
        """

        self.btn_vessel = QPushButton("(F9) Vessel +")
        self.btn_vessel.setCheckable(True)
        self.btn_vessel.setFixedSize(94, 25)
        self.btn_vessel.setStyleSheet(btn_style)
        self.btn_vessel.setCursor(Qt.PointingHandCursor)
        self.btn_vessel.clicked.connect(self._toggle_vessel_plus)

        self.btn_vision = QPushButton("(F8) Vision X")
        self.btn_vision.setCheckable(True)
        self.btn_vision.setFixedSize(94, 25)
        self.btn_vision.setStyleSheet(btn_style)
        self.btn_vision.setCursor(Qt.PointingHandCursor)
        self.btn_vision.clicked.connect(self._toggle_vision_x)

        vessel_box.addWidget(self.btn_vessel)
        vessel_box.addWidget(self.btn_vision)
        top_lay.addLayout(vessel_box)

        top_lay.addWidget(self._create_etched_sep())

        # === Group C: Video Operations & Card Status ===
        vid_col = QVBoxLayout()
        vid_col.setSpacing(2)
        vid_col.setAlignment(Qt.AlignVCenter)

        vid_row = QHBoxLayout()
        vid_row.setSpacing(4)

        # Open Video (White button, Bold Green Text)
        self.btn_open_vid = QPushButton("Open Video")
        self.btn_open_vid.setFixedSize(84, 26)
        self.btn_open_vid.setCursor(Qt.PointingHandCursor)
        self.btn_open_vid.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #008000;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid #333333;
                border-radius: 3px;
            }
            QPushButton:hover {
                background: #FFFFFF;
            }
        """)
        self.btn_open_vid.clicked.connect(self._handle_open_video)
        vid_row.addWidget(self.btn_open_vid)

        # Close Video (Light Grey Button, Disabled Text)
        self.btn_close_vid = QPushButton("Close Video")
        self.btn_close_vid.setFixedSize(82, 26)
        self.btn_close_vid.setCursor(Qt.PointingHandCursor)
        self.btn_close_vid.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F0F0F0, stop:1 #D8D8D8);
                color: #8C8C8C;
                font-size: 11px;
                font-weight: 700;
                border: 1px solid #444444;
                border-radius: 3px;
            }
            QPushButton:hover {
                color: #555555;
            }
        """)
        self.btn_close_vid.clicked.connect(self._handle_close_video)
        vid_row.addWidget(self.btn_close_vid)

        # Record Video with 3D Red Sphere Icon & Bold Red Text
        self.btn_rec_vid = QPushButton(" Record Video")
        self.btn_rec_vid.setIcon(self._create_red_sphere_icon())
        self.btn_rec_vid.setIconSize(QSize(14, 14))
        self.btn_rec_vid.setFixedSize(112, 26)
        self.btn_rec_vid.setCursor(Qt.PointingHandCursor)
        self.btn_rec_vid.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #CC0000;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid #333333;
                border-radius: 3px;
            }
            QPushButton:hover {
                background: #FFF0F0;
            }
        """)
        self.btn_rec_vid.clicked.connect(self._toggle_recording)
        vid_row.addWidget(self.btn_rec_vid)

        vid_col.addLayout(vid_row)

        primary_card = CaptureDeviceManager.get_primary_usb_card()
        card_name = (primary_card or {}).get("name", "No Capture Card")
        self.lbl_card_status = QLabel(f"Capture Card: {card_name}")
        self.lbl_card_status.setAlignment(Qt.AlignCenter)
        self.lbl_card_status.setStyleSheet("color: #FFFFFF; font-size: 11px; font-weight: 700; margin-top: 1px;")
        vid_col.addWidget(self.lbl_card_status)
        top_lay.addLayout(vid_col)

        top_lay.addWidget(self._create_etched_sep())

        # === Group D: GIANT [Capture Image] BUTTON ===
        self.btn_capture = QPushButton("Capture\nImage")
        self.btn_capture.setFixedSize(88, 52)
        self.btn_capture.setCursor(Qt.PointingHandCursor)
        self.btn_capture.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:0.5 #E8E8E8, stop:1 #D0D0D0);
                color: #002060;
                font-size: 14px;
                font-weight: 900;
                border: 1.5px solid #222222;
                border-radius: 3px;
                line-height: 1.1;
            }
            QPushButton:hover {
                background: #FFFFFF;
                color: #003399;
                border-color: #000000;
            }
            QPushButton:pressed {
                background: #B8D0E8;
            }
        """)
        self.btn_capture.clicked.connect(self._handle_capture_image)
        top_lay.addWidget(self.btn_capture)

        top_lay.addWidget(self._create_etched_sep())

        # === Group E: Workflow Navigation Buttons (Write Report, Archive, New Patient) ===
        nav_lay = QHBoxLayout()
        nav_lay.setSpacing(6)

        sub_btn_style = """
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #000000;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid #333333;
                border-radius: 3px;
                text-align: center;
            }
            QPushButton:hover {
                background: #FFFFFF;
            }
            QPushButton:pressed {
                background: #C8C8C8;
            }
        """

        self.btn_write_report = QPushButton("Write\nReport")
        self.btn_write_report.setFixedSize(62, 50)
        self.btn_write_report.setStyleSheet(sub_btn_style)
        self.btn_write_report.setCursor(Qt.PointingHandCursor)
        self.btn_write_report.clicked.connect(self._open_write_report)
        nav_lay.addWidget(self.btn_write_report)

        self.btn_archive = QPushButton("Patients\nArchive")
        self.btn_archive.setFixedSize(68, 50)
        self.btn_archive.setStyleSheet(sub_btn_style)
        self.btn_archive.setCursor(Qt.PointingHandCursor)
        self.btn_archive.clicked.connect(self._open_archive)
        nav_lay.addWidget(self.btn_archive)

        self.btn_new_pat = QPushButton("New\nPatient")
        self.btn_new_pat.setFixedSize(62, 50)
        self.btn_new_pat.setStyleSheet(sub_btn_style)
        self.btn_new_pat.setCursor(Qt.PointingHandCursor)
        self.btn_new_pat.clicked.connect(self._open_new_patient)
        nav_lay.addWidget(self.btn_new_pat)

        top_lay.addLayout(nav_lay)

        top_lay.addStretch()

        # === Group F: Circular 3D Metallic HOME Button ===
        btn_home = HomeButton(self)
        btn_home.clicked.connect(self.close)
        top_lay.addWidget(btn_home)

        parent_layout.addWidget(top_bar)

    def _create_red_sphere_icon(self) -> QIcon:
        """Generates a 3D red sphere icon for Record button."""
        pix = QPixmap(16, 16)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)
        grad = QRadialGradient(5, 5, 7)
        grad.setColorAt(0.0, QColor("#FF6666"))
        grad.setColorAt(0.4, QColor("#EE0000"))
        grad.setColorAt(1.0, QColor("#880000"))
        painter.setBrush(QBrush(grad))
        painter.setPen(QPen(QColor("#550000"), 1))
        painter.drawEllipse(1, 1, 13, 13)
        painter.end()
        return QIcon(pix)

    def _build_patient_subbar(self, parent_layout: QVBoxLayout):
        subbar = QFrame()
        subbar.setFixedHeight(44)
        subbar.setStyleSheet("background: #2B2B2B; border: none; margin: 0px 2px;")
        sub_lay = QHBoxLayout(subbar)
        sub_lay.setContentsMargins(4, 2, 4, 2)
        sub_lay.setSpacing(10)

        # 1. Patient Auto ID Box (Matching large silver "9" box in screenshot)
        auto_id_val = str(self.patient_data.get("auto_id", "9"))
        if auto_id_val.startswith("0000000"):
            auto_id_val = auto_id_val.replace("0000000", "")
        self.lbl_id_badge = QLabel(auto_id_val or "9")
        self.lbl_id_badge.setFixedSize(48, 38)
        self.lbl_id_badge.setAlignment(Qt.AlignCenter)
        self.lbl_id_badge.setStyleSheet("""
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
            color: #000000;
            font-size: 24px;
            font-weight: 900;
            border: 1.5px solid #444444;
            border-radius: 2px;
        """)
        sub_lay.addWidget(self.lbl_id_badge)

        # 2. Patient Name Title with elegant serif font & underline
        sub_lay.addStretch(1)
        name_str = self.patient_data.get("name", "Nayem Islam")
        self.lbl_patient_title = QLabel(name_str)
        self.lbl_patient_title.setAlignment(Qt.AlignCenter)
        self.lbl_patient_title.setStyleSheet("""
            color: #FFFFFF;
            font-size: 26px;
            font-family: 'Times New Roman', 'Georgia', serif;
            font-weight: 500;
            text-decoration: underline;
        """)
        sub_lay.addWidget(self.lbl_patient_title)
        sub_lay.addStretch(1)

        # 3. Live Reporting Button
        self.btn_live_reporting = QPushButton("Live Reporting")
        self.btn_live_reporting.setFixedHeight(30)
        self.btn_live_reporting.setCursor(Qt.PointingHandCursor)
        self.btn_live_reporting.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #000000;
                font-weight: 700;
                font-size: 12px;
                border: 1px solid #444444;
                border-radius: 2px;
                padding: 3px 12px;
            }
            QPushButton:hover {
                background: #FFFFFF;
            }
        """)
        self.btn_live_reporting.clicked.connect(self._toggle_live_reporting)
        sub_lay.addWidget(self.btn_live_reporting)

        parent_layout.addWidget(subbar)

    def _build_workspace_center(self, parent_layout: QVBoxLayout):
        center_frame = QFrame()
        center_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        center_lay = QHBoxLayout(center_frame)
        center_lay.setContentsMargins(2, 0, 2, 0)
        center_lay.setSpacing(4)

        # === A. LEFT COLUMN: Captured Images Tray ===
        tray_frame = QFrame()
        tray_frame.setFixedWidth(130)
        tray_frame.setObjectName("imagesTrayFrame")
        tray_frame.setStyleSheet("""
            QFrame#imagesTrayFrame {
                background: #737984;
                border: 1px solid #404040;
            }
        """)
        tray_lay = QVBoxLayout(tray_frame)
        tray_lay.setContentsMargins(2, 2, 2, 2)
        tray_lay.setSpacing(2)

        # Tray Title Header Bar
        lbl_tray_title = QLabel("Captured Images Tray")
        lbl_tray_title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lbl_tray_title.setStyleSheet("""
            background: #9AA0A6;
            color: #202124;
            font-size: 10px;
            font-weight: 700;
            padding: 2px 4px;
            border-bottom: 1px solid #606060;
        """)
        tray_lay.addWidget(lbl_tray_title)

        # Scroll area for captured thumbnails
        self.tray_scroll = QScrollArea()
        self.tray_scroll.setWidgetResizable(True)
        self.tray_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tray_scroll.setStyleSheet("""
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: #C0C0C0;
                width: 14px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: #808080;
                min-height: 20px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 12px;
                background: #A0A0A0;
            }
        """)
        self.tray_container = QWidget()
        self.tray_layout = QVBoxLayout(self.tray_container)
        self.tray_layout.setContentsMargins(2, 2, 2, 2)
        self.tray_layout.setSpacing(6)
        self.tray_layout.setAlignment(Qt.AlignTop)
        self.tray_scroll.setWidget(self.tray_container)
        tray_lay.addWidget(self.tray_scroll, 1)

        center_lay.addWidget(tray_frame)

        # === B. CENTER COLUMN: Live Video Viewport Container ===
        vp_container = QFrame()
        vp_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        vp_lay = QVBoxLayout(vp_container)
        vp_lay.setContentsMargins(0, 0, 0, 0)
        vp_lay.setSpacing(0)

        # Viewport Header Bar (Soft baby blue with navy text)
        vp_header = QLabel('Live (Press "F11" Button for Full Screen Preview On/Off)')
        vp_header.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        vp_header.setFixedHeight(22)
        vp_header.setStyleSheet("""
            background: #A6C6E2;
            color: #1A3050;
            font-size: 11px;
            font-weight: bold;
            padding-left: 8px;
            border-bottom: 1px solid #7FAAD0;
        """)
        vp_lay.addWidget(vp_header)

        # Video Playback Progress Bar (Visible on top of video player during video playback)
        self.video_playback_toolbar = QFrame()
        self.video_playback_toolbar.setFixedHeight(34)
        self.video_playback_toolbar.setStyleSheet("""
            QFrame {
                background: #111827;
                border-bottom: 1px solid #1F2937;
                padding: 2px 8px;
            }
        """)
        vid_tb_lay = QHBoxLayout(self.video_playback_toolbar)
        vid_tb_lay.setContentsMargins(8, 2, 8, 2)
        vid_tb_lay.setSpacing(10)

        # Play / Pause Toggle Button
        self.btn_vid_play_pause = QPushButton("⏸")
        self.btn_vid_play_pause.setFixedSize(28, 24)
        self.btn_vid_play_pause.setCursor(Qt.PointingHandCursor)
        self.btn_vid_play_pause.setToolTip("Play / Pause Video")
        self.btn_vid_play_pause.setStyleSheet("""
            QPushButton {
                background: #1E293B;
                color: #38BDF8;
                font-size: 13px;
                font-weight: bold;
                border: 1px solid #334155;
                border-radius: 4px;
            }
            QPushButton:hover {
                background: #38BDF8;
                color: #0F172A;
            }
        """)
        self.btn_vid_play_pause.clicked.connect(self._toggle_video_play_pause)
        vid_tb_lay.addWidget(self.btn_vid_play_pause)

        # Interactive Seek/Progress Slider
        self.video_progress_slider = QSlider(Qt.Horizontal)
        self.video_progress_slider.setRange(0, 1000)
        self.video_progress_slider.setValue(0)
        self.video_progress_slider.setCursor(Qt.PointingHandCursor)
        self.video_progress_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                height: 6px;
                background: #334155;
                border-radius: 3px;
            }
            QSlider::sub-page:horizontal {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #06B6D4, stop:1 #10B981);
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #FFFFFF;
                border: 2px solid #10B981;
                width: 14px;
                height: 14px;
                margin: -4px 0;
                border-radius: 7px;
            }
            QSlider::handle:horizontal:hover {
                background: #10B981;
                border: 2px solid #FFFFFF;
            }
        """)
        self.video_progress_slider.sliderMoved.connect(self._on_seek_slider_moved)
        self.video_progress_slider.sliderPressed.connect(self._on_seek_slider_pressed)
        self.video_progress_slider.sliderReleased.connect(self._on_seek_slider_released)
        vid_tb_lay.addWidget(self.video_progress_slider, 1)

        # Video Timestamp
        self.lbl_video_time = QLabel("00:00 / 00:00")
        self.lbl_video_time.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600; min-width: 85px;")
        vid_tb_lay.addWidget(self.lbl_video_time)

        # Snap Frame Button right on top toolbar
        self.btn_snap_frame = QPushButton("📸 Snap Frame")
        self.btn_snap_frame.setCursor(Qt.PointingHandCursor)
        self.btn_snap_frame.setFixedHeight(24)
        self.btn_snap_frame.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #10B981, stop:1 #059669);
                color: #FFFFFF;
                font-size: 11px;
                font-weight: 700;
                border: 1px solid #047857;
                border-radius: 4px;
                padding: 0 10px;
            }
            QPushButton:hover {
                background: #34D399;
            }
        """)
        self.btn_snap_frame.clicked.connect(lambda: self._handle_capture_image("video_snap"))
        vid_tb_lay.addWidget(self.btn_snap_frame)

        self.video_playback_toolbar.setVisible(False)
        vp_lay.addWidget(self.video_playback_toolbar)

        # Live Viewport Widget
        self.viewport = LiveVideoViewport(self)
        self.viewport.set_patient_info(self.patient_data)
        
        # Load saved crop frame settings from database
        try:
            crop_cfg = self.db.get_crop_settings()
            self.viewport.set_crop_points(crop_cfg["x1"], crop_cfg["y1"], crop_cfg["x2"], crop_cfg["y2"])
            self.chk_crop.setChecked(crop_cfg.get("enabled", False))
        except Exception:
            pass

        self.viewport.crop_points_changed.connect(self._on_crop_points_changed)
        self.viewport.setContextMenuPolicy(Qt.CustomContextMenu)
        self.viewport.customContextMenuRequested.connect(self._show_viewport_menu)

        vp_lay.addWidget(self.viewport, 1)

        # Authentic bottom horizontal scrollbar under video viewport
        self.video_scrollbar = QScrollBar(Qt.Horizontal)
        self.video_scrollbar.setFixedHeight(12)
        self.video_scrollbar.setStyleSheet("""
            QScrollBar:horizontal {
                background: #C0C0C0;
                height: 12px;
                margin: 0px;
            }
            QScrollBar::handle:horizontal {
                background: #808080;
                min-width: 30px;
            }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
                width: 12px;
                background: #A0A0A0;
            }
        """)
        vp_lay.addWidget(self.video_scrollbar)

        center_lay.addWidget(vp_container, 1)

        # === C. RIGHT COLUMN: Live Reporting Panel ===
        # Hidden by default
        self.reporting_panel = QFrame()
        self.reporting_panel.setFixedWidth(460)
        self.reporting_panel.setVisible(False)
        self.reporting_panel.setObjectName("reportingPanel")
        self.reporting_panel.setStyleSheet("""
            QFrame#reportingPanel {
                background: #505050;
                border: 1px solid #333333;
            }
        """)
        rep_lay = QVBoxLayout(self.reporting_panel)
        rep_lay.setContentsMargins(4, 4, 4, 4)
        rep_lay.setSpacing(3)

        # Toolbar row matching Demo/Screenshot 2026-09-20 003705.png:
        tool_row = QHBoxLayout()
        tool_row.setSpacing(2)

        tb_style = """
            QToolButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #000000;
                font-weight: 900;
                border: 1px solid #555555;
                border-radius: 2px;
                width: 22px;
                height: 22px;
            }
            QToolButton:hover {
                background: #FFFFFF;
            }
            QToolButton:pressed {
                background: #A0C0E0;
            }
        """

        btn_b = QToolButton()
        btn_b.setText("B")
        btn_b.setStyleSheet(tb_style)
        btn_b.clicked.connect(lambda: self.report_editor.setFontWeight(QFont.Bold if self.report_editor.fontWeight() != QFont.Bold else QFont.Normal))
        tool_row.addWidget(btn_b)

        btn_i = QToolButton()
        btn_i.setText("I")
        btn_i.setStyleSheet(tb_style.replace("font-weight: 900;", "font-weight: 900; font-style: italic;"))
        btn_i.clicked.connect(lambda: self.report_editor.setFontItalic(not self.report_editor.fontItalic()))
        tool_row.addWidget(btn_i)

        btn_u = QToolButton()
        btn_u.setText("U")
        btn_u.setStyleSheet(tb_style.replace("font-weight: 900;", "font-weight: 900; text-decoration: underline;"))
        btn_u.clicked.connect(lambda: self.report_editor.setFontUnderline(not self.report_editor.fontUnderline()))
        tool_row.addWidget(btn_u)

        btn_bullet = QToolButton()
        btn_bullet.setText("⁝≡")
        btn_bullet.setToolTip("Bulleted List")
        btn_bullet.setStyleSheet(tb_style)
        btn_bullet.clicked.connect(self._insert_bullet_list)
        tool_row.addWidget(btn_bullet)

        btn_left = QToolButton()
        btn_left.setText("≡")
        btn_left.setToolTip("Align Left")
        btn_left.setStyleSheet(tb_style)
        btn_left.clicked.connect(lambda: self.report_editor.setAlignment(Qt.AlignLeft))
        tool_row.addWidget(btn_left)

        btn_center = QToolButton()
        btn_center.setText("≚")
        btn_center.setToolTip("Align Center")
        btn_center.setStyleSheet(tb_style)
        btn_center.clicked.connect(lambda: self.report_editor.setAlignment(Qt.AlignCenter))
        tool_row.addWidget(btn_center)

        btn_right = QToolButton()
        btn_right.setText("≣")
        btn_right.setToolTip("Align Right")
        btn_right.setStyleSheet(tb_style)
        btn_right.clicked.connect(lambda: self.report_editor.setAlignment(Qt.AlignRight))
        tool_row.addWidget(btn_right)

        self.combo_font_sz = QComboBox()
        self.combo_font_sz.addItems(["9", "10", "11", "12", "14", "16", "18"])
        self.combo_font_sz.setCurrentText("11")
        self.combo_font_sz.setFixedWidth(46)
        self.combo_font_sz.setFixedHeight(24)
        self.combo_font_sz.currentTextChanged.connect(lambda sz: self.report_editor.setFontPointSize(float(sz)))
        tool_row.addWidget(self.combo_font_sz)

        btn_show_tmpl = QPushButton("Show Templates List")
        btn_show_tmpl.setFixedHeight(24)
        btn_show_tmpl.setCursor(Qt.PointingHandCursor)
        btn_show_tmpl.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #000000;
                font-size: 11px;
                font-weight: bold;
                border: 1px solid #555555;
                border-radius: 2px;
                padding: 2px 8px;
            }
            QPushButton:hover {
                background: #FFFFFF;
            }
        """)
        btn_show_tmpl.clicked.connect(self._show_templates_popup)
        tool_row.addWidget(btn_show_tmpl)

        rep_lay.addLayout(tool_row)

        # Main Rich Text Live Report Area
        # Matches Demo/Screenshot 2026-09-20 003705.png (pure white canvas with "N/A")
        self.report_editor = QTextEdit()
        self.report_editor.setStyleSheet("""
            QTextEdit {
                background: #FFFFFF;
                color: #000000;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 11pt;
                border: 1px solid #333333;
                padding: 6px;
            }
        """)
        self.report_editor.setPlainText("N/A\n")
        self._report_autosave_timer = QTimer(self)
        self._report_autosave_timer.setSingleShot(True)
        self._report_autosave_timer.setInterval(400)
        self._report_autosave_timer.timeout.connect(self._save_live_report)
        self.report_editor.textChanged.connect(self._report_autosave_timer.start)
        rep_lay.addWidget(self.report_editor, 1)

        center_lay.addWidget(self.reporting_panel)

        parent_layout.addWidget(center_frame, 1)

    def _build_bottom_adjustment_bar(self, parent_layout: QVBoxLayout):
        bot_bar = QFrame()
        bot_bar.setObjectName("botAdjustmentBar")
        bot_bar.setFixedHeight(64)
        bot_bar.setStyleSheet("""
            QFrame#botAdjustmentBar {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #4E4E4E, stop:0.06 #323232, stop:0.5 #202020, stop:0.95 #121212, stop:1 #080808);
                border-top: 1px solid #707070;
                border-bottom: 1px solid #141414;
                border-left: 1px solid #404040;
                border-right: 1px solid #404040;
            }
        """)
        bot_lay = QHBoxLayout(bot_bar)
        bot_lay.setContentsMargins(8, 4, 8, 4)
        bot_lay.setSpacing(10)

        # 1. Port Input Selector Button (S-Video Port In as shown in screenshot)
        self.btn_port_in = QPushButton("S-Video\nPort In")
        self.btn_port_in.setFixedSize(84, 50)
        self.btn_port_in.setCursor(Qt.PointingHandCursor)
        self.btn_port_in.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #444444, stop:1 #222222);
                color: #FFFFFF;
                font-size: 13px;
                font-weight: 800;
                border: 1.5px solid #666666;
                border-radius: 2px;
            }
            QPushButton:hover {
                background: #555555;
            }
            QPushButton:pressed {
                background: #111111;
            }
        """)
        self.btn_port_in.clicked.connect(self._toggle_port_input)
        bot_lay.addWidget(self.btn_port_in)

        bot_lay.addWidget(self._create_etched_sep())

        # 2. Video Type & Resolution Selectors
        vt_col = QVBoxLayout()
        vt_col.setSpacing(3)
        vt_col.setAlignment(Qt.AlignVCenter)
        
        # Row 1: Video Type (with all 17 standards from Demo/Screenshot 2026-09-20 003705.png)
        r1 = QHBoxLayout()
        lbl_vt = QLabel("Video Type")
        lbl_vt.setFixedWidth(70)
        lbl_vt.setStyleSheet("font-size: 11px; font-weight: bold; color: #FFFFFF;")
        self.combo_video_type = QComboBox()
        self.combo_video_type.setFixedWidth(230)
        self.combo_video_type.setFixedHeight(22)
        video_types = [
            "NTSC (M) Standard, 7.5 IRE Black",
            "NTSC (M) Standard, 0 IRE Black Jpn",
            "NTSC 433",
            "PAL (B) Standard",
            "PAL (D) Standard",
            "PAL (H) Standard",
            "PAL (I) Standard",
            "PAL (M) Standard",
            "PAL (N) Standard",
            "SECAM (B) Standard",
            "SECAM (D) Standard",
            "SECAM (G) Standard",
            "SECAM (H) Standard",
            "SECAM (K) Standard",
            "SECAM (K1) Standard",
            "SECAM (L) Standard",
            "SECAM (L1) Standard"
        ]
        self.combo_video_type.addItems(video_types)
        self.combo_video_type.setCurrentText("PAL (B) Standard")
        self.combo_video_type.currentTextChanged.connect(self._on_video_type_changed)
        r1.addWidget(lbl_vt)
        r1.addWidget(self.combo_video_type)
        vt_col.addLayout(r1)

        # Row 2: Resolution (with 1920x1080x24,15 as shown in screenshot)
        r2 = QHBoxLayout()
        lbl_res = QLabel("Resolution")
        lbl_res.setFixedWidth(70)
        lbl_res.setStyleSheet("font-size: 11px; font-weight: bold; color: #FFFFFF;")
        self.combo_res = QComboBox()
        self.combo_res.setFixedWidth(230)
        self.combo_res.setFixedHeight(22)
        self.combo_res.addItems([
            "1920x1080x24,15",
            "1280x720x30",
            "720x576x25",
            "640x480x30"
        ])
        self.combo_res.setCurrentText("1920x1080x24,15")
        self.combo_res.currentTextChanged.connect(self._on_resolution_changed)
        r2.addWidget(lbl_res)
        r2.addWidget(self.combo_res)
        vt_col.addLayout(r2)

        # Sync initial Video Type and Resolution with viewport
        self._on_video_type_changed(self.combo_video_type.currentText(), show_toast=False)
        self._on_resolution_changed(self.combo_res.currentText(), show_toast=False)

        bot_lay.addLayout(vt_col)

        bot_lay.addWidget(self._create_etched_sep())

        # 3. 2x2 Grid of Sliders: Brightness & Hue, Contrast & Saturation
        slider_grid = QGridLayout()
        slider_grid.setHorizontalSpacing(10)
        slider_grid.setVerticalSpacing(2)

        # Brightness
        slider_grid.addWidget(self._create_slider_label("Brightness"), 0, 0)
        self.slider_bright, self.lbl_bright_val = self._create_stepped_slider("bright")
        slider_grid.addLayout(self.slider_bright, 0, 1)

        # Hue
        slider_grid.addWidget(self._create_slider_label("Hue"), 0, 2)
        self.slider_hue, self.lbl_hue_val = self._create_stepped_slider("hue")
        slider_grid.addLayout(self.slider_hue, 0, 3)

        # Contrast
        slider_grid.addWidget(self._create_slider_label("Contrast"), 1, 0)
        self.slider_contrast, self.lbl_contrast_val = self._create_stepped_slider("contrast")
        slider_grid.addLayout(self.slider_contrast, 1, 1)

        # Saturation
        slider_grid.addWidget(self._create_slider_label("Saturation"), 1, 2)
        self.slider_sat, self.lbl_sat_val = self._create_stepped_slider("sat")
        slider_grid.addLayout(self.slider_sat, 1, 3)

        bot_lay.addLayout(slider_grid, 1)

        bot_lay.addWidget(self._create_etched_sep())

        # 4. Reset Color Button (Silver button with Bold Navy Text)
        btn_reset_color = QPushButton("Reset Color")
        btn_reset_color.setFixedSize(86, 48)
        btn_reset_color.setCursor(Qt.PointingHandCursor)
        btn_reset_color.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #002060;
                font-weight: 800;
                font-size: 12px;
                border: 1px solid #444444;
                border-radius: 2px;
            }
            QPushButton:hover {
                background: #FFFFFF;
                color: #003399;
            }
            QPushButton:pressed {
                background: #B8D0E8;
            }
        """)
        btn_reset_color.clicked.connect(self._reset_colors)
        bot_lay.addWidget(btn_reset_color)

        parent_layout.addWidget(bot_bar)

    def _create_slider_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet("font-size: 11px; font-weight: bold; color: #FFFFFF;")
        lbl.setFixedWidth(64)
        return lbl

    def _create_stepped_slider(self, key: str):
        layout = QHBoxLayout()
        layout.setSpacing(2)

        btn_dec = QToolButton()
        btn_dec.setText("<")
        btn_dec.setFixedSize(16, 20)
        btn_dec.setStyleSheet("""
            QToolButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D0D0D0);
                color: #000000;
                font-weight: bold;
                font-size: 10px;
                border: 1px solid #444444;
                border-radius: 1px;
            }
            QToolButton:hover {
                background: #FFFFFF;
            }
        """)

        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 100)
        slider.setValue(50)
        slider.setMinimumWidth(150)
        slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        slider.setStyleSheet("""
            QSlider::groove:horizontal {
                height: 12px;
                background: #FFFFFF;
                border: 1px solid #555555;
            }
            QSlider::sub-page:horizontal {
                background: #FFFFFF;
            }
            QSlider::handle:horizontal {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #DCDCDC, stop:1 #A0A0A0);
                border: 1px solid #404040;
                width: 14px;
                margin-top: -1px;
                margin-bottom: -1px;
            }
        """)

        btn_inc = QToolButton()
        btn_inc.setText(">")
        btn_inc.setFixedSize(16, 20)
        btn_inc.setStyleSheet(btn_dec.styleSheet())

        val_box = QLabel("50")
        val_box.setFixedSize(30, 20)
        val_box.setAlignment(Qt.AlignCenter)
        val_box.setStyleSheet("background: #111111; color: #FFFFFF; font-size: 11px; font-weight: bold; border: 1px solid #555555;")

        btn_dec.clicked.connect(lambda: slider.setValue(max(0, slider.value() - 2)))
        btn_inc.clicked.connect(lambda: slider.setValue(min(100, slider.value() + 2)))

        def on_change(v):
            val_box.setText(str(v))
            self._sync_adjustments()

        slider.valueChanged.connect(on_change)
        setattr(self, f"_slider_widget_{key}", slider)

        layout.addWidget(btn_dec)
        layout.addWidget(slider)
        layout.addWidget(btn_inc)
        layout.addWidget(val_box)
        return layout, val_box

    def _create_etched_sep(self) -> QFrame:
        sep = QFrame()
        sep.setFrameShape(QFrame.VLine)
        sep.setStyleSheet("""
            border-left: 1px solid #141414;
            border-right: 1px solid #5A5A5A;
            max-width: 2px;
            margin-top: 4px;
            margin-bottom: 4px;
        """)
        return sep

    def _show_viewport_menu(self, pos):
        menu = QMenu(self)
        action_select = menu.addAction("Select Image Frame (2 Points)")
        action_select.triggered.connect(self._start_frame_selection)
        action_reset = menu.addAction("Reset Frame to Default")
        action_reset.triggered.connect(self._reset_frame_selection)
        menu.addSeparator()
        action_fs = menu.addAction("Toggle Full Screen Preview (F11)")
        action_fs.triggered.connect(self._toggle_fullscreen)
        menu.exec(self.viewport.mapToGlobal(pos))

    def _start_frame_selection(self):
        """Starts 2-point corner frame selection mode on the live viewport."""
        if hasattr(self, 'viewport'):
            self.viewport.start_point_selection()

    def _reset_frame_selection(self):
        """Resets 2-point crop coordinates back to default and updates database."""
        if hasattr(self, 'viewport'):
            self.viewport.reset_crop_frame()

    def _on_crop_points_changed(self, x1: float, y1: float, x2: float, y2: float):
        """Persists newly selected crop points to SQLite."""
        try:
            self.db.save_crop_settings(self.chk_crop.isChecked(), x1, y1, x2, y2)
        except Exception:
            pass

    # =========================================================================
    # ACTIONS & WORKFLOW LOGIC
    # =========================================================================

    def _parse_resolution_text(self, text: str):
        """Parses strings like '1920x1080x24,15' or '1280x720x30' into (w, h, fps)."""
        try:
            parts = text.lower().split("x")
            w = int(parts[0].strip())
            h = int(parts[1].strip())
            fps_str = parts[2].split(",")[0].strip() if len(parts) > 2 else "30"
            fps = int(fps_str)
            return w, h, fps
        except Exception:
            return 1920, 1080, 24

    def _on_resolution_changed(self, text: str, show_toast: bool = True):
        w, h, fps = self._parse_resolution_text(text)
        self.viewport.set_resolution(w, h, fps)
        if show_toast:
            self.viewport.show_osd(f"Resolution: {w}×{h} @ {fps} FPS")

    def _on_video_type_changed(self, standard: str, show_toast: bool = True):
        fps = 30 if "ntsc" in standard.lower() else 25
        self.viewport.set_video_standard(standard, fps=fps)
        if show_toast:
            self.viewport.show_osd(f"Video Type: {standard}")

    def _sync_adjustments(self):
        b = getattr(self, "_slider_widget_bright").value()
        c = getattr(self, "_slider_widget_contrast").value()
        h = getattr(self, "_slider_widget_hue").value()
        s = getattr(self, "_slider_widget_sat").value()
        self.viewport.set_adjustments(b, c, h, s)

    def _sync_filters(self):
        crop_on = self.chk_crop.isChecked()
        self.viewport.set_filters(
            vessel_plus=self.btn_vessel.isChecked(),
            vision_x=self.btn_vision.isChecked(),
            crop=crop_on,
            invert_gray=self.chk_invert.isChecked()
        )
        try:
            if hasattr(self, 'viewport') and self.viewport.crop_p1 and self.viewport.crop_p2:
                self.db.save_crop_settings(
                    crop_on,
                    self.viewport.crop_p1.x(),
                    self.viewport.crop_p1.y(),
                    self.viewport.crop_p2.x(),
                    self.viewport.crop_p2.y()
                )
        except Exception:
            pass

    def _toggle_vessel_plus(self):
        if self.sender() != self.btn_vessel:
            self.btn_vessel.setChecked(not self.btn_vessel.isChecked())
        self._sync_filters()

    def _toggle_vision_x(self):
        if self.sender() != self.btn_vision:
            self.btn_vision.setChecked(not self.btn_vision.isChecked())
        self._sync_filters()

    def _reset_colors(self):
        getattr(self, "_slider_widget_bright").setValue(50)
        getattr(self, "_slider_widget_contrast").setValue(50)
        getattr(self, "_slider_widget_hue").setValue(50)
        getattr(self, "_slider_widget_sat").setValue(50)
        self.viewport.set_adjustments(50, 50, 50, 50)

    def _toggle_port_input(self):
        cur = self.btn_port_in.text()
        if "S-Video" in cur:
            self.btn_port_in.setText("Composite\nPort In")
        elif "Composite" in cur:
            self.btn_port_in.setText("HDMI\nPort In")
        else:
            self.btn_port_in.setText("S-Video\nPort In")

    def _load_patient_report(self):
        """Loads saved Live Report contents from SQLite for the active patient."""
        if not hasattr(self, "report_editor"):
            return
        auto_id = str(self.patient_data.get("auto_id", "9"))
        saved = self.db.get_patient_report(auto_id)
        self.report_editor.blockSignals(True)
        try:
            if saved.get("findings_html"):
                self.report_editor.setHtml(saved["findings_html"])
            elif saved.get("findings"):
                self.report_editor.setPlainText(saved["findings"])
            else:
                self.report_editor.setPlainText("N/A\n")
        finally:
            self.report_editor.blockSignals(False)

    def _save_live_report(self):
        """Persists Live Report contents to SQLite for future editing."""
        if not hasattr(self, "report_editor"):
            return
        auto_id = str(self.patient_data.get("auto_id", "9"))
        text_val = self.report_editor.toPlainText()
        html_val = self.report_editor.toHtml()
        self.patient_data["findings"] = text_val
        self.patient_data["findings_html"] = html_val
        try:
            self.db.save_patient_report(auto_id, text_val, html_val)
        except Exception as e:
            print(f"[Warning] Failed to save live report: {e}")

    def _toggle_live_reporting(self):
        is_visible = self.reporting_panel.isVisible()
        if is_visible:
            self._save_live_report()
        self.reporting_panel.setVisible(not is_visible)

    def _open_write_report(self):
        """Saves Live Report, turns off camera, and opens the Report Page."""
        self._save_live_report()
        was_playing_file = getattr(self.viewport, '_is_playing_file', False)
        self.viewport.stop_camera()
        from app.ui.report_window import ProcedureReportWindow
        report_win = ProcedureReportWindow(patient_record=dict(self.patient_data), parent=self)
        report_win.setAttribute(Qt.WA_DeleteOnClose, True)
        report_win.setWindowModality(Qt.ApplicationModal)
        loop = QEventLoop(self)
        report_win.destroyed.connect(loop.quit)
        report_win.showMaximized()
        loop.exec()
        self._load_patient_report()
        if self.isVisible() and not getattr(self, '_manual_video_closed', False) and not was_playing_file:
            self.viewport.start_camera()

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            if hasattr(self, '_normal_geometry') and self._normal_geometry:
                self.setGeometry(self._normal_geometry)
            else:
                screen = QApplication.primaryScreen()
                if screen:
                    avail = screen.availableGeometry()
                    w = min(1366, int(avail.width() * 0.92))
                    h = min(768, int(avail.height() * 0.92))
                    x = avail.x() + (avail.width() - w) // 2
                    y = avail.y() + (avail.height() - h) // 2
                    self.setGeometry(x, y, w, h)
            if hasattr(self, 'btn_win_max'):
                self.btn_win_max.setText("🗖")
                self.btn_win_max.setToolTip("Full Screen")
        else:
            self._normal_geometry = self.geometry()
            screen = self.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen else None
            if avail:
                self.setGeometry(avail)
            self.showMaximized()
            if hasattr(self, 'btn_win_max'):
                self.btn_win_max.setText("🗗")
                self.btn_win_max.setToolTip("Restore Down")

    def _reset_auto_capture_state(self):
        self._prev_still_gray = None
        self._still_since = None
        self._captured_for_current_still = False

    def _toggle_auto_capture(self, checked: bool):
        self._reset_auto_capture_state()
        if checked:
            self._auto_capture_timer.start(200)
        else:
            self._auto_capture_timer.stop()

    def _handle_auto_capture(self):
        if not self.chk_auto_capture.isChecked():
            return
        frame = getattr(self.viewport, "_latest_cv_frame", None)
        if frame is None:
            self._reset_auto_capture_state()
            return

        small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        now = time.monotonic()

        if self._prev_still_gray is None:
            self._prev_still_gray = gray
            self._still_since = now
            return

        mean_diff = float(np.mean(cv2.absdiff(gray, self._prev_still_gray)))
        self._prev_still_gray = gray

        if mean_diff > 2.5:
            # Camera moved: reset stillness timer and re-arm for next 3s hold
            self._still_since = now
            self._captured_for_current_still = False
            return

        if self._still_since is None:
            self._still_since = now

        if not self._captured_for_current_still and (now - self._still_since) >= 3.0:
            self._captured_for_current_still = True
            self._handle_capture_image(source="auto_still")

    def _build_video_save_path(self, dest_dir: str) -> str:
        """Builds a clean video filename using Report ID and Patient Name."""
        raw_id = str(self.patient_data.get("report_id") or self.patient_data.get("auto_id") or "9").strip()
        if raw_id.startswith("0000000"):
            raw_id = raw_id.replace("0000000", "", 1)
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in raw_id) or "0"

        raw_name = str(self.patient_data.get("name") or "Patient").strip()
        safe_name = "_".join(
            "".join(c if c.isalnum() or c in ("-", "_", " ") else "_" for c in raw_name).split()
        ) or "Patient"

        candidate = os.path.join(dest_dir, f"Report_{safe_id}_{safe_name}.avi")
        if os.path.exists(candidate):
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            candidate = os.path.join(dest_dir, f"Report_{safe_id}_{safe_name}_{timestamp}.avi")
        return candidate

    def _finalize_recording(self, open_explorer: bool = True) -> Optional[str]:
        """Stops active recording, resets Record button UI, and reveals the saved video."""
        saved_path = self.viewport.stop_recording()
        self.btn_rec_vid.setText(" Record Video")
        self.btn_rec_vid.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #CC0000;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid #333333;
                border-radius: 3px;
            }
        """)
        if saved_path:
            self.viewport.show_osd(f"🎬 Saved: {os.path.basename(saved_path)}", duration_ms=2200)
            if open_explorer:
                norm_path = os.path.normpath(saved_path)
                try:
                    if os.path.exists(norm_path):
                        subprocess.Popen(f'explorer /select,"{norm_path}"')
                    else:
                        folder = os.path.dirname(norm_path)
                        if os.path.exists(folder):
                            subprocess.Popen(f'explorer "{folder}"')
                except Exception:
                    try:
                        folder = os.path.dirname(norm_path)
                        os.startfile(folder)
                    except Exception:
                        pass
        return saved_path

    def _toggle_recording(self):
        if not self.viewport._is_recording:
            initial_dir = getattr(self, "_last_video_dir", None) or self._captures_dir
            dest_dir = QFileDialog.getExistingDirectory(
                self,
                "Select Video Destination Folder",
                initial_dir
            )
            if not dest_dir:
                return
            self._last_video_dir = dest_dir
            rec_path = self._build_video_save_path(dest_dir)
            self.viewport.start_recording(rec_path)
            self.btn_rec_vid.setText("⏹ Stop Rec")
            self.btn_rec_vid.setStyleSheet("""
                QPushButton {
                    background: #DC2626;
                    color: #FFFFFF;
                    font-size: 11px;
                    font-weight: 800;
                    border: 1px solid #7F1D1D;
                    border-radius: 3px;
                }
            """)
            self.viewport.show_osd(f"🔴 Recording: {os.path.basename(rec_path)}", duration_ms=1800)
        else:
            self._finalize_recording(open_explorer=True)

    def _toggle_video_play_pause(self):
        if hasattr(self, 'viewport'):
            is_paused = self.viewport.toggle_video_pause()
            self.btn_vid_play_pause.setText("▶" if is_paused else "⏸")
            self.btn_vid_play_pause.setToolTip("Resume Video" if is_paused else "Pause Video")

    def _on_seek_slider_pressed(self):
        self._slider_is_seeking = True

    def _on_seek_slider_moved(self, value: int):
        if hasattr(self, 'viewport') and getattr(self.viewport, '_cap_thread', None):
            total_frames = getattr(self.viewport._cap_thread, 'total_frames', 0)
            if total_frames > 0:
                target_frame = int((value / 1000.0) * total_frames)
                self.viewport.seek_video_frame(target_frame)

    def _on_seek_slider_released(self):
        self._slider_is_seeking = False
        val = self.video_progress_slider.value()
        self._on_seek_slider_moved(val)

    def _on_video_playback_progress(self, current_frame: int, total_frames: int):
        if getattr(self, '_slider_is_seeking', False):
            return
        if total_frames > 0:
            val = int((current_frame / float(total_frames)) * 1000.0)
            self.video_progress_slider.blockSignals(True)
            self.video_progress_slider.setValue(val)
            self.video_progress_slider.blockSignals(False)

            # Format timestamp assuming 30 fps
            fps = 30.0
            cur_sec = int(current_frame / fps)
            tot_sec = int(total_frames / fps)
            cur_str = f"{cur_sec // 60:02d}:{cur_sec % 60:02d}"
            tot_str = f"{tot_sec // 60:02d}:{tot_sec % 60:02d}"
            self.lbl_video_time.setText(f"{cur_str} / {tot_str}")

    def _handle_open_video(self):
        initial_dir = getattr(self, "_last_video_dir", None) or self._captures_dir
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Recorded Video",
            initial_dir,
            "Video Files (*.avi *.mp4 *.mkv *.mov *.wmv);;All Files (*)"
        )
        if not file_path:
            return
        self._last_video_dir = os.path.dirname(file_path)
        self._manual_video_closed = False
        self.viewport.start_video_file(file_path)

        # Connect playback progress signal from cap thread
        if hasattr(self.viewport, '_cap_thread') and self.viewport._cap_thread:
            self.viewport._cap_thread.playback_progress.connect(self._on_video_playback_progress)

        self.btn_vid_play_pause.setText("⏸")
        self.video_playback_toolbar.setVisible(True)
        self.btn_open_vid.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #D0F0D0, stop:1 #A0E0A0);
                color: #006000;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid #008000;
                border-radius: 3px;
            }
        """)
        self.btn_close_vid.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #000000;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid #333333;
                border-radius: 3px;
            }
        """)

    def _handle_close_video(self):
        if getattr(self.viewport, '_is_recording', False):
            self._finalize_recording(open_explorer=True)
        self._manual_video_closed = True
        self.video_playback_toolbar.setVisible(False)
        self.viewport.stop_camera()
        self.btn_open_vid.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #D2D2D2);
                color: #008000;
                font-size: 11px;
                font-weight: 800;
                border: 1px solid #333333;
                border-radius: 3px;
            }
        """)
        self.btn_close_vid.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F0F0F0, stop:1 #D8D8D8);
                color: #8C8C8C;
                font-size: 11px;
                font-weight: 700;
                border: 1px solid #444444;
                border-radius: 3px;
            }
        """)

    def _init_bronchoscope_trigger(self):
        """Initializes hardware and application-level listeners for Bronchoscope button (Middle Click)."""
        self._last_scope_capture_time = 0.0
        self._scope_debounce_seconds = 0.40  # 400ms anti-chatter debounce
        self._last_mbutton_state = False

        # 1. Application-wide Qt Event Filter
        self._scope_event_filter = BronchoscopeEventFilter(self._trigger_scope_capture, self)
        app_inst = QApplication.instance()
        if app_inst:
            app_inst.installEventFilter(self._scope_event_filter)

        # 2. Global Hardware Poller for VK_MBUTTON (0x04)
        # Guarantees trigger even if cursor is outside video or on secondary screen
        self._scope_poll_timer = QTimer(self)
        self._scope_poll_timer.timeout.connect(self._poll_hardware_scope_trigger)
        self._scope_poll_timer.start(28)  # 35Hz polling for instant response

        # 3. Direct Viewport signal connection
        if hasattr(self, 'viewport'):
            self.viewport.scope_middle_click_signal.connect(lambda: self._trigger_scope_capture("viewport_middle_click"))

    def _poll_hardware_scope_trigger(self):
        """Polls Windows API for physical Bronchoscope button (VK_MBUTTON = 0x04)."""
        if not self.isVisible() or self.isMinimized():
            return
        try:
            # 0x04 = VK_MBUTTON (Middle mouse button)
            state = ctypes.windll.user32.GetAsyncKeyState(0x04)
            is_down = bool(state & 0x8000)
            if is_down and not self._last_mbutton_state:
                self._trigger_scope_capture("hardware_vk_mbutton")
            self._last_mbutton_state = is_down
        except Exception:
            pass

    def _trigger_scope_capture(self, source: str = "scope"):
        """Triggers image capture from the Bronchoscope button with anti-chatter debounce."""
        now = time.time()
        if now - self._last_scope_capture_time < self._scope_debounce_seconds:
            return  # Discard rapid bounce chatter
        self._last_scope_capture_time = now
        self._handle_capture_image(source=source)

    def _play_shutter_chime(self):
        """Plays non-blocking loud crisp medical beep confirmation (2000 Hz, 140 ms)."""
        def _beep():
            try:
                winsound.Beep(2000, 140)
            except Exception:
                try:
                    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                except Exception:
                    pass
        threading.Thread(target=_beep, daemon=True).start()

    def _handle_capture_image(self, source: Any = "manual"):
        """Captures frame from live viewport, saves to disk and database, and displays in tray."""
        frame_img = self.viewport.grab_current_frame()

        # Play loud medical beep sound on capture (no visual white flash)
        self._play_shutter_chime()

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        auto_id = str(self.patient_data.get("auto_id", "9"))
        filename = f"capture_{auto_id}_{timestamp}.png"
        filepath = os.path.join(self._captures_dir, filename)

        frame_img.save(filepath, "PNG")

        frame_idx = len(self.captured_images) + 1
        db_id = self.db.save_study_image(
            patient_auto_id=auto_id,
            file_path=filepath,
            frame_number=frame_idx,
            caption=f"Frame {frame_idx} • {self.patient_data.get('proc', 'Endoscopy')}"
        )

        record = {
            "id": db_id,
            "path": filepath,
            "image": frame_img,
            "frame": frame_idx
        }
        self.captured_images.append(record)
        self._add_thumbnail_to_tray(record, highlight=True)

    def _clear_tray(self):
        """Clears all thumbnail cards from the tray."""
        self.captured_images.clear()
        self._selected_card_widget = None
        while self.tray_layout.count():
            item = self.tray_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

    def _load_patient_thumbnails(self):
        """Loads captured study images for the active patient from the database and disk."""
        self._clear_tray()
        auto_id = str(self.patient_data.get("auto_id", "9"))
        saved_imgs = self.db.get_study_images(auto_id)
        
        for item in saved_imgs:
            fp = item.get("file_path", "")
            if fp and os.path.exists(fp):
                # Never load dummy/preview/reference images into the tray
                fn = os.path.basename(fp).lower()
                caption = str(item.get("caption", "")).lower()
                norm_fp = fp.replace("\\", "/").lower()
                if "preview_" in fn or "ref_tray_frame" in fn or "standard reference view" in caption or "trial edition" in caption:
                    continue
                if "assets/" in norm_fp or "assets\\" in fp.lower():
                    continue

                img = QImage(fp)
                if not img.isNull():
                    record = {
                        "id": item.get("id"),
                        "path": fp,
                        "image": img,
                        "frame": item.get("frame_number", len(self.captured_images) + 1)
                    }
                    self.captured_images.append(record)
                    self._add_thumbnail_to_tray(record, highlight=(len(self.captured_images) == len(saved_imgs)))

    def _add_thumbnail_to_tray(self, record: dict, highlight: bool = False):
        card = QFrame()
        card.setFixedSize(118, 84)
        card.setCursor(Qt.PointingHandCursor)

        border_css = "border: 3px solid #00C800;" if highlight else "border: 2px solid #111111;"
        card.setStyleSheet(f"""
            QFrame {{
                background-color: #000000;
                {border_css}
            }}
        """)

        clay = QVBoxLayout(card)
        clay.setContentsMargins(0, 0, 0, 0)
        clay.setSpacing(0)

        img_lbl = QLabel(card)
        img_lbl.setAlignment(Qt.AlignCenter)
        pix = QPixmap.fromImage(record["image"]).scaled(112, 78, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        img_lbl.setPixmap(pix)
        clay.addWidget(img_lbl)

        # Image Remove Icon Button at Top-Right
        btn_remove = QPushButton("✕", card)
        btn_remove.setObjectName("thumbDeleteBtn")
        btn_remove.setToolTip(f"Remove Frame #{record.get('frame', '')}")
        btn_remove.setFixedSize(20, 20)
        btn_remove.move(card.width() - 24, 4)
        btn_remove.setCursor(Qt.PointingHandCursor)
        btn_remove.setStyleSheet("""
            QPushButton#thumbDeleteBtn {
                background-color: rgba(220, 38, 38, 0.85);
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 0.8);
                border-radius: 10px;
                font-size: 11px;
                font-weight: 900;
                padding: 0px;
                margin: 0px;
            }
            QPushButton#thumbDeleteBtn:hover {
                background-color: #EF4444;
                border: 1px solid #FFFFFF;
            }
            QPushButton#thumbDeleteBtn:pressed {
                background-color: #991B1B;
            }
        """)
        btn_remove.clicked.connect(lambda checked=False, r=record, c=card: self._handle_delete_thumbnail(r, c))

        def on_card_click(event):
            if btn_remove.geometry().contains(event.pos()):
                return
            self._on_thumbnail_clicked(record, card)

        card.mousePressEvent = on_card_click
        
        card.setContextMenuPolicy(Qt.CustomContextMenu)
        card.customContextMenuRequested.connect(lambda pos, r=record, c=card: self._show_thumbnail_menu(pos, r, c))

        self.tray_layout.addWidget(card)
        if highlight:
            self._selected_card_widget = card

        QTimer.singleShot(50, lambda: self.tray_scroll.verticalScrollBar().setValue(self.tray_scroll.verticalScrollBar().maximum()))

    def _handle_delete_thumbnail(self, record: dict, card_widget: QFrame):
        """Removes a captured frame from the tray, database, and filesystem."""
        frame_num = record.get("frame", "")
        reply = QMessageBox.question(
            self,
            "Remove Captured Image",
            f"Are you sure you want to remove Frame #{frame_num}?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        # 1. Delete from database if record has an ID
        if record.get("id"):
            try:
                self.db.delete_study_image(record["id"])
            except Exception as e:
                print(f"[Warning] Failed to delete image from DB: {e}")

        # 2. Delete file from captures dir if it exists
        file_path = record.get("path")
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except Exception as e:
                print(f"[Warning] Failed to remove image file: {e}")

        # 3. Remove record from internal list
        if record in self.captured_images:
            self.captured_images.remove(record)

        # 4. Remove widget from tray UI
        if self._selected_card_widget == card_widget:
            self._selected_card_widget = None

        self.tray_layout.removeWidget(card_widget)
        card_widget.deleteLater()

    def _on_thumbnail_clicked(self, record: dict, card_widget: QFrame):
        self._select_thumbnail(record, card_widget)
        self._zoom_image(record["path"], record["frame"])

    def _select_thumbnail(self, record: dict, card_widget: Optional[QFrame] = None):
        if self._selected_card_widget and self._selected_card_widget != card_widget:
            self._selected_card_widget.setStyleSheet("QFrame { background-color: #000000; border: 2px solid #111111; }")
        if card_widget:
            card_widget.setStyleSheet("QFrame { background-color: #000000; border: 3px solid #00C800; }")
            self._selected_card_widget = card_widget

    def _show_thumbnail_menu(self, pos, record: dict, card_widget: QFrame):
        menu = QMenu(self)
        act_zoom = menu.addAction("🔍 Zoom Preview")
        act_export = menu.addAction("💾 Export Image")
        menu.addSeparator()
        act_del = menu.addAction("🗑 Delete Image")
        act_zoom.triggered.connect(lambda: self._zoom_image(record["path"], record.get("frame", 1)))
        act_export.triggered.connect(lambda: self._export_image(record["path"]))
        act_del.triggered.connect(lambda: self._handle_delete_thumbnail(record, card_widget))
        menu.exec(card_widget.mapToGlobal(pos))

    def _export_image(self, src_path: str):
        target, _ = QFileDialog.getSaveFileName(self, "Export Endoscopy Image", "Endoscopy_Capture.png", "PNG Image (*.png);;JPEG (*.jpg)")
        if target:
            try:
                import shutil
                shutil.copy2(src_path, target)
                QMessageBox.information(self, "Export Success", f"✓ Captured image exported to:\n{target}")
            except Exception as e:
                QMessageBox.warning(self, "Export Failed", str(e))

    def _zoom_image(self, file_path: str, frame_num: int):
        from app.ui.main_window import ImagePreviewModal
        dlg = ImagePreviewModal(file_path, f"Captured Frame #{frame_num} Review", self)
        dlg.exec()

    def _insert_bullet_list(self):
        cursor = self.report_editor.textCursor()
        cursor.insertList(QTextListFormat.ListDisc)

    def _show_templates_popup(self):
        procs = self.db.get_procedures()
        items = [f"{p.get('name', '')} ({p.get('code', '')})" for p in procs]
        if not items:
            items = ["UPPER GI ENDOSCOPY", "COLONOSCOPY", "ERCP / FLUOROSCOPY", "BRONCHOSCOPY"]
        
        msg = QMessageBox(self)
        msg.setWindowTitle("Insert Report Template")
        msg.setText("Select an Endoscopy Standard Template to insert into live findings:")
        combo = QComboBox(msg)
        combo.addItems(items)
        msg.layout().addWidget(combo)
        msg.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        if msg.exec() == QMessageBox.Ok:
            sel_name = combo.currentText().split(" (")[0]
            for p in procs:
                if p.get("name") == sel_name:
                    findings = p.get("default_findings", "")
                    self.report_editor.append(f"\n--- {sel_name} Standard Template ---\n{findings}\n")
                    break

    def _run_modal_sub_dialog(self, dlg) -> int:
        """Turns camera off while another page/dialog is open, then restores it on return."""
        self.viewport.stop_camera()
        try:
            dlg.showMaximized()
            return dlg.exec()
        finally:
            if self.isVisible() and not getattr(self, '_manual_video_closed', False):
                self.viewport.start_camera()

    def _open_archive(self):
        from app.ui.dialogs.archive_dialog import ArchiveDialog
        dlg = ArchiveDialog(parent=self)
        self._run_modal_sub_dialog(dlg)

    def _open_new_patient(self):
        from app.ui.dialogs.new_patient_dialog import NewPatientDialog
        dlg = NewPatientDialog(parent=self)
        if self._run_modal_sub_dialog(dlg) == QDialog.Accepted:
            self._save_live_report()
            latest = self.db.get_patients(limit=1)
            if latest:
                p = latest[0]
                self.patient_data = p
                self.lbl_id_badge.setText(str(p.get("auto_id", "9")).replace("0000000", ""))
                self.lbl_patient_title.setText(p.get("name", "Nayem Islam"))
                if hasattr(self, 'lbl_title_status'):
                    pat_id = str(p.get("auto_id", "9")).replace("0000000", "")
                    self.lbl_title_status.setText(f"● LIVE  [{pat_id}] {p.get('name', 'Nayem Islam')}")
                self.viewport.set_patient_info(self.patient_data)
                self._load_patient_thumbnails()
                self._load_patient_report()
        self._load_patient_report()
