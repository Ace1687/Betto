"""Animation helpers, and one honest answer to "should we animate at all?".

`reduced_motion` was a field that was set to False and never read from
anything, so the setting existed without being respected. Windows exposes the
real preference (Settings > Accessibility > Visual effects > Animation
effects); this reads it, and config can still force either way.

Every animation in the app goes through here, so there is one place that knows
about the preference and one place that knows the durations.
"""

from PyQt6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QPropertyAnimation,
    pyqtProperty,
    QObject,
)
from PyQt6.QtWidgets import QGraphicsOpacityEffect

from config import config
from ui.theme import DURATION

# Qt's own easing, named so the intent is readable at the call site.
EASE_OUT = QEasingCurve.Type.OutCubic
EASE_IN_OUT = QEasingCurve.Type.InOutCubic


def _os_prefers_reduced_motion() -> bool:
    """Windows' "Animation effects" toggle, or False if it can't be read."""
    try:
        import ctypes

        SPI_GETCLIENTAREAANIMATION = 0x1042
        enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0
        )
        if not ok:
            return False
        return not bool(enabled.value)
    except Exception:
        # Not Windows, or the call isn't available. Animating is the safer
        # default here: a missing accessibility API is not a preference.
        return False


def reduced_motion() -> bool:
    override = getattr(config, "reduced_motion", None)
    if override is not None:
        return bool(override)
    return _os_prefers_reduced_motion()


def _hold(widget, animation: QPropertyAnimation) -> None:
    """Keep a reference so the animation isn't collected mid-flight."""
    running = getattr(widget, "_animations", None)
    if running is None:
        running = []
        widget._animations = running
    running.append(animation)
    animation.finished.connect(lambda: running.remove(animation)
                               if animation in running else None)


def animate(widget, prop: bytes, start, end, ms=None, ease=EASE_OUT, on_done=None):
    """Animate a Qt property, or jump straight to the end under reduced motion."""
    if reduced_motion() or ms == 0:
        widget.setProperty(prop.decode(), end)
        if on_done:
            on_done()
        return None
    anim = QPropertyAnimation(widget, prop)
    anim.setDuration(DURATION["base"] if ms is None else ms)
    anim.setEasingCurve(ease)
    anim.setStartValue(start)
    anim.setEndValue(end)
    if on_done:
        anim.finished.connect(on_done)
    _hold(widget, anim)
    anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    return anim


class Fader(QObject):
    """Animates a widget's opacity, then takes the effect back off.

    A QGraphicsOpacityEffect left attached forces the widget through an
    offscreen pixmap on every repaint, which is exactly the cost you don't
    want on a transcript that is still streaming. So it is applied for the
    duration of the fade and removed at the end.
    """

    def __init__(self, widget):
        super().__init__(widget)
        self._widget = widget
        self._effect = QGraphicsOpacityEffect(widget)
        self._effect.setOpacity(0.0)
        widget.setGraphicsEffect(self._effect)

    def _get(self) -> float:
        return self._effect.opacity()

    def _set(self, value: float) -> None:
        self._effect.setOpacity(value)

    opacity = pyqtProperty(float, fget=_get, fset=_set)

    def detach(self) -> None:
        self._widget.setGraphicsEffect(None)
        self._effect = None


def fade_in(widget, ms=None, on_done=None):
    """Fade a widget up from transparent. No-op under reduced motion."""
    if reduced_motion():
        if on_done:
            on_done()
        return None
    fader = Fader(widget)

    def finish():
        fader.detach()
        if on_done:
            on_done()

    anim = QPropertyAnimation(fader, b"opacity")
    anim.setDuration(DURATION["base"] if ms is None else ms)
    anim.setEasingCurve(EASE_OUT)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.finished.connect(finish)
    widget._fader = fader  # outlive the local scope
    _hold(widget, anim)
    anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    return anim
