"""Real-time studio image processing pipeline (presets, crop, color grading, vignette, sharpen)."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np


@dataclass(slots=True)
class ImageSettings:
    rotation_deg: int = 0  # 0, 90, 180, 270
    mirror_h: bool = False
    mirror_v: bool = False
    crop_zoom: float = 1.0  # 1.0 .. 2.0 digital reframing
    brightness: float = 0.0  # -40 .. +40
    contrast: float = 1.0  # 0.6 .. 1.6
    saturation: float = 1.0  # 0.0 .. 2.0
    warmth: float = 0.0  # -30 .. +30
    sharpness: float = 0.0  # 0.0 .. 1.0
    vignette: float = 0.0  # 0.0 .. 1.0
    bypass_color: bool = False

    def is_identity_color(self) -> bool:
        return (
            self.bypass_color
            or (
                abs(self.brightness) < 0.5
                and abs(self.contrast - 1.0) < 0.01
                and abs(self.saturation - 1.0) < 0.01
                and abs(self.warmth) < 0.5
                and self.sharpness < 0.02
                and self.vignette < 0.02
            )
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> ImageSettings:
        valid = {k: v for k, v in data.items() if k in cls.__slots__}
        return cls(**valid)


COLOR_PRESETS: dict[str, dict[str, float]] = {
    "Natural": {
        "brightness": 0.0,
        "contrast": 1.0,
        "saturation": 1.0,
        "warmth": 0.0,
        "sharpness": 0.0,
        "vignette": 0.0,
    },
    "Estudio": {
        "brightness": 7.0,
        "contrast": 1.08,
        "saturation": 1.06,
        "warmth": 3.0,
        "sharpness": 0.25,
        "vignette": 0.12,
    },
    "Cine": {
        "brightness": -4.0,
        "contrast": 1.18,
        "saturation": 0.92,
        "warmth": 6.0,
        "sharpness": 0.20,
        "vignette": 0.35,
    },
    "Cálido": {
        "brightness": 4.0,
        "contrast": 1.05,
        "saturation": 1.12,
        "warmth": 14.0,
        "sharpness": 0.12,
        "vignette": 0.15,
    },
    "Frío Tech": {
        "brightness": 3.0,
        "contrast": 1.12,
        "saturation": 0.95,
        "warmth": -11.0,
        "sharpness": 0.30,
        "vignette": 0.20,
    },
    "B&N Pro": {
        "brightness": 2.0,
        "contrast": 1.24,
        "saturation": 0.0,
        "warmth": 0.0,
        "sharpness": 0.28,
        "vignette": 0.32,
    },
}

_vignette_cache: dict[tuple[int, int, int], np.ndarray] = {}


def _get_vignette_mask(h: int, w: int, strength: float) -> np.ndarray:
    bucket = int(round(strength * 20))
    key = (h, w, bucket)
    cached = _vignette_cache.get(key)
    if cached is not None:
        return cached
    if len(_vignette_cache) > 12:
        _vignette_cache.clear()
    y = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    x = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r2 = x * x + y * y
    mask = np.clip(1.0 - (strength * 0.45) * r2, 0.35, 1.0)
    mask_u8 = (mask * 255.0).astype(np.uint8)[:, :, None]
    _vignette_cache[key] = mask_u8
    return mask_u8


def process_frame(rgb: np.ndarray, settings: ImageSettings) -> np.ndarray:
    """Apply geometric and studio color adjustments to an RGB24 frame."""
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

    if settings.crop_zoom > 1.01:
        h, w = out.shape[:2]
        cw = max(16, int(w / settings.crop_zoom))
        ch = max(16, int(h / settings.crop_zoom))
        x0 = (w - cw) // 2
        y0 = (h - ch) // 2
        cropped = out[y0 : y0 + ch, x0 : x0 + cw]
        out = cv2.resize(cropped, (w, h), interpolation=cv2.INTER_LINEAR)

    if settings.is_identity_color():
        return out

    if abs(settings.brightness) >= 0.5 or abs(settings.contrast - 1.0) >= 0.01:
        out = cv2.convertScaleAbs(out, alpha=settings.contrast, beta=settings.brightness)

    if settings.saturation <= 0.02:
        gray = cv2.cvtColor(out, cv2.COLOR_RGB2GRAY)
        out = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
    elif abs(settings.saturation - 1.0) >= 0.01:
        hsv = cv2.cvtColor(out, cv2.COLOR_RGB2HSV).astype(np.float32)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * settings.saturation, 0, 255)
        out = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)

    if abs(settings.warmth) >= 0.5:
        shift = int(settings.warmth * 1.2)
        arr = out.astype(np.int16)
        arr[:, :, 0] = np.clip(arr[:, :, 0] + shift, 0, 255)
        arr[:, :, 2] = np.clip(arr[:, :, 2] - shift, 0, 255)
        out = arr.astype(np.uint8)

    if settings.sharpness >= 0.02:
        blurred = cv2.GaussianBlur(out, (0, 0), sigmaX=1.2)
        amount = settings.sharpness * 1.1
        out = cv2.addWeighted(out, 1.0 + amount, blurred, -amount, 0)

    if settings.vignette >= 0.02:
        h, w = out.shape[:2]
        mask = _get_vignette_mask(h, w, settings.vignette)
        out = ((out.astype(np.uint16) * mask.astype(np.uint16)) >> 8).astype(np.uint8)

    return out
