"""Shared binary framing protocol between iOS Cam app and Windows desktop client."""

from __future__ import annotations

import json
import socket
import struct
from dataclasses import dataclass
from typing import Any

DEFAULT_TCP_PORT = 54321
DEFAULT_UDP_DISCOVERY_PORT = 54322

FRAME_VIDEO_H264 = 0x01
FRAME_STATUS_JSON = 0x02
FRAME_CONTROL_JSON = 0x03
FRAME_PING = 0x04
FRAME_VIDEO_HEVC = 0x05

FLAG_KEYFRAME = 0x01

HEADER_STRUCT = struct.Struct(">BBQI")  # type (1B), flags (1B), timestamp_us (8B), length (4B)
HEADER_SIZE = HEADER_STRUCT.size  # 14 bytes
MAX_PAYLOAD_SIZE = 16 * 1024 * 1024  # 16 MB safety limit per frame


@dataclass(slots=True)
class Packet:
    frame_type: int
    flags: int
    timestamp_us: int
    payload: bytes

    @property
    def is_keyframe(self) -> bool:
        return bool(self.flags & FLAG_KEYFRAME)

    @property
    def is_video(self) -> bool:
        return self.frame_type in (FRAME_VIDEO_H264, FRAME_VIDEO_HEVC)

    @property
    def codec_name(self) -> str:
        return "hevc" if self.frame_type == FRAME_VIDEO_HEVC else "h264"

    def decode_json(self) -> dict[str, Any]:
        return json.loads(self.payload.decode("utf-8"))


def encode_packet(
    frame_type: int,
    payload: bytes = b"",
    flags: int = 0,
    timestamp_us: int = 0,
) -> bytes:
    header = HEADER_STRUCT.pack(frame_type, flags, timestamp_us, len(payload))
    return header + payload


def encode_control(command: dict[str, Any]) -> bytes:
    raw = json.dumps(command, separators=(",", ":")).encode("utf-8")
    return encode_packet(FRAME_CONTROL_JSON, raw)


def encode_ping(timestamp_us: int) -> bytes:
    return encode_packet(FRAME_PING, b"", flags=0, timestamp_us=timestamp_us)


def recv_exact(sock: socket.socket, n: int) -> bytes:
    """Read exactly n bytes from a blocking socket, raising ConnectionError on EOF."""
    buf = bytearray(n)
    view = memoryview(buf)
    received = 0
    while received < n:
        chunk_len = sock.recv_into(view[received:], n - received)
        if chunk_len == 0:
            raise ConnectionError("Socket closed by peer")
        received += chunk_len
    return bytes(buf)


def read_packet(sock: socket.socket) -> Packet:
    """Read one framed packet from a TCP socket."""
    header = recv_exact(sock, HEADER_SIZE)
    frame_type, flags, timestamp_us, length = HEADER_STRUCT.unpack(header)
    if length > MAX_PAYLOAD_SIZE:
        raise ValueError(f"Packet length {length} exceeds safety limit")
    payload = recv_exact(sock, length) if length > 0 else b""
    return Packet(
        frame_type=frame_type,
        flags=flags,
        timestamp_us=timestamp_us,
        payload=payload,
    )
