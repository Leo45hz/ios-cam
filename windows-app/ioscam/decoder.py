"""Low-latency multi-threaded H.264 and HEVC (H.265) Annex-B decoder using PyAV."""

from __future__ import annotations

import av
import numpy as np


class VideoDecoder:
    """Decodes raw H.264 or HEVC Annex-B access units into RGB24 numpy frames."""

    def __init__(self, codec_name: str = "h264") -> None:
        self._codec_name = codec_name
        self._codec = self._create_codec(codec_name)
        self._waiting_for_keyframe = True

    @property
    def codec_name(self) -> str:
        return self._codec_name

    @staticmethod
    def _create_codec(codec_name: str) -> av.CodecContext:
        ctx = av.CodecContext.create(codec_name, "r")
        try:
            ctx.thread_type = "SLICE"
            ctx.thread_count = 0
        except Exception:
            pass
        try:
            ctx.flags |= av.codec.context.Flags.LOW_DELAY
        except Exception:
            pass
        try:
            ctx.open()
        except Exception:
            pass
        return ctx

    def reset(self, codec_name: str | None = None) -> None:
        if codec_name is not None:
            self._codec_name = codec_name
        self._codec = self._create_codec(self._codec_name)
        self._waiting_for_keyframe = True

    def decode(
        self,
        annex_b_data: bytes,
        is_keyframe: bool = False,
        target_max_height: int | None = None,
        codec_name: str | None = None,
    ) -> list[np.ndarray]:
        """Decode one Annex-B access unit into RGB24 uint8 arrays (H, W, 3)."""
        if not annex_b_data:
            return []

        if codec_name and codec_name != self._codec_name:
            self.reset(codec_name)

        if self._waiting_for_keyframe:
            if not is_keyframe and not self._contains_keyframe(annex_b_data, self._codec_name):
                return []
            self._waiting_for_keyframe = False

        try:
            packet = av.Packet(annex_b_data)
            frames = self._codec.decode(packet)
            out: list[np.ndarray] = []
            for f in frames:
                if target_max_height and f.height > target_max_height:
                    new_h = target_max_height
                    new_w = int(round(f.width * (new_h / f.height)))
                    new_w += new_w % 2
                    out.append(f.reformat(width=new_w, height=new_h, format="rgb24").to_ndarray())
                else:
                    out.append(f.to_ndarray(format="rgb24"))
            return out
        except av.FFmpegError:
            self._waiting_for_keyframe = True
            return []

    @staticmethod
    def _contains_keyframe(data: bytes, codec_name: str) -> bool:
        i = 0
        limit = len(data) - 4
        while i < limit:
            if data[i] == 0 and data[i + 1] == 0:
                start_len = 0
                if data[i + 2] == 1:
                    start_len = 3
                elif i + 4 < len(data) and data[i + 2] == 0 and data[i + 3] == 1:
                    start_len = 4
                if start_len:
                    hdr = data[i + start_len]
                    if codec_name == "hevc":
                        nal_type = (hdr >> 1) & 0x3F
                        if nal_type in (19, 20, 32, 33, 34):
                            return True
                    else:
                        nal_type = hdr & 0x1F
                        if nal_type in (5, 7):
                            return True
                    i += start_len + 1
                    continue
            i += 1
        return False


# Backward-compatible alias
H264Decoder = VideoDecoder
