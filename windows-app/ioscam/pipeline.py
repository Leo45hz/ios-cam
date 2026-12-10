"""Real-time image processing pipeline (rotation, mirror, color grading, sharpen)."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(slots=True)
class ImageSettings:
    rotation_deg: int = 0  # 0, 90, 180, 270
    mirror_h: bool = False
    mirror_v: bool = False
    brightness: float = 0.0  # -50 .. +50
    contrast: float = 1.0  # 0.5 .. 1.8
    saturation: float = 1.0  # 0.0 .. 2.0
    warmth: float = 0.0  # -30 (cool) .. +30 (warm)
    sharpness: float = 0.0  # 0.0 .. 1.0

    def is_identity_color(self) -> bool:
        return (
            abs(self.brightness) < 0.5
            and abs(self.contrast - 1.0) < 0.01
            and abs(self.saturation - 1.0) < 0.01
            and abs(self.warmth) < 0.5
            and self.sharpness < 0.02
        )


def process_frame(rgb: np.ndarray, settings: ImageSettings) -> np.ndarray:
    """Apply geometric and color adjustments to an RGB24 frame."""
    out = rgb

    rot = settings.rotation_deg % 360
    if rot == 90:
        out = cv2.rotate(out, cv2.ROTATE_90_CLOCKWISE)
    elif rot == 180:
        out = cv2.rotate(out, cv2.ROTATE_180)
    elif rot == 270:
        out = cv2.rotate(out, cv2.ROTATE_90_COUNTERCLOCKWISE)

    if settings.mirror_h and settings.mirror_v:
        out = cv2.flip(out, -1)
    elif settings.mirror_h:
        out = cv2.flip(out, 1)
    elif settings.mirror_v:
        out = cv2.flip(out, 0)

    if settings.is_identity_color():
        return out

    # Brightness + Contrast in one vectorized OpenCV call
    if abs(settings.brightness) >= 0.5 or abs(settings.contrast - 1.0) >= 0.01:
        out = cv2.convertScaleAbs(out, alpha=settings.contrast, beta=settings.brightness)

    # Saturation in HSV space
    if abs(settings.saturation - 1.0) >= 0.01:
        hsv = cv2.cvtColor(out, cv2.COLOR_RGB2HSV).astype(np.float32)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * settings.saturation, 0, 255)
        out = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)

    # Color temperature shift (R vs B channel balance)
    if abs(settings.warmth) >= 0.5:
        shift = settings.warmth * 1.2
        arr = out.astype(np.int16)
        arr[:, :, 0] = np.clip(arr[:, :, 0] + int(shift), 0, 255)
        arr[:, :, 2] = np.clip(arr[:, :, 2] - int(shift), 0, 255)
        out = arr.astype(np.uint8)

    # Unsharp mask sharpening
    if settings.sharpness >= 0.02:
        blurred = cv2.GaussianBlur(out, (0, 0), sigmaX=1.2)
        amount = settings.sharpness * 1.1
        out = cv2.addWeighted(out, 1.0 + amount, blurred, -amount, 0)

    return out
