"""Capture one Windows window using PrintWindow, without foreground/input APIs."""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import subprocess
import sys

from visual_evidence import capture_record, now, write_json


class BitmapHeader(C.Structure):
    _fields_ = [("size", W.DWORD), ("width", W.LONG), ("height", W.LONG),
                ("planes", W.WORD), ("bit_count", W.WORD), ("compression", W.DWORD),
                ("image_size", W.DWORD), ("xppm", W.LONG), ("yppm", W.LONG),
                ("colors_used", W.DWORD), ("colors_important", W.DWORD)]


class BitmapInfo(C.Structure):
    _fields_ = [("header", BitmapHeader), ("colors", W.DWORD * 3)]


class Windows:
    def __init__(self):
        if os.name != "nt":
            raise ValueError("Window capture requires Windows")
        self.user = C.WinDLL("user32", use_last_error=True)
        self.gdi = C.WinDLL("gdi32", use_last_error=True)
        self.kernel = C.WinDLL("kernel32", use_last_error=True)
        self.dwm = C.WinDLL("dwmapi")
        self.callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        signatures = [
            (self.user, "EnumWindows", [self.callback_type, W.LPARAM], W.BOOL),
            (self.user, "IsWindow", [W.HWND], W.BOOL),
            (self.user, "IsWindowVisible", [W.HWND], W.BOOL),
            (self.user, "IsIconic", [W.HWND], W.BOOL),
            (self.user, "GetWindowTextLengthW", [W.HWND], C.c_int),
            (self.user, "GetWindowTextW", [W.HWND, W.LPWSTR, C.c_int], C.c_int),
            (self.user, "GetWindowThreadProcessId", [W.HWND, C.POINTER(W.DWORD)], W.DWORD),
            (self.user, "GetWindowRect", [W.HWND, C.POINTER(W.RECT)], W.BOOL),
            (self.user, "GetClientRect", [W.HWND, C.POINTER(W.RECT)], W.BOOL),
            (self.user, "GetForegroundWindow", [], W.HWND),
            (self.user, "GetDC", [W.HWND], W.HDC),
            (self.user, "ReleaseDC", [W.HWND, W.HDC], C.c_int),
            (self.user, "PrintWindow", [W.HWND, W.HDC, W.UINT], W.BOOL),
            (self.gdi, "CreateCompatibleDC", [W.HDC], W.HDC),
            (self.gdi, "CreateDIBSection", [W.HDC, C.POINTER(BitmapInfo), W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD], W.HANDLE),
            (self.gdi, "SelectObject", [W.HDC, W.HANDLE], W.HANDLE),
            (self.gdi, "DeleteObject", [W.HANDLE], W.BOOL),
            (self.gdi, "DeleteDC", [W.HDC], W.BOOL),
            (self.kernel, "OpenProcess", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            (self.kernel, "QueryFullProcessImageNameW", [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)], W.BOOL),
            (self.kernel, "CloseHandle", [W.HANDLE], W.BOOL),
            (self.dwm, "DwmGetWindowAttribute", [W.HWND, W.DWORD, C.c_void_p, W.DWORD], W.LONG),
        ]
        for library, name, params, result in signatures:
            function = getattr(library, name)
            function.argtypes, function.restype = params, result
        try:
            self.user.SetProcessDpiAwarenessContext.argtypes = [C.c_void_p]
            self.user.SetProcessDpiAwarenessContext(C.c_void_p(-4))
        except AttributeError:
            pass

    def info(self, hwnd):
        if not self.user.IsWindow(hwnd):
            raise ValueError("Window no longer exists")
        title = C.create_unicode_buffer(self.user.GetWindowTextLengthW(hwnd) + 1)
        self.user.GetWindowTextW(hwnd, title, len(title))
        pid = W.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, C.byref(pid))
        rect = W.RECT()
        self.user.GetWindowRect(hwnd, C.byref(rect))
        cloaked = W.DWORD()
        self.dwm.DwmGetWindowAttribute(hwnd, 14, C.byref(cloaked), C.sizeof(cloaked))
        executable = None
        handle = self.kernel.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                name, count = C.create_unicode_buffer(32768), W.DWORD(32768)
                if self.kernel.QueryFullProcessImageNameW(handle, 0, name, C.byref(count)):
                    executable = name.value
            finally:
                self.kernel.CloseHandle(handle)
        return {"hwnd": hex(hwnd), "title": title.value, "pid": pid.value, "executable": executable,
                "minimized": bool(self.user.IsIconic(hwnd)), "visible": bool(self.user.IsWindowVisible(hwnd)),
                "cloaked": bool(cloaked.value), "rect_xyxy": [rect.left, rect.top, rect.right, rect.bottom]}

    def windows(self, title=None, pid=None):
        result = []

        @self.callback_type
        def collect(hwnd, _):
            if self.user.IsWindowVisible(hwnd) and self.user.GetWindowTextLengthW(hwnd):
                try:
                    item = self.info(hwnd)
                    if (title is None or title.casefold() in item["title"].casefold()) and (pid is None or pid == item["pid"]):
                        result.append(item)
                except (OSError, ValueError):
                    pass
            return True

        if not self.user.EnumWindows(collect, 0):
            raise C.WinError(C.get_last_error())
        return result

    def capture(self, hwnd, destination, client_only=False):
        from PIL import Image
        target = self.info(hwnd)
        if target["minimized"] or target["cloaked"] or not target["visible"]:
            raise ValueError("Target is minimized, cloaked or hidden; no restore/activation attempted")
        rect = W.RECT()
        function = self.user.GetClientRect if client_only else self.user.GetWindowRect
        if not function(hwnd, C.byref(rect)):
            raise C.WinError(C.get_last_error())
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width < 32 or height < 32 or width * height > 80_000_000:
            raise ValueError(f"Invalid or excessive window size: {width}x{height}")
        source_dc = self.user.GetDC(hwnd)
        memory_dc, bitmap, previous = None, None, None
        if not source_dc:
            raise C.WinError(C.get_last_error())
        try:
            memory_dc = self.gdi.CreateCompatibleDC(source_dc)
            if not memory_dc:
                raise C.WinError(C.get_last_error())
            info = BitmapInfo()
            info.header.size = C.sizeof(BitmapHeader)
            info.header.width, info.header.height = width, -height
            info.header.planes, info.header.bit_count = 1, 32
            bits = C.c_void_p()
            bitmap = self.gdi.CreateDIBSection(source_dc, C.byref(info), 0, C.byref(bits), None, 0)
            if not bitmap or not bits.value:
                raise C.WinError(C.get_last_error())
            previous = self.gdi.SelectObject(memory_dc, bitmap)
            if not previous or previous == C.c_void_p(-1).value:
                raise ValueError("Unable to select capture bitmap")
            if not self.user.PrintWindow(hwnd, memory_dc, 2 | int(client_only)):
                raise ValueError("PrintWindow failed; no foreground or desktop fallback attempted")
            image = Image.frombytes("RGB", (width, height), C.string_at(bits, width * height * 4), "raw", "BGRX")
            image.save(destination)
        finally:
            if previous and previous != C.c_void_p(-1).value:
                self.gdi.SelectObject(memory_dc, previous)
            if bitmap:
                self.gdi.DeleteObject(bitmap)
            if memory_dc:
                self.gdi.DeleteDC(memory_dc)
            self.user.ReleaseDC(hwnd, source_dc)
        return target


def run(args):
    windows = Windows()
    if args.command == "list":
        return {"windows": windows.windows(args.title, args.pid)}, 0
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    before = hex(windows.user.GetForegroundWindow() or 0)
    target = None
    try:
        if args.hwnd is not None:
            target = windows.info(int(args.hwnd, 0))
        else:
            if args.title is None and args.pid is None:
                raise ValueError("Specify --hwnd, --title or --pid")
            matches = windows.windows(args.title, args.pid)
            if len(matches) != 1:
                raise ValueError(f"Expected exactly one target, found {len(matches)}; use list then --hwnd")
            target = matches[0]
        if target["minimized"] or target["cloaked"] or not target["visible"]:
            raise ValueError("Target is minimized, cloaked or hidden; no restore/activation attempted")
        command = [sys.executable, str(Path(__file__).resolve()), "_worker", "--hwnd", target["hwnd"], "--out", str(out)]
        if args.client_only:
            command.append("--client-only")
        result = subprocess.run(command, capture_output=True, timeout=args.timeout, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ValueError(result.stderr.decode("utf-8", errors="replace").strip() or "Capture subprocess failed")
        record = json.loads(result.stdout.decode("utf-8"))
        after_target = windows.info(int(target["hwnd"], 0))
        if after_target["pid"] != target["pid"] or after_target["rect_xyxy"] != target["rect_xyxy"] or after_target["title"] != target["title"]:
            record["status"] = "uncertain"
            record["warnings"].append("Window identity, title or size changed during capture; repeat after the state stabilizes.")
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        record = {"kind": "capture", "status": "uncertain", "captured_at": now(),
                  "source": {"backend": "PrintWindow", "target": target}, "warnings": [str(error)]}
    after = hex(windows.user.GetForegroundWindow() or 0)
    record.update(foreground_before=before, foreground_after=after, foreground_unchanged=before == after,
                  no_activation_apis_used=True)
    write_json(out / "capture.json", record)
    return record, 0 if record["status"] == "captured" else 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "capture", "_worker"):
        p = commands.add_parser(name)
        p.add_argument("--title")
        p.add_argument("--pid", type=int)
        if name != "list":
            p.add_argument("--hwnd")
            p.add_argument("--out", required=True)
            p.add_argument("--timeout", type=float, default=10)
            p.add_argument("--client-only", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "_worker":
            target = Windows().capture(int(args.hwnd, 0), Path(args.out) / "capture.png", args.client_only)
            result = capture_record(Path(args.out) / "capture.png", "PrintWindow", target,
                                    client_only=args.client_only, freshness="Requires application-state/content confirmation")
            code = 0
        else:
            result, code = run(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    except (ValueError, OSError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
