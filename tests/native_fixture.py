"""An offscreen, nonactivating test window. Never touches user-owned windows."""
import ctypes as C
from ctypes import wintypes as W
import json
import sys

user = C.WinDLL("user32", use_last_error=True)
user.SetProcessDpiAwarenessContext.argtypes = [C.c_void_p]
user.SetProcessDpiAwarenessContext(C.c_void_p(-4))
user.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p]
user.CreateWindowExW.restype = W.HWND
user.ShowWindow.argtypes = [W.HWND, C.c_int]
user.GetMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
user.DispatchMessageW.argtypes = [C.POINTER(W.MSG)]
user.TranslateMessage.argtypes = [C.POINTER(W.MSG)]
# WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, STATIC popup, outside every display.
hwnd = user.CreateWindowExW(0x08000080, "STATIC", "visual-fixture BACKGROUND CAPTURE TEST 2026\r\nOffscreen native window", 0x80000001 | 0x00800000,
                            -20000, -20000, 800, 420, None, None, None, None)
if not hwnd:
    raise C.WinError(C.get_last_error())
user.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE, own offscreen fixture only.
print(json.dumps({"hwnd": hex(hwnd)}), flush=True)
message = W.MSG()
while user.GetMessageW(C.byref(message), None, 0, 0) > 0:
    user.TranslateMessage(C.byref(message))
    user.DispatchMessageW(C.byref(message))
