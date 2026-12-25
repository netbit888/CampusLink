# -*- coding: utf-8 -*-
"""用 PrintWindow 截取窗口（被遮挡也能截），用于界面验收。

用法: python tools/win_shot.py <窗口类名或标题> <输出png>
"""
import ctypes
import sys

from PIL import Image

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

u = ctypes.windll.user32
g = ctypes.windll.gdi32
P = ctypes.c_void_p


class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                ("r", ctypes.c_long), ("b", ctypes.c_long)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32)]


u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
u.FindWindowW.restype = P
u.GetWindowRect.argtypes = [P, ctypes.POINTER(RECT)]
u.GetWindowRect.restype = ctypes.c_int
u.GetWindowDC.argtypes = [P]
u.GetWindowDC.restype = P
u.ReleaseDC.argtypes = [P, P]
u.PrintWindow.argtypes = [P, P, ctypes.c_uint]
u.PrintWindow.restype = ctypes.c_int
g.CreateCompatibleDC.argtypes = [P]
g.CreateCompatibleDC.restype = P
g.CreateCompatibleBitmap.argtypes = [P, ctypes.c_int, ctypes.c_int]
g.CreateCompatibleBitmap.restype = P
g.SelectObject.argtypes = [P, P]
g.SelectObject.restype = P
g.DeleteObject.argtypes = [P]
g.DeleteDC.argtypes = [P]
g.GetDIBits.argtypes = [P, P, ctypes.c_uint, ctypes.c_uint, P, ctypes.c_void_p, ctypes.c_uint]
g.GetDIBits.restype = ctypes.c_int


def shot(key: str, out: str) -> bool:
    hwnd = u.FindWindowW(key, None) or u.FindWindowW(None, key)
    if not hwnd:
        print("window not found:", key)
        return False
    r = RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.r - r.l, r.b - r.t
    if w <= 0 or h <= 0:
        print("bad rect", r.l, r.t, r.r, r.b)
        return False
    wdc = u.GetWindowDC(hwnd)
    mdc = g.CreateCompatibleDC(wdc)
    bmp = g.CreateCompatibleBitmap(wdc, w, h)
    old = g.SelectObject(mdc, bmp)
    ok = u.PrintWindow(hwnd, mdc, 2)  # PW_RENDERFULLCONTENT
    g.SelectObject(mdc, old)
    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth = w
    bi.biHeight = -h
    bi.biPlanes = 1
    bi.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    g.DeleteObject(bmp)
    g.DeleteDC(mdc)
    u.ReleaseDC(hwnd, wdc)
    img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    img.save(out)
    print("saved", out, w, h, "printwindow=", ok)
    return True


if __name__ == "__main__":
    ok = shot(sys.argv[1], sys.argv[2])
    sys.exit(0 if ok else 1)
