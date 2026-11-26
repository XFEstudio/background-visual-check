"""Passively observe foreground events while running the actual click tests."""
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'work/visual/click-upgrade'/('focus-'+uuid.uuid4().hex[:10]);OUT.mkdir(parents=True)
user=C.WinDLL('user32',use_last_error=True);kernel=C.WinDLL('kernel32',use_last_error=True)
CALLBACK=C.WINFUNCTYPE(None,W.HANDLE,W.DWORD,W.HWND,W.LONG,W.LONG,W.DWORD,W.DWORD)
user.GetForegroundWindow.restype=W.HWND;user.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
user.SetWinEventHook.argtypes=[W.DWORD,W.DWORD,W.HMODULE,CALLBACK,W.DWORD,W.DWORD,W.DWORD];user.SetWinEventHook.restype=W.HANDLE
user.UnhookWinEvent.argtypes=[W.HANDLE];user.PeekMessageW.argtypes=[C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT,W.UINT]
user.TranslateMessage.argtypes=[C.POINTER(W.MSG)];user.DispatchMessageW.argtypes=[C.POINTER(W.MSG)]
class PROCESS(C.Structure):
    _fields_=[('size',W.DWORD),('usage',W.DWORD),('pid',W.DWORD),('heap',C.c_size_t),('module',W.DWORD),('threads',W.DWORD),('parent',W.DWORD),('priority',W.LONG),('flags',W.DWORD),('name',W.WCHAR*260)]
kernel.CreateToolhelp32Snapshot.argtypes=[W.DWORD,W.DWORD];kernel.CreateToolhelp32Snapshot.restype=W.HANDLE
kernel.Process32FirstW.argtypes=[W.HANDLE,C.POINTER(PROCESS)];kernel.Process32NextW.argtypes=[W.HANDLE,C.POINTER(PROCESS)];kernel.CloseHandle.argtypes=[W.HANDLE]
kernel.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];kernel.OpenProcess.restype=W.HANDLE
kernel.GetProcessTimes.argtypes=[W.HANDLE,C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME)]
known={};events=[];started=time.monotonic();started_at=datetime.now(timezone.utc).isoformat();root_pid=None;root_created=None

def creation_time(pid):
    handle=kernel.OpenProcess(0x1000,False,pid)
    if not handle:return None
    try:
        created=W.FILETIME();exited=W.FILETIME();system=W.FILETIME();cpu=W.FILETIME()
        if not kernel.GetProcessTimes(handle,C.byref(created),C.byref(exited),C.byref(system),C.byref(cpu)):return None
        return (created.dwHighDateTime<<32)|created.dwLowDateTime
    finally:kernel.CloseHandle(handle)
def snapshot():
    handle=kernel.CreateToolhelp32Snapshot(2,0)
    if handle==C.c_void_p(-1).value:return
    entry=PROCESS();entry.size=C.sizeof(entry)
    try:
        ok=kernel.Process32FirstW(handle,C.byref(entry))
        while ok:
            previous=known.get(entry.pid)
            born=previous[2] if previous and previous[:2]==(entry.parent,entry.name) else creation_time(entry.pid)
            known[entry.pid]=(entry.parent,entry.name,born);ok=kernel.Process32NextW(handle,C.byref(entry))
    finally:kernel.CloseHandle(handle)
def record(hwnd,origin):
    pid=W.DWORD();user.GetWindowThreadProcessId(hwnd,C.byref(pid));chain=[];current=pid.value;seen=set();child_created=None;owned=False
    while current and current not in seen:
        parent,name,cached_created=known.get(current,(0,'unknown',None))
        born=creation_time(current) or cached_created
        # PIDs are reused. A newer process cannot be the parent of an older one.
        if born is None or (child_created is not None and born>child_created):break
        chain.append(current);seen.add(current)
        if current==root_pid and born==root_created:owned=True
        child_created=born;current=parent
    events.append({'elapsed_ms':round((time.monotonic()-started)*1000,2),'origin':origin,'hwnd':hex(hwnd or 0),'pid':pid.value,
                   'executable':known.get(pid.value,(0,'unknown',None))[1],'pid_chain':chain,'belongs_to_test_tree':owned})
@CALLBACK
def callback(_hook,_event,hwnd,_object,_child,_thread,_when):snapshot();record(hwnd,'EVENT_SYSTEM_FOREGROUND')
snapshot();hook=user.SetWinEventHook(3,3,None,callback,0,0,0)
if not hook:raise C.WinError(C.get_last_error())
record(user.GetForegroundWindow(),'start')
stdout=open(OUT/'tests.stdout.log','w',encoding='utf-8');stderr=open(OUT/'tests.stderr.log','w',encoding='utf-8')
child=subprocess.Popen([sys.executable,'-X','utf8',str(ROOT/'tests/test_clicks.py')],stdout=stdout,stderr=stderr,creationflags=subprocess.CREATE_NO_WINDOW);root_pid=child.pid;root_created=creation_time(root_pid)
if root_created is None:raise RuntimeError('Cannot establish test process identity')
last_snapshot=0
try:
    while child.poll() is None:
        if time.monotonic()-started>180:child.terminate();raise TimeoutError('Click test suite timed out')
        if time.monotonic()-last_snapshot>.05:snapshot();last_snapshot=time.monotonic()
        msg=W.MSG()
        while user.PeekMessageW(C.byref(msg),None,0,0,1):user.TranslateMessage(C.byref(msg));user.DispatchMessageW(C.byref(msg))
        time.sleep(.01)
    for _ in range(20):
        msg=W.MSG()
        while user.PeekMessageW(C.byref(msg),None,0,0,1):user.TranslateMessage(C.byref(msg));user.DispatchMessageW(C.byref(msg))
        time.sleep(.01)
finally:
    stdout.close();stderr.close();snapshot();record(user.GetForegroundWindow(),'end');user.UnhookWinEvent(hook)
trace={'started_at':started_at,'duration_seconds':round(time.monotonic()-started,3),'test_exit_code':child.returncode,'test_root_pid':root_pid,
       'method':'Passive EVENT_SYSTEM_FOREGROUND hook with process creation times and ancestry','events':events,
       'test_process_foreground_events':[e for e in events if e['belongs_to_test_tree']],
       'foreground_start_end_equal':events[0]['hwnd']==events[-1]['hwnd']}
(OUT/'focus-trace.json').write_text(json.dumps(trace,ensure_ascii=False,indent=2),encoding='utf-8')
logs=(OUT/'tests.stdout.log').read_text(encoding='utf-8');print(logs);print((OUT/'tests.stderr.log').read_text(encoding='utf-8'))
result={'status':'passed' if child.returncode==0 and not trace['test_process_foreground_events'] else 'failed',
        'trace':str(OUT/'focus-trace.json'),'test_exit_code':child.returncode,'test_process_foreground_events':len(trace['test_process_foreground_events']),
        'duration_seconds':trace['duration_seconds'],'suite_output':json.loads(logs.splitlines()[0])['test_output'] if logs else None}
(ROOT/'work/visual/click-upgrade/latest-validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False,indent=2));sys.exit(0 if result['status']=='passed' else 1)
