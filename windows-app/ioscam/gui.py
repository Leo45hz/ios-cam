"""Camo-inspired dark desktop UI for iOS Cam on Windows."""

from __future__ import annotations

import math
import os
import sys
import threading
import time
from fractions import Fraction
from typing import Any

import av
import customtkinter as ctk
import cv2
import numpy as np
from PIL import Image

from .client import IOSCamClient
from .decoder import H264Decoder
from .discovery import WifiDevice, WifiDiscovery
from .pipeline import ImageSettings, process_frame
from .protocol import DEFAULT_TCP_PORT
from .usbmux import USBDevice, USBMuxWatcher
from .virtual_cam import VirtualCamOutput


def _resolve_asset_path(rel_path: str) -> str | None:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidate = os.path.join(base, rel_path)
        if os.path.exists(candidate):
            return candidate
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidate = os.path.join(here, rel_path)
    return candidate if os.path.exists(candidate) else None


class IOSCamApp(ctk.CTk):
    """Main desktop application window."""

    def __init__(self) -> None:
        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("iOS Cam — Studio Webcam para iPhone")
        self.geometry("1260x800")
        self.minsize(1000, 680)
        self.configure(fg_color="#0D1017")

        ico = _resolve_asset_path(os.path.join("assets", "icon.ico"))
        if ico:
            try:
                self.iconbitmap(ico)
            except Exception:
                pass

        # State
        self._frame_lock = threading.Lock()
        self._latest_rgb: np.ndarray | None = None
        self._preview_dirty = False
        self._fps_counter = 0
        self._fps_last_ts = time.monotonic()
        self._measured_fps = 0.0
        self._measured_mbps = 0.0
        self._current_res = (1920, 1080)
        self._target_fps = 30
        self._device_status: dict[str, Any] = {}
        self._connection_state = "disconnected"
        self._connection_text = "Esperando iPhone..."
        self._auto_usb = True
        self._usb_devices: list[USBDevice] = []
        self._wifi_devices: list[WifiDevice] = []
        self._usbmux_available = False
        self._lens_map: dict[str, str] = {}

        self._image_settings = ImageSettings()
        self._vcam = VirtualCamOutput(width=1920, height=1080, fps=30)

        # Test stream state
        self._test_running = False
        self._test_stop = threading.Event()
        self._test_thread: threading.Thread | None = None

        # Networking & discovery
        self._client = IOSCamClient(
            on_frame=self._handle_incoming_frame,
            on_status=self._handle_status,
            on_connection_change=self._handle_connection_change,
            on_bandwidth=self._handle_bandwidth,
        )
        self._usb_watcher = USBMuxWatcher(on_change=self._handle_usb_change)
        self._wifi_discovery = WifiDiscovery(on_change=self._handle_wifi_change)

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._usb_watcher.start()
        self._wifi_discovery.start()
        self.after(30, self._ui_tick)

    # ------------------------------------------------------------------ UI setup

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._sidebar = ctk.CTkScrollableFrame(
            self,
            width=340,
            corner_radius=0,
            fg_color="#141824",
            scrollbar_button_color="#2A3142",
        )
        self._sidebar.grid(row=0, column=0, sticky="nsew")

        title_lbl = ctk.CTkLabel(
            self._sidebar,
            text="iOS Cam Studio",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#F8FAFC",
        )
        title_lbl.pack(anchor="w", padx=16, pady=(16, 2))

        subtitle_lbl = ctk.CTkLabel(
            self._sidebar,
            text="4K / 60 FPS sin marca de agua ni pagos",
            font=ctk.CTkFont(size=12),
            text_color="#94A3B8",
        )
        subtitle_lbl.pack(anchor="w", padx=16, pady=(0, 12))

        self._build_connection_section()
        self._build_camera_section()
        self._build_image_section()

        right = ctk.CTkFrame(self, corner_radius=0, fg_color="#0D1017")
        right.grid(row=0, column=1, sticky="nsew", padx=14, pady=14)
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)

        topbar = ctk.CTkFrame(right, fg_color="#141824", corner_radius=12, height=60)
        topbar.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        topbar.grid_columnconfigure(1, weight=1)

        self._status_pill = ctk.CTkLabel(
            topbar,
            text="● Desconectado",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#F59E0B",
        )
        self._status_pill.grid(row=0, column=0, padx=16, pady=14, sticky="w")

        self._stats_label = ctk.CTkLabel(
            topbar,
            text="0×0 @ 0 FPS  |  0.0 Mbps  |  Cámara Virtual: Apagada",
            font=ctk.CTkFont(size=12),
            text_color="#94A3B8",
        )
        self._stats_label.grid(row=0, column=1, padx=12, pady=14, sticky="w")

        self._vcam_btn = ctk.CTkButton(
            topbar,
            text="Activar Cámara Virtual",
            height=36,
            corner_radius=8,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._toggle_virtual_cam,
        )
        self._vcam_btn.grid(row=0, column=2, padx=14, pady=12, sticky="e")

        self._preview_frame = ctk.CTkFrame(right, fg_color="#090B10", corner_radius=14)
        self._preview_frame.grid(row=1, column=0, sticky="nsew")
        self._preview_frame.grid_rowconfigure(0, weight=1)
        self._preview_frame.grid_columnconfigure(0, weight=1)

        self._preview_label = ctk.CTkLabel(
            self._preview_frame,
            text=(
                "Conecta tu iPhone por cable USB o Wi-Fi\n"
                "y abre la app iOS Cam en el teléfono.\n\n"
                "Consejo para 4K 60 FPS sin retraso:\n"
                "Usa cable USB (con 'Dispositivos Apple') o Wi-Fi 5 GHz,\n"
                "y deja 'Salida Cámara Virtual' en 1080p si usas Discord/Zoom."
            ),
            font=ctk.CTkFont(size=15),
            text_color="#94A3B8",
            justify="center",
        )
        self._preview_label.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)

    def _section_header(self, text: str) -> None:
        lbl = ctk.CTkLabel(
            self._sidebar,
            text=text.upper(),
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#64748B",
        )
        lbl.pack(anchor="w", padx=16, pady=(14, 6))

    def _build_connection_section(self) -> None:
        self._section_header("Conexión")
        card = ctk.CTkFrame(self._sidebar, fg_color="#1B2131", corner_radius=10)
        card.pack(fill="x", padx=14, pady=2)

        self._usb_info_lbl = ctk.CTkLabel(
            card,
            text="USB Apple: Verificando servicio...",
            font=ctk.CTkFont(size=12),
            text_color="#CBD5E1",
            anchor="w",
        )
        self._usb_info_lbl.pack(fill="x", padx=12, pady=(10, 4))

        self._auto_usb_switch = ctk.CTkSwitch(
            card,
            text="Auto-conectar al enchufar USB",
            font=ctk.CTkFont(size=12),
            command=self._on_auto_usb_toggle,
        )
        self._auto_usb_switch.select()
        self._auto_usb_switch.pack(anchor="w", padx=12, pady=4)

        self._device_menu = ctk.CTkOptionMenu(
            card,
            values=["Ningún iPhone detectado"],
            fg_color="#252D40",
            button_color="#334155",
            command=self._on_device_selected,
        )
        self._device_menu.pack(fill="x", padx=12, pady=(6, 6))

        ip_row = ctk.CTkFrame(card, fg_color="transparent")
        ip_row.pack(fill="x", padx=12, pady=(2, 8))
        self._ip_entry = ctk.CTkEntry(
            ip_row,
            placeholder_text="IP Wi-Fi (ej. 192.168.1.50)",
            height=32,
        )
        self._ip_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(
            ip_row,
            text="Conectar",
            width=82,
            height=32,
            command=self._connect_manual_ip,
        ).pack(side="right")

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 10))
        self._test_btn = ctk.CTkButton(
            btn_row,
            text="Probar Simulador Local",
            height=30,
            fg_color="#334155",
            hover_color="#475569",
            command=self._toggle_test_stream,
        )
        self._test_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(
            btn_row,
            text="Desconectar",
            width=92,
            height=30,
            fg_color="#3F1D2B",
            hover_color="#7F1D1D",
            command=self._disconnect_all,
        ).pack(side="right")

    def _build_camera_section(self) -> None:
        self._section_header("Cámara del iPhone")
        card = ctk.CTkFrame(self._sidebar, fg_color="#1B2131", corner_radius=10)
        card.pack(fill="x", padx=14, pady=2)

        ctk.CTkLabel(card, text="Lente", font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(
            anchor="w", padx=12, pady=(10, 2)
        )
        self._lens_menu = ctk.CTkOptionMenu(
            card,
            values=["1x Gran Angular (Principal)"],
            fg_color="#252D40",
            button_color="#334155",
            command=self._on_lens_change,
        )
        self._lens_menu.pack(fill="x", padx=12, pady=(0, 8))

        res_row = ctk.CTkFrame(card, fg_color="transparent")
        res_row.pack(fill="x", padx=12, pady=(0, 8))
        self._res_menu = ctk.CTkOptionMenu(
            res_row,
            values=["1080p (1920x1080)", "4K (3840x2160)", "720p (1280x720)"],
            fg_color="#252D40",
            button_color="#334155",
            command=self._on_res_change,
        )
        self._res_menu.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self._fps_menu = ctk.CTkOptionMenu(
            res_row,
            values=["30 FPS", "60 FPS", "24 FPS"],
            width=96,
            fg_color="#252D40",
            button_color="#334155",
            command=self._on_fps_change,
        )
        self._fps_menu.pack(side="right")

        ctk.CTkLabel(card, text="Bitrate / Fluidez", font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(
            anchor="w", padx=12, pady=(2, 2)
        )
        self._bitrate_menu = ctk.CTkOptionMenu(
            card,
            values=["12 Mbps (Equilibrado)", "8 Mbps (Wi-Fi Fluido)", "20 Mbps (Alta 4K)", "25 Mbps (Máxima USB)"],
            fg_color="#252D40",
            button_color="#334155",
            command=self._on_bitrate_change,
        )
        self._bitrate_menu.pack(fill="x", padx=12, pady=(0, 8))

        ctk.CTkLabel(card, text="Salida PC / Cámara Virtual", font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(
            anchor="w", padx=12, pady=(2, 2)
        )
        self._out_res_menu = ctk.CTkOptionMenu(
            card,
            values=["Nativa (Igual al iPhone)", "1080p (Ultra fluido para 4K)", "720p (Máximo FPS)"],
            fg_color="#252D40",
            button_color="#334155",
            command=self._on_output_scale_change,
        )
        self._out_res_menu.pack(fill="x", padx=12, pady=(0, 8))

        self._zoom_slider, self._zoom_val_lbl = self._add_slider(
            card, "Zoom", 1.0, 5.0, 1.0, "{:.1f}x", self._on_zoom_change
        )

        focus_row = ctk.CTkFrame(card, fg_color="transparent")
        focus_row.pack(fill="x", padx=12, pady=(4, 0))
        self._auto_focus_switch = ctk.CTkSwitch(
            focus_row,
            text="Enfoque Automático",
            font=ctk.CTkFont(size=12),
            command=self._on_focus_mode,
        )
        self._auto_focus_switch.select()
        self._auto_focus_switch.pack(anchor="w")
        self._focus_slider, self._focus_val_lbl = self._add_slider(
            card, "Enfoque manual", 0.0, 1.0, 0.5, "{:.2f}", self._on_focus_manual
        )

        exp_row = ctk.CTkFrame(card, fg_color="transparent")
        exp_row.pack(fill="x", padx=12, pady=(4, 0))
        self._auto_exp_switch = ctk.CTkSwitch(
            exp_row,
            text="Exposición Automática",
            font=ctk.CTkFont(size=12),
            command=self._on_exposure_mode,
        )
        self._auto_exp_switch.select()
        self._auto_exp_switch.pack(anchor="w")
        self._exp_slider, self._exp_val_lbl = self._add_slider(
            card, "Compensación EV", -2.5, 2.5, 0.0, "{:+.1f}", self._on_exposure_bias
        )

        self._torch_switch = ctk.CTkSwitch(
            card,
            text="Linterna / Luz de relleno",
            font=ctk.CTkFont(size=12),
            command=self._on_torch_toggle,
        )
        self._torch_switch.pack(anchor="w", padx=12, pady=(6, 12))

    def _build_image_section(self) -> None:
        self._section_header("Imagen y Encuadre (PC)")
        card = ctk.CTkFrame(self._sidebar, fg_color="#1B2131", corner_radius=10)
        card.pack(fill="x", padx=14, pady=(2, 18))

        rot_row = ctk.CTkFrame(card, fg_color="transparent")
        rot_row.pack(fill="x", padx=12, pady=(10, 6))
        ctk.CTkLabel(rot_row, text="Rotar:", font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(
            side="left"
        )
        self._rot_seg = ctk.CTkSegmentedButton(
            rot_row,
            values=["0°", "90°", "180°", "270°"],
            command=self._on_rotation_change,
        )
        self._rot_seg.set("0°")
        self._rot_seg.pack(side="right")

        flip_row = ctk.CTkFrame(card, fg_color="transparent")
        flip_row.pack(fill="x", padx=12, pady=4)
        self._mirror_h_sw = ctk.CTkSwitch(
            flip_row, text="Espejo H", font=ctk.CTkFont(size=12), command=self._on_mirror_change
        )
        self._mirror_h_sw.pack(side="left", padx=(0, 12))
        self._mirror_v_sw = ctk.CTkSwitch(
            flip_row, text="Espejo V", font=ctk.CTkFont(size=12), command=self._on_mirror_change
        )
        self._mirror_v_sw.pack(side="left")

        self._bright_slider, self._bright_val_lbl = self._add_slider(
            card, "Brillo", -40.0, 40.0, 0.0, "{:+.0f}", self._on_image_slider
        )
        self._contrast_slider, self._contrast_val_lbl = self._add_slider(
            card, "Contraste", 0.6, 1.6, 1.0, "{:.2f}", self._on_image_slider
        )
        self._sat_slider, self._sat_val_lbl = self._add_slider(
            card, "Saturación", 0.0, 2.0, 1.0, "{:.2f}", self._on_image_slider
        )
        self._warmth_slider, self._warmth_val_lbl = self._add_slider(
            card, "Temperatura", -30.0, 30.0, 0.0, "{:+.0f}", self._on_image_slider
        )
        self._sharp_slider, self._sharp_val_lbl = self._add_slider(
            card, "Nitidez", 0.0, 1.0, 0.0, "{:.2f}", self._on_image_slider
        )

        ctk.CTkButton(
            card,
            text="Restablecer Ajustes",
            height=30,
            fg_color="#334155",
            hover_color="#475569",
            command=self._reset_image_settings,
        ).pack(fill="x", padx=12, pady=(6, 12))

    def _add_slider(
        self,
        parent: ctk.CTkFrame,
        label: str,
        min_v: float,
        max_v: float,
        default: float,
        fmt: str,
        cmd,
    ) -> tuple[ctk.CTkSlider, ctk.CTkLabel]:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(4, 0))
        ctk.CTkLabel(row, text=label, font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(side="left")
        val_lbl = ctk.CTkLabel(
            row,
            text=fmt.format(default),
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#60A5FA",
        )
        val_lbl.pack(side="right")

        def _wrapped(v: float) -> None:
            val_lbl.configure(text=fmt.format(float(v)))
            cmd(v)

        slider = ctk.CTkSlider(parent, from_=min_v, to=max_v, command=_wrapped)
        slider.set(default)
        slider.pack(fill="x", padx=12, pady=(2, 4))
        return slider, val_lbl

    # ------------------------------------------------------------------ Discovery & USB

    def _handle_usb_change(self, devices: list[USBDevice], service_available: bool) -> None:
        self.after(0, self._apply_usb_update, devices, service_available)

    def _apply_usb_update(self, devices: list[USBDevice], service_available: bool) -> None:
        self._usb_devices = devices
        self._usbmux_available = service_available

        if not service_available:
            self._usb_info_lbl.configure(
                text="USB Apple: No detectado (usa Wi-Fi o instala Dispositivos Apple)",
                text_color="#F59E0B",
            )
        elif not devices:
            self._usb_info_lbl.configure(
                text="USB Apple: Listo (conecta tu iPhone por cable)",
                text_color="#94A3B8",
            )
        else:
            self._usb_info_lbl.configure(
                text=f"USB Apple: {len(devices)} iPhone conectado",
                text_color="#10B981",
            )

        self._refresh_device_menu()

        if (
            self._auto_usb
            and devices
            and not self._client.is_connected
            and not self._test_running
            and self._connection_state == "disconnected"
        ):
            self._client.connect_usb(devices[0].device_id, DEFAULT_TCP_PORT)

    def _handle_wifi_change(self, devices: list[WifiDevice]) -> None:
        self.after(0, self._apply_wifi_update, devices)

    def _apply_wifi_update(self, devices: list[WifiDevice]) -> None:
        self._wifi_devices = devices
        self._refresh_device_menu()

    def _refresh_device_menu(self) -> None:
        items: list[str] = []
        for d in self._usb_devices:
            short = d.serial[:8] if d.serial else str(d.device_id)
            items.append(f"[USB] iPhone ({short}) #{d.device_id}")
        for w in self._wifi_devices:
            items.append(f"[Wi-Fi] {w.name} ({w.ip})")
        if not items:
            items = ["Ningún iPhone detectado"]
        self._device_menu.configure(values=items)
        if self._device_menu.get() not in items:
            self._device_menu.set(items[0])

    def _on_device_selected(self, choice: str) -> None:
        self._stop_test_stream()
        if choice.startswith("[USB]"):
            try:
                dev_id = int(choice.split("#")[-1])
                self._client.connect_usb(dev_id, DEFAULT_TCP_PORT)
            except ValueError:
                pass
        elif choice.startswith("[Wi-Fi]"):
            ip = choice.rsplit("(", 1)[-1].rstrip(")")
            self._client.connect_wifi(ip, DEFAULT_TCP_PORT)

    def _on_auto_usb_toggle(self) -> None:
        self._auto_usb = bool(self._auto_usb_switch.get())

    def _connect_manual_ip(self) -> None:
        ip = self._ip_entry.get().strip()
        if not ip:
            return
        self._stop_test_stream()
        self._client.connect_wifi(ip, DEFAULT_TCP_PORT)

    def _disconnect_all(self) -> None:
        self._stop_test_stream()
        self._client.disconnect()

    # ------------------------------------------------------------------ Camera commands

    def _on_lens_change(self, label: str) -> None:
        lens_id = self._lens_map.get(label)
        if lens_id:
            self._client.send_command({"cmd": "set_lens", "lens": lens_id})

    def _on_res_change(self, label: str) -> None:
        if label.startswith("4K"):
            w, h = 3840, 2160
        elif label.startswith("720p"):
            w, h = 1280, 720
        else:
            w, h = 1920, 1080
        self._client.send_command({"cmd": "set_resolution", "width": w, "height": h})

    def _on_fps_change(self, label: str) -> None:
        fps = 60 if "60" in label else (24 if "24" in label else 30)
        self._target_fps = fps
        self._client.send_command({"cmd": "set_fps", "fps": fps})

    def _on_bitrate_change(self, label: str) -> None:
        try:
            mbps = int(label.split()[0])
        except ValueError:
            mbps = 12
        self._client.send_command({"cmd": "set_bitrate", "mbps": mbps})

    def _on_output_scale_change(self, label: str) -> None:
        if label.startswith("1080p"):
            self._client.set_output_max_height(1080)
        elif label.startswith("720p"):
            self._client.set_output_max_height(720)
        else:
            self._client.set_output_max_height(None)

    def _on_zoom_change(self, val: float) -> None:
        self._client.send_command({"cmd": "set_zoom", "zoom": round(float(val), 2)})

    def _on_focus_mode(self) -> None:
        auto = bool(self._auto_focus_switch.get())
        self._client.send_command(
            {"cmd": "set_focus", "mode": "auto" if auto else "manual", "value": float(self._focus_slider.get())}
        )

    def _on_focus_manual(self, val: float) -> None:
        self._auto_focus_switch.deselect()
        self._client.send_command({"cmd": "set_focus", "mode": "manual", "value": round(float(val), 3)})

    def _on_exposure_mode(self) -> None:
        auto = bool(self._auto_exp_switch.get())
        self._client.send_command(
            {"cmd": "set_exposure", "mode": "auto" if auto else "bias", "ev": round(float(self._exp_slider.get()), 2)}
        )

    def _on_exposure_bias(self, val: float) -> None:
        self._client.send_command({"cmd": "set_exposure", "mode": "bias", "ev": round(float(val), 2)})

    def _on_torch_toggle(self) -> None:
        self._client.send_command({"cmd": "set_torch", "enabled": bool(self._torch_switch.get())})

    # ------------------------------------------------------------------ Image settings

    def _on_rotation_change(self, label: str) -> None:
        self._image_settings.rotation_deg = int(label.replace("°", ""))

    def _on_mirror_change(self) -> None:
        self._image_settings.mirror_h = bool(self._mirror_h_sw.get())
        self._image_settings.mirror_v = bool(self._mirror_v_sw.get())

    def _on_image_slider(self, _val: float) -> None:
        self._image_settings.brightness = float(self._bright_slider.get())
        self._image_settings.contrast = float(self._contrast_slider.get())
        self._image_settings.saturation = float(self._sat_slider.get())
        self._image_settings.warmth = float(self._warmth_slider.get())
        self._image_settings.sharpness = float(self._sharp_slider.get())

    def _reset_image_settings(self) -> None:
        self._rot_seg.set("0°")
        self._mirror_h_sw.deselect()
        self._mirror_v_sw.deselect()
        self._bright_slider.set(0.0)
        self._contrast_slider.set(1.0)
        self._sat_slider.set(1.0)
        self._warmth_slider.set(0.0)
        self._sharp_slider.set(0.0)
        self._bright_val_lbl.configure(text="+0")
        self._contrast_val_lbl.configure(text="1.00")
        self._sat_val_lbl.configure(text="1.00")
        self._warmth_val_lbl.configure(text="+0")
        self._sharp_val_lbl.configure(text="0.00")
        self._image_settings = ImageSettings()

    # ------------------------------------------------------------------ Video pipeline & Virtual Cam

    def _toggle_virtual_cam(self) -> None:
        if self._vcam.enabled:
            self._vcam.stop()
            self._vcam_btn.configure(text="Activar Cámara Virtual", fg_color="#2563EB", hover_color="#1D4ED8")
        else:
            w, h = self._current_res
            ok = self._vcam.start(width=w, height=h, fps=self._target_fps)
            if ok:
                self._vcam_btn.configure(
                    text="Cámara Virtual ACTIVA (Detener)",
                    fg_color="#059669",
                    hover_color="#047857",
                )
            else:
                self._stats_label.configure(text=self._vcam.last_error or "Error en Cámara Virtual")

    def _handle_incoming_frame(self, rgb: np.ndarray, _timestamp_us: int) -> None:
        processed = process_frame(rgb, self._image_settings)
        h, w = processed.shape[:2]
        self._current_res = (w, h)

        if self._vcam.enabled:
            self._vcam.send_frame(processed, target_fps=self._target_fps)

        self._fps_counter += 1
        now = time.monotonic()
        if now - self._fps_last_ts >= 1.0:
            self._measured_fps = self._fps_counter / (now - self._fps_last_ts)
            self._fps_counter = 0
            self._fps_last_ts = now

        with self._frame_lock:
            self._latest_rgb = processed
            self._preview_dirty = True

    def _handle_bandwidth(self, mbps: float) -> None:
        self._measured_mbps = mbps

    def _handle_status(self, status: dict[str, Any]) -> None:
        self.after(0, self._apply_status, status)

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._device_status = status
        lenses = status.get("lenses")
        if isinstance(lenses, list) and lenses:
            labels = []
            new_map: dict[str, str] = {}
            for item in lenses:
                lid = str(item.get("id", ""))
                lname = str(item.get("label", lid))
                if lid:
                    labels.append(lname)
                    new_map[lname] = lid
            if labels:
                self._lens_map = new_map
                self._lens_menu.configure(values=labels)
                active = status.get("active_lens")
                for lname, lid in new_map.items():
                    if lid == active:
                        self._lens_menu.set(lname)
                        break

        w = status.get("width")
        if isinstance(w, int):
            if w >= 3840:
                self._res_menu.set("4K (3840x2160)")
            elif w >= 1920:
                self._res_menu.set("1080p (1920x1080)")
            else:
                self._res_menu.set("720p (1280x720)")

        fps = status.get("fps")
        if isinstance(fps, int) and fps in (24, 30, 60):
            self._target_fps = fps
            self._fps_menu.set(f"{fps} FPS")

    def _handle_connection_change(self, state: str, text: str) -> None:
        self.after(0, self._apply_connection_change, state, text)

    def _apply_connection_change(self, state: str, text: str) -> None:
        self._connection_state = state
        self._connection_text = text
        colors = {
            "connected": "#10B981",
            "connecting": "#38BDF8",
            "waiting_app": "#F59E0B",
            "reconnecting": "#F59E0B",
            "disconnected": "#94A3B8",
        }
        self._status_pill.configure(text=f"● {text}", text_color=colors.get(state, "#94A3B8"))

    # ------------------------------------------------------------------ UI tick

    def _ui_tick(self) -> None:
        frame_to_draw: np.ndarray | None = None
        with self._frame_lock:
            if self._preview_dirty and self._latest_rgb is not None:
                frame_to_draw = self._latest_rgb
                self._preview_dirty = False

        if frame_to_draw is not None:
            fh, fw = frame_to_draw.shape[:2]
            pw = max(320, self._preview_frame.winfo_width() - 24)
            ph = max(240, self._preview_frame.winfo_height() - 24)

            # Fast 2x subsample before resize when previewing 4K to keep UI latency near zero
            sample = frame_to_draw[::2, ::2] if fw >= 2560 else frame_to_draw
            sh, sw = sample.shape[:2]
            scale = min(pw / sw, ph / sh)
            nw, nh = max(1, int(sw * scale)), max(1, int(sh * scale))
            resized = cv2.resize(sample, (nw, nh), interpolation=cv2.INTER_LINEAR)
            pil_img = Image.fromarray(resized)
            ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(nw, nh))
            self._preview_label.configure(image=ctk_img, text="")
            self._preview_label._img_ref = ctk_img

            vcam_str = "ACTIVA" if self._vcam.enabled else "Apagada"
            bat = self._device_status.get("battery")
            bat_str = f"  |  Batería: {int(bat * 100)}%" if isinstance(bat, (int, float)) and bat >= 0 else ""
            bw_str = f"  |  {self._measured_mbps:.1f} Mbps" if self._measured_mbps > 0.05 else ""
            self._stats_label.configure(
                text=f"{fw}×{fh} @ {self._measured_fps:.1f} FPS{bw_str}  |  Cámara Virtual: {vcam_str}{bat_str}"
            )

        self.after(30, self._ui_tick)

    # ------------------------------------------------------------------ Local H.264 Simulator

    def _toggle_test_stream(self) -> None:
        if self._test_running:
            self._stop_test_stream()
        else:
            self._client.disconnect()
            self._test_running = True
            self._test_stop.clear()
            self._test_btn.configure(text="Detener Simulador", fg_color="#7C2D12")
            self._apply_connection_change("connected", "Modo Simulador H.264 (720p)")
            self._test_thread = threading.Thread(target=self._run_test_stream, daemon=True)
            self._test_thread.start()

    def _stop_test_stream(self) -> None:
        self._test_stop.set()
        self._test_running = False
        if self._test_thread is not None and self._test_thread.is_alive():
            self._test_thread.join(timeout=1.0)
        self._test_thread = None
        self._test_btn.configure(text="Probar Simulador Local", fg_color="#334155")

    def _run_test_stream(self) -> None:
        decoder = H264Decoder()
        encoder = None
        try:
            enc = av.CodecContext.create("libx264", "w")
            enc.width = 1280
            enc.height = 720
            enc.pix_fmt = "yuv420p"
            enc.time_base = Fraction(1, 30)
            enc.options = {"preset": "ultrafast", "tune": "zerolatency"}
            enc.open()
            encoder = enc
        except Exception:
            encoder = None

        t0 = time.monotonic()
        frame_idx = 0
        while not self._test_stop.is_set():
            img = np.zeros((720, 1280, 3), dtype=np.uint8)
            img[:, :] = (18, 24, 38)
            elapsed = time.monotonic() - t0
            cx = int(640 + 380 * math.sin(elapsed * 2.0))
            cy = int(360 + 180 * math.cos(elapsed * 1.4))
            cv2.circle(img, (cx, cy), 72, (37, 99, 235), -1)
            cv2.circle(img, (cx, cy), 34, (16, 185, 129), -1)
            cv2.putText(
                img,
                f"iOS Cam Simulador H.264 | Frame {frame_idx}",
                (44, 72),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.0,
                (248, 250, 252),
                2,
                cv2.LINE_AA,
            )
            cv2.putText(
                img,
                "Activa 'Camara Virtual' arriba y abre Zoom / Discord / OBS",
                (44, 118),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (148, 163, 184),
                2,
                cv2.LINE_AA,
            )

            if encoder is not None:
                vf = av.VideoFrame.from_ndarray(img, format="rgb24")
                vf.pts = frame_idx
                for pkt in encoder.encode(vf):
                    decoded = decoder.decode(bytes(pkt), is_keyframe=(frame_idx % 30 == 0))
                    for rgb in decoded:
                        self._handle_incoming_frame(rgb, int(elapsed * 1_000_000))
            else:
                self._handle_incoming_frame(img, int(elapsed * 1_000_000))

            frame_idx += 1
            time.sleep(1.0 / 30.0)

    def _on_close(self) -> None:
        self._stop_test_stream()
        self._client.disconnect()
        self._usb_watcher.stop()
        self._wifi_discovery.stop()
        self._vcam.stop()
        self.destroy()
