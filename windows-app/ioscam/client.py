"""Connection manager for iOS Cam (USB via usbmuxd or Wi-Fi TCP) with HEVC/H.264 & RTT ping."""

from __future__ import annotations

import queue
import socket
import threading
import time
from typing import Any, Callable

import numpy as np

from .decoder import VideoDecoder
from .protocol import (
    DEFAULT_TCP_PORT,
    FRAME_PING,
    FRAME_STATUS_JSON,
    encode_control,
    encode_ping,
    read_packet,
)
from .usbmux import connect_usb_port


class IOSCamClient:
    """Connects to an iPhone running iOS Cam over USB (usbmuxd) or Wi-Fi TCP."""

    def __init__(
        self,
        on_frame: Callable[[np.ndarray, int], None],
        on_status: Callable[[dict[str, Any]], None],
        on_connection_change: Callable[[str, str], None],
        on_telemetry: Callable[[float, float, str], None] | None = None,
    ) -> None:
        self._on_frame = on_frame
        self._on_status = on_status
        self._on_connection_change = on_connection_change
        self._on_telemetry = on_telemetry

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._send_queue: queue.Queue[bytes] = queue.Queue(maxsize=64)
        self._decoder = VideoDecoder("h264")

        self._slot_lock = threading.Lock()
        self._slot_event = threading.Event()
        self._pending_frame: tuple[np.ndarray, int] | None = None
        self._target_max_height: int | None = None

        self._mode: str = "none"
        self._target_device_id: int | None = None
        self._target_ip: str = ""
        self._target_port: int = DEFAULT_TCP_PORT
        self._connected = False
        self._rtt_ms = 0.0
        self._mbps = 0.0
        self._active_codec = "H.264"

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def mode(self) -> str:
        return self._mode

    def set_output_max_height(self, max_height: int | None) -> None:
        self._target_max_height = max_height

    def connect_usb(self, device_id: int, port: int = DEFAULT_TCP_PORT) -> None:
        self.disconnect()
        self._mode = "usb"
        self._target_device_id = device_id
        self._target_port = port
        self._start_worker()

    def connect_wifi(self, ip: str, port: int = DEFAULT_TCP_PORT) -> None:
        self.disconnect()
        self._mode = "wifi"
        self._target_ip = ip.strip()
        self._target_port = port
        self._start_worker()

    def disconnect(self) -> None:
        self._stop_event.set()
        self._slot_event.set()
        self._connected = False
        while not self._send_queue.empty():
            try:
                self._send_queue.get_nowait()
            except queue.Empty:
                break
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._mode = "none"
        self._rtt_ms = 0.0
        self._mbps = 0.0
        self._on_connection_change("disconnected", "Desconectado")

    def send_command(self, cmd: dict[str, Any]) -> None:
        if not self._connected:
            return
        try:
            self._send_queue.put_nowait(encode_control(cmd))
        except queue.Full:
            pass

    def _enqueue_raw(self, data: bytes) -> None:
        if not self._connected:
            return
        try:
            self._send_queue.put_nowait(data)
        except queue.Full:
            pass

    def _start_worker(self) -> None:
        self._stop_event.clear()
        self._slot_event.clear()
        self._decoder.reset("h264")
        self._thread = threading.Thread(target=self._run, name="ioscam-client", daemon=True)
        self._thread.start()

    def _open_socket(self) -> socket.socket:
        if self._mode == "usb":
            assert self._target_device_id is not None
            return connect_usb_port(self._target_device_id, self._target_port, timeout=3.0)
        if self._mode == "wifi":
            sock = socket.create_connection((self._target_ip, self._target_port), timeout=3.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(None)
            return sock
        raise RuntimeError("Invalid connection mode")

    def _run(self) -> None:
        consumer_stop = threading.Event()
        consumer = threading.Thread(
            target=self._frame_consumer_loop,
            args=(consumer_stop,),
            name="ioscam-frame-consumer",
            daemon=True,
        )
        consumer.start()

        try:
            while not self._stop_event.is_set():
                sock: socket.socket | None = None
                writer_stop = threading.Event()
                try:
                    label = "USB" if self._mode == "usb" else f"Wi-Fi ({self._target_ip})"
                    self._on_connection_change("connecting", f"Conectando por {label}...")
                    sock = self._open_socket()
                    try:
                        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
                    except OSError:
                        pass

                    self._connected = True
                    self._decoder.reset("h264")
                    self._on_connection_change("connected", f"Conectado por {label}")
                    self.send_command({"cmd": "request_keyframe"})

                    writer = threading.Thread(
                        target=self._writer_loop,
                        args=(sock, writer_stop),
                        name="ioscam-writer",
                        daemon=True,
                    )
                    writer.start()

                    bytes_window = 0
                    bw_ts = time.monotonic()
                    last_ping_ts = 0.0

                    while not self._stop_event.is_set():
                        now = time.monotonic()
                        if now - last_ping_ts >= 1.5:
                            last_ping_ts = now
                            self._enqueue_raw(encode_ping(time.perf_counter_ns() // 1000))

                        pkt = read_packet(sock)
                        bytes_window += len(pkt.payload) + 14
                        now = time.monotonic()
                        if now - bw_ts >= 1.0:
                            self._mbps = (bytes_window * 8.0) / ((now - bw_ts) * 1_000_000.0)
                            if self._on_telemetry is not None:
                                self._on_telemetry(self._mbps, self._rtt_ms, self._active_codec)
                            bytes_window = 0
                            bw_ts = now

                        if pkt.is_video:
                            cname = pkt.codec_name
                            self._active_codec = "HEVC" if cname == "hevc" else "H.264"
                            frames = self._decoder.decode(
                                pkt.payload,
                                is_keyframe=pkt.is_keyframe,
                                target_max_height=self._target_max_height,
                                codec_name=cname,
                            )
                            if frames:
                                latest = frames[-1]
                                with self._slot_lock:
                                    self._pending_frame = (latest, pkt.timestamp_us)
                                self._slot_event.set()
                        elif pkt.frame_type == FRAME_STATUS_JSON:
                            try:
                                self._on_status(pkt.decode_json())
                            except ValueError:
                                pass
                        elif pkt.frame_type == FRAME_PING and pkt.timestamp_us > 0:
                            now_us = time.perf_counter_ns() // 1000
                            rtt = max(0.0, (now_us - pkt.timestamp_us) / 1000.0)
                            if rtt < 5000.0:
                                self._rtt_ms = rtt
                                if self._on_telemetry is not None:
                                    self._on_telemetry(self._mbps, self._rtt_ms, self._active_codec)

                except ConnectionRefusedError as exc:
                    self._connected = False
                    self._on_connection_change("waiting_app", str(exc))
                    self._sleep_interruptible(1.5)
                except (OSError, ConnectionError, ValueError) as exc:
                    self._connected = False
                    if not self._stop_event.is_set():
                        self._on_connection_change("reconnecting", f"Reconectando... ({exc})")
                        self._sleep_interruptible(1.5)
                finally:
                    self._connected = False
                    writer_stop.set()
                    if sock is not None:
                        try:
                            sock.close()
                        except OSError:
                            pass
        finally:
            consumer_stop.set()
            self._slot_event.set()

    def _frame_consumer_loop(self, consumer_stop: threading.Event) -> None:
        while not consumer_stop.is_set() and not self._stop_event.is_set():
            self._slot_event.wait(timeout=0.2)
            self._slot_event.clear()
            with self._slot_lock:
                item = self._pending_frame
                self._pending_frame = None
            if item is not None:
                rgb, ts = item
                self._on_frame(rgb, ts)

    def _writer_loop(self, sock: socket.socket, writer_stop: threading.Event) -> None:
        while not writer_stop.is_set() and not self._stop_event.is_set():
            try:
                payload = self._send_queue.get(timeout=0.3)
                sock.sendall(payload)
            except queue.Empty:
                continue
            except OSError:
                break

    def _sleep_interruptible(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            time.sleep(0.1)
