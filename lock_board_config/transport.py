"""Serial and USB-HID transports for the lock board config link."""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Optional

from .protocol import HID_PID, HID_REPORT_SIZE, HID_VID, SYNC, build_frame, parse_frame


class TransportError(RuntimeError):
    pass


class BaseTransport:
    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def read(self, max_bytes: int = 256, timeout: float = 0.05) -> bytes:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def send_frame(self, cmd: int, payload: bytes = b"") -> None:
        self.write(build_frame(cmd, payload))


class SerialTransport(BaseTransport):
    def __init__(self, port: str, baud: int = 115200):
        try:
            import serial
        except ImportError as exc:
            raise TransportError("pyserial is required: pip install pyserial") from exc
        try:
            self._ser = serial.Serial(
                port=port,
                baudrate=baud,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.05,
                write_timeout=1.0,
            )
        except Exception as exc:
            raise TransportError(f"No serial port found or occupied: {exc}") from exc

    def write(self, data: bytes) -> None:
        self._ser.write(data)
        self._ser.flush()

    def read(self, max_bytes: int = 256, timeout: float = 0.05) -> bytes:
        self._ser.timeout = timeout
        return self._ser.read(max_bytes)

    def close(self) -> None:
        if self._ser and self._ser.is_open:
            self._ser.close()


class HidTransport(BaseTransport):
    def __init__(self, vid: int = HID_VID, pid: int = HID_PID):
        try:
            import hid
        except ImportError as exc:
            raise TransportError("hidapi is required: pip install hidapi") from exc
        self._device = None
        for info in hid.enumerate(vid, pid):
            path = info.get("path")
            if not path:
                continue
            try:
                dev = hid.device()
                dev.open_path(path)
                self._device = dev
                break
            except Exception:
                continue
        if self._device is None:
            raise TransportError("No USB device found")

    def write(self, data: bytes) -> None:
        chunk = data[:64]
        report = bytes([0x00]) + chunk + bytes(64 - len(chunk))
        self._device.write(report)

    def read(self, max_bytes: int = 256, timeout: float = 0.05) -> bytes:
        try:
            raw = self._device.read(HID_REPORT_SIZE, timeout_ms=max(1, int(timeout * 1000)))
        except Exception:
            return b""
        if not raw:
            return b""
        data = bytes(raw)
        if data and data[0] == 0x00:
            data = data[1:]
        return data[:max_bytes]

    def close(self) -> None:
        if self._device is not None:
            try:
                self._device.close()
            except Exception:
                pass
            self._device = None


class FrameSession:
    """Accumulates bytes and dispatches complete A5 frames."""

    def __init__(self, transport: BaseTransport, on_frame: Callable[[int, bytes], None]):
        self.transport = transport
        self.on_frame = on_frame
        self._buf = bytearray()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._outbox: queue.Queue[tuple[int, bytes]] = queue.Queue()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="frame-rx", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self.transport.close()

    def send(self, cmd: int, payload: bytes = b"") -> None:
        """Queue a frame (safe to call from the RX callback)."""
        self._outbox.put((cmd, payload))

    def send_now(self, cmd: int, payload: bytes = b"") -> None:
        self.transport.send_frame(cmd, payload)

    def _flush_outbox(self) -> None:
        while True:
            try:
                cmd, payload = self._outbox.get_nowait()
            except queue.Empty:
                return
            try:
                self.transport.send_frame(cmd, payload)
            except Exception:
                pass

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._flush_outbox()
            try:
                chunk = self.transport.read(64, timeout=0.1)
            except Exception:
                time.sleep(0.05)
                continue
            if chunk:
                with self._lock:
                    self._buf.extend(chunk)
                    self._drain()
            else:
                time.sleep(0.01)

    def _drain(self) -> None:
        while True:
            while self._buf and self._buf[0] != SYNC:
                del self._buf[0]
            parsed = parse_frame(bytes(self._buf))
            if parsed is None:
                if len(self._buf) >= 2 and (self._buf[1] < 4 or self._buf[1] > 200):
                    del self._buf[0]
                    continue
                if len(self._buf) > 512:
                    del self._buf[0]
                    continue
                return
            cmd, payload = parsed
            length = self._buf[1]
            del self._buf[:length]
            try:
                self.on_frame(cmd, payload)
            except Exception:
                pass


def list_serial_ports() -> list[str]:
    found: list[str] = []
    try:
        import serial.tools.list_ports_windows  # noqa: F401
        from serial.tools import list_ports

        for p in list_ports.comports():
            if p.device:
                found.append(p.device)
    except Exception:
        pass

    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as key:
            i = 0
            while True:
                try:
                    _name, value, _ = winreg.EnumValue(key, i)
                    if isinstance(value, str) and value:
                        found.append(value)
                    i += 1
                except OSError:
                    break
    except Exception:
        pass

    try:
        import ctypes
        from ctypes import wintypes

        QueryDosDeviceW = ctypes.windll.kernel32.QueryDosDeviceW
        QueryDosDeviceW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        QueryDosDeviceW.restype = wintypes.DWORD
        size = 65536
        while True:
            buf = ctypes.create_unicode_buffer(size)
            n = QueryDosDeviceW(None, buf, size)
            if n:
                for name in buf[:n].split("\x00"):
                    if len(name) >= 4 and name.upper().startswith("COM") and name[3:].isdigit():
                        found.append(f"COM{int(name[3:])}")
                break
            if ctypes.GetLastError() == 122:
                size *= 2
                continue
            break
    except Exception:
        pass

    seen: set[str] = set()
    result: list[str] = []
    for port in found:
        port = port.strip()
        if not port:
            continue
        key = port.upper()
        if key in seen:
            continue
        seen.add(key)
        result.append(port)

    def _sort_key(p: str):
        up = p.upper()
        if up.startswith("COM") and up[3:].isdigit():
            return (0, int(up[3:]))
        return (1, up)

    result.sort(key=_sort_key)
    return result


def hid_available() -> bool:
    try:
        import hid

        return any(True for _ in hid.enumerate(HID_VID, HID_PID))
    except Exception:
        return False
