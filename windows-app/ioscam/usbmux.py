"""Pure-Python Apple usbmuxd client for automatic iPhone USB detection and TCP tunneling."""

from __future__ import annotations

import plistlib
import socket
import struct
import threading
import time
from dataclasses import dataclass
from typing import Callable

USBMUXD_HOST = "127.0.0.1"
USBMUXD_PORT = 27015

# usbmuxd binary header: length (4B), version (4B), msg_type (4B), tag (4B)
MUX_HEADER = struct.Struct("<IIII")
MUX_VERSION_PLIST = 1
MUX_MSG_PLIST = 8


@dataclass(slots=True)
class USBDevice:
    device_id: int
    serial: str
    product_id: int
    connection_type: str


def _send_plist(sock: socket.socket, tag: int, payload_dict: dict) -> None:
    body = plistlib.dumps(payload_dict, fmt=plistlib.FMT_XML)
    header = MUX_HEADER.pack(MUX_HEADER.size + len(body), MUX_VERSION_PLIST, MUX_MSG_PLIST, tag)
    sock.sendall(header + body)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray(n)
    view = memoryview(buf)
    got = 0
    while got < n:
        r = sock.recv_into(view[got:], n - got)
        if r == 0:
            raise ConnectionError("usbmuxd connection closed")
        got += r
    return bytes(buf)


def _recv_plist(sock: socket.socket) -> tuple[int, dict]:
    raw_header = _recv_exact(sock, MUX_HEADER.size)
    length, version, msg_type, tag = MUX_HEADER.unpack(raw_header)
    body_len = length - MUX_HEADER.size
    body = _recv_exact(sock, body_len) if body_len > 0 else b""
    if version != MUX_VERSION_PLIST or msg_type != MUX_MSG_PLIST:
        raise ValueError(f"Unexpected usbmuxd packet version={version}, type={msg_type}")
    return tag, plistlib.loads(body)


def is_usbmuxd_available(timeout: float = 0.4) -> bool:
    """Return True if Apple Mobile Device / usbmuxd daemon is listening on 127.0.0.1:27015."""
    try:
        with socket.create_connection((USBMUXD_HOST, USBMUXD_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def connect_usb_port(device_id: int, port: int, timeout: float = 3.0) -> socket.socket:
    """Open a raw TCP tunnel through usbmuxd to a listening port on the connected iPhone."""
    sock = socket.create_connection((USBMUXD_HOST, USBMUXD_PORT), timeout=timeout)
    try:
        # usbmuxd Connect expects PortNumber in network byte order passed as integer
        _send_plist(
            sock,
            tag=1,
            payload_dict={
                "MessageType": "Connect",
                "ClientVersionString": "ios-cam-windows",
                "ProgName": "ios-cam",
                "DeviceID": device_id,
                "PortNumber": socket.htons(port),
            },
        )
        _, reply = _recv_plist(sock)
        if reply.get("MessageType") == "Result":
            err = int(reply.get("Number", -1))
            if err == 0:
                sock.settimeout(None)
                return sock
            if err == 3:
                raise ConnectionRefusedError(
                    f"Port {port} is not open on iPhone (open iOS Cam app on the phone)"
                )
            raise OSError(f"usbmuxd Connect failed with code {err}: {reply}")
        raise OSError(f"Unexpected usbmuxd reply: {reply}")
    except Exception:
        sock.close()
        raise


class USBMuxWatcher:
    """Background watcher that monitors USB iPhone attach/detach events via usbmuxd."""

    def __init__(
        self,
        on_change: Callable[[list[USBDevice], bool], None] | None = None,
    ) -> None:
        self._on_change = on_change
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._devices: dict[int, USBDevice] = {}
        self._service_available = False

    @property
    def service_available(self) -> bool:
        with self._lock:
            return self._service_available

    def get_devices(self) -> list[USBDevice]:
        with self._lock:
            return list(self._devices.values())

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="usbmux-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _notify(self) -> None:
        if self._on_change is not None:
            with self._lock:
                devices = list(self._devices.values())
                avail = self._service_available
            self._on_change(devices, avail)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            sock: socket.socket | None = None
            try:
                sock = socket.create_connection((USBMUXD_HOST, USBMUXD_PORT), timeout=2.0)
                sock.settimeout(2.0)
                _send_plist(
                    sock,
                    tag=1,
                    payload_dict={
                        "MessageType": "Listen",
                        "ClientVersionString": "ios-cam-windows",
                        "ProgName": "ios-cam",
                    },
                )
                _, ack = _recv_plist(sock)
                if ack.get("MessageType") != "Result" or ack.get("Number", -1) != 0:
                    raise OSError(f"usbmuxd Listen rejected: {ack}")

                with self._lock:
                    self._service_available = True
                    self._devices.clear()
                self._notify()

                while not self._stop_event.is_set():
                    try:
                        _, msg = _recv_plist(sock)
                    except socket.timeout:
                        continue

                    mtype = msg.get("MessageType")
                    if mtype == "Attached":
                        props = msg.get("Properties", {})
                        conn_type = str(props.get("ConnectionType", "USB"))
                        if conn_type != "USB":
                            continue
                        dev = USBDevice(
                            device_id=int(msg["DeviceID"]),
                            serial=str(props.get("SerialNumber", "")),
                            product_id=int(props.get("ProductID", 0)),
                            connection_type=conn_type,
                        )
                        with self._lock:
                            self._devices[dev.device_id] = dev
                        self._notify()
                    elif mtype == "Detached":
                        dev_id = int(msg["DeviceID"])
                        with self._lock:
                            self._devices.pop(dev_id, None)
                        self._notify()

            except OSError:
                with self._lock:
                    changed = self._service_available or bool(self._devices)
                    self._service_available = False
                    self._devices.clear()
                if changed:
                    self._notify()
                time.sleep(1.5)
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
