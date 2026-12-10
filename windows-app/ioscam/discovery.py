"""Local Wi-Fi UDP discovery listener for iOS Cam devices."""

from __future__ import annotations

import json
import socket
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .protocol import DEFAULT_TCP_PORT, DEFAULT_UDP_DISCOVERY_PORT


@dataclass(slots=True)
class WifiDevice:
    name: str
    ip: str
    port: int
    model: str
    last_seen: float


class WifiDiscovery:
    """Listens for UDP broadcast beacons emitted by the iOS Cam app on the local network."""

    def __init__(
        self,
        listen_port: int = DEFAULT_UDP_DISCOVERY_PORT,
        on_change: Callable[[list[WifiDevice]], None] | None = None,
    ) -> None:
        self._listen_port = listen_port
        self._on_change = on_change
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._devices: dict[str, WifiDevice] = {}

    def get_devices(self) -> list[WifiDevice]:
        now = time.monotonic()
        with self._lock:
            stale = [ip for ip, d in self._devices.items() if now - d.last_seen > 6.0]
            for ip in stale:
                del self._devices[ip]
            return list(self._devices.values())

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="wifi-discovery", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", self._listen_port))
            sock.settimeout(1.0)
            while not self._stop_event.is_set():
                try:
                    data, (ip, _) = sock.recvfrom(2048)
                    info = json.loads(data.decode("utf-8"))
                    if info.get("app") != "ios-cam":
                        continue
                    dev = WifiDevice(
                        name=str(info.get("name", "iPhone")),
                        ip=ip,
                        port=int(info.get("port", DEFAULT_TCP_PORT)),
                        model=str(info.get("model", "iPhone")),
                        last_seen=time.monotonic(),
                    )
                    with self._lock:
                        is_new = ip not in self._devices
                        self._devices[ip] = dev
                    if is_new and self._on_change is not None:
                        self._on_change(self.get_devices())
                except socket.timeout:
                    # Prune expired devices periodically
                    before = len(self._devices)
                    devices = self.get_devices()
                    if len(devices) != before and self._on_change is not None:
                        self._on_change(devices)
                except (ValueError, UnicodeDecodeError, OSError):
                    continue
        except OSError:
            pass
        finally:
            sock.close()
