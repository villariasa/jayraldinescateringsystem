# utils/animations.py
"""Reusable Qt/PySide6 UI animation helpers.

Provides lightweight fade, slide-fade, and dialog open animations plus dialog
centering. Animations are deliberately kept cheap and self-cleaning because
QGraphicsEffect-based rendering routes widgets through an offscreen buffer,
which hurts performance and can corrupt child repaints on weaker GPUs — so
effects are attached only for the duration of the animation and then removed.
"""
from PySide6.QtCore import (
    QPoint,
    QRect,
    QTimer,
    QPropertyAnimation,
    QParallelAnimationGroup,
    QVariantAnimation,
    QEasingCurve,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QGraphicsDropShadowEffect
from PySide6.QtGui import QColor

def create_soft_shadow(widget, radius=15, y_offset=4, opacity=20):
    """No-op shadow factory kept for API compatibility.

    Returns None intentionally so existing call sites keep working while the
    real drop-shadow effect stays disabled for the performance reason below.
    """
    # QGraphicsDropShadowEffect forces full software rasterization on older
    # Intel HD (4600 etc.) GPUs — disabled globally for performance.
    # Visual appearance is maintained via CSS border/background styles.
    return None

def apply_fade_in(widget, duration=600):
    """Lightweight no-op: QGraphicsOpacityEffect forces full-screen offscreen
    software rasterization on laptop GPUs, causing page-switch and scroll lag."""
    return None


def _opacity_effect(widget):
    """Return an opacity effect for the widget, creating one if needed.

    Returns None when the widget already has a different (non-opacity) graphics
    effect, so we never clobber an effect the caller depends on.
    """
    effect = widget.graphicsEffect()
    # Bail out rather than overwrite an unrelated effect already installed.
    if effect is not None and not isinstance(effect, QGraphicsOpacityEffect):
        return None
    if effect is None:
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
    return effect


def animate_slide_fade_in(widget, offset_x=0, offset_y=0, duration=220):
    """Instant transition without QGraphicsOpacityEffect offscreen-buffer stalls."""
    return None


def _scaled_rect(rect: QRect, scale: float) -> QRect:
    """Return a copy of rect scaled about its center by the given factor.

    Width/height are clamped to at least 1px so zero-size rects never occur.
    """
    width = max(1, int(rect.width() * scale))
    height = max(1, int(rect.height() * scale))
    center = rect.center()
    return QRect(center.x() - width // 2, center.y() - height // 2, width, height)


def center_dialog_on_window(dialog):
    """Centers a dialog horizontally and vertically over the top-level MainWindow or screen."""
    from PySide6.QtWidgets import QApplication
    top_win = None
    # Prefer the dialog's own top-level window as the centering reference.
    if dialog.parent():
        top_win = dialog.parent().window()
    # Fall back to the active window if there's no usable parent window.
    if not top_win or top_win == dialog:
        top_win = QApplication.activeWindow()

    if top_win and top_win != dialog:
        # Center over the reference window's geometry.
        win_rect = top_win.geometry()
        x = win_rect.x() + (win_rect.width() - dialog.width()) // 2
        y = win_rect.y() + (win_rect.height() - dialog.height()) // 2
    else:
        # No window to anchor to — center on the primary screen instead.
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            x = avail.x() + (avail.width() - dialog.width()) // 2
            y = avail.y() + (avail.height() - dialog.height()) // 2
        else:
            x, y = 0, 0

    # Ensure dialog is never positioned outside available screen area
    screen = QApplication.primaryScreen()
    if screen:
        avail = screen.availableGeometry()
        x = max(avail.left() + 8, min(x, avail.right() - dialog.width() - 8))
        y = max(avail.top() + 8, min(y, avail.bottom() - dialog.height() - 8))
    dialog.move(x, y)


def animate_dialog_open(dialog, duration=240, auto_center=True):
    """Center modal over MainWindow instantaneously without geometry-relayout stutter."""
    if auto_center:
        center_dialog_on_window(dialog)
    return None
