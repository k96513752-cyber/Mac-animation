"""ATHENA Stage Manager: macOS-style Stage Manager for Windows 10/11.

pip install PySide6
python stage_manager.py      Ctrl+Shift+S disables; use the tray icon to enable or quit
"""
import ctypes, os, sys, time
from ctypes import wintypes as W
from PySide6.QtCore import (Qt, QTimer, QRect, QVariantAnimation, QEasingCurve,
                            QFileInfo, QAbstractNativeEventFilter)
from PySide6.QtGui import (QPainter, QColor, QFont, QImage, QTransform, QPen,
                           QPainterPath, QCursor, QIcon, QPixmap, QAction)
from PySide6.QtWidgets import (QApplication, QWidget, QFileIconProvider, QMenu,
                               QSystemTrayIcon)

MAX_APPS, CARD_W, ANIM_MS = 20, 200, 380  # 20 = every app
WINDOW_ANIM_MS = 600
MIN_CARD_W, MAX_CARD_W, MAX_CARD_H = 120, 230, 185
STAGE_W, STAGE_H = 0.72, 0.82  # size of the center window (part of screen)
STAGE_SHIFT_X = 72  # keep the center window clear of the left-side strip
CLEAR_STAGE = True  # opening a window minimizes the others, like macOS
BOTTOM_GAP = 90  # space left for your own dock
TILT = 40  # degrees; 0 = flat, bigger = more tilt
IGNORE = ("PowerToys", "Picture-in-Picture", "Task Manager", "Program Manager")

u32, dwm, k32 = ctypes.windll.user32, ctypes.windll.dwmapi, ctypes.windll.kernel32
gdi = ctypes.windll.gdi32


class SIZE(ctypes.Structure):
    _fields_ = [("cx", W.LONG), ("cy", W.LONG)]


class THUMB(ctypes.Structure):
    _fields_ = [("flags", W.DWORD), ("dest", W.RECT), ("source", W.RECT),
                ("opacity", ctypes.c_ubyte), ("visible", W.BOOL), ("clientOnly", W.BOOL)]


H, P = W.HWND, ctypes.POINTER
ENUM = ctypes.WINFUNCTYPE(W.BOOL, H, W.LPARAM)


def sig(fn, res, *args):
    fn.restype, fn.argtypes = res, args


sig(u32.EnumWindows, W.BOOL, ENUM, W.LPARAM)
sig(u32.GetForegroundWindow, H)
sig(u32.SetForegroundWindow, W.BOOL, H)
sig(u32.IsWindowVisible, W.BOOL, H)
sig(u32.IsIconic, W.BOOL, H)
sig(u32.IsZoomed, W.BOOL, H)
sig(u32.ShowWindow, W.BOOL, H, ctypes.c_int)
sig(u32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
sig(u32.GetWindow, H, H, W.UINT)
sig(u32.GetWindowTextW, ctypes.c_int, H, W.LPWSTR, ctypes.c_int)
sig(u32.GetClassNameW, ctypes.c_int, H, W.LPWSTR, ctypes.c_int)
sig(u32.GetWindowLongW, W.LONG, H, ctypes.c_int)
sig(u32.SetWindowLongW, W.LONG, H, ctypes.c_int, W.LONG)
sig(u32.GetWindowRect, W.BOOL, H, P(W.RECT))
sig(u32.GetClientRect, W.BOOL, H, P(W.RECT))
sig(u32.SetWindowPos, W.BOOL, H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT)
sig(u32.GetWindowThreadProcessId, W.DWORD, H, P(W.DWORD))
sig(k32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
sig(k32.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, P(W.DWORD))
sig(k32.CloseHandle, W.BOOL, W.HANDLE)
sig(dwm.DwmGetWindowAttribute, ctypes.c_long, H, W.DWORD, ctypes.c_void_p, W.DWORD)
sig(dwm.DwmSetWindowAttribute, ctypes.c_long, H, W.DWORD, ctypes.c_void_p, W.DWORD)
sig(dwm.DwmRegisterThumbnail, ctypes.c_long, H, H, P(W.HANDLE))
sig(dwm.DwmUnregisterThumbnail, ctypes.c_long, W.HANDLE)
sig(dwm.DwmUpdateThumbnailProperties, ctypes.c_long, W.HANDLE, P(THUMB))
sig(dwm.DwmQueryThumbnailSourceSize, ctypes.c_long, W.HANDLE, P(SIZE))


sig(u32.IsHungAppWindow, W.BOOL, H)
sig(u32.SetLayeredWindowAttributes, W.BOOL, H, W.COLORREF, W.BYTE, W.DWORD)
sig(u32.GetDC, W.HDC, H)
sig(u32.ReleaseDC, ctypes.c_int, H, W.HDC)
sig(u32.PrintWindow, W.BOOL, H, W.HDC, W.UINT)
sig(gdi.CreateCompatibleDC, W.HDC, W.HDC)
sig(gdi.CreateDIBSection, W.HBITMAP, W.HDC, ctypes.c_void_p, W.UINT, P(ctypes.c_void_p), W.HANDLE, W.DWORD)
sig(gdi.SelectObject, W.HGDIOBJ, W.HDC, W.HGDIOBJ)
sig(gdi.DeleteObject, W.BOOL, W.HGDIOBJ)
sig(gdi.DeleteDC, W.BOOL, W.HDC)


class BMI(ctypes.Structure):
    _fields_ = [("size", W.DWORD), ("w", W.LONG), ("h", W.LONG), ("planes", W.WORD),
                ("bits", W.WORD), ("rest", W.DWORD * 7)]


def capture(hwnd):
    """Snapshot of one window (even if covered). None if it can't be taken."""
    if u32.IsIconic(hwnd) or u32.IsHungAppWindow(hwnd):
        return None
    outer, seen = W.RECT(), W.RECT()
    u32.GetWindowRect(hwnd, ctypes.byref(outer))
    w, h = outer.right - outer.left, outer.bottom - outer.top
    if w < 50 or h < 50:
        return None
    screen = u32.GetDC(None)
    dc, bits = gdi.CreateCompatibleDC(screen), ctypes.c_void_p()
    info = BMI(size=40, w=w, h=-h, planes=1, bits=32)
    bmp = gdi.CreateDIBSection(screen, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
    image = None
    if bmp:
        old = gdi.SelectObject(dc, bmp)
        if u32.PrintWindow(hwnd, dc, 2):
            image = QImage(ctypes.string_at(bits, w * h * 4), w, h, QImage.Format_RGB32)
            if not dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(seen), 16):
                image = image.copy(seen.left - outer.left, seen.top - outer.top,
                                   seen.right - seen.left, seen.bottom - seen.top)
            image = image.scaledToWidth(640, Qt.SmoothTransformation)
        gdi.SelectObject(dc, old)
        gdi.DeleteObject(bmp)
    gdi.DeleteDC(dc)
    u32.ReleaseDC(None, screen)
    return image


def text(hwnd, fn=u32.GetWindowTextW):
    buf = ctypes.create_unicode_buffer(256)
    fn(hwnd, buf, 256)
    return buf.value


def exe_of(hwnd):
    pid, size = W.DWORD(), W.DWORD(520)
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc = k32.OpenProcess(0x1000, False, pid.value)
    if not proc:
        return str(hwnd)
    buf = ctypes.create_unicode_buffer(520)
    ok = k32.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size))
    k32.CloseHandle(proc)
    return buf.value if ok else str(hwnd)


def manageable(hwnd):
    if not u32.IsWindowVisible(hwnd) or u32.GetWindow(hwnd, 4):  # owned popup
        return False
    ex = u32.GetWindowLongW(hwnd, -20)
    if ex & 0x80 or ex & 0x8:  # tool window / always on top
        return False
    cloaked = W.DWORD()
    dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
    title = text(hwnd)
    return bool(title) and not cloaked.value and not any(w in title for w in IGNORE)


def windows():
    found = []

    def each(hwnd, _):
        if manageable(hwnd):
            found.append(hwnd)
        return True

    u32.EnumWindows(ENUM(each), 0)
    return found


class Overlay(QWidget):
    """Frameless, never takes focus, stays on top."""
    def __init__(self, translucent=False):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint |
                         Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        if translucent:
            self.setAttribute(Qt.WA_TranslucentBackground)
        self.hwnd = int(self.winId())
        ex = u32.GetWindowLongW(self.hwnd, -20)
        u32.SetWindowLongW(self.hwnd, -20, ex | 0x08000000 | 0x80)


class Card(Overlay):
    """A live DWM thumbnail: sharp, GPU scaled, no screenshots."""
    FOOT = 30

    def __init__(self, on_click=None, on_hover=None, translucent=False):
        super().__init__(translucent)
        self.on_click, self.on_hover = on_click, on_hover
        self.on_drag_drop = None
        self.src, self.thumb, self.icon, self.label = None, W.HANDLE(), None, ""
        self.home = QRect()
        self.drag_start = None
        self.drag_geometry = None
        self.dragging = False
        if not translucent:  # Windows 11 rounded corners (boxes tilted cards)
            pref = ctypes.c_int(2)
            dwm.DwmSetWindowAttribute(self.hwnd, 33, ctypes.byref(pref), 4)
        self.anim = QVariantAnimation(self, duration=ANIM_MS)
        self.anim.setEasingCurve(QEasingCurve.OutQuint)
        self.anim.valueChanged.connect(self.setGeometry)

    def set_source(self, src, icon, label):
        self.icon, self.label = icon, label
        if src != self.src:
            self.release()
            self.src = src
            dwm.DwmRegisterThumbnail(self.hwnd, src, ctypes.byref(self.thumb))
        self.fit()
        self.update()

    def release(self):
        if self.thumb:
            dwm.DwmUnregisterThumbnail(self.thumb)
        self.thumb, self.src = W.HANDLE(), None

    def fit(self):
        """Keep the source aspect ratio inside the area above the footer."""
        if not self.thumb:
            return
        rc, size = W.RECT(), SIZE()
        u32.GetClientRect(self.hwnd, ctypes.byref(rc))
        dwm.DwmQueryThumbnailSourceSize(self.thumb, ctypes.byref(size))
        areaW, areaH = rc.right - 12, rc.bottom - int(self.FOOT * self.devicePixelRatioF()) - 6
        if size.cx <= 0 or size.cy <= 0 or areaW <= 0 or areaH <= 0:
            return
        s = min(areaW / size.cx, areaH / size.cy)
        w, h = int(size.cx * s), int(size.cy * s)
        x, y = 6 + (areaW - w) // 2, 6 + (areaH - h) // 2
        props = THUMB(flags=0x1 | 0x4 | 0x8, dest=W.RECT(x, y, x + w, y + h),
                      opacity=255, visible=not u32.IsIconic(self.src))
        dwm.DwmUpdateThumbnailProperties(self.thumb, ctypes.byref(props))

    def fly(self, rect, start=None):
        self.home = QRect(rect)
        self.anim.stop()
        if start is not None:
            self.setGeometry(start)
        self.show()
        self.anim.setStartValue(self.geometry())
        self.anim.setEndValue(rect)
        self.anim.start()

    def resizeEvent(self, _):
        self.fit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#232428"))
        if self.icon:
            shot = TiltCard.shots.get(self.src, (0, None))[1]
            if self.src and u32.IsIconic(self.src) and shot:
                fit = shot.size().scaled(self.width() - 12, self.height() - self.FOOT - 6, Qt.KeepAspectRatio)
                p.drawImage(QRect((self.width() - fit.width()) // 2, 6, fit.width(), fit.height()), shot)
            elif self.src and u32.IsIconic(self.src):
                self.icon.paint(p, QRect(self.width() // 2 - 24, (self.height() - self.FOOT) // 2 - 24, 48, 48))
            self.icon.paint(p, QRect(10, self.height() - 25, 18, 18))
        p.setPen(QColor("#f2f2f4"))
        p.setFont(QFont("Segoe UI Variable Text", 9))
        room = self.width() - 44
        p.drawText(QRect(34, self.height() - self.FOOT, room, self.FOOT - 2), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.label, Qt.ElideRight, room))

    def enterEvent(self, _):
        if self.on_click and not self.dragging and self.anim.state() != QVariantAnimation.Running:
            self.anim.setDuration(140)
            self.anim.setStartValue(self.geometry())
            self.anim.setEndValue(self.home.adjusted(-5, -4, 5, 4))
            self.anim.start()
        if self.on_hover:
            self.on_hover()

    def leaveEvent(self, _):
        if self.dragging:
            return
        if self.on_click:
            self.anim.stop()
            self.anim.setStartValue(self.geometry())
            self.anim.setEndValue(self.home)
            self.anim.start()
            self.anim.setDuration(ANIM_MS)

    def mousePressEvent(self, event):
        if self.on_click and event.button() == Qt.MouseButton.LeftButton:
            self.anim.stop()
            self.drag_start = event.globalPosition().toPoint()
            self.drag_geometry = self.geometry()
            self.dragging = False

    def mouseMoveEvent(self, event):
        if self.drag_start is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        delta = event.globalPosition().toPoint() - self.drag_start
        if not self.dragging and delta.manhattanLength() >= QApplication.startDragDistance():
            self.dragging = True
        if self.dragging:
            self.move(self.drag_geometry.topLeft() + delta)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.drag_start is None:
            return
        was_dragging = self.dragging
        drop = event.globalPosition().toPoint()
        self.drag_start = self.drag_geometry = None
        self.dragging = False
        if was_dragging:
            if self.on_drag_drop and self.on_drag_drop(drop):
                self.on_click()
            else:
                self.fly(self.home)
        elif self.on_click:
            self.on_click()


class TiltCard(Card):
    """Side strip card: a snapshot drawn in perspective, like macOS."""
    shots = {}  # hwnd -> (time, image); keeps a picture after minimizing

    def __init__(self, on_click):
        super().__init__(on_click, translucent=True)
        self.behind = []  # other windows of the same app

    def set_stack(self, hwnds):
        self.behind = hwnds[:2]
        for h in self.behind:
            if h not in self.shots:
                image = capture(h)
                if image:
                    self.shots[h] = (time.monotonic(), image)
        self.update()

    def set_source(self, src, icon, label):
        self.src, self.icon = src, icon
        taken, image = self.shots.get(src, (0, None))
        if time.monotonic() - taken > 2.5:
            self.shots[src] = (time.monotonic(), capture(src) or image)
        self.update()

    def release(self):
        self.src = None

    def fit(self):
        pass

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        image = self.shots.get(self.src, (0, None))[1]
        areaW, areaH = self.width() - 24, self.height() - 24
        ratio = image.width() / image.height() if image else 1.6
        w = min(areaW, areaH * ratio)
        rect = QRect(int(-w / 2), int(-w / ratio / 2), int(w), int(w / ratio))
        tilt = QTransform().translate(self.width() / 2, self.height() / 2 - 4)
        tilt.rotate(-TILT, Qt.YAxis)  # right edge goes away from you
        p.setTransform(tilt)
        for n in range(len(self.behind), 0, -1):  # furthest window first
            back = rect.translated(-n * 6, -n * 6)
            layer = QPainterPath()
            layer.addRoundedRect(back, 10, 10)
            p.save()
            p.setClipPath(layer)
            p.fillRect(back, QColor("#34353b"))
            older = self.shots.get(self.behind[n - 1], (0, None))[1]
            if older:
                p.drawImage(back, older)
            p.fillRect(back, QColor(0, 0, 0, 60))
            p.restore()
            p.setPen(QPen(QColor(255, 255, 255, 60), 1))
            p.drawPath(layer)
        p.setPen(Qt.NoPen)
        for i in range(8, 0, -2):  # soft shadow
            p.setBrush(QColor(0, 0, 0, 16))
            p.drawRoundedRect(rect.adjusted(-i, -i + 4, i, i + 4), 12 + i, 12 + i)
        shape = QPainterPath()
        shape.addRoundedRect(rect, 10, 10)
        p.save()
        p.setClipPath(shape)
        p.fillRect(rect, QColor("#2a2b30"))
        if image:
            p.drawImage(rect, image)
        elif self.icon:
            self.icon.paint(p, QRect(-24, -24, 48, 48))
        p.restore()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.drawPath(shape)
        p.resetTransform()
        if self.icon:
            corner = tilt.map(rect.bottomLeft())
            size = 40
            spot = QRect(max(0, corner.x() - 12), min(self.height() - size, corner.y() - size // 2), size, size)
            p.drawPixmap(spot, self.icon.pixmap(256, 256))


class Backdrop(Overlay):
    def __init__(self, close):
        super().__init__(translucent=True)
        self.close_picker = close

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 120))

    def mousePressEvent(self, _):
        self.close_picker()


class Stage:
    def __init__(self):
        self.on, self.order, self.cards, self.picker = True, [], {}, []
        self.icons, self.groups = {}, {}
        self.window_anim, self.window_anim_target = None, None
        self.maximized_window = None
        self.peeking, self.tried, self.hidden = None, set(), set()
        self.drag_button_down = False
        self.drag_candidate = None
        self.drag_moved = False
        self.provider = QFileIconProvider()
        self.backdrop = Backdrop(self.close_picker)
        self.tray, self.tray_toggle = None, None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.create_tray_icon(), QApplication.instance())
            self.tray.setToolTip("ATHENA Stage Manager")
            self.tray_menu = QMenu()
            self.tray_toggle = QAction("Disable Stage Manager", self.tray_menu)
            self.tray_toggle.triggered.connect(self.toggle)
            self.tray_menu.addAction(self.tray_toggle)
            self.tray_menu.addSeparator()
            quit_action = QAction("Quit", self.tray_menu)
            quit_action.triggered.connect(QApplication.quit)
            self.tray_menu.addAction(quit_action)
            self.tray.setContextMenu(self.tray_menu)
            self.tray.activated.connect(self.tray_activated)
            self.tray.show()
        else:
            print("System tray is unavailable; Ctrl+Shift+S will disable Stage Manager")
        self.timer = QTimer(interval=350)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.pointer_timer = QTimer(interval=25)
        self.pointer_timer.timeout.connect(self.update_maximized_sidebar)
        self.pointer_timer.timeout.connect(self.track_window_drag)
        self.pointer_timer.start()

    def create_tray_icon(self):
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#8ab4f8"), 2))
        painter.setBrush(QColor("#20242b"))
        painter.drawRoundedRect(QRect(3, 3, 26, 26), 6, 6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#8ab4f8"))
        for x, y in ((8, 8), (17, 8), (8, 17), (17, 17)):
            painter.drawRoundedRect(QRect(x, y, 6, 6), 1, 1)
        painter.end()
        return QIcon(pixmap)

    def toggle(self):
        self.on = not self.on
        if self.tray_toggle:
            self.tray_toggle.setText("Disable Stage Manager" if self.on else "Enable Stage Manager")
        self.refresh()

    def disable(self):
        if self.on:
            self.on = False
            if self.tray_toggle:
                self.tray_toggle.setText("Enable Stage Manager")
            self.refresh()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle()

    def area(self):
        return QApplication.primaryScreen().availableGeometry()

    def sidebar_size(self, area, count):
        gap = 8
        count = max(1, count)
        available_height = area.height() - BOTTOM_GAP
        height = min(MAX_CARD_H, max(1, (available_height - gap * (count - 1)) // count))
        fit_width = max(MIN_CARD_W, int(max(1, height - 24) * 1.6 + 24))
        preferred_width = min(MAX_CARD_W, max(CARD_W, int(area.width() * .22)))
        return min(preferred_width, fit_width), height, gap

    def stage_x(self, area, width, sidebar_width=CARD_W):
        centered = area.center().x() - width // 2 + STAGE_SHIFT_X
        clear_of_sidebar = area.left() + 14 + sidebar_width + 24
        right_edge = area.left() + area.width() - width
        return min(max(centered, clear_of_sidebar), right_edge)

    def accepts_stage_drop(self, point):
        area = self.area()
        width, height = int(area.width() * STAGE_W), int(area.height() * STAGE_H)
        target = QRect(self.stage_x(area, width),
                       area.top() + (area.height() - BOTTOM_GAP - height) // 2,
                       width, height)
        return target.adjusted(-36, -36, 36, 36).contains(point)

    def accepts_sidebar_drop(self, point):
        return any(card.isVisible() and card.home.contains(point)
                   for card in self.cards.values())

    def track_window_drag(self):
        left_down = bool(u32.GetAsyncKeyState(0x01) & 0x8000)
        if left_down and not self.drag_button_down:
            hwnd = u32.GetForegroundWindow()
            rect = W.RECT()
            point = QCursor.pos()
            over_card = any(card.isVisible() and card.geometry().contains(point)
                            for card in self.cards.values())
            if not over_card and hwnd and manageable(hwnd) and not u32.IsIconic(hwnd) \
                    and u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                self.drag_candidate = (
                    hwnd, (rect.left, rect.top, rect.right, rect.bottom), point)
                self.drag_moved = False
                self.drag_pointer_moved = False
                self.drop_hover_key = None
                self.drop_hover_since = None
        elif left_down and self.drag_candidate:
            hwnd, start, start_point = self.drag_candidate
            rect = W.RECT()
            if u32.GetWindowRect(hwnd, ctypes.byref(rect)):
                same_size = (rect.right - rect.left == start[2] - start[0]
                             and rect.bottom - rect.top == start[3] - start[1])
                moved = abs(rect.left - start[0]) + abs(rect.top - start[1])
                self.drag_moved = self.drag_moved or (same_size and moved >= 8)
            point = QCursor.pos()
            delta = point - start_point
            self.drag_pointer_moved = self.drag_pointer_moved or (
                delta.manhattanLength() >= QApplication.startDragDistance())
            if self.drop_target is None and self.drag_pointer_moved and not self.drag_moved:
                target_key = next(
                    (key for key, card in self.cards.items()
                     if card.isVisible() and card.geometry().contains(point)
                     and card.src and card.src != hwnd),
                    None,
                )
                if target_key != self.drop_hover_key:
                    self.drop_hover_key = target_key
                    self.drop_hover_since = time.monotonic() if target_key else None
                elif target_key and time.monotonic() - self.drop_hover_since >= 0.6:
                    card = self.cards.get(target_key)
                    if card:
                        self.open_drop_target(card.src, card, hwnd)
            else:
                self.drop_hover_key = None
                self.drop_hover_since = None
        elif not left_down and self.drag_button_down and self.drag_candidate:
            hwnd, _, _ = self.drag_candidate
            point = QCursor.pos()
            if self.drop_target:
                target = self.drop_target
                rect = W.RECT()
                dropped_on_target = False
                if u32.IsWindow(target) and u32.GetWindowRect(target, ctypes.byref(rect)):
                    dpr = QApplication.primaryScreen().devicePixelRatio()
                    x, y = int(point.x() * dpr), int(point.y() * dpr)
                    dropped_on_target = rect.left <= x < rect.right and rect.top <= y < rect.bottom
                if dropped_on_target:
                    self.drop_finish_timer.start()
                else:
                    self.finish_drop_handoff(False)
            elif self.drag_moved and self.accepts_sidebar_drop(point) \
                    and hwnd == u32.GetForegroundWindow() and manageable(hwnd) \
                    and not u32.IsIconic(hwnd):
                image = capture(hwnd)
                if image:
                    TiltCard.shots[hwnd] = (time.monotonic(), image)
                u32.ShowWindow(hwnd, 7)
                self.hidden.add(hwnd)
            self.drag_candidate = None
            self.drag_moved = False
            self.drag_pointer_moved = False
            self.drop_hover_key = None
            self.drop_hover_since = None
        self.drag_button_down = left_down

    def open_drop_target(self, hwnd, card, source_hwnd):
        if not u32.IsWindow(hwnd) or u32.IsHungAppWindow(hwnd):
            return
        if source_hwnd != hwnd and u32.IsWindow(source_hwnd) \
                and not u32.IsIconic(source_hwnd) and not u32.IsHungAppWindow(source_hwnd):
            image = capture(source_hwnd)
            if image:
                TiltCard.shots[source_hwnd] = (time.monotonic(), image)
            u32.ShowWindowAsync(source_hwnd, 7)
            self.hidden.add(source_hwnd)
        self.drop_target = hwnd
        self.drop_source = source_hwnd
        self.drop_handoff_active = True
        self.to_minimize = []
        self.settle_window_animation()
        if self.peeking and self.peeking[0] == hwnd:
            self.end_peek(minimize=False)
        origin = QRect(card.geometry())
        self.close_picker()
        for sidebar_card in self.cards.values():
            sidebar_card.hide()
        area = self.area()
        width, height = int(area.width() * STAGE_W), int(area.height() * STAGE_H)
        target = QRect(self.stage_x(area, width, origin.width()),
                       area.top() + (area.height() - BOTTOM_GAP - height) // 2,
                       width, height)
        self.animate_window(hwnd, target, origin)

    def finish_drop_handoff(self, dropped=True):
        hwnd = self.drop_target
        if dropped and hwnd and self.window_anim and self.window_anim_target \
                and self.window_anim_target[0] == hwnd:
            self.drop_finish_timer.start(100)
            return
        self.drop_target = None
        self.drop_source = None
        self.drop_handoff_active = bool(
            not dropped and self.window_anim and self.window_anim_target
            and self.window_anim_target[0] == hwnd)
        self.refresh()

    def icon(self, exe):
        if exe not in self.icons:
            self.icons[exe] = self.provider.icon(QFileInfo(exe))
        return self.icons[exe]

    def name(self, exe, hwnds):
        if len(hwnds) > 1:
            return f"{os.path.basename(exe).removesuffix('.exe').title()}  ({len(hwnds)})"
        return text(hwnds[0])

    def fullscreen(self, hwnd):
        if not hwnd or text(hwnd, u32.GetClassNameW) in ("Progman", "WorkerW"):
            return False
        r, screen = W.RECT(), QApplication.primaryScreen()
        u32.GetWindowRect(hwnd, ctypes.byref(r))
        dpr, g = screen.devicePixelRatio(), screen.geometry()
        no_caption = (u32.GetWindowLongW(hwnd, -16) & 0xC00000) != 0xC00000
        return no_caption and r.left <= 0 and r.top <= 0 and r.right >= g.width() * dpr - 1 \
            and r.bottom >= g.height() * dpr - 1

    def refresh(self):
        fg = u32.GetForegroundWindow()
        if not self.on or self.fullscreen(fg):
            self.maximized_window = None
            self.hide_all()
            return
        if fg and u32.IsZoomed(fg):
            if self.maximized_window != fg:
                self.close_picker()
            self.maximized_window = fg
            self.update_maximized_sidebar()
            return
        self.maximized_window = None
        if self.picker:
            return
        live = windows()
        self.order = [h for h in self.order if h in live] + [h for h in live if h not in self.order]
        if fg in self.order:
            self.order.remove(fg)
            self.order.insert(0, fg)
        self.groups = {}
        for h in self.order:
            self.groups.setdefault(exe_of(h), []).append(h)
        self.layout_strip(fg)
        self.peek()

    def update_maximized_sidebar(self):
        hwnd = self.maximized_window
        if not self.on or not hwnd or hwnd != u32.GetForegroundWindow() or not u32.IsZoomed(hwnd):
            return
        area = self.area()
        sidebar_width = max([CARD_W] + [card.width() for card in self.cards.values()]) + 28
        sidebar_area = QRect(area.left(), area.top(), sidebar_width,
                             max(1, area.height() - BOTTOM_GAP))
        visible = sidebar_area.contains(QCursor.pos())
        for card in self.cards.values():
            if visible and not card.isVisible():
                card.show()
            elif not visible and card.isVisible():
                card.hide()

    def peek(self):
        """Photograph one never-seen minimized window: restore it invisibly, then minimize."""
        if self.peeking:
            return
        for h in self.order:
            if h in self.tried or h in TiltCard.shots and TiltCard.shots[h][1] or not u32.IsIconic(h):
                continue
            self.tried.add(h)
            ex = u32.GetWindowLongW(h, -20)
            if ex & 0x80000 or u32.IsHungAppWindow(h):
                continue
            u32.SetWindowLongW(h, -20, ex | 0x80000)
            if not u32.SetLayeredWindowAttributes(h, 0, 0, 2):  # e.g. admin window
                u32.SetWindowLongW(h, -20, ex)
                continue
            off = ctypes.c_int(1)
            dwm.DwmSetWindowAttribute(h, 3, ctypes.byref(off), 4)
            self.peeking = (h, ex)
            u32.ShowWindow(h, 4)  # show without taking focus
            QTimer.singleShot(300, self.end_peek)
            return

    def end_peek(self, minimize=True):
        if not self.peeking:
            return
        h, ex = self.peeking
        self.peeking = None
        try:
            TiltCard.shots[h] = (time.monotonic(), capture(h))
        finally:
            if minimize:
                u32.ShowWindow(h, 7)
            u32.SetLayeredWindowAttributes(h, 0, 255, 2)
            u32.SetWindowLongW(h, -20, ex)
            on = ctypes.c_int(0)
            dwm.DwmSetWindowAttribute(h, 3, ctypes.byref(on), 4)

    def layout_strip(self, fg):
        area = self.area()
        side = {k: [h for h in v if h != fg] for k, v in self.groups.items()}
        keys = [k for k in side if side[k]][:MAX_APPS]
        for k in [k for k in self.cards if k not in keys]:
            card = self.cards.pop(k)
            card.release()
            card.deleteLater()
        card_width, height, gap = self.sidebar_size(area, len(keys))
        used_height = len(keys) * height + max(0, len(keys) - 1) * gap
        top = area.top() + (area.height() - BOTTOM_GAP - used_height) // 2
        for i, k in enumerate(keys):
            rect = QRect(area.left() + 14, top + i * (height + gap), card_width, height)
            card, start = self.cards.get(k), None
            if card is None:
                card = self.cards[k] = TiltCard(lambda k=k: self.choose(k))
                card.on_drag_drop = self.accepts_stage_drop
                start = rect.translated(-card_width - 40, 0)
            wins = side[k]
            if start is not None or card.home != rect:
                card.fly(rect, start)
            card.set_source(wins[0], self.icon(k), self.name(k, wins))
            card.set_stack(wins[1:])
            card.show()

    def choose(self, key):
        wins = self.groups.get(key, [])
        if len(wins) == 1:
            self.open(wins[0], self.cards.get(key))
        elif wins:
            self.show_picker(key, wins[:6])

    def show_picker(self, key, wins):
        self.close_picker()
        area, icon = self.area(), self.icon(key)
        self.backdrop.setGeometry(area)
        self.backdrop.show()
        origin = self.cards[key].geometry() if key in self.cards else self.area()
        card_width, card_height, gap = self.sidebar_size(area, len(wins))
        big = Card()
        bw, bh = int(area.width() * .46), int(area.height() * .50)
        big.fly(QRect(self.stage_x(area, bw, card_width),
                      area.center().y() - bh // 2, bw, bh), origin)
        big.set_source(wins[0], icon, text(wins[0]))
        self.picker = [big]
        used_height = len(wins) * card_height + (len(wins) - 1) * gap
        top = area.top() + (area.height() - BOTTOM_GAP - used_height) // 2
        for i, hwnd in enumerate(wins):
            card = Card(on_hover=lambda h=hwnd: big.set_source(h, icon, text(h)))
            card.on_click = lambda h=hwnd, c=card: self.open(h, c)
            card.on_drag_drop = self.accepts_stage_drop
            card.fly(QRect(area.left() + 14, top + i * (card_height + gap),
                           card_width, card_height), origin)
            card.set_source(hwnd, icon, text(hwnd))
            self.picker.append(card)

    def close_picker(self):
        for card in self.picker:
            card.release()
            card.hide()
            card.deleteLater()
        self.picker = []
        self.backdrop.hide()

    def open(self, hwnd, origin=None):
        """Minimize the current window, then animate the selected one from its card."""
        self.settle_window_animation()
        if self.peeking and self.peeking[0] == hwnd:
            self.end_peek(minimize=False)
        source = QRect(origin.geometry()) if origin else None
        if origin:
            origin.hide()
        self.close_picker()
        current = u32.GetForegroundWindow()
        if CLEAR_STAGE and current and current != hwnd and not u32.IsIconic(current) \
                and manageable(current):
            image = capture(current)
            if image:
                TiltCard.shots[current] = (time.monotonic(), image)
            u32.ShowWindow(current, 7)
            self.hidden.add(current)
        area = self.area()
        w, h = int(area.width() * STAGE_W), int(area.height() * STAGE_H)
        target = QRect(self.stage_x(area, w, source.width() if source else CARD_W),
                       area.top() + (area.height() - BOTTOM_GAP - h) // 2, w, h)
        self.animate_window(hwnd, target, source)

    def settle_window_animation(self):
        if not self.window_anim:
            return
        self.window_anim.stop()
        if self.window_anim_target:
            hwnd, target = self.window_anim_target
            if not u32.SetWindowPos(hwnd, None, target.x(), target.y(), target.width(),
                                    target.height(), 0x0004 | 0x0010):
                print(f"Could not finish moving the selected window: {hwnd}")
        self.window_anim.deleteLater()
        self.window_anim = self.window_anim_target = None

    def animate_window(self, hwnd, target, source=None):
        dpr = QApplication.primaryScreen().devicePixelRatio()
        u32.ShowWindow(hwnd, 9)  # restore
        current = W.RECT()
        if not u32.GetWindowRect(hwnd, ctypes.byref(current)):
            print(f"Could not read the selected window position: {hwnd}")
            return
        if source:
            source_rect = QRect(*(int(v * dpr) for v in
                                  (source.x(), source.y(), source.width(), source.height())))
            if not u32.SetWindowPos(hwnd, None, source_rect.x(), source_rect.y(),
                                    source_rect.width(), source_rect.height(),
                                    0x0004 | 0x0010):
                print(f"Could not position the selected window at its sidebar card: {hwnd}")
            else:
                current = W.RECT()
                if not u32.GetWindowRect(hwnd, ctypes.byref(current)):
                    print(f"Could not read the selected window position: {hwnd}")
                    return
        if not u32.SetForegroundWindow(hwnd):
            u32.keybd_event(0x12, 0, 0, 0)  # Alt tap unlocks focus switching
            u32.keybd_event(0x12, 0, 2, 0)
            if not u32.SetForegroundWindow(hwnd):
                print(f"Could not bring the selected window to the foreground: {hwnd}")

        start = QRect(current.left, current.top, current.right - current.left,
                      current.bottom - current.top)
        end = QRect(*(int(v * dpr) for v in
                      (target.x(), target.y(), target.width(), target.height())))
        if start == end:
            self.finish_open(hwnd)
            return

        animation = self.window_anim = QVariantAnimation(duration=WINDOW_ANIM_MS)
        self.window_anim_target = (hwnd, end)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        animation.setStartValue(start)
        animation.setEndValue(end)

        def move(rect):
            if not u32.SetWindowPos(hwnd, None, rect.x(), rect.y(), rect.width(),
                                    rect.height(), 0x0004 | 0x0010):
                print(f"Could not animate the selected window position: {hwnd}")
                animation.stop()
                if self.window_anim is animation:
                    self.window_anim = self.window_anim_target = None
                animation.deleteLater()

        animation.valueChanged.connect(move)
        animation.finished.connect(lambda: self.finish_open(hwnd, animation))
        animation.start()

    def finish_open(self, hwnd, animation=None):
        if animation and self.window_anim is not animation:
            return
        if animation:
            self.window_anim = self.window_anim_target = None
            animation.deleteLater()
        if CLEAR_STAGE:
            for other in self.order:
                if other == hwnd or u32.IsIconic(other) or u32.IsHungAppWindow(other):
                    continue
                image = capture(other)  # picture first, then minimize
                if image:
                    TiltCard.shots[other] = (time.monotonic(), image)
                u32.ShowWindow(other, 7)
                self.hidden.add(other)

    def shutdown(self):
        self.end_peek()
        self.settle_window_animation()
        for h in self.hidden:
            if u32.IsIconic(h):
                u32.ShowWindow(h, 4)

    def hide_all(self):
        self.close_picker()
        for card in self.cards.values():
            card.hide()


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self, stage):
        super().__init__()
        self.stage = stage
        self.combo_down = False
        if not u32.RegisterHotKey(None, 1, 0x2 | 0x4 | 0x4000, ord("S")):
            print("Ctrl+Shift+S could not be registered; using key-state polling")
        self.poll_timer = QTimer(interval=25)
        self.poll_timer.timeout.connect(self.poll_combo)
        self.poll_timer.start()

    def poll_combo(self):
        ctrl = bool(u32.GetAsyncKeyState(0xA2) & 0x8000
                    or u32.GetAsyncKeyState(0xA3) & 0x8000)
        shift = bool(u32.GetAsyncKeyState(0xA0) & 0x8000
                     or u32.GetAsyncKeyState(0xA1) & 0x8000)
        pressed = ctrl and shift and bool(u32.GetAsyncKeyState(ord("S")) & 0x8000)
        if pressed and not self.combo_down:
            QApplication.quit()
        self.combo_down = pressed

    def nativeEventFilter(self, kind, message):
        msg = W.MSG.from_address(int(message))
        if msg.message == 0x0312 and msg.wParam == 1:
            QApplication.quit()
            return True, 0
        return False, 0

# ===== ATHENA LAG/CRASH FIX: paste ABOVE  if __name__ == "__main__":  =====
import faulthandler, queue, threading
from PySide6.QtCore import QObject, Signal

faulthandler.enable(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      "stage_crash.log"), "a"))
MAX_APPS = 8      # most recent apps in the side strip
SHOT_AGE = 4.0    # seconds before a side picture is refreshed
sig(u32.IsWindow, W.BOOL, H)
sig(u32.ShowWindowAsync, W.BOOL, H, ctypes.c_int)

_capture = capture


def capture(hwnd):
    image = _capture(hwnd)
    return image.copy() if image else None  # image owns its own pixels


class Snapper(QObject):
    """Takes pictures on a background thread so the UI never waits."""
    done = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.jobs, self.pending = queue.Queue(), set()
        threading.Thread(target=self.run, daemon=True).start()

    def request(self, hwnd):
        if hwnd not in self.pending:
            self.pending.add(hwnd)
            self.jobs.put(hwnd)

    def run(self):
        while True:
            hwnd = self.jobs.get()
            try:
                image = capture(hwnd)
            except Exception as error:
                print(f"Capture failed: {error}")
                image = None
            self.done.emit(hwnd, image)


def want(card, hwnd):
    if time.monotonic() - card.shots.get(hwnd, (0, None))[0] > SHOT_AGE and not u32.IsIconic(hwnd):
        card.snapper.request(hwnd)


def set_stack(self, hwnds):
    for h in hwnds[:2]:
        if h not in self.shots:
            want(self, h)
    if self.behind != hwnds[:2]:
        self.behind = hwnds[:2]
        self.update()


def set_source(self, src, icon, label):
    changed = src != self.src
    self.src, self.icon = src, icon
    want(self, src)
    if changed:
        self.update()


def got_shot(self, hwnd, image):
    self.snapper.pending.discard(hwnd)
    if not u32.IsWindow(hwnd):
        return
    old = TiltCard.shots.get(hwnd, (0, None))[1]
    TiltCard.shots[hwnd] = (time.monotonic(), image or old)
    for card in self.cards.values():
        if hwnd == card.src or hwnd in card.behind:
            card.update()


def minimize_next(self):
    """One window per tick, never all at once."""
    if not self.to_minimize:
        self.minimize_timer.stop()
        return
    h = self.to_minimize.pop()
    if u32.IsWindow(h) and h != u32.GetForegroundWindow() and not u32.IsIconic(h) \
            and not u32.IsHungAppWindow(h):
        u32.ShowWindowAsync(h, 7)
        self.hidden.add(h)


_init, _refresh, _peek = Stage.__init__, Stage.refresh, Stage.peek
_open, _shutdown = Stage.open, Stage.shutdown


def init(self):
    self.to_minimize = []
    self.drag_pointer_moved = False
    self.drop_hover_key = None
    self.drop_hover_since = None
    self.drop_target = None
    self.drop_source = None
    self.drop_handoff_active = False
    self.snapper = TiltCard.snapper = Snapper()
    self.snapper.done.connect(self.got_shot)
    self.minimize_timer = QTimer(interval=60)
    self.minimize_timer.timeout.connect(self.minimize_next)
    self.drop_finish_timer = QTimer()
    self.drop_finish_timer.setSingleShot(True)
    self.drop_finish_timer.setInterval(350)
    self.drop_finish_timer.timeout.connect(self.finish_drop_handoff)
    _init(self)


def refresh(self):
    if self.drop_target:
        for card in self.cards.values():
            card.hide()
        return
    if self.window_anim:  # no relayout during a transition
        return
    for h in [h for h in TiltCard.shots if not u32.IsWindow(h)]:
        del TiltCard.shots[h]
    _refresh(self)


def peek(self):
    if not self.to_minimize and not self.window_anim:
        _peek(self)


def open_window(self, hwnd, origin=None):
    if u32.IsHungAppWindow(hwnd):
        return
    self.to_minimize = []
    _open(self, hwnd, origin)


def animate_window(self, hwnd, target, source=None):
    """Resize once, then only move: heavy apps no longer redraw every frame."""
    dpr = QApplication.primaryScreen().devicePixelRatio()
    u32.ShowWindow(hwnd, 9)
    current = W.RECT()
    if not u32.GetWindowRect(hwnd, ctypes.byref(current)):
        return
    end = QRect(*(int(v * dpr) for v in
                  (target.x(), target.y(), target.width(), target.height())))
    start = source.topLeft() * dpr if source else QRect(current.left, current.top, 1, 1).topLeft()
    u32.SetWindowPos(hwnd, None, start.x(), start.y(), end.width(), end.height(),
                     0x0004 | 0x0010 | 0x4000)
    if not u32.SetForegroundWindow(hwnd):
        u32.keybd_event(0x12, 0, 0, 0)
        u32.keybd_event(0x12, 0, 2, 0)
        u32.SetForegroundWindow(hwnd)
    animation = self.window_anim = QVariantAnimation(duration=WINDOW_ANIM_MS)
    self.window_anim_target = (hwnd, end)
    animation.setEasingCurve(QEasingCurve.OutCubic)
    animation.setStartValue(start)
    animation.setEndValue(end.topLeft())
    animation.valueChanged.connect(lambda pt: u32.SetWindowPos(
        hwnd, None, pt.x(), pt.y(), 0, 0, 0x0001 | 0x0004 | 0x0010 | 0x4000))
    animation.finished.connect(lambda: self.finish_open(hwnd, animation))
    animation.start()


def finish_open(self, hwnd, animation=None):
    if animation:
        if self.window_anim is not animation:
            return
        self.window_anim = self.window_anim_target = None
        animation.deleteLater()
    if self.drop_handoff_active:
        self.to_minimize = []
        if self.drop_target is None:
            self.drop_handoff_active = False
        return
    if CLEAR_STAGE:
        self.to_minimize = [h for h in self.order if h != hwnd]
        self.minimize_timer.start()


def shutdown(self):
    self.to_minimize = []
    _shutdown(self)


TiltCard.set_stack, TiltCard.set_source = set_stack, set_source
Stage.__init__, Stage.got_shot, Stage.minimize_next = init, got_shot, minimize_next
Stage.refresh, Stage.peek, Stage.open = refresh, peek, open_window
Stage.animate_window, Stage.finish_open, Stage.shutdown = animate_window, finish_open, shutdown
# ===== FIX END =====

if __name__ == "__main__":
    if k32.CreateMutexW(None, False, "AthenaStageManager") and k32.GetLastError() == 183:
        sys.exit("Stage Manager is already running")
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    stage = Stage()
    hotkeys = Hotkeys(stage)
    app.installNativeEventFilter(hotkeys)
    app.aboutToQuit.connect(stage.shutdown)
    stage.refresh()
    sys.exit(app.exec())