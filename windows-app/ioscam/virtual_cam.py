"""Virtual Camera output bridge using pyvirtualcam (OBS Virtual Camera on Windows)."""

from __future__ import annotations

import threading
import time

import cv2
import numpy as np
import pyvirtualcam


class VirtualCamOutput:
    """Manages an OBS Virtual Camera device and handles dynamic resolution changes."""

    def __init__(self, width: int = 1920, height: int = 1080, fps: int = 30) -> None:
        self._lock = threading.Lock()
        self._width = width
        self._height = height
        self._fps = fps
        self._cam: pyvirtualcam.Camera | None = None
        self._enabled = False
        self._last_error: str | None = None
        self._frame_interval = 1.0 / max(1, fps)
        self._last_send_time = 0.0

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    @property
    def device_name(self) -> str:
        with self._lock:
            return self._cam.device if self._cam is not None else "OBS Virtual Camera"

    @property
    def last_error(self) -> str | None:
        with self._lock:
            return self._last_error

    def start(self, width: int | None = None, height: int | None = None, fps: int | None = None) -> bool:
        with self._lock:
            if width:
                self._width = width
            if height:
                self._height = height
            if fps:
                self._fps = max(1, fps)
                self._frame_interval = 1.0 / self._fps
            return self._open_locked()

    def stop(self) -> None:
        with self._lock:
            self._enabled = False
            self._close_locked()

    def send_frame(self, rgb_frame: np.ndarray, target_fps: int = 30) -> None:
        """Send frame to virtual camera with rate limiting to match target FPS."""
        with self._lock:
            if not self._enabled:
                return

            h, w = rgb_frame.shape[:2]

            # Reopen if resolution or FPS changed
            if self._cam is None or w != self._width or h != self._height or target_fps != self._fps:
                self._width = w
                self._height = h
                self._fps = target_fps
                self._frame_interval = 1.0 / max(1, target_fps)
                if not self._open_locked():
                    return

            # Only resize if absolutely necessary (avoid CPU cost)
            if rgb_frame.shape[1] != self._width or rgb_frame.shape[0] != self._height:
                rgb_frame = cv2.resize(rgb_frame, (self._width, self._height), interpolation=cv2.INTER_LINEAR)

            try:
                assert self._cam is not None
                self._cam.send(rgb_frame)
            except Exception as exc:
                self._last_error = str(exc)
                self._close_locked()
                self._enabled = False

    def _open_locked(self) -> bool:
        self._close_locked()
        try:
            self._cam = pyvirtualcam.Camera(
                width=self._width,
                height=self._height,
                fps=max(1, self._fps),
                fmt=pyvirtualcam.PixelFormat.RGB,
                backend="obs",
            )
            self._enabled = True
            self._last_error = None
            self._last_send_time = 0.0
            return True
        except Exception as exc:
            self._cam = None
            self._enabled = False
            self._last_error = (
                f"No se pudo abrir OBS Virtual Camera ({exc}). "
                "Asegúrate de tener OBS Studio instalado y que otra app no esté bloqueando la cámara."
            )
            return False

    def _close_locked(self) -> None:
        if self._cam is not None:
            try:
                self._cam.close()
            except Exception:
                pass
            self._cam = None