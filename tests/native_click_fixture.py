"""Own offscreen Win32 fixture. No global input/focus/capture operations."""
import ctypes as C
from ctypes import wintypes as W
import json
import sys

user=C.WinDLL('user32',use_last_error=True);gdi=C.WinDLL('gdi32',use_last_error=True);kernel=C.WinDLL('kernel32',use_last_error=True)
user.SetProcessDpiAwarenessContext.argtypes=[C.c_void_p];user.SetProcessDpiAwarenessContext(C.c_void_p(-4))
PROC=C.WINFUNCTYPE(C.c_ssize_t,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
class WC(C.Structure):
    _fields_=[('style',W.UINT),('proc',PROC),('clsExtra',C.c_int),('wndExtra',C.c_int),('instance',W.HINSTANCE),('icon',W.HICON),('cursor',W.HANDLE),('background',W.HBRUSH),('menu',W.LPCWSTR),('name',W.LPCWSTR)]
class PAINT(C.Structure):
    _fields_=[('dc',W.HDC),('erase',W.BOOL),('rect',W.RECT),('restore',W.BOOL),('update',W.BOOL),('reserved',C.c_byte*32)]
user.RegisterClassW.argtypes=[C.POINTER(WC)];user.CreateWindowExW.argtypes=[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p];user.CreateWindowExW.restype=W.HWND
user.DefWindowProcW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];user.DefWindowProcW.restype=C.c_ssize_t
user.BeginPaint.argtypes=[W.HWND,C.POINTER(PAINT)];user.BeginPaint.restype=W.HDC;user.EndPaint.argtypes=[W.HWND,C.POINTER(PAINT)]
user.SetWindowTextW.argtypes=[W.HWND,W.LPCWSTR];user.ShowWindow.argtypes=[W.HWND,C.c_int]
user.EnableWindow.argtypes=[W.HWND,W.BOOL];user.GetMessageW.argtypes=[C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT]
user.SetWindowPos.argtypes=[W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT]
user.TranslateMessage.argtypes=[C.POINTER(W.MSG)];user.DispatchMessageW.argtypes=[C.POINTER(W.MSG)]
user.DrawTextW.argtypes=[W.HDC,W.LPCWSTR,C.c_int,C.POINTER(W.RECT),W.UINT]
gdi.Rectangle.argtypes=[W.HDC,C.c_int,C.c_int,C.c_int,C.c_int]
kernel.GetModuleHandleW.argtypes=[W.LPCWSTR];kernel.GetModuleHandleW.restype=W.HMODULE
count=0;client_count=0;status=None;client_status=None
@PROC
def callback(hwnd,message,wparam,lparam):
    global count,client_count
    if message==0x111 and (wparam&65535) in [1001,1003,1004]:
        count+=1;user.SetWindowTextW(status,f'Count: {count}');return 0
    if message==0x202:
        x=C.c_short(lparam&65535).value;y=C.c_short((lparam>>16)&65535).value
        if 40<=x<=240 and 275<=y<=350:
            client_count+=1;user.SetWindowTextW(client_status,f'Client: {client_count}')
        return 0
    if message==0xF:
        paint=PAINT();dc=user.BeginPaint(hwnd,C.byref(paint));gdi.Rectangle(dc,40,275,240,350)
        r=W.RECT(48,290,230,340);user.DrawTextW(dc,'Coordinate click area',-1,C.byref(r),0x10)
        user.EndPaint(hwnd,C.byref(paint));return 0
    return user.DefWindowProcW(hwnd,message,wparam,lparam)
instance=kernel.GetModuleHandleW(None);wc=WC(0,callback,0,0,instance,None,None,W.HBRUSH(6),None,'BackgroundClickFixture')
if not user.RegisterClassW(C.byref(wc)):raise C.WinError(C.get_last_error())
root=user.CreateWindowExW(0x08000080,wc.name,'Background click fixture',0x80000000,-20000,-20000,800,420,None,None,instance,None)
if not root:raise C.WinError(C.get_last_error())
def child(cls,text,x,y,width,height,identifier):
    return user.CreateWindowExW(0,cls,text,0x54000000,x,y,width,height,root,W.HMENU(identifier),instance,None)
status=child('STATIC','Count: 0',40,25,400,30,1002)
button=child('BUTTON','Increment',40,80,160,50,1001)
disabled=child('BUTTON','Disabled',240,80,160,50,1003);user.EnableWindow(disabled,False)
covered=child('BUTTON','Covered',40,160,160,50,1004)
cover=child('STATIC','Overlay blocks this button',35,155,230,80,1006)
user.SetWindowPos(cover,None,0,0,0,0,0x13)  # own offscreen child, top Z-order, SWP_NOACTIVATE|NOMOVE|NOSIZE
client_status=child('STATIC','Client: 0',300,285,300,35,1005)
user.ShowWindow(root,4)
print(json.dumps({'hwnd':hex(root),'button':hex(button),'status':hex(status),'disabled':hex(disabled),'covered':hex(covered)}),flush=True)
msg=W.MSG()
while user.GetMessageW(C.byref(msg),None,0,0)>0:user.TranslateMessage(C.byref(msg));user.DispatchMessageW(C.byref(msg))
