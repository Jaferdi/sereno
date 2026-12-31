"""The pointer the user sees going to each control the on-screen agent uses. Most presses go through UI Automation and
it only shows where; click() is for the controls that answer to nothing but the mouse."""
import ctypes
import math
import time
from ctypes import wintypes

from sereno.windows.win32 import user32


TICK = 1 / 120


def position():
    point = wintypes.POINT()
    user32.GetPhysicalCursorPos(ctypes.byref(point))
    return point.x, point.y


def window():
    """Top-level window under the pointer."""
    return user32.GetAncestor(user32.WindowFromPhysicalPoint(wintypes.POINT(*position())), 2)  # 2 = GA_ROOT


def click(times=1):
    for _ in range(times):
        user32.mouse_event(2, 0, 0, 0, 0)  # 2, 4 = left button down, up
        user32.mouse_event(4, 0, 0, 0, 0)


def glide(x, y):
    """Slides the pointer to (x, y) in 0.12-0.3 s and returns whether it got there. The user's hand wins: moved on
    the way, the pointer is let go."""
    x0, y0 = here = position()
    if here == (x, y):
        return True
    steps = int(min(0.3, 0.12 + math.hypot(x - x0, y - y0) / 6000) / TICK)
    for i in range(1, steps + 1):
        if position() != here:
            return False
        t = i / steps
        eased = t * t * (3 - 2 * t)
        here = round(x0 + (x - x0) * eased), round(y0 + (y - y0) * eased)
        user32.SetPhysicalCursorPos(*here)
        time.sleep(TICK)
    return position() == here
