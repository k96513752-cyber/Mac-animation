import sys
import math
import traceback
import ctypes
from ctypes import wintypes
import pyvda

from PySide6.QtWidgets import QApplication, QWidget, QFileIconProvider
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QFileInfo, QElapsedTimer
from PySide6.QtGui import (
    QPainter, QColor, QPen, QFont, QLinearGradient, QRadialGradient, QFontMetrics, QPixmap, QPainterPath
)


# ---------------------------------------------------------------------------
# Win32 / DWM setup
# ---------------------------------------------------------------------------
dwmapi = ctypes.WinDLL("dwmapi")
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
DWMWA_CLOAKED = 14
SW_RESTORE = 9
WM_CLOSE = 0x0010

DWM_TNP_RECTDESTINATION = 0x1
DWM_TNP_OPACITY = 0x4
DWM_TNP_VISIBLE = 0x8


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    _fields_ = [
        ("dwFlags", wintypes.DWORD),
        ("rcDestination", RECT),
        ("rcSource", RECT),
        ("opacity", ctypes.c_ubyte),
        ("fVisible", wintypes.BOOL),
        ("fSourceClientAreaOnly", wintypes.BOOL),
    ]


dwmapi.DwmRegisterThumbnail.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.POINTER(wintypes.HANDLE)
]
dwmapi.DwmRegisterThumbnail.restype = ctypes.c_long

dwmapi.DwmUpdateThumbnailProperties.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(DWM_THUMBNAIL_PROPERTIES)
]
dwmapi.DwmUpdateThumbnailProperties.restype = ctypes.c_long

dwmapi.DwmUnregisterThumbnail.argtypes = [wintypes.HANDLE]
dwmapi.DwmUnregisterThumbnail.restype = ctypes.c_long

dwmapi.DwmQueryThumbnailSourceSize.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(wintypes.SIZE)
]
dwmapi.DwmQueryThumbnailSourceSize.restype = ctypes.c_long

dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


# ---------------------------------------------------------------------------
# Blur-behind (Acrylic) support
# ---------------------------------------------------------------------------
class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint),
        ("AnimationId", ctypes.c_int),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


ACCENT_ENABLE_BLURBEHIND = 3          # simple blur
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4   # acrylic (blur + noise + tint)
WCA_ACCENT_POLICY = 19

try:
    user32.SetWindowCompositionAttribute.argtypes = [
        wintypes.HWND, ctypes.POINTER(WINDOWCOMPOSITIONATTRIBDATA)
    ]
    user32.SetWindowCompositionAttribute.restype = wintypes.BOOL
except AttributeError:
    pass


def enable_blur(hwnd, tint_rgb=(10, 12, 20), tint_alpha=0, acrylic=False):
    """
    Window ke peeche ka content blur karta hai.
    tint_alpha: 0-255. Zyada = zyada dark/opaque tint, kam = zyada transparent.
    acrylic=False karoge to plain blur milega.
    """
    try:
        accent = ACCENT_POLICY()
        accent.AccentState = ACCENT_ENABLE_ACRYLICBLURBEHIND if acrylic else ACCENT_ENABLE_BLURBEHIND
        accent.AccentFlags = 2
        r, g, b = tint_rgb
        # GradientColor ka format AABBGGRR hai
        accent.GradientColor = (tint_alpha << 24) | (b << 16) | (g << 8) | r

        data = WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = WCA_ACCENT_POLICY
        data.Data = ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p)
        data.SizeOfData = ctypes.sizeof(accent)

        return bool(user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data)))
    except Exception:
        return False


def is_cloaked(hwnd):
    cloaked = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return cloaked.value != 0


def get_open_windows(own_hwnd, include_cloaked=False):
    """Sirf real, user-facing top-level windows (Alt+Tab jaise)."""
    windows = []

    def callback(hwnd, extra):
        if not hwnd or int(hwnd) == own_hwnd:
            return True
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindow(hwnd, GW_OWNER):
            return True

        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex_style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
            return True
        if is_cloaked(hwnd) and not include_cloaked:
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True

        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)

        if title.value and title.value != "Program Manager":
            windows.append((hwnd, title.value))
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return windows


def get_exe_path(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        kernel32.CloseHandle(handle)
    return None


def activate_window(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)


# ---------------------------------------------------------------------------
# Card (ek window ka floating preview)
# ---------------------------------------------------------------------------
class Card:
    def __init__(self, hwnd, title, thumb, src_w, src_h, icon, index):
        self.hwnd = hwnd
        self.title = title
        self.thumb = thumb
        self.src_w = src_w
        self.src_h = src_h
        self.icon = icon

        # spring state (position + size, aur unki velocity)
        self.x = self.y = self.w = self.h = 0.0
        self.vx = self.vy = self.vw = self.vh = 0.0

        self.start = QRectF()    # window ki original jagah (closing animation ka goal)
        self.target = QRectF()   # grid me final jagah
        self.orig = QRectF()     # window ki asli jagah (mini desktop preview ke liye)

        self.alpha = 0.0
        self.hover_t = 0.0
        self.delay = 0.0         # stagger delay (seconds)

        # floating ke liye
        self.phase = index * 1.7 + 0.6
        self.depth = 0.6 + (index % 3) * 0.45   # parallax depth
        self.ox = 0.0            # float offset (draw time par add hota hai)
        self.oy = 0.0

    def base_rect(self):
        return QRectF(self.x, self.y, self.w, self.h)

    def draw_rect(self):
        return QRectF(self.x + self.ox, self.y + self.oy, self.w, self.h)


# ---------------------------------------------------------------------------
# Mission Control
# ---------------------------------------------------------------------------
class MissionControl(QWidget):

    quit_on_close = True    # standalone chalaoge to band hone par app quit hoga
    on_closed = None        # launcher yahan callback lagata hai

    SPACES_BAR_HEIGHT = 120
    TITLE_HEIGHT = 30
    GAP = 40
    SIDE_MARGIN = 70
    BOTTOM_MARGIN = 60

    def __init__(self):
        super().__init__()

        self.setWindowTitle("Athena Mission Control")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # overlay dikhne se PEHLE screen ka screenshot lekar blur karte hain
        self.bg_blur = self.make_blurred_screenshot()

        self.cards = []
        print("Mission Control v4")
        self.desktop_count = 1
        self.current_desktop = 1
        self.pending_desktop = None
        self.desktop_windows = {}   # desktop number -> [(rect, icon), ...]
        self.hover = -1
        self.mouse_pos = None
        self.par_x = 0.0
        self.par_y = 0.0
        self.par_goal = (0.0, 0.0)

        self.closing = False
        self.close_time = 0.0
        self.open_time = 0.0
        self.pending_activate = None
        self.float_amt = 0.0
        self.title_gate = 0.0

        # spring settings: open = softly floaty, close = quick & tight
        self.spring_k = 150.0
        self.spring_c = 2 * 0.80 * math.sqrt(self.spring_k)

        self.icon_provider = QFileIconProvider()
        self.icon_cache = {}

        self.clock = QElapsedTimer()
        self.total_time = 0.0

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.tick)

        self.showFullScreen()
        QTimer.singleShot(10, self.start_up)

    # ---------------- virtual desktops ----------------
    def refresh_desktops(self):
        try:
            self.desktop_count = len(pyvda.get_virtual_desktops())
            self.current_desktop = pyvda.VirtualDesktop.current().number
            print("Desktops:", self.desktop_count, "Current:", self.current_desktop)
        except Exception as e:
            print("Desktop refresh error:", e)
            self.desktop_count, self.current_desktop = 1, 1
        self.refresh_desktop_windows()

    def refresh_desktop_windows(self):
        """Har virtual desktop ki windows (mini preview ke liye)."""
        result = {}
        try:
            dpr = self.dpr
            for hwnd, title in get_open_windows(int(self.winId()), include_cloaked=True):
                try:
                    num = pyvda.AppView(hwnd).desktop.number
                except Exception:
                    continue
                # current desktop par cloaked = ghost window, skip
                if is_cloaked(hwnd) and num == self.current_desktop:
                    continue
                if user32.IsIconic(hwnd):
                    continue
                r = RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(r))
                rect = QRectF(r.left / dpr, r.top / dpr,
                              (r.right - r.left) / dpr, (r.bottom - r.top) / dpr)
                result.setdefault(num, []).append((rect, self.icon_for(hwnd)))
        except Exception as e:
            print("Desktop windows error:", e)
        self.desktop_windows = result

    def switch_desktop(self, number):
        try:
            pyvda.VirtualDesktop(number).go()
        except Exception as e:
            print("Desktop switch error:", e)

    def create_desktop(self):
        try:
            pyvda.VirtualDesktop.create()
        except Exception as e:
            print("Desktop creation error:", e)
        self.refresh_desktops()

    def remove_desktop(self, number):
        if self.desktop_count <= 1:
            return
        try:
            pyvda.VirtualDesktop(number).remove()
        except Exception as e:
            print("Desktop remove error:", e)
        self.refresh_desktops()
        QTimer.singleShot(350, lambda: self.build_cards(animate=False))

    def spaces_layout(self):
        thumb_w, thumb_h, gap = 150, 84, 22
        n = self.desktop_count
        total_w = n * thumb_w + (n - 1) * gap + gap + 44
        x = (self.width() - total_w) / 2
        y = 10
        thumbs = []
        for _ in range(n):
            thumbs.append(QRectF(x, y, thumb_w, thumb_h))
            x += thumb_w + gap
        plus = QRectF(x, y, 44, thumb_h)
        return thumbs, plus

    def desktop_close_rect(self, thumb):
        return QRectF(thumb.right() - 22, thumb.top() + 4, 18, 18)

    # ---------------- data ----------------
    @property
    def dpr(self):
        return self.devicePixelRatioF()

    def start_up(self):
        self.refresh_desktops()
        self.build_cards(animate=True)
        self.clock.start()
        self.timer.start()

    def icon_for(self, hwnd):
        path = get_exe_path(hwnd)
        if not path:
            return None
        if path not in self.icon_cache:
            self.icon_cache[path] = self.icon_provider.icon(QFileInfo(path))
        return self.icon_cache[path]

    def build_cards(self, animate):
        old_state = {
            c.hwnd: (c.x, c.y, c.w, c.h, c.alpha) for c in self.cards
        }
        self.clear_previews()

        own_hwnd = int(self.winId())
        dpr = self.dpr

        for hwnd, title in get_open_windows(own_hwnd):
            thumb = wintypes.HANDLE()
            if dwmapi.DwmRegisterThumbnail(own_hwnd, hwnd, ctypes.byref(thumb)) != 0:
                continue

            size = wintypes.SIZE()
            if dwmapi.DwmQueryThumbnailSourceSize(thumb, ctypes.byref(size)) != 0 \
                    or size.cx <= 0 or size.cy <= 0:
                size.cx, size.cy = 1280, 720

            card = Card(hwnd, title, thumb, size.cx / dpr, size.cy / dpr,
                        self.icon_for(hwnd), len(self.cards))
            self.cards.append(card)

        self.layout_cards()

        for i, card in enumerate(self.cards):
            card.orig = self.original_rect(card)
            if not animate and card.hwnd in old_state:
                card.x, card.y, card.w, card.h, card.alpha = old_state[card.hwnd]
                card.start = card.orig
                card.delay = 0.0
            else:
                card.start = card.orig
                card.x, card.y = card.start.x(), card.start.y()
                card.w, card.h = card.start.width(), card.start.height()
                card.alpha = 0.0
                card.delay = i * 0.03   # stagger

        self.hover = -1
        if animate:
            self.open_time = 0.0
            self.float_amt = 0.0
            self.title_gate = 0.0
            self.closing = False

    def original_rect(self, card):
        """Window ki asli screen position; minimized ho to center se chhota sa start."""
        t = card.target
        if user32.IsIconic(card.hwnd):
            c = t.center()
            w, h = t.width() * 0.5, t.height() * 0.5
            return QRectF(c.x() - w / 2, c.y() - h / 2, w, h)

        r = RECT()
        user32.GetWindowRect(card.hwnd, ctypes.byref(r))
        dpr = self.dpr
        return QRectF(r.left / dpr, r.top / dpr, (r.right - r.left) / dpr, (r.bottom - r.top) / dpr)

    # ---------------- layout ----------------
    def layout_cards(self):
        n = len(self.cards)
        if n == 0:
            return

        avail = QRectF(
            self.SIDE_MARGIN,
            self.SPACES_BAR_HEIGHT + 10,
            self.width() - 2 * self.SIDE_MARGIN,
            self.height() - self.SPACES_BAR_HEIGHT - 10 - self.BOTTOM_MARGIN,
        )

        best_rows, best_score = 1, -1.0
        for rows in range(1, n + 1):
            cols = math.ceil(n / rows)
            cell_w = (avail.width() - (cols - 1) * self.GAP) / cols
            cell_h = (avail.height() - (rows - 1) * self.GAP) / rows - self.TITLE_HEIGHT
            if cell_h <= 40:
                continue
            score = sum(min(cell_w / c.src_w, cell_h / c.src_h, 1.0) for c in self.cards)
            if score > best_score:
                best_rows, best_score = rows, score

        rows = best_rows
        cols = math.ceil(n / rows)
        cell_w = (avail.width() - (cols - 1) * self.GAP) / cols
        cell_h = (avail.height() - (rows - 1) * self.GAP) / rows - self.TITLE_HEIGHT

        grid = [self.cards[i:i + cols] for i in range(0, n, cols)]

        sized, row_heights = [], []
        for row in grid:
            row_sized = []
            for c in row:
                s = min(cell_w / c.src_w, cell_h / c.src_h, 1.0)
                row_sized.append((c, c.src_w * s, c.src_h * s))
            sized.append(row_sized)
            row_heights.append(max(h for _, _, h in row_sized) + self.TITLE_HEIGHT)

        total_h = sum(row_heights) + (len(grid) - 1) * self.GAP
        y = avail.y() + (avail.height() - total_h) / 2

        for row_sized, row_h in zip(sized, row_heights):
            row_w = sum(w for _, w, _ in row_sized) + (len(row_sized) - 1) * self.GAP
            x = avail.x() + (avail.width() - row_w) / 2
            for c, w, h in row_sized:
                c.target = QRectF(x, y + (row_h - self.TITLE_HEIGHT - h), w, h)
                x += w + self.GAP
            y += row_h + self.GAP

    # ---------------- physics / animation loop ----------------
    def tick(self):
        dt = self.clock.restart() / 1000.0
        dt = max(0.001, min(dt, 1 / 20))
        self.total_time += dt

        if self.closing:
            self.close_time += dt
        else:
            self.open_time += dt

        float_goal = 1.0 if (not self.closing and self.open_time > 0.45) else 0.0
        self.float_amt += (float_goal - self.float_amt) * min(1.0, dt * 1.8)

        gate_goal = 0.0 if self.closing else 1.0
        self.title_gate += (gate_goal - self.title_gate) * min(1.0, dt * 6)

        self.par_x += (self.par_goal[0] - self.par_x) * min(1.0, dt * 3.0)
        self.par_y += (self.par_goal[1] - self.par_y) * min(1.0, dt * 3.0)

        if not self.closing and self.mouse_pos is not None:
            idx = self.card_at(self.mouse_pos)
            if idx != self.hover:
                self.hover = idx
                self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.ArrowCursor)

        steps = max(1, int(dt / 0.008))
        sdt = dt / steps

        for i, c in enumerate(self.cards):
            if not self.closing and c.delay > 0:
                c.delay -= dt
                continue

            base = c.start if self.closing else c.target

            if self.closing and c.hwnd == self.pending_activate:
                scale_h = 0.0
            else:
                scale_h = c.hover_t

            scale = 1.0 + 0.05 * scale_h
            gw, gh = base.width() * scale, base.height() * scale
            gx = base.center().x() - gw / 2
            gy = base.center().y() - gh / 2 - 10 * scale_h

            for _ in range(steps):
                c.vx += (self.spring_k * (gx - c.x) - self.spring_c * c.vx) * sdt
                c.vy += (self.spring_k * (gy - c.y) - self.spring_c * c.vy) * sdt
                c.vw += (self.spring_k * (gw - c.w) - self.spring_c * c.vw) * sdt
                c.vh += (self.spring_k * (gh - c.h) - self.spring_c * c.vh) * sdt
                c.x += c.vx * sdt
                c.y += c.vy * sdt
                c.w += c.vw * sdt
                c.h += c.vh * sdt

            if self.closing:
                alpha_goal = 1.0 if c.hwnd == self.pending_activate else 0.0
            else:
                alpha_goal = 1.0
            c.alpha += (alpha_goal - c.alpha) * min(1.0, dt * (9 if not self.closing else 14))

            hover_goal = 1.0 if (i == self.hover and not self.closing) else 0.0
            c.hover_t += (hover_goal - c.hover_t) * min(1.0, dt * 12)

            fa = self.float_amt
            t = self.total_time
            fx = math.cos(t * 0.85 + c.phase) * 3.0 * fa * c.depth
            fy = math.sin(t * 1.05 + c.phase) * 5.5 * fa
            px = -self.par_x * 10.0 * c.depth * fa
            py = -self.par_y * 7.0 * c.depth * fa
            c.ox = fx + px
            c.oy = fy + py

        self.update_previews()
        self.update()

        if self.closing and self.close_time > 0.42:
            self.finish_close()

    def finish_close(self):
        self.timer.stop()
        self.clear_previews()
        target = self.pending_activate
        desktop = self.pending_desktop
        self.close()
        if desktop:
            self.switch_desktop(desktop)
        elif target:
            activate_window(target)
        if self.on_closed:
            self.on_closed()
        if self.quit_on_close:
            QApplication.quit()

    # ---------------- DWM thumbnails ----------------
    def update_previews(self):
        dpr = self.dpr

        for c in self.cards:
            r = c.draw_rect()
            alpha = max(0.0, min(1.0, c.alpha))

            left = int(round(r.left() * dpr))
            top = int(round(r.top() * dpr))
            right = max(left + 2, int(round(r.right() * dpr)))
            bottom = max(top + 2, int(round(r.bottom() * dpr)))

            props = DWM_THUMBNAIL_PROPERTIES()
            props.dwFlags = DWM_TNP_RECTDESTINATION | DWM_TNP_OPACITY | DWM_TNP_VISIBLE
            props.rcDestination = RECT(left, top, right, bottom)
            props.opacity = int(255 * alpha)
            props.fVisible = alpha > 0.01
            props.fSourceClientAreaOnly = False

            dwmapi.DwmUpdateThumbnailProperties(c.thumb, ctypes.byref(props))

    def clear_previews(self):
        for c in self.cards:
            dwmapi.DwmUnregisterThumbnail(c.thumb)
        self.cards.clear()

    # ---------------- painting ----------------
    def paintEvent(self, event):
        try:
            self._paint(event)
        except Exception:
            traceback.print_exc()

    def _paint(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        self.paint_background(painter)
        self.paint_spaces_bar(painter)

        if not self.cards:
            painter.setPen(QColor(255, 255, 255, 160))
            painter.setFont(QFont("Segoe UI", 14))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No open windows")

        for c in self.cards:
            self.paint_shadow(painter, c)

        for c in self.cards:
            r = c.draw_rect()
            a = max(0.0, min(1.0, c.alpha))

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(20, 22, 30, int(255 * a)))
            painter.drawRoundedRect(r, 8, 8)

            if c.hover_t > 0.02:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(255, 255, 255, int(235 * c.hover_t * a)), 3))
                painter.drawRoundedRect(r.adjusted(-5, -5, 5, 5), 12, 12)

            self.paint_title(painter, c, r)
            self.paint_close_button(painter, c)

        painter.setOpacity(1.0)
        painter.setPen(QColor(255, 255, 255, 90))
        painter.setFont(QFont("Segoe UI", 9))
        painter.drawText(
            QRectF(0, self.height() - 40, self.width(), 24),
            Qt.AlignmentFlag.AlignCenter,
            "Click: open   •   X / Middle-click / Del: close window   •   Esc: exit   •   v4",
        )

        painter.end()

    def make_blurred_screenshot(self):
        """Screen ka screenshot -> bahut chhota -> wapas bada = smooth blur."""
        try:
            shot = QApplication.primaryScreen().grabWindow(0)
            w, h = shot.width(), shot.height()
            ign = Qt.AspectRatioMode.IgnoreAspectRatio
            smooth = Qt.TransformationMode.SmoothTransformation
            step1 = shot.scaled(max(1, w // 4), max(1, h // 4), ign, smooth)
            step2 = step1.scaled(max(1, w // 26), max(1, h // 26), ign, smooth)
            return step2.scaled(max(1, w // 6), max(1, h // 6), ign, smooth)
        except Exception as e:
            print("Screenshot blur error:", e)
            return QPixmap()

    def paint_background(self, painter):
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.bg_blur is not None and not self.bg_blur.isNull():
            painter.drawPixmap(self.rect(), self.bg_blur)
        else:
            painter.fillRect(self.rect(), QColor(20, 24, 40))

        # glass tint (dark blue-ish)
        painter.fillRect(self.rect(), QColor(14, 18, 36, 105))

        # glass sheen
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0.0, QColor(255, 255, 255, 45))
        g.setColorAt(0.5, QColor(255, 255, 255, 12))
        g.setColorAt(1.0, QColor(255, 255, 255, 28))
        painter.fillRect(self.rect(), g)

        # upar se halka cool glow
        glow = QRadialGradient(QPointF(self.width() * 0.5, 0), self.width() * 0.6)
        glow.setColorAt(0.0, QColor(160, 190, 255, 55))
        glow.setColorAt(1.0, QColor(160, 190, 255, 0))
        painter.fillRect(self.rect(), glow)

    def paint_shadow(self, painter, c):
        a = max(0.0, min(1.0, c.alpha))
        if a <= 0.01:
            return

        base = c.base_rect()
        lift = max(0.0, -c.oy) + c.hover_t * 12.0
        offset = 16 + lift * 1.4
        spread_unit = 3.2 + lift * 0.12

        painter.setPen(Qt.PenStyle.NoPen)
        layers = 9
        for k in range(1, layers + 1):
            s = k * spread_unit
            layer_alpha = int(16 * a * (1.0 - k / (layers + 1)) * (1.0 + 0.5 * c.hover_t))
            painter.setBrush(QColor(0, 0, 0, layer_alpha))
            painter.drawRoundedRect(
                base.adjusted(-s, -s + offset, s, s + offset), 10 + s, 10 + s
            )

    def paint_title(self, painter, c, rect):
        a = max(0.0, min(1.0, c.alpha)) ** 2 * self.title_gate
        if a <= 0.01:
            return

        font = QFont("Segoe UI", 10)
        painter.setFont(font)
        fm = QFontMetrics(font)

        icon_size = 18
        max_text_w = max(60, rect.width() - icon_size - 16 - 30)
        text = fm.elidedText(c.title, Qt.TextElideMode.ElideRight, int(max_text_w))
        text_w = fm.horizontalAdvance(text)

        total_w = text_w + (icon_size + 8 if c.icon else 0)
        x = rect.left() + (rect.width() - 26 - total_w) / 2
        y = rect.bottom() + 12

        if c.icon:
            pm = c.icon.pixmap(icon_size, icon_size)
            painter.setOpacity(a)
            painter.drawPixmap(int(x), int(y), pm)
            painter.setOpacity(1.0)
            x += icon_size + 8

        painter.setPen(QColor(255, 255, 255, int(255 * a)))
        painter.drawText(
            QRectF(x, y - 2, text_w + 4, icon_size + 4),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )

    def card_close_rect(self, c):
        r = c.draw_rect()
        return QRectF(r.right() - 26, r.bottom() + 7, 24, 24)

    def paint_close_button(self, painter, c):
        a = max(0.0, min(1.0, c.alpha)) * (0.55 + 0.45 * c.hover_t) * self.title_gate
        if a <= 0.02:
            return
        rect = self.card_close_rect(c)
        over = self.mouse_pos is not None and rect.adjusted(-3, -3, 3, 3).contains(self.mouse_pos)

        painter.setPen(QPen(QColor(255, 255, 255, int(160 * a)), 1))
        painter.setBrush(QColor(235, 70, 70, int(255 * a)) if over else QColor(0, 0, 0, int(175 * a)))
        painter.drawEllipse(rect)

        pen = QPen(QColor(255, 255, 255, int(240 * a)), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        ctr = rect.center()
        d = 4.5
        painter.drawLine(QPointF(ctr.x() - d, ctr.y() - d), QPointF(ctr.x() + d, ctr.y() + d))
        painter.drawLine(QPointF(ctr.x() - d, ctr.y() + d), QPointF(ctr.x() + d, ctr.y() - d))

    def paint_desktop_contents(self, painter, r, number):
        """Desktop thumbnail ke andar: blurred wallpaper + us desktop ki windows."""
        pad = 3
        inner = r.adjusted(pad, pad, -pad, -pad)
        painter.save()
        path = QPainterPath()
        path.addRoundedRect(inner, 6, 6)
        painter.setClipPath(path)

        if self.bg_blur is not None and not self.bg_blur.isNull():
            painter.drawPixmap(inner.toRect(), self.bg_blur)
        painter.fillRect(inner, QColor(10, 14, 30, 70))

        sx = inner.width() / max(1, self.width())
        sy = inner.height() / max(1, self.height())
        for rect, icon in reversed(self.desktop_windows.get(number, [])):
            mr = QRectF(
                inner.x() + rect.x() * sx,
                inner.y() + rect.y() * sy,
                max(8.0, rect.width() * sx),
                max(6.0, rect.height() * sy),
            )
            painter.setPen(QPen(QColor(255, 255, 255, 190), 1))
            painter.setBrush(QColor(34, 38, 54, 225))
            painter.drawRoundedRect(mr, 2, 2)
            if icon is not None and mr.width() >= 16 and mr.height() >= 14:
                pm = icon.pixmap(14, 14)
                painter.drawPixmap(int(mr.center().x() - 7), int(mr.center().y() - 7), pm)
        painter.restore()

    def paint_spaces_bar(self, painter):
        gate = min(1.0, self.open_time * 4) if not self.closing else max(0.0, 1 - self.close_time * 4)
        painter.setOpacity(gate)

        # frosted bar
        bar = QRectF(0, 0, self.width(), 100)
        bg = QLinearGradient(0, 0, 0, 100)
        painter.fillRect(bar, QColor(8, 12, 26, 120))
        bg.setColorAt(0, QColor(255, 255, 255, 60))
        bg.setColorAt(1, QColor(255, 255, 255, 22))
        painter.fillRect(bar, bg)
        painter.setPen(QPen(QColor(255, 255, 255, 100), 1))
        painter.drawLine(QPointF(0, 100), QPointF(self.width(), 100))

        thumbs, plus = self.spaces_layout()
        mp = self.mouse_pos

        for i, r in enumerate(thumbs):
            selected = (i + 1 == self.current_desktop)
            hovered = mp is not None and r.contains(mp)

            fill = QLinearGradient(r.topLeft(), r.bottomLeft())
            fill.setColorAt(0, QColor(255, 255, 255, 120 if selected else (90 if hovered else 62)))
            fill.setColorAt(1, QColor(255, 255, 255, 55 if selected else 34))
            painter.setBrush(fill)
            painter.setPen(QPen(QColor(255, 255, 255, 235), 2) if selected
                           else QPen(QColor(255, 255, 255, 140), 1))
            painter.drawRoundedRect(r, 8, 8)

            self.paint_desktop_contents(painter, r, i + 1)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if selected:
                painter.setPen(QPen(QColor(130, 175, 255, 150), 5))
                painter.drawRoundedRect(r.adjusted(-2, -2, 2, 2), 10, 10)
            painter.setPen(QPen(QColor(255, 255, 255, 240), 2) if selected
                           else QPen(QColor(255, 255, 255, 150), 1))
            painter.drawRoundedRect(r, 8, 8)

            # label
            painter.setPen(QColor(255, 255, 255, 255 if selected else 170))
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold if selected else QFont.Weight.Normal))
            painter.drawText(
                QRectF(r.x(), r.bottom() + 2, r.width(), 16),
                Qt.AlignmentFlag.AlignCenter, f"Desktop {i + 1}",
            )

            # X button (sirf hover par, aur tabhi jab 1 se zyada desktop ho)
            if self.desktop_count > 1:
                cr = self.desktop_close_rect(r)
                over = mp is not None and cr.adjusted(-3, -3, 3, 3).contains(mp)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(235, 70, 70, 240) if over else QColor(0, 0, 0, 170 if hovered else 110))
                painter.drawEllipse(cr)
                pen = QPen(QColor(255, 255, 255, 240), 1.6)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                ctr = cr.center()
                d = 4.0
                painter.drawLine(QPointF(ctr.x() - d, ctr.y() - d), QPointF(ctr.x() + d, ctr.y() + d))
                painter.drawLine(QPointF(ctr.x() - d, ctr.y() + d), QPointF(ctr.x() + d, ctr.y() - d))

        # + button
        hov = mp is not None and plus.contains(mp)
        painter.setBrush(QColor(255, 255, 255, 45 if hov else 22))
        painter.setPen(QPen(QColor(255, 255, 255, 90), 1))
        painter.drawRoundedRect(plus, 8, 8)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 2))
        pc = plus.center()
        painter.drawLine(QPointF(pc.x() - 8, pc.y()), QPointF(pc.x() + 8, pc.y()))
        painter.drawLine(QPointF(pc.x(), pc.y() - 8), QPointF(pc.x(), pc.y() + 8))
        painter.setOpacity(1.0)

    # ---------------- interaction ----------------
    def card_at(self, pos):
        for index in range(len(self.cards) - 1, -1, -1):
            c = self.cards[index]
            if c.alpha < 0.3:
                continue
            hit = c.draw_rect().adjusted(-8, -8, 8, self.TITLE_HEIGHT)
            if hit.contains(pos):
                return index
        return -1

    def mouseMoveEvent(self, event):
        self.mouse_pos = event.position()
        nx = (self.mouse_pos.x() - self.width() / 2) / (self.width() / 2)
        ny = (self.mouse_pos.y() - self.height() / 2) / (self.height() / 2)
        self.par_goal = (max(-1.0, min(1.0, nx)), max(-1.0, min(1.0, ny)))

    def leaveEvent(self, event):
        self.mouse_pos = None
        self.hover = -1
        self.par_goal = (0.0, 0.0)

    def close_window(self, card):
        user32.PostMessageW(card.hwnd, WM_CLOSE, 0, 0)
        # window band hone me time lag sakta hai, isliye 2 baar refresh
        QTimer.singleShot(350, lambda: self.build_cards(animate=False))
        QTimer.singleShot(1200, lambda: self.build_cards(animate=False))

    def mousePressEvent(self, event):
        if self.closing:
            return
        pos = event.position()

        # ---- top Spaces bar ----
        if pos.y() <= self.SPACES_BAR_HEIGHT:
            if event.button() != Qt.MouseButton.LeftButton:
                return
            thumbs, plus = self.spaces_layout()
            if plus.contains(pos):
                self.create_desktop()
                return
            for i, r in enumerate(thumbs):
                if not r.contains(pos):
                    continue
                if self.desktop_count > 1 and self.desktop_close_rect(r).adjusted(-3, -3, 3, 3).contains(pos):
                    self.remove_desktop(i + 1)
                elif i + 1 == self.current_desktop:
                    self.exit_overlay(None)
                else:
                    self.pending_desktop = i + 1
                    self.exit_overlay(None)
                return
            return

        # ---- window cards ----
        index = self.card_at(pos)

        if event.button() == Qt.MouseButton.LeftButton:
            if index < 0:
                self.exit_overlay(None)
                return
            card = self.cards[index]
            if self.card_close_rect(card).adjusted(-3, -3, 3, 3).contains(pos):
                self.close_window(card)
            else:
                self.exit_overlay(card.hwnd)

        elif event.button() == Qt.MouseButton.MiddleButton and index >= 0:
            self.close_window(self.cards[index])

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.exit_overlay(None)
        elif event.key() == Qt.Key.Key_Delete and 0 <= self.hover < len(self.cards):
            self.close_window(self.cards[self.hover])
        else:
            super().keyPressEvent(event)

    def exit_overlay(self, hwnd_to_activate):
        if self.closing:
            return
        self.closing = True
        self.close_time = 0.0
        self.pending_activate = hwnd_to_activate
        self.hover = -1

        # closing me tez aur tight spring
        self.spring_k = 320.0
        self.spring_c = 2 * 1.0 * math.sqrt(self.spring_k)

        for c in self.cards:
            c.delay = 0.0
            c.start = self.original_rect(c)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.cards:
            self.layout_cards()

    def closeEvent(self, event):
        self.timer.stop()
        self.clear_previews()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MissionControl()
    sys.exit(app.exec())