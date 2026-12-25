# -*- coding: utf-8 -*-
"""捷连校园 CampusLink —— Win32 原生界面层（纯标准库 ctypes）。

配合 campus_login.py（核心逻辑）使用；入口为 App(cfg).run()。
"""
import ctypes
import queue
import threading
import time
import urllib.parse
import webbrowser

from campus_login import (
    APP_DIR,
    APP_NAME,
    APP_NAME_EN,
    APP_TAGLINE,
    APP_VERSION,
    MUTEX_NAME,
    LoginResult,
    credentials_ready,
    do_login,
    browser_fallback,
    dump_portal,
    is_online,
    resource_path,
    save_config,
    set_autostart,
    write_log,
)

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
                             ctypes.c_size_t, ctypes.c_ssize_t)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint), ("style", ctypes.c_uint),
        ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p), ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", ctypes.c_void_p),
    ]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t), ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint32), ("pt", ctypes.c_long * 2)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("hWnd", ctypes.c_void_p),
                ("uID", ctypes.c_uint32), ("uFlags", ctypes.c_uint32),
                ("uCallbackMessage", ctypes.c_uint32), ("hIcon", ctypes.c_void_p),
                ("szTip", ctypes.c_wchar * 128), ("dwState", ctypes.c_uint32),
                ("dwStateMask", ctypes.c_uint32), ("szInfo", ctypes.c_wchar * 256),
                ("uTimeout", ctypes.c_uint32), ("szInfoTitle", ctypes.c_wchar * 64),
                ("dwInfoFlags", ctypes.c_uint32), ("guidItem", ctypes.c_byte * 16),
                ("hBalloonIcon", ctypes.c_void_p)]


P = ctypes.c_void_p
U = ctypes.c_uint
I = ctypes.c_int

# ---- Win32 函数签名（64 位下必须全部声明，否则句柄会被截断） ----
user32.CreateWindowExW.argtypes = [U, ctypes.c_wchar_p, ctypes.c_wchar_p, U, I, I, I, I, P, P, P, P]
user32.CreateWindowExW.restype = P
gdi32.CreateFontW.argtypes = [I, I, I, I, I, U, U, U, U, U, U, U, U, ctypes.c_wchar_p]
gdi32.CreateFontW.restype = P
user32.SendMessageW.argtypes = [P, U, ctypes.c_size_t, ctypes.c_ssize_t]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.PostMessageW.argtypes = [P, U, ctypes.c_size_t, ctypes.c_ssize_t]
user32.PostMessageW.restype = I
user32.DefWindowProcW.argtypes = [P, U, ctypes.c_size_t, ctypes.c_ssize_t]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = ctypes.c_ushort
kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
kernel32.GetModuleHandleW.restype = P
kernel32.CreateMutexW.argtypes = [P, I, ctypes.c_wchar_p]
kernel32.CreateMutexW.restype = P
kernel32.CloseHandle.argtypes = [P]
user32.LoadIconW.argtypes = [P, P]
user32.LoadIconW.restype = P
user32.LoadCursorW.argtypes = [P, P]
user32.LoadCursorW.restype = P
user32.LoadImageW.argtypes = [P, ctypes.c_wchar_p, U, I, I, U]
user32.LoadImageW.restype = P
user32.GetSystemMetrics.argtypes = [I]
user32.GetSystemMetrics.restype = I
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), P, U, U]
user32.GetMessageW.restype = ctypes.c_ssize_t
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.ShowWindow.argtypes = [P, I]
user32.UpdateWindow.argtypes = [P]
user32.SetForegroundWindow.argtypes = [P]
user32.InvalidateRect.argtypes = [P, ctypes.POINTER(RECT), I]
user32.DestroyWindow.argtypes = [P]
user32.DestroyWindow.restype = I
user32.PostQuitMessage.argtypes = [I]
user32.CreatePopupMenu.restype = P
user32.AppendMenuW.argtypes = [P, U, ctypes.c_size_t, ctypes.c_wchar_p]
user32.TrackPopupMenu.argtypes = [P, U, I, I, I, P, P]
user32.TrackPopupMenu.restype = I
user32.DestroyMenu.argtypes = [P]
user32.GetCursorPos.argtypes = [ctypes.POINTER(ctypes.c_long * 2)]
user32.EnableWindow.argtypes = [P, I]
user32.SetFocus.argtypes = [P]
user32.GetWindowTextLengthW.argtypes = [P]
user32.GetWindowTextLengthW.restype = I
user32.GetWindowTextW.argtypes = [P, ctypes.c_wchar_p, I]
user32.GetWindowTextW.restype = I
user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
user32.FindWindowW.restype = P
user32.RegisterWindowMessageW.argtypes = [ctypes.c_wchar_p]
user32.RegisterWindowMessageW.restype = U
user32.SetTimer.argtypes = [P, ctypes.c_size_t, U, P]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [P, ctypes.c_size_t]
user32.MessageBoxW.argtypes = [P, ctypes.c_wchar_p, ctypes.c_wchar_p, U]
user32.MessageBoxW.restype = I
user32.OpenClipboard.argtypes = [P]
user32.OpenClipboard.restype = I
user32.EmptyClipboard.restype = I
user32.SetClipboardData.argtypes = [U, P]
user32.SetClipboardData.restype = P
user32.CloseClipboard.restype = I
kernel32.GlobalAlloc.argtypes = [U, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = P
kernel32.GlobalLock.argtypes = [P]
kernel32.GlobalLock.restype = P
kernel32.GlobalUnlock.argtypes = [P]
kernel32.GlobalFree.argtypes = [P]
gdi32.CreateSolidBrush.argtypes = [U]
gdi32.CreateSolidBrush.restype = P
gdi32.SetTextColor.argtypes = [P, U]
gdi32.SetBkMode.argtypes = [P, I]
shell32.Shell_NotifyIconW.argtypes = [U, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = I

WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_TABSTOP = 0x00010000
WS_VSCROLL = 0x00200000
ES_PASSWORD = 0x0020
ES_AUTOHSCROLL = 0x0080
ES_READONLY = 0x0800
ES_MULTILINE = 0x0004
ES_AUTOVSCROLL = 0x0040
BS_DEFPUSHBUTTON = 0x0001
BS_AUTOCHECKBOX = 0x0003
SS_LEFT = 0x0000
SS_RIGHT = 0x0002
SS_ETCHEDHORZ = 0x0010
CBS_DROPDOWNLIST = 0x0003
CB_ADDSTRING = 0x0143
CB_SETCURSEL = 0x014E
CB_GETCURSEL = 0x0147
BM_GETCHECK = 0x00F0
BM_SETCHECK = 0x00F1
BST_CHECKED = 1
WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_SETFONT = 0x0030
EM_SETSEL = 0x00B1
EM_SCROLLCARET = 0x00B7
EM_SETPASSWORDCHAR = 0x00CC
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_TIMER = 0x0113
WM_COMMAND = 0x0111
WM_CTLCOLORSTATIC = 0x0138
WM_APP_LOGIN_DONE = 0x8001
WM_APP_TRAY = 0x8002
WM_APP_STATUS = 0x8004
WM_APP_TRIGGER_LOGIN = 0x8005
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
NIIF_INFO, NIIF_WARNING = 1, 2
LR_LOADFROMFILE = 0x0010
IMAGE_ICON = 1
IDI_APPLICATION = 32512
IDC_ARROW = 32512
SW_HIDE, SW_SHOWNORMAL = 0, 1
MB_OK = 0
MB_ICONINFORMATION = 0x40
TPM_RETURNCMD = 0x0100
TPM_LEFTBUTTON = 0x0000
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
WS_EX_CLIENTEDGE = 0x00000200
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

CLASS_NAME = "CampusLinkMainWindow"
WINDOW_TITLE = f"{APP_NAME} {APP_NAME_EN}"
TIMER_LOG = 1


def enable_dpi_awareness():
    """进程级 DPI 感知，避免高缩放比下界面被位图拉伸发糊。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


enable_dpi_awareness()


class App:
    """捷连校园主窗口：状态卡 + 主操作 + 设置 + 日志 + 托盘常驻。"""

    W, H = 520, 716

    ID_USER, ID_PASS, ID_ISP, ID_PORTAL = 101, 102, 103, 104
    ID_BTN_LOGIN, ID_BTN_BROWSER, ID_BTN_DIAG, ID_BTN_OPEN, ID_BTN_ABOUT = 201, 202, 203, 204, 205
    ID_AUTO, ID_AUTOSTART, ID_SAVE, ID_SHOW_PWD, ID_BTN_COPY, ID_BTN_CLEAR = 206, 207, 208, 209, 210, 211
    ID_STATUS, ID_STATUS_SUB, ID_STATUS_BG, ID_LOG = 301, 302, 303, 304
    ID_SUBTITLE, ID_VERSION, ID_TIP, ID_LOG_TITLE = 401, 402, 403, 404

    # 颜色（COLORREF = 0x00BBGGRR）
    C_BG = 0xFBF7F5      # #F5F7FB
    C_CARD = 0xFFF3ED    # #EDF3FF
    C_TEXT = 0x2A170F    # #0F172A
    C_MUTED = 0x8B7464   # #64748B
    C_FAINT = 0xB8A394   # #94A3B8
    C_BLUE = 0xEB6325    # #2563EB
    C_GREEN = 0x3D8015   # #15803D
    C_ORANGE = 0x0953B4  # #B45309
    C_RED = 0x2626DC     # #DC2626

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.hwnd = None
        self.ctrls = {}
        self.hicon = None
        self.busy = False
        self.last_result = None
        self.tray_added = False
        self._quitting = False
        self._status_color = self.C_BLUE
        self._pending_status = (None, None, None)
        self._log_q: queue.Queue = queue.Queue(maxsize=800)
        self._log_lines: list[str] = []
        self._log_dirty = False
        self._gray_ids = {self.ID_SUBTITLE, self.ID_VERSION, self.ID_TIP,
                          self.ID_LOG_TITLE, self.ID_STATUS_SUB}
        self.brush_bg = gdi32.CreateSolidBrush(self.C_BG)
        self.brush_white = gdi32.CreateSolidBrush(0xFFFFFF)
        self.brush_card = gdi32.CreateSolidBrush(self.C_CARD)
        try:
            user32.GetDpiForSystem.restype = U
            dpi = int(user32.GetDpiForSystem() or 96)
        except Exception:
            dpi = 96
        self._scale = max(1.0, min(3.0, dpi / 96.0))
        self.font_title = gdi32.CreateFontW(-self.s(30), 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
        self.font_big = gdi32.CreateFontW(-self.s(22), 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
        self.font = gdi32.CreateFontW(-self.s(15), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
        self.font_small = gdi32.CreateFontW(-self.s(13), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
        self.wndproc = WNDPROC(self._wndproc)

    def s(self, v):
        """逻辑像素 -> 物理像素（按系统 DPI 缩放）。"""
        return int(round(v * self._scale))

    # ------------------------------------------------------------------
    # 控件辅助
    # ------------------------------------------------------------------
    def ctrl(self, cls, text, x, y, w, h, cid, style=0, font=None, ex=0):
        x, y, w, h = self.s(x), self.s(y), self.s(w), self.s(h)
        hw = user32.CreateWindowExW(ex, cls, text, WS_CHILD | WS_VISIBLE | style,
                                    x, y, w, h, self.hwnd, ctypes.c_void_p(cid), None, None)
        if font:
            user32.SendMessageW(hw, WM_SETFONT, font, 1)
        if cid is not None:
            self.ctrls[cid] = hw
        return hw

    def label(self, text, x, y, w, h, cid=None, font=None, style=SS_LEFT):
        return self.ctrl("STATIC", text, x, y, w, h, cid, style, font or self.font)

    def set_text(self, cid, text):
        hw = self.ctrls.get(cid)
        if hw:
            buf = ctypes.create_unicode_buffer(str(text))
            user32.SendMessageW(hw, WM_SETTEXT, 0, ctypes.addressof(buf))

    def get_text(self, cid) -> str:
        hw = self.ctrls.get(cid)
        if not hw:
            return ""
        n = user32.GetWindowTextLengthW(hw)
        buf = ctypes.create_unicode_buffer(max(n + 2, 4))
        user32.GetWindowTextW(hw, buf, len(buf))
        return buf.value

    def _build_ui(self):
        c = self.cfg
        W = self.W
        # ---- 顶部品牌区 ----
        self.label(APP_NAME, 24, 16, 300, 40, font=self.font_title)
        self.label(APP_TAGLINE, 24, 58, 360, 20, cid=self.ID_SUBTITLE,
                   font=self.font_small, style=SS_LEFT)
        self.label(f"v{APP_VERSION} · 免费使用", W - 24 - 180, 22, 180, 20,
                   cid=self.ID_VERSION, font=self.font_small, style=SS_RIGHT)
        self.ctrl("STATIC", "", 24, 86, W - 48, 1, None, SS_ETCHEDHORZ)

        # ---- 状态卡 ----
        self.ctrl("STATIC", "", 24, 98, W - 48, 84, self.ID_STATUS_BG, SS_LEFT)
        self.ctrl("STATIC", "● 正在检测网络…", 40, 110, W - 80, 34,
                  self.ID_STATUS, SS_LEFT, self.font_big)
        self.ctrl("STATIC", "正在检查网络连通性…", 40, 146, W - 80, 22,
                  self.ID_STATUS_SUB, SS_LEFT, self.font_small)

        # ---- 主操作 ----
        self.ctrl("BUTTON", "一 键 登 录", 24, 196, 296, 46, self.ID_BTN_LOGIN,
                  BS_DEFPUSHBUTTON | WS_TABSTOP, self.font_big)
        self.ctrl("BUTTON", "浏览器登录", 332, 196, W - 24 - 332, 46, self.ID_BTN_BROWSER,
                  WS_TABSTOP, self.font)

        # ---- 设置区 ----
        row = 258
        self.label("账号", 24, row + 5, 56, 22, font=self.font)
        self.ctrl("EDIT", str(c.get("user", "")), 84, row, W - 24 - 84, 30, self.ID_USER,
                  ES_AUTOHSCROLL | WS_TABSTOP, self.font, ex=WS_EX_CLIENTEDGE)
        row += 38
        self.label("密码", 24, row + 5, 56, 22, font=self.font)
        self.ctrl("EDIT", str(c.get("password", "")), 84, row, 328, 30, self.ID_PASS,
                  ES_PASSWORD | ES_AUTOHSCROLL | WS_TABSTOP, self.font, ex=WS_EX_CLIENTEDGE)
        self.ctrl("BUTTON", "显示密码", 420, row + 3, 76, 24, self.ID_SHOW_PWD,
                  BS_AUTOCHECKBOX | WS_TABSTOP, self.font_small)
        row += 38
        self.label("运营商", 24, row + 5, 56, 22, font=self.font)
        isp = self.ctrl("COMBOBOX", "", 84, row, 136, 200, self.ID_ISP,
                        CBS_DROPDOWNLIST | WS_TABSTOP, self.font)
        for item in ("移动", "联通", "电信", "校园网"):
            buf = ctypes.create_unicode_buffer(item)
            user32.SendMessageW(isp, CB_ADDSTRING, 0, ctypes.addressof(buf))
        isps = ("移动", "联通", "电信", "校园网")
        idx = isps.index(c["isp"]) if c.get("isp") in isps else 0
        user32.SendMessageW(isp, CB_SETCURSEL, idx, 0)
        self.ctrl("BUTTON", "诊断", 232, row, 80, 30, self.ID_BTN_DIAG, WS_TABSTOP, self.font_small)
        self.ctrl("BUTTON", "打开门户", 320, row, 96, 30, self.ID_BTN_OPEN, WS_TABSTOP, self.font_small)
        self.ctrl("BUTTON", "关于", 424, row, 72, 30, self.ID_BTN_ABOUT, WS_TABSTOP, self.font_small)
        row += 38
        self.label("门户", 24, row + 5, 56, 22, font=self.font)
        self.ctrl("EDIT", str(c.get("portal", "")), 84, row, W - 24 - 84, 30, self.ID_PORTAL,
                  ES_AUTOHSCROLL | WS_TABSTOP, self.font, ex=WS_EX_CLIENTEDGE)
        row += 44
        self.ctrl("BUTTON", "断线自动重连", 24, row, 132, 26, self.ID_AUTO,
                  BS_AUTOCHECKBOX | WS_TABSTOP, self.font_small)
        user32.SendMessageW(self.ctrls[self.ID_AUTO], BM_SETCHECK,
                            BST_CHECKED if c.get("auto_reconnect", True) else 0, 0)
        self.ctrl("BUTTON", "开机自启", 164, row, 96, 26, self.ID_AUTOSTART,
                  BS_AUTOCHECKBOX | WS_TABSTOP, self.font_small)
        user32.SendMessageW(self.ctrls[self.ID_AUTOSTART], BM_SETCHECK,
                            BST_CHECKED if c.get("auto_start", False) else 0, 0)
        self.ctrl("BUTTON", "保存设置", W - 24 - 112, row - 2, 112, 30, self.ID_SAVE,
                  WS_TABSTOP, self.font_small)

        # ---- 日志区 ----
        self.label("运行日志", 24, 464, 120, 20, cid=self.ID_LOG_TITLE,
                   font=self.font_small, style=SS_LEFT)
        self.ctrl("BUTTON", "复制", W - 24 - 56, 458, 56, 26, self.ID_BTN_COPY,
                  WS_TABSTOP, self.font_small)
        self.ctrl("BUTTON", "清空", W - 24 - 56 - 64, 458, 56, 26, self.ID_BTN_CLEAR,
                  WS_TABSTOP, self.font_small)
        self.ctrl("EDIT", "", 24, 490, W - 48, 150, self.ID_LOG,
                  ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL | WS_TABSTOP,
                  self.font_small, ex=WS_EX_CLIENTEDGE)
        self.label("关闭窗口会最小化到托盘继续守护网络；右键托盘图标可重新打开或退出。",
                   24, 650, W - 48, 22, cid=self.ID_TIP, font=self.font_small, style=SS_LEFT)

    # ------------------------------------------------------------------
    # 状态与日志（线程安全）
    # ------------------------------------------------------------------
    def _set_status(self, text, color, sub=""):
        self._pending_status = (text, color, sub)
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_APP_STATUS, 0, 0)

    def _set_sub(self, sub):
        self._pending_status = (None, None, sub)
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_APP_STATUS, 0, 0)

    def _apply_status(self, hwnd):
        text, color, sub = self._pending_status
        if text is not None:
            self.set_text(self.ID_STATUS, text)
            if color is not None:
                self._status_color = color
            hw = self.ctrls.get(self.ID_STATUS)
            if hw:
                user32.InvalidateRect(hw, None, 1)
        if sub is not None:
            self.set_text(self.ID_STATUS_SUB, sub)
        self._pending_status = (None, None, None)

    def log(self, msg):
        """任意线程可调用：写磁盘日志并入队，由 UI 线程定时刷新。"""
        try:
            write_log(msg)
        except Exception:
            pass
        try:
            self._log_q.put_nowait(msg)
        except queue.Full:
            try:
                self._log_q.get_nowait()
            except Exception:
                pass
            try:
                self._log_q.put_nowait(msg)
            except Exception:
                pass

    def _pump_log(self):
        dirty = False
        while True:
            try:
                msg = self._log_q.get_nowait()
            except queue.Empty:
                break
            self._log_lines.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
            dirty = True
        if not dirty and not self._log_dirty:
            return
        if len(self._log_lines) > 400:
            self._log_lines = self._log_lines[-400:]
        self._log_dirty = False
        hw = self.ctrls.get(self.ID_LOG)
        if hw:
            text = "\r\n".join(self._log_lines)
            buf = ctypes.create_unicode_buffer(text)
            user32.SendMessageW(hw, WM_SETTEXT, 0, ctypes.addressof(buf))
            user32.SendMessageW(hw, EM_SETSEL, len(text), len(text))
            user32.SendMessageW(hw, EM_SCROLLCARET, 0, 0)

    def _enable(self, cid, enable):
        hw = self.ctrls.get(cid)
        if hw:
            user32.EnableWindow(hw, 1 if enable else 0)

    def _set_busy(self, busy):
        self.busy = busy
        self._enable(self.ID_BTN_LOGIN, not busy)
        self._enable(self.ID_BTN_BROWSER, not busy)
        self._enable(self.ID_BTN_DIAG, not busy)

    # ------------------------------------------------------------------
    # 配置读写
    # ------------------------------------------------------------------
    def _read_cfg_from_ui(self) -> dict:
        c = dict(self.cfg)
        isps = ("移动", "联通", "电信", "校园网")
        idx = -1
        if self.ctrls.get(self.ID_ISP):
            idx = user32.SendMessageW(self.ctrls[self.ID_ISP], CB_GETCURSEL, 0, 0)
        c["user"] = self.get_text(self.ID_USER).strip()
        c["password"] = self.get_text(self.ID_PASS)
        c["portal"] = self.get_text(self.ID_PORTAL).strip()
        c["isp"] = isps[idx] if 0 <= idx < len(isps) else "移动"
        if self.ctrls.get(self.ID_AUTO):
            c["auto_reconnect"] = user32.SendMessageW(self.ctrls[self.ID_AUTO], BM_GETCHECK, 0, 0) == BST_CHECKED
        if self.ctrls.get(self.ID_AUTOSTART):
            c["auto_start"] = user32.SendMessageW(self.ctrls[self.ID_AUTOSTART], BM_GETCHECK, 0, 0) == BST_CHECKED
        return c

    def _save_settings(self):
        cfg = self._read_cfg_from_ui()
        self.cfg = cfg
        try:
            save_config(cfg)
        except Exception as e:
            self.log(f"保存配置失败: {type(e).__name__}: {e}")
            self._set_sub("保存失败，请查看日志")
            return
        self.log("设置已保存（密码已使用 Windows DPAPI 加密存储）。")
        self._set_sub("设置已保存")

    def _on_option_changed(self):
        cfg = self._read_cfg_from_ui()
        self.cfg = cfg
        try:
            save_config(cfg)
        except Exception as e:
            self.log(f"保存配置失败: {type(e).__name__}: {e}")
        if not cfg.get("auto_reconnect", True):
            self.log("断线自动重连已关闭。")
        if cfg.get("auto_start"):
            ok = set_autostart(True)
            self.log("开机自启已开启。" if ok else "开机自启设置失败（写入注册表被拒绝）。")
        else:
            ok = set_autostart(False)
            self.log("开机自启已关闭。" if ok else "关闭开机自启失败（写入注册表被拒绝）。")

    def _toggle_password(self):
        hw = self.ctrls.get(self.ID_PASS)
        if not hw:
            return
        show = user32.SendMessageW(self.ctrls[self.ID_SHOW_PWD], BM_GETCHECK, 0, 0) == BST_CHECKED
        user32.SendMessageW(hw, EM_SETPASSWORDCHAR, 0 if show else ord("*"), 0)
        user32.InvalidateRect(hw, None, 1)

    # ------------------------------------------------------------------
    # 托盘
    # ------------------------------------------------------------------
    def _make_hicon(self):
        h = None
        try:
            ico = resource_path("assets/campuslink.ico")
            if ico.exists():
                h = user32.LoadImageW(None, str(ico), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
        except Exception:
            h = None
        return h or user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

    def _add_tray(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP
        nid.uCallbackMessage = WM_APP_TRAY
        nid.hIcon = self.hicon
        nid.szTip = f"{APP_NAME} - 点击打开"
        self.tray_added = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))

    def _tray_tip(self, text):
        if not self.tray_added or not self.hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_TIP
        nid.szTip = text[:120]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _tray_balloon(self, title, text):
        if not self.tray_added or not self.hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title[:60]
        nid.szInfo = text[:250]
        nid.dwInfoFlags = NIIF_INFO
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _show_main(self):
        if self.hwnd:
            user32.ShowWindow(self.hwnd, SW_SHOWNORMAL)
            user32.SetForegroundWindow(self.hwnd)

    def _tray_menu(self):
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, 1, "一键登录")
        user32.AppendMenuW(menu, MF_STRING, 2, "显示主窗口")
        user32.AppendMenuW(menu, MF_STRING, 3, "检测网络")
        user32.AppendMenuW(menu, MF_STRING, 4, "导出诊断")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, 5, "退出")
        pt = (ctypes.c_long * 2)()
        user32.GetCursorPos(pt)
        user32.SetForegroundWindow(self.hwnd)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        cmd = user32.TrackPopupMenu(menu, TPM_RETURNCMD | TPM_LEFTBUTTON,
                                    pt[0], pt[1], 0, self.hwnd, None)
        user32.DestroyMenu(menu)
        if cmd == 1:
            self._start_login(False)
        elif cmd == 2:
            self._show_main()
        elif cmd == 3:
            self._do_check()
        elif cmd == 4:
            self._do_diag()
        elif cmd == 5:
            self._quit_app()

    def _quit_app(self):
        self._quitting = True
        self.cfg = dict(self.cfg)
        self.cfg["auto_reconnect"] = False  # 仅本次进程内存生效，不写回配置
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def _hide_to_tray(self):
        user32.ShowWindow(self.hwnd, SW_HIDE)
        if not self.cfg.get("close_hint_shown"):
            self.cfg["close_hint_shown"] = True
            try:
                save_config(self.cfg)
            except Exception:
                pass
            self._tray_balloon(f"{APP_NAME} 仍在后台运行",
                               "窗口已最小化到托盘。双击托盘图标重新打开，右键可退出。")
        self.log("窗口已最小化到系统托盘。")

    # ------------------------------------------------------------------
    # 登录 / 检测 / 诊断
    # ------------------------------------------------------------------
    def _start_login(self, force_browser=False):
        if self.busy or self._quitting:
            return
        cfg = self._read_cfg_from_ui() if self.hwnd else dict(self.cfg)
        self.cfg = cfg
        if not credentials_ready(cfg):
            self._set_status("● 请先完成账号配置", self.C_ORANGE,
                             "填写账号和密码，点击「保存设置」后再登录")
            self.log("尚未填写账号或密码，已取消登录。")
            if self.hwnd and self.ctrls.get(self.ID_USER):
                user32.SetFocus(self.ctrls[self.ID_USER])
            return
        try:
            save_config(cfg)
        except Exception as e:
            self.log(f"保存配置失败: {type(e).__name__}: {e}")
        self._set_busy(True)
        if force_browser:
            self._set_status("● 正在打开浏览器…", self.C_BLUE, "使用 Edge 运行门户页面并自动填表")
            self.log("启动浏览器自动登录...")
        else:
            self._set_status("● 正在登录…", self.C_BLUE, "正在检测网络并完成认证")
            self.log("开始登录流程...")
        self._tray_tip(f"{APP_NAME} - 正在认证…")
        threading.Thread(target=self._worker, args=(dict(cfg), False, force_browser),
                         daemon=True).start()

    def _worker(self, cfg, silent, force_browser):
        def bg_log(msg):
            write_log(msg)
            if not silent:
                try:
                    self._log_q.put_nowait(msg)
                except Exception:
                    pass

        try:
            if force_browser:
                res = browser_fallback(cfg, log=bg_log, reason="手动指定浏览器登录")
            else:
                res = do_login(cfg, log=bg_log)
        except Exception as e:
            res = LoginResult(False, f"程序异常: {type(e).__name__}: {e}")
        self.last_result = res
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_APP_LOGIN_DONE, 0, 0)

    def _on_login_done(self):
        self._set_busy(False)
        res = self.last_result
        if not res:
            return
        if res.ok:
            tail = " · 断线自动重连已开启" if self.cfg.get("auto_reconnect", True) else ""
            self._set_status("● 已在线", self.C_GREEN, "网络已连接" + tail)
            self._tray_tip(f"{APP_NAME} - 已在线")
            self.log("成功: " + res.message)
        else:
            self._set_status("● 认证未成功", self.C_RED, (res.message or "请查看下方日志")[:70])
            self._tray_tip(f"{APP_NAME} - 未在线")
            self.log("失败: " + res.message)
        if res.detail:
            self.log(res.detail)

    def _do_check(self):
        if self.busy or self._quitting:
            self.log("正在处理中，请稍候再检测网络。")
            return

        def chk():
            host = urllib.parse.urlparse(self.cfg.get("portal", "")).hostname or ""
            try:
                ok = is_online(host)
            except Exception:
                ok = False
            if ok:
                self._set_status("● 已在线", self.C_GREEN, "网络连通正常，可以正常上网")
                self._tray_tip(f"{APP_NAME} - 已在线")
                self.log("网络检测：在线")
            else:
                self._set_status("● 未联网", self.C_ORANGE, "点击「一键登录」完成认证")
                self._tray_tip(f"{APP_NAME} - 未在线")
                self.log("网络检测：离线")

        threading.Thread(target=chk, daemon=True).start()

    def _do_diag(self):
        if self.busy or self._quitting:
            self.log("正在处理中，请稍候再导出诊断。")
            return
        cfg = self._read_cfg_from_ui() if self.hwnd else dict(self.cfg)
        self.cfg = cfg
        try:
            save_config(cfg)
        except Exception:
            pass
        self._set_sub("正在导出诊断文件…")

        def diag():
            try:
                out = dump_portal(cfg, log=self.log)
                self._set_sub(f"诊断文件已导出：{out}")
            except Exception as e:
                self.log(f"诊断导出失败: {type(e).__name__}: {e}")
                self._set_sub("诊断导出失败，详见日志")

        threading.Thread(target=diag, daemon=True).start()

    # ------------------------------------------------------------------
    # 日志复制 / 清空
    # ------------------------------------------------------------------
    def _copy_to_clipboard(self, text: str) -> bool:
        try:
            data = (text + "\0").encode("utf-16-le")
            if not user32.OpenClipboard(self.hwnd):
                return False
            try:
                user32.EmptyClipboard()
                h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not h:
                    return False
                p = kernel32.GlobalLock(h)
                ctypes.memmove(p, data, len(data))
                kernel32.GlobalUnlock(h)
                if not user32.SetClipboardData(CF_UNICODETEXT, h):
                    kernel32.GlobalFree(h)
                    return False
                return True
            finally:
                user32.CloseClipboard()
        except Exception:
            return False

    def _copy_log(self):
        text = self.get_text(self.ID_LOG) if self.ctrls.get(self.ID_LOG) else ""
        if not text:
            self._set_sub("日志为空，无需复制")
            return
        ok = self._copy_to_clipboard(text)
        self._set_sub("日志已复制到剪贴板" if ok else "复制失败，请查看日志")

    def _clear_log(self):
        self._log_lines = []
        self._log_dirty = False
        self.set_text(self.ID_LOG, "")
        self._set_sub("日志显示已清空（磁盘历史日志保留）")

    def _about(self):
        text = (
            f"{APP_NAME} {APP_NAME_EN}  v{APP_VERSION}\n"
            "校园网一键认证助手 · 永久免费\n\n"
            "· 自动识别认证门户（Dr.COM / 锐捷 eportal / 通用表单）\n"
            "· 断线自动重连，常驻系统托盘\n"
            "· 账号密码经 Windows DPAPI 加密，仅保存在本机\n\n"
            "本软件不收取任何费用，无订阅、无广告、无内购。\n"
            "本软件与任何学校或运营商无关，仅作为本地网络认证辅助工具。"
        )
        user32.MessageBoxW(self.hwnd, text, f"关于 {APP_NAME}", MB_OK | MB_ICONINFORMATION)

    # ------------------------------------------------------------------
    # 自动重连
    # ------------------------------------------------------------------
    def _auto_loop(self):
        while not self._quitting:
            time.sleep(15)
            if not self.hwnd or self._quitting:
                return
            cfg = self.cfg
            if not cfg.get("auto_reconnect", True):
                continue
            if self.busy:
                continue
            if not credentials_ready(cfg):
                continue
            host = urllib.parse.urlparse(cfg.get("portal", "")).hostname or ""
            try:
                online = is_online(host)
            except Exception:
                online = False
            if not online and not self.busy and not self._quitting and self.hwnd:
                self.log("检测到断线，自动重连中...")
                user32.PostMessageW(self.hwnd, WM_APP_TRIGGER_LOGIN, 0, 0)

    # ------------------------------------------------------------------
    # 消息处理
    # ------------------------------------------------------------------
    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            return self._handle(hwnd, msg, wparam, lparam)
        except Exception as e:
            try:
                write_log(f"界面异常: {type(e).__name__}: {e}")
            except Exception:
                pass
            try:
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
            except Exception:
                return 0

    def _handle(self, hwnd, msg, wparam, lparam):
        if msg == WM_COMMAND:
            cid = wparam & 0xFFFF
            if cid == self.ID_BTN_LOGIN:
                self._start_login(False)
            elif cid == self.ID_BTN_BROWSER:
                self._start_login(True)
            elif cid == self.ID_BTN_DIAG:
                self._do_diag()
            elif cid == self.ID_BTN_OPEN:
                portal = self.get_text(self.ID_PORTAL).strip() or self.cfg.get("portal", "").strip()
                if portal:
                    if not portal.startswith("http"):
                        portal = "http://" + portal
                    webbrowser.open(portal)
                    self.log(f"已打开门户页面: {portal}")
                else:
                    self.log("门户地址为空：请先点击「一键登录」自动发现，或填写门户地址。")
            elif cid == self.ID_BTN_ABOUT:
                self._about()
            elif cid == self.ID_SHOW_PWD:
                self._toggle_password()
            elif cid == self.ID_BTN_COPY:
                self._copy_log()
            elif cid == self.ID_BTN_CLEAR:
                self._clear_log()
            elif cid == self.ID_AUTO or cid == self.ID_AUTOSTART:
                self._on_option_changed()
            elif cid == self.ID_SAVE:
                self._save_settings()
            return 0
        if msg == WM_APP_TRIGGER_LOGIN:
            if not self.busy and not self._quitting:
                self._start_login(False)
            return 0
        if msg == WM_APP_STATUS:
            self._apply_status(hwnd)
            return 0
        if msg == WM_APP_LOGIN_DONE:
            self._on_login_done()
            return 0
        if msg == WM_APP_TRAY:
            ev = lparam & 0xFFFF
            if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self._show_main()
            elif ev == WM_RBUTTONUP:
                self._tray_menu()
            return 0
        if msg == WM_TIMER:
            if wparam == TIMER_LOG:
                self._pump_log()
            return 0
        if self._wm_taskbar_created and msg == self._wm_taskbar_created:
            # 资源管理器重启后托盘图标会消失，这里重新添加
            self.tray_added = False
            self._add_tray()
            return 0
        if msg == WM_CTLCOLORSTATIC:
            hdc = wparam
            if lparam in (self.ctrls.get(self.ID_STATUS_BG), self.ctrls.get(self.ID_STATUS),
                          self.ctrls.get(self.ID_STATUS_SUB)):
                if lparam == self.ctrls.get(self.ID_STATUS):
                    gdi32.SetTextColor(hdc, self._status_color)
                elif lparam == self.ctrls.get(self.ID_STATUS_SUB):
                    gdi32.SetTextColor(hdc, self.C_MUTED)
                else:
                    gdi32.SetTextColor(hdc, self.C_TEXT)
                gdi32.SetBkMode(hdc, 1)
                return self.brush_card
            gray = lparam in {self.ctrls.get(i) for i in self._gray_ids}
            gdi32.SetTextColor(hdc, self.C_MUTED if gray else self.C_TEXT)
            gdi32.SetBkMode(hdc, 1)
            return self.brush_bg
        if msg == WM_CLOSE:
            if self._quitting:
                user32.DestroyWindow(hwnd)
            else:
                self._hide_to_tray()
            return 0
        if msg == WM_DESTROY:
            self._quitting = True
            self.hwnd = None
            if self.tray_added:
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = hwnd
                nid.uID = 1
                nid.uFlags = NIF_ICON
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                self.tray_added = False
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> int:
        ctypes.set_last_error(0)
        mutex = kernel32.CreateMutexW(None, 0, MUTEX_NAME)
        if ctypes.get_last_error() == 183:
            if mutex:
                kernel32.CloseHandle(mutex)
            old = user32.FindWindowW(CLASS_NAME, None)
            if old:
                user32.ShowWindow(old, SW_SHOWNORMAL)
                user32.SetForegroundWindow(old)
            return 0

        hinst = kernel32.GetModuleHandleW(None)
        self.hicon = self._make_hicon()
        cls = WNDCLASSEXW()
        cls.cbSize = ctypes.sizeof(WNDCLASSEXW)
        cls.lpfnWndProc = self.wndproc
        cls.hInstance = hinst
        cls.hIcon = self.hicon
        cls.hIconSm = self.hicon
        cls.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        cls.hbrBackground = self.brush_bg
        cls.lpszClassName = CLASS_NAME
        atom = user32.RegisterClassExW(ctypes.byref(cls))
        if not atom and ctypes.get_last_error() != 1410:
            if mutex:
                kernel32.CloseHandle(mutex)
            raise OSError(f"RegisterClassExW failed: {ctypes.get_last_error()}")
        self._wm_taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

        W, H = self.s(self.W), self.s(self.H)
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        x = (sw - W) // 2
        y = max(self.s(16), (sh - H) // 2)
        self.hwnd = user32.CreateWindowExW(
            0, CLASS_NAME, WINDOW_TITLE, 0x00CA0000,
            x, y, W, H, None, None, hinst, None)
        if not self.hwnd:
            if mutex:
                kernel32.CloseHandle(mutex)
            raise OSError(f"CreateWindowExW failed: {ctypes.get_last_error()}")

        self._build_ui()
        self._add_tray()
        user32.ShowWindow(self.hwnd, SW_HIDE if self.cfg.get("start_minimized") else SW_SHOWNORMAL)
        user32.UpdateWindow(self.hwnd)
        user32.SetTimer(self.hwnd, TIMER_LOG, 120, None)

        if credentials_ready(self.cfg):
            self._pending_status = ("● 正在检测网络…", self.C_BLUE, "正在检查网络连通性…")
        else:
            self._pending_status = ("● 请先完成账号配置", self.C_ORANGE,
                                    "填写账号和密码，点击「保存设置」，即可一键登录")
        user32.PostMessageW(self.hwnd, WM_APP_STATUS, 0, 0)
        if not self.cfg.get("start_minimized") and self.ctrls.get(self.ID_USER):
            user32.SetFocus(self.ctrls[self.ID_USER])

        threading.Thread(target=self._auto_loop, daemon=True).start()
        if credentials_ready(self.cfg):
            user32.PostMessageW(self.hwnd, WM_APP_TRIGGER_LOGIN, 0, 0)
        else:
            self.log("尚未完成账号配置：填写账号和密码并保存后即可一键登录。")

        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if mutex:
            kernel32.CloseHandle(mutex)
        return 0
