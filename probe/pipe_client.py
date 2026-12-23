import ctypes
from ctypes import wintypes

PIPE_NAME = r"\\.\pipe\hoi4_ai_advisor"
SEP = "\x1f"

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE = ctypes.c_void_p(-1).value
ERROR_MORE_DATA = 234
ERROR_PIPE_BUSY = 231
ERROR_BROKEN_PIPE = 109
READ_CHUNK = 65536


class ProbeError(Exception):
    pass


class Client:
    def __init__(self, transport):
        self._transport = transport

    def call(self, cmd, *args):
        parts = [cmd.encode("utf-8")]
        for arg in args:
            parts.append(arg if isinstance(arg, bytes) else str(arg).encode("utf-8"))
        message = SEP.encode("ascii").join(parts)
        raw = self._transport.exchange(message)
        reply = raw.decode("utf-8", "replace")
        status, sep, body = reply.partition(SEP)
        if sep and status == "OK":
            return body
        if sep and status == "ERR":
            raise ProbeError(body)
        raise ProbeError("bad reply: " + repr(reply[:80]))


class PipeTransport:
    def __init__(self, name=PIPE_NAME, wait_ms=2000):
        self.name = name
        self.wait_ms = wait_ms

    def exchange(self, data):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.restype = wintypes.HANDLE
        create_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        wait_pipe = kernel32.WaitNamedPipeW
        wait_pipe.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        read_file = kernel32.ReadFile
        read_file.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        write_file = kernel32.WriteFile
        write_file.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        close = kernel32.CloseHandle
        close.argtypes = [wintypes.HANDLE]

        handle = create_file(self.name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
        if not handle or handle == INVALID_HANDLE:
            code = ctypes.get_last_error()
            if code == ERROR_PIPE_BUSY and wait_pipe(self.name, self.wait_ms):
                handle = create_file(self.name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
            if not handle or handle == INVALID_HANDLE:
                raise ProbeError("pipe unavailable (error %d)" % ctypes.get_last_error())
        try:
            written = wintypes.DWORD(0)
            buf = ctypes.create_string_buffer(data, len(data))
            if not write_file(handle, buf, len(data), ctypes.byref(written), None):
                raise ProbeError("write failed (error %d)" % ctypes.get_last_error())
            out = bytearray()
            chunk = ctypes.create_string_buffer(READ_CHUNK)
            while True:
                got = wintypes.DWORD(0)
                ok = read_file(handle, chunk, READ_CHUNK, ctypes.byref(got), None)
                out += chunk.raw[: got.value]
                if ok:
                    break
                code = ctypes.get_last_error()
                if code == ERROR_MORE_DATA:
                    continue
                if code == ERROR_BROKEN_PIPE:
                    break
                raise ProbeError("read failed (error %d)" % code)
            return bytes(out)
        finally:
            close(handle)
