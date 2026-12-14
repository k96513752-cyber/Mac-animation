
import ctypes
import sys
import time
from ctypes import wintypes

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import mission_control as mcmod

# True rakho to console me har foreground window ki (class, title) print hogi.
# Agar gesture detect na ho, to Task View khol kar dekho wo kya naam deta hai.
DEBUG = True

TASK_VIEW_CLASSES = {"MultitaskingViewFrame"}          # Windows 10
TASK_VIEW_TITLES = {"Task View"}                       # Windows 11 (English)

VK_ESCAPE = 0x1B
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002
ERROR_ALREADY_EXISTS = 183

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]

kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE


def foreground_info():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "", ""
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls, 256)
    n = user32.GetWindowTextLengthW(hwnd)
    title = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, title, n + 1)
    return cls.value, title.value


def is_task_view(cls, title):
    return cls in TASK_VIEW_CLASSES or title in TASK_VIEW_TITLES


def tap(vk):
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def force_foreground(hwnd):
    # Alt tap = Windows ka foreground-lock bypass, taaki Esc key Mission Control ko mile
    tap(VK_MENU)
    user32.SetForegroundWindow(hwnd)


class GestureLauncher:
    def __init__(self):
        self.mc = None
        self.pending_at = None
        self.cooldown_until = 0.0
        self.last_fg = None

        self.timer = QTimer()
        self.timer.setTimerType(Qt_PreciseTimer())
        self.timer.setInterval(15)
        self.timer.timeout.connect(self.poll)

    def start(self):
        self.timer.start()

    def poll(self):
        now = time.monotonic()
        fg = foreground_info()
        if DEBUG and fg != self.last_fg:
            print("Foreground:", fg)
        self.last_fg = fg

        if self.mc is not None or now < self.cooldown_until:
            return

        if self.pending_at is not None:
            if now >= self.pending_at and not is_task_view(*fg):
                self.pending_at = None
                self.open_mission_control()
            elif now > self.pending_at + 1.5:      # Esc kaam nahi kiya, give up
                self.pending_at = None
                self.cooldown_until = now + 1.0
            return

        if is_task_view(*fg):
            tap(VK_ESCAPE)                         # Task View band karo
            self.pending_at = now + 0.30           # uski animation khatam hone do

    def open_mission_control(self):
        w = mcmod.MissionControl()
        w.quit_on_close = False
        w.on_closed = self.on_mc_closed
        self.mc = w
        force_foreground(int(w.winId()))

    def on_mc_closed(self):
        w, self.mc = self.mc, None
        self.cooldown_until = time.monotonic() + 0.8
        if w is not None:
            w.deleteLater()


def Qt_PreciseTimer():
    from PySide6.QtCore import Qt
    return Qt.TimerType.PreciseTimer


def already_running():
    kernel32.CreateMutexW(None, False, "AthenaMissionControlGesture")
    return ctypes.get_last_error() == ERROR_ALREADY_EXISTS


if __name__ == "__main__":
    if already_running():
        print("Gesture launcher pehle se chal raha hai.")
        sys.exit(0)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    launcher = GestureLauncher()
    launcher.start()
    print("Gesture launcher ready: three-finger swipe up")
    sys.exit(app.exec())