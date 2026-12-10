"""Low-latency H.264 Annex-B video decoder using PyAV (FFmpeg)."""

from __future__ import annotations

import av
import numpy as np


class H264Decoder:
    """Decodes raw H.264 Annex-B access units into RGB24 numpy frames."""

    def __init__(self) -> None:
        self._codec = self._create_codec()
        self._waiting_for_keyframe = True

    @staticmethod
    def _create_codec() -> av.CodecContext:
        ctx = av.CodecContext.create("h264", "r")
        # Prefer slice-level threading to avoid multi-frame buffering delay
        try:
            ctx.thread_type = "SLICE"
        except Exception:
            pass
        try:
            ctx.flags |= av.codec.context.Flags.LOW_DELAY
        except Exception:
            pass
        return ctx

    def reset(self) -> None:
        self._codec = self._create_codec()
        self._waiting_for_keyframe = True

    def decode(self, annex_b_data: bytes, is_keyframe: bool = False) -> list[np.ndarray]:
        """Decode one Annex-B access unit into a list of RGB24 uint8 arrays (H, W, 3)."""
        if not annex_b_data:
            return []

        if self._waiting_for_keyframe:
            if not is_keyframe and not self._contains_sps_or_idr(annex_b_data):
                return []
            self._waiting_for_keyframe = False

        try:
            packet = av.Packet(annex_b_data)
            frames = self._codec.decode(packet)
            return [f.to_ndarray(format="rgb24") for f in frames]
        except av.FFmpegError:
            # Wait for next IDR keyframe with SPS/PPS to recover cleanly
            self._waiting_for_keyframe = True
            return []

    @staticmethod
    def _contains_sps_or_idr(data: bytes) -> bool:
        # Quick scan for 0x000001 or 0x00000001 start codes with NALU type 5 (IDR) or 7 (SPS)
        i = 0
        limit = len(data) - 4
        while i < limit:
            if data[i] == 0 and data[i + 1] == 0:
                if data[i + 2] == 1:
                    nal_type = data[i + 3] & 0x1F
                    if nal_type in (5, 7):
                        return True
                    i += 4
                    continue
                if i + 4 < len(data) and data[i + 2] == 0 and data[i + 3] == 1:
                    nal_type = data[i + 4] & 0x1F
                    if nal_type in (5, 7):
                        return True
                    i += 5
                    continue
            i += 1
        return False
