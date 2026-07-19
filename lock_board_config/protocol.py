"""Local A5 config protocol — cellular (GPRS) board profile."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Optional


SYNC = 0xA5
HID_VID = 0x4159  # "AY"
HID_PID = 0x434C  # "CL"
HID_REPORT_SIZE = 65  # report-id + 64 bytes


class Cmd(IntEnum):
    QUERY_MODE = 0xC0
    GPRS_WRITE = 0xC1
    GPRS_READ = 0xC2


# C0 response: [status, mode, ...] — mode 1 = cellular/GPRS profile
MODE_GPRS = 1

LOCK_TYPES = ("Normally Closed", "Normally Open")
SERIAL_BAUDS = ("9600", "19200", "38400", "57600", "115200")


def xor_checksum(data: bytes) -> int:
    chk = 0
    for b in data:
        chk ^= b
    return chk & 0xFF


def build_frame(cmd: int, payload: bytes = b"") -> bytes:
    if len(payload) > 250:
        raise ValueError("payload too long")
    length = len(payload) + 4
    body = bytes([SYNC, length, cmd & 0xFF]) + payload
    return body + bytes([xor_checksum(body)])


def parse_frame(buf: bytes) -> Optional[tuple[int, bytes]]:
    """Return (cmd, payload) if a complete valid frame is at the start of buf."""
    if len(buf) < 4:
        return None
    if buf[0] != SYNC:
        return None
    length = buf[1]
    if length < 4 or length > 255:
        return None
    if len(buf) < length:
        return None
    frame = buf[:length]
    if xor_checksum(frame[:-1]) != frame[-1]:
        return None
    return frame[2], frame[3:-1]


def response_ok(payload: bytes) -> bool:
    """Write/query replies start with a status byte (0 = success)."""
    return len(payload) >= 1 and payload[0] == 0


def query_mode(payload: bytes) -> Optional[int]:
    """Extract board mode from C0 reply (byte 1)."""
    if len(payload) < 2 or payload[0] != 0:
        return None
    return payload[1]


@dataclass
class GprsConfig:
    board_id: str = ""
    protocol_header: str = ""
    lock_type: int = 0
    server_address: str = ""
    server_port: int = 0

    def to_payload(self) -> bytes:
        _require_len(self.board_id, 8, "Device ID fixed to 8 bytes")
        _require_len(self.protocol_header, 4, "Protocol header fixed to 4 bytes")
        if not self.server_address:
            raise ValueError("Please fill in the server address correctly")
        if len(self.server_address) > 48:
            raise ValueError("Server address cannot exceed 48 bytes")
        if not (1 <= self.server_port <= 0xFFFF):
            raise ValueError("Server port error")
        if self.lock_type not in (0, 1):
            raise ValueError("Please select lock type")
        hostport = f"{self.server_address}:{self.server_port:05d}".encode("ascii") + b"\x00"
        return (
            self.board_id.encode("ascii")
            + self.protocol_header.encode("ascii")
            + bytes([self.lock_type])
            + hostport
        )

    @classmethod
    def from_payload(cls, payload: bytes) -> "GprsConfig":
        """Parse C2 body. Board replies include a leading status byte."""
        data = payload
        if data and data[0] == 0x00 and len(data) >= 15:
            # status (1) + id(8) + hdr(4) + lock(1) + host...
            data = data[1:]
        if len(data) < 14:
            raise ValueError("Config payload too short")
        board_id = data[0:8].decode("ascii", "replace")
        header = data[8:12].decode("ascii", "replace")
        lock_type = data[12]
        host, port = _split_host_port(data[13:])
        return cls(board_id, header, lock_type, host, port)


def _require_len(value: str, expected: int, message: str) -> None:
    if len(value) != expected:
        raise ValueError(message)


def _c_string(data: bytes) -> str:
    if b"\x00" in data:
        data = data.split(b"\x00", 1)[0]
    return data.decode("ascii", "replace")


def _split_host_port(data: bytes) -> tuple[str, int]:
    text = _c_string(data)
    if ":" not in text:
        return text, 0
    host, _, port_s = text.rpartition(":")
    try:
        return host, int(port_s)
    except ValueError:
        return host, 0
