"""Foreground game client capture on demand. Windows-only APIs are created lazily; tests inject a backend."""

import json
import ntpath
import os
import struct
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

from .observation import Word, crop_fits

ROI_MAX = (720, 440)
FRAME_TTL = 30.0
POLL = 0.025
MAX_CLIENT = 4096
ALT, KEY_C, ESC, LBUTTON = 0x12, 0x43, 0x1B, 0x01
PANEL_INPUT_BOUNDS = {
    "compact": (556, 34, 366, 152, 130),
    "standard": (606, 34, 406, 152, 130),
    "large": (740, 34, 526, 152, 130),
}


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _png(pixels, width, height, mono=False):
    """PNG from BGRX bytes; mono turns each pixel into pure black or white."""
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = pixels[2::4], pixels[1::4], pixels[0::4]
    if mono:
        for i in range(0, len(rgb), 3):
            value = 255 if (rgb[i] * 299 + rgb[i + 1] * 587 + rgb[i + 2] * 114) // 1000 >= 128 else 0
            rgb[i:i + 3] = bytes((value, value, value))
    stride = width * 3
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(bytes(raw)))
            + _chunk(b"IEND", b""))


def _powershell():
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return ntpath.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def parse_ocr(raw):
    lines = []
    for text in raw.decode("utf-8").splitlines():
        if not text.strip():
            continue
        words = json.loads(text)["words"]
        words = [words] if isinstance(words, dict) else words
        row = []
        for word in words:
            x, y, w, h = (word[k] for k in ("x", "y", "w", "h"))
            if not all(type(v) is int and v >= 0 for v in (x, y)) or not all(type(v) is int and v > 0 for v in (w, h)):
                raise ValueError("bad OCR bounds")
            if not isinstance(word["text"], str) or len(word["text"]) > 64:
                raise ValueError("bad OCR text")
            row.append(Word(word["text"], (x, y, w, h)))
        lines.append(row)
    return lines


def ocr_lines(png):
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    script = str(Path(__file__).with_name("ocr.ps1"))
    try:
        done = subprocess.run([_powershell(), "-NoProfile", "-NonInteractive", "-File", script], input=png,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6, creationflags=flags)
        if done.returncode != 0:
            return []
        return parse_ocr(done.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return []


def roi_box(width, height, cx, cy):
    """Pointer-centred region no larger than ROI_MAX and clamped to the client area."""
    rw, rh = min(ROI_MAX[0], width), min(ROI_MAX[1], height)
    x = min(max(cx - rw // 2, 0), width - rw)
    y = min(max(cy - rh // 2, 0), height - rh)
    return x, y, rw, rh


class Frame:
    def __init__(self, bgrx, width, height, owner, hwnd, expires, epoch=0, client_height=None):
        self.bgrx, self.width, self.height = bgrx, width, height
        self.owner, self.hwnd, self.expires, self.epoch = owner, hwnd, expires, epoch
        self.client_height = client_height

    def valid(self):
        owner = self.owner
        return (owner is not None and owner.epoch == self.epoch
                and owner.clock() < self.expires and owner.live(self.hwnd))

    def _region(self, box):
        x, y, w, h = box
        stride = self.width * 4
        return b"".join(self.bgrx[(y + j) * stride + x * 4:(y + j) * stride + (x + w) * 4] for j in range(h))

    def crop(self, box):
        x, y, w, h = box
        if not crop_fits(w, h):
            return None
        if x < 0 or y < 0 or x + w > self.width or y + h > self.height:
            return None
        if (w, h) == (self.width, self.height):
            return None
        return _png(self._region(box), w, h, mono=True)

    def read(self):
        if not self.valid():
            return []
        return ocr_lines(_png(self.bgrx, self.width, self.height))


class _Win32:
    """Foreground window, its process path, the client render and the Alt+C state. Created on Windows only."""

    def __init__(self, hotkey=(KEY_C, 1)):
        import ctypes
        from ctypes import wintypes as w

        self.ctypes, self.w = ctypes, w
        self.hotkey = hotkey
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        u, k, g = self.user, self.kernel, self.gdi
        u.GetForegroundWindow.restype = w.HWND
        u.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
        u.GetWindowThreadProcessId.restype = w.DWORD
        u.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        u.GetAsyncKeyState.restype = ctypes.c_short
        u.GetCursorPos.argtypes = (ctypes.POINTER(w.POINT),)
        u.GetCursorPos.restype = w.BOOL
        u.ScreenToClient.argtypes = (w.HWND, ctypes.POINTER(w.POINT))
        u.ScreenToClient.restype = w.BOOL
        u.GetClientRect.argtypes = (w.HWND, ctypes.POINTER(w.RECT))
        u.GetClientRect.restype = w.BOOL
        u.PrintWindow.argtypes = (w.HWND, w.HDC, w.UINT)
        u.PrintWindow.restype = w.BOOL
        k.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
        k.OpenProcess.restype = w.HANDLE
        k.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
        k.QueryFullProcessImageNameW.restype = w.BOOL
        k.CloseHandle.argtypes = (w.HANDLE,)
        g.CreateCompatibleDC.argtypes = (w.HDC,)
        g.CreateCompatibleDC.restype = w.HDC
        g.CreateDIBSection.argtypes = (w.HDC, ctypes.c_void_p, w.UINT, ctypes.POINTER(ctypes.c_void_p),
                                       w.HANDLE, w.DWORD)
        g.CreateDIBSection.restype = w.HBITMAP
        g.SelectObject.argtypes = (w.HDC, w.HGDIOBJ)
        g.SelectObject.restype = w.HGDIOBJ
        g.DeleteObject.argtypes = (w.HGDIOBJ,)
        g.DeleteDC.argtypes = (w.HDC,)

    def _down(self, key):
        return bool(self.user.GetAsyncKeyState(key) & 0x8000)

    def keys(self):
        vk, mods = self.hotkey
        alt_ok = (self._down(ALT) == bool(mods & 1))
        ctrl_ok = (self._down(0x11) == bool(mods & 2))
        shift_ok = (self._down(0x10) == bool(mods & 4))
        return {"alt_c": self._down(vk) and alt_ok and ctrl_ok and shift_ok,
                "esc": self._down(ESC), "lbutton": self._down(LBUTTON)}

    def foreground(self):
        hwnd = self.user.GetForegroundWindow()
        if not hwnd:
            return None
        pid = self.w.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, self.ctypes.byref(pid))
        return hwnd, pid.value

    def exe_path(self, pid):
        handle = self.kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            buf, size = self.ctypes.create_unicode_buffer(1024), self.w.DWORD(1024)
            ok = self.kernel.QueryFullProcessImageNameW(handle, 0, buf, self.ctypes.byref(size))
            return buf.value if ok else None
        finally:
            self.kernel.CloseHandle(handle)

    def cursor(self, hwnd):
        point = self.w.POINT()
        if not self.user.GetCursorPos(self.ctypes.byref(point)):
            return None
        if not self.user.ScreenToClient(hwnd, self.ctypes.byref(point)):
            return None
        return point.x, point.y

    def grab(self, hwnd):
        ctypes, w = self.ctypes, self.w
        rect = w.RECT()
        if not self.user.GetClientRect(hwnd, ctypes.byref(rect)):
            return None
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if not (0 < width <= MAX_CLIENT and 0 < height <= MAX_CLIENT):
            return None
        header = (ctypes.c_int32 * 10)(40, width, -height, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)  # top-down header
        bits = ctypes.c_void_p()
        dc = self.gdi.CreateCompatibleDC(None)  # memory DC only, never a desktop DC
        if not dc:
            return None
        bitmap = None
        try:
            bitmap = self.gdi.CreateDIBSection(dc, ctypes.cast(header, ctypes.c_void_p), 0, ctypes.byref(bits), None, 0)
            if not bitmap or not bits.value:
                return None
            old = self.gdi.SelectObject(dc, bitmap)
            if not old:
                return None
            try:
                if not self.user.PrintWindow(hwnd, dc, 1 | 2):  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
                    return None
            finally:
                self.gdi.SelectObject(dc, old)
            data = ctypes.string_at(bits.value, width * height * 4)
        finally:
            if bitmap:
                self.gdi.DeleteObject(bitmap)
            self.gdi.DeleteDC(dc)
        if not any(data):
            return None
        return data, width, height


class Capture:
    def __init__(self, pid, exe, backend=None, clock=time.monotonic, threaded=None, hotkey=(KEY_C, 1),
                 panel_size="standard"):
        if not ntpath.isabs(exe) or ntpath.basename(exe).lower() != "hoi4.exe":
            raise ValueError("capture needs the absolute path to hoi4.exe")
        self.pid, self.exe = pid, ntpath.normcase(ntpath.normpath(exe))
        self.backend, self.clock, self.threaded = backend, clock, threaded
        self.hotkey = hotkey
        self.panel_size = panel_size if panel_size in PANEL_INPUT_BOUNDS else "standard"
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.epoch = 0
        self.frame = None
        self.active = None
        self.pending = False
        self.eligible = None
        self._last = {}
        self._thread = None

    def __enter__(self):
        if self.backend is None and sys.platform == "win32":
            self.backend = _Win32(hotkey=self.hotkey)
        if self.threaded is None:
            self.threaded = self.backend is not None
        self.stop.clear()
        self._last = {}
        if self.threaded:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self._thread:
            self._thread.join(timeout=1)
            self._thread = None
        self.reset()

    def _run(self):
        while not self.stop.wait(POLL):
            try:
                self._step()
            except Exception:
                self.reset()

    def _drop(self):
        self.epoch += 1
        self.frame = None
        self.active = None
        self.pending = False

    def reset(self):
        with self.lock:
            self._drop()

    def live(self, hwnd):
        fg = self.backend.foreground() if self.backend else None
        return fg is not None and fg[0] == hwnd and fg[1] == self.pid

    def _authorised(self):
        fg = self.backend.foreground()
        if not fg or fg[1] != self.pid:
            return None
        path = self.backend.exe_path(fg[1])
        if not path or ntpath.normcase(ntpath.normpath(path)) != self.exe:
            return None
        return fg[0]

    def _grab(self, hwnd, now, generation):
        grabbed = self.backend.grab(hwnd)
        cursor = self.backend.cursor(hwnd) if grabbed is not None else None
        if grabbed is None or cursor is None:
            return None
        data, width, height = grabbed
        x, y, w, h = roi_box(width, height, *cursor)
        stride = width * 4
        region = b"".join(data[(y + j) * stride + x * 4:(y + j) * stride + (x + w) * 4] for j in range(h))
        return Frame(region, w, h, owner=self, hwnd=hwnd, expires=now + FRAME_TTL, epoch=generation,
                     client_height=height)

    def _input_click(self, hwnd):
        """Only the default 1x edit box after capture, matching the active panel size preset."""
        if not self.frame or not self.frame.client_height:
            return False
        point = self.backend.cursor(hwnd)
        height, self.frame.client_height = self.frame.client_height, None
        min_h, x0, x1, y0_off, y1_off = PANEL_INPUT_BOUNDS.get(self.panel_size, PANEL_INPUT_BOUNDS["standard"])
        return bool(point and height >= min_h and x0 <= point[0] < x1 and height - y0_off <= point[1] < height - y1_off)

    def _step(self):
        now = self.clock()
        with self.lock:
            hwnd = self._authorised()
            if self.active is not None and (hwnd != self.active[0] or now >= self.active[1]):
                self._drop()
            if hwnd is None:
                self._last = {}
                return
            keys = self.backend.keys()
            rising = {key for key, down in keys.items() if down and not self._last.get(key)}
            self._last = dict(keys)
            if "esc" in rising or ("lbutton" in rising and not self._input_click(hwnd)):
                self._drop()
            if "alt_c" not in rising:
                return
            self._drop()
            if self.eligible is not None and not self.eligible():
                return
            self.pending = True
            generation = self.epoch
        frame = self._grab(hwnd, now, generation)
        with self.lock:
            if self.epoch != generation:
                return
            self.pending = False
            if frame is not None and not self.stop.is_set() and frame.valid():
                self.frame, self.active = frame, (frame.hwnd, frame.expires)

    def ticket(self):
        with self.lock:
            return self.epoch if self.frame is not None else None

    def take(self):
        with self.lock:
            if self.pending:
                self._drop()  # a capture still in flight is superseded by this take
            frame, self.frame = self.frame, None
        return frame if frame is not None and frame.valid() else None
