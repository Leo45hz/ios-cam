"""Studio-grade dark desktop UI (v2.0) for iOS Cam on Windows."""

from __future__ import annotations

import datetime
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
from .decoder import VideoDecoder
from .discovery import WifiDevice, WifiDiscovery
from .pipeline import COLOR_PRESETS, ImageSettings, process_frame
from .protocol import DEFAULT_TCP_PORT
from .settings import AppConfig, get_snapshots_dir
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

        self.title("iOS Cam Studio — Webcam 4K/60FPS para iPhone")
        self.geometry("1320x820")
        self.minsize(1020, 680)
        self.configure(fg_color="#0B0E14")

        ico = _resolve_asset_path(os.path.join("assets", "icon.ico"))
        if ico:
            try:
                self.iconbitmap(ico)
            except Exception:
                pass

        # Load persisted configuration
        self._config = AppConfig.load()
        self._image_settings = ImageSettings.from_dict(self._config.image)
        self._active_preset = self._config.color_preset
        self._auto_usb = bool(self._config.auto_usb)
        self._auto_vcam = bool(self._config.auto_vcam)
        self._grid_overlay = bool(self._config.grid_overlay)

        # Runtime state
        self._frame_lock = threading.Lock()
        self._latest_rgb: np.ndarray | None = None
        self._preview_dirty = False
        self._fps_counter = 0
        self._fps_last_ts = time.monotonic()
        self._measured_fps = 0.0
        self._measured_mbps = 0.0
        self._measured_rtt_ms = 0.0
        self._active_codec = "H.264"
        self._current_res = (1920, 1080)
        self._target_fps = 30
        self._device_status: dict[str, Any] = {}
        self._connection_state = "disconnected"
        self._connection_text = "Esperando iPhone..."
        self._usb_devices: list[USBDevice] = []
        self._wifi_devices: list[WifiDevice] = []
        self._usbmux_available = False
        self._sidebar_visible = True
        self._toast_until = 0.0
        self._toast_text = ""

        self._lens_buttons: dict[str, ctk.CTkButton] = {}
        self._preset_buttons: dict[str, ctk.CTkButton] = {}
        self._active_lens_id = "back_wide"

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
            on_telemetry=self._handle_telemetry,
        )
        self._apply_output_scale_from_label(self._config.output_scale)

        self._usb_watcher = USBMuxWatcher(on_change=self._handle_usb_change)
        self._wifi_discovery = WifiDiscovery(on_change=self._handle_wifi_change)

        self._build_ui()
        self._restore_ui_from_config()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._usb_watcher.start()
        self._wifi_discovery.start()
        self.after(30, self._ui_tick)

    # ------------------------------------------------------------------ UI setup

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Left sidebar container
        self._sidebar_container = ctk.CTkFrame(self, width=356, corner_radius=0, fg_color="#121622")
        self._sidebar_container.grid(row=0, column=0, sticky="nsew")
        self._sidebar_container.grid_propagate(False)
        self._sidebar_container.grid_rowconfigure(2, weight=1)
        self._sidebar_container.grid_columnconfigure(0, weight=1)

        # Brand header
        brand = ctk.CTkFrame(self._sidebar_container, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))

        icon_png = _resolve_asset_path(os.path.join("assets", "icon.png"))
        if icon_png:
            try:
                pil_ico = Image.open(icon_png).resize((30, 30), Image.Resampling.LANCZOS)
                ctk_ico = ctk.CTkImage(light_image=pil_ico, dark_image=pil_ico, size=(30, 30))
                ico_lbl = ctk.CTkLabel(brand, image=ctk_ico, text="")
                ico_lbl._img_ref = ctk_ico
                ico_lbl.pack(side="left", padx=(0, 10))
            except Exception:
                pass

        brand_txt = ctk.CTkFrame(brand, fg_color="transparent")
        brand_txt.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            brand_txt,
            text="iOS Cam Studio",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color="#F8FAFC",
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand_txt,
            text="Webcam 4K / 60 FPS sin límites",
            font=ctk.CTkFont(size=11),
            text_color="#94A3B8",
        ).pack(anchor="w")

        ctk.CTkLabel(
            brand,
            text="v2.0",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#60A5FA",
            fg_color="#1E293B",
            corner_radius=6,
            padx=7,
            pady=2,
        ).pack(side="right")

        # 3-Tab switcher
        self._tab_seg = ctk.CTkSegmentedButton(
            self._sidebar_container,
            values=["Conexión", "Cámara", "Imagen"],
            height=34,
            font=ctk.CTkFont(size=12, weight="bold"),
            selected_color="#2563EB",
            selected_hover_color="#1D4ED8",
            unselected_color="#1B2233",
            unselected_hover_color="#252E44",
            command=self._on_tab_change,
        )
        self._tab_seg.set("Conexión")
        self._tab_seg.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))

        # Tab bodies (each scrollable)
        self._tab_frames: dict[str, ctk.CTkScrollableFrame] = {}
        for name in ("Conexión", "Cámara", "Imagen"):
            sf = ctk.CTkScrollableFrame(
                self._sidebar_container,
                corner_radius=0,
                fg_color="#121622",
                scrollbar_button_color="#2A3348",
            )
            self._tab_frames[name] = sf

        self._build_connection_tab(self._tab_frames["Conexión"])
        self._build_camera_tab(self._tab_frames["Cámara"])
        self._build_image_tab(self._tab_frames["Imagen"])
        self._tab_frames["Conexión"].grid(row=2, column=0, sticky="nsew")

        # Right Studio Monitor Area
        right = ctk.CTkFrame(self, corner_radius=0, fg_color="#0B0E14")
        right.grid(row=0, column=1, sticky="nsew", padx=12, pady=12)
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)

        # Top Toolbar
        topbar = ctk.CTkFrame(right, fg_color="#121622", corner_radius=12, height=58)
        topbar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        topbar.grid_columnconfigure(2, weight=1)

        self._sidebar_btn = ctk.CTkButton(
            topbar,
            text="☰",
            width=36,
            height=34,
            corner_radius=8,
            fg_color="#1E2538",
            hover_color="#2B354E",
            command=self._toggle_sidebar,
        )
        self._sidebar_btn.grid(row=0, column=0, padx=(10, 6), pady=12)

        self._status_pill = ctk.CTkLabel(
            topbar,
            text="● Desconectado",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#F59E0B",
        )
        self._status_pill.grid(row=0, column=1, padx=8, pady=12, sticky="w")

        self._stats_label = ctk.CTkLabel(
            topbar,
            text="Listo para conectar",
            font=ctk.CTkFont(size=12),
            text_color="#94A3B8",
        )
        self._stats_label.grid(row=0, column=2, padx=10, pady=12, sticky="w")

        actions = ctk.CTkFrame(topbar, fg_color="transparent")
        actions.grid(row=0, column=3, padx=10, pady=10, sticky="e")

        self._grid_btn = ctk.CTkButton(
            actions,
            text="Grid",
            width=54,
            height=34,
            corner_radius=8,
            fg_color="#1E2538",
            hover_color="#2B354E",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._toggle_grid,
        )
        self._grid_btn.pack(side="left", padx=(0, 6))

        self._snap_btn = ctk.CTkButton(
            actions,
            text="Foto",
            width=58,
            height=34,
            corner_radius=8,
            fg_color="#1E2538",
            hover_color="#2B354E",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._take_snapshot,
        )
        self._snap_btn.pack(side="left", padx=(0, 8))

        self._vcam_btn = ctk.CTkButton(
            actions,
            text="Activar Cámara Virtual",
            height=36,
            corner_radius=8,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._toggle_virtual_cam,
        )
        self._vcam_btn.pack(side="left")

        # Preview Canvas
        self._preview_frame = ctk.CTkFrame(right, fg_color="#07090E", corner_radius=14, border_width=1, border_color="#1B2233")
        self._preview_frame.grid(row=1, column=0, sticky="nsew")
        self._preview_frame.grid_rowconfigure(0, weight=1)
        self._preview_frame.grid_columnconfigure(0, weight=1)

        self._preview_label = ctk.CTkLabel(
            self._preview_frame,
            text=(
                "Conecta tu iPhone por USB o Wi-Fi y abre iOS Cam\n\n"
                "• USB: Latencia mínima (requiere 'Dispositivos Apple' en Microsoft Store)\n"
                "• Wi-Fi: Aparece automáticamente o ingresa la IP que muestra tu iPhone\n"
                "• 4K 60 FPS: Prueba HEVC (H.265) en Wi-Fi o Salida 1080p para Discord/Zoom"
            ),
            font=ctk.CTkFont(size=14),
            text_color="#94A3B8",
            justify="center",
        )
        self._preview_label.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)

        # Bottom telemetry footer
        footer = ctk.CTkFrame(right, fg_color="#121622", corner_radius=10, height=34)
        footer.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self._footer_left = ctk.CTkLabel(
            footer,
            text="OBS Virtual Camera lista para Zoom, Discord, Meet, Teams y OBS",
            font=ctk.CTkFont(size=11),
            text_color="#64748B",
        )
        self._footer_left.pack(side="left", padx=12, pady=6)

        self._footer_right = ctk.CTkLabel(
            footer,
            text="Preset: Natural",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#60A5FA",
        )
        self._footer_right.pack(side="right", padx=12, pady=6)

    def _card(self, parent: ctk.CTkScrollableFrame, title: str) -> ctk.CTkFrame:
        ctk.CTkLabel(
            parent,
            text=title.upper(),
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color="#64748B",
        ).pack(anchor="w", padx=12, pady=(10, 4))
        card = ctk.CTkFrame(parent, fg_color="#1A2030", corner_radius=10)
        card.pack(fill="x", padx=10, pady=(0, 4))
        return card

    def _build_connection_tab(self, parent: ctk.CTkScrollableFrame) -> None:
        c1 = self._card(parent, "Dispositivo iPhone")

        self._usb_info_lbl = ctk.CTkLabel(
            c1,
            text="USB Apple: Verificando...",
            font=ctk.CTkFont(size=12),
            text_color="#CBD5E1",
            anchor="w",
            wraplength=295,
            justify="left",
        )
        self._usb_info_lbl.pack(fill="x", padx=12, pady=(10, 6))

        self._device_menu = ctk.CTkOptionMenu(
            c1,
            values=["Ningún iPhone detectado"],
            fg_color="#242C40",
            button_color="#334155",
            command=self._on_device_selected,
        )
        self._device_menu.pack(fill="x", padx=12, pady=(0, 8))

        ip_row = ctk.CTkFrame(c1, fg_color="transparent")
        ip_row.pack(fill="x", padx=12, pady=(0, 8))
        self._ip_entry = ctk.CTkEntry(ip_row, placeholder_text="IP Wi-Fi (ej. 192.168.1.50)", height=32)
        self._ip_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(ip_row, text="Conectar", width=82, height=32, command=self._connect_manual_ip).pack(side="right")

        btn_row = ctk.CTkFrame(c1, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 10))
        self._test_btn = ctk.CTkButton(
            btn_row,
            text="Simulador Local",
            height=30,
            fg_color="#2D3748",
            hover_color="#475569",
            command=self._toggle_test_stream,
        )
        self._test_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(
            btn_row,
            text="Desconectar",
            width=92,
            height=30,
            fg_color="#451A2B",
            hover_color="#7F1D1D",
            command=self._disconnect_all,
        ).pack(side="right")

        c2 = self._card(parent, "Automatización")
        self._auto_usb_switch = ctk.CTkSwitch(
            c2,
            text="Auto-conectar al enchufar USB",
            font=ctk.CTkFont(size=12),
            command=self._on_auto_usb_toggle,
        )
        self._auto_usb_switch.pack(anchor="w", padx=12, pady=(10, 6))

        self._auto_vcam_switch = ctk.CTkSwitch(
            c2,
            text="Auto-activar Cámara Virtual al conectar",
            font=ctk.CTkFont(size=12),
            command=self._on_auto_vcam_toggle,
        )
        self._auto_vcam_switch.pack(anchor="w", padx=12, pady=(0, 10))

        c3 = self._card(parent, "Calidad y Rendimiento 4K60")
        ctk.CTkLabel(c3, text="Codec de video", font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(
            anchor="w", padx=12, pady=(10, 2)
        )
        self._codec_menu = ctk.CTkOptionMenu(
            c3,
            values=["H.264 (Baja Latencia)", "HEVC H.265 (Mejor para 4K Wi-Fi)"],
            fg_color="#242C40",
            button_color="#334155",
            command=self._on_codec_change,
        )
        self._codec_menu.pack(fill="x", padx=12, pady=(0, 8))

        ctk.CTkLabel(c3, text="Bitrate objetivo", font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(
            anchor="w", padx=12, pady=(0, 2)
        )
        self._bitrate_menu = ctk.CTkOptionMenu(
            c3,
            values=["8 Mbps (Wi-Fi Fluido)", "12 Mbps (Equilibrado)", "20 Mbps (Alta 4K)", "25 Mbps (Máxima USB)"],
            fg_color="#242C40",
            button_color="#334155",
            command=self._on_bitrate_change,
        )
        self._bitrate_menu.pack(fill="x", padx=12, pady=(0, 8))

        ctk.CTkLabel(c3, text="Salida PC / Cámara Virtual", font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(
            anchor="w", padx=12, pady=(0, 2)
        )
        self._out_res_menu = ctk.CTkOptionMenu(
            c3,
            values=["Nativa (Igual al iPhone)", "1080p (Ultra fluido para 4K)", "720p (Máximo FPS)"],
            fg_color="#242C40",
            button_color="#334155",
            command=self._on_output_scale_change,
        )
        self._out_res_menu.pack(fill="x", padx=12, pady=(0, 12))

    def _build_camera_tab(self, parent: ctk.CTkScrollableFrame) -> None:
        c1 = self._card(parent, "Lente y Resolución")

        self._lenses_container = ctk.CTkFrame(c1, fg_color="transparent")
        self._lenses_container.pack(fill="x", padx=10, pady=(10, 8))
        self._rebuild_lens_pills([
            {"id": "back_ultrawide", "short": "0.5x"},
            {"id": "back_wide", "short": "1x"},
            {"id": "back_telephoto", "short": "Tele"},
            {"id": "front_wide", "short": "Frontal"},
        ])

        self._res_seg = ctk.CTkSegmentedButton(
            c1,
            values=["720p", "1080p", "4K"],
            height=30,
            command=self._on_res_change,
        )
        self._res_seg.set("1080p")
        self._res_seg.pack(fill="x", padx=12, pady=(0, 8))

        fps_orient = ctk.CTkFrame(c1, fg_color="transparent")
        fps_orient.pack(fill="x", padx=12, pady=(0, 10))
        self._fps_seg = ctk.CTkSegmentedButton(
            fps_orient,
            values=["24 FPS", "30 FPS", "60 FPS"],
            height=30,
            command=self._on_fps_change,
        )
        self._fps_seg.set("30 FPS")
        self._fps_seg.pack(fill="x", pady=(0, 8))

        self._orient_seg = ctk.CTkSegmentedButton(
            fps_orient,
            values=["Horizontal", "Vertical"],
            height=28,
            command=self._on_orientation_change,
        )
        self._orient_seg.set("Horizontal")
        self._orient_seg.pack(fill="x")

        c2 = self._card(parent, "Óptica, Enfoque y Color (Sensor)")
        self._zoom_slider, self._zoom_val_lbl = self._add_slider(
            c2, "Zoom del iPhone", 1.0, 5.0, 1.0, "{:.1f}x", self._on_zoom_change
        )

        self._auto_focus_switch = ctk.CTkSwitch(
            c2, text="Enfoque Automático", font=ctk.CTkFont(size=12), command=self._on_focus_mode
        )
        self._auto_focus_switch.select()
        self._auto_focus_switch.pack(anchor="w", padx=12, pady=(6, 0))
        self._focus_slider, self._focus_val_lbl = self._add_slider(
            c2, "Enfoque manual", 0.0, 1.0, 0.5, "{:.2f}", self._on_focus_manual
        )

        self._auto_exp_switch = ctk.CTkSwitch(
            c2, text="Exposición Automática", font=ctk.CTkFont(size=12), command=self._on_exposure_mode
        )
        self._auto_exp_switch.select()
        self._auto_exp_switch.pack(anchor="w", padx=12, pady=(6, 0))
        self._exp_slider, self._exp_val_lbl = self._add_slider(
            c2, "Compensación EV", -2.5, 2.5, 0.0, "{:+.1f}", self._on_exposure_bias
        )

        self._auto_wb_switch = ctk.CTkSwitch(
            c2, text="Balance de Blancos Auto", font=ctk.CTkFont(size=12), command=self._on_wb_mode
        )
        self._auto_wb_switch.select()
        self._auto_wb_switch.pack(anchor="w", padx=12, pady=(6, 0))
        self._wb_slider, self._wb_val_lbl = self._add_slider(
            c2, "Temperatura Sensor", 2800.0, 8000.0, 5200.0, "{:.0f}K", self._on_wb_manual
        )

        c3 = self._card(parent, "Control Remoto del Teléfono")
        self._torch_switch = ctk.CTkSwitch(
            c3, text="Linterna / Luz de relleno", font=ctk.CTkFont(size=12), command=self._on_torch_toggle
        )
        self._torch_switch.pack(anchor="w", padx=12, pady=(10, 6))

        self._stab_switch = ctk.CTkSwitch(
            c3, text="Estabilización electrónica", font=ctk.CTkFont(size=12), command=self._on_stab_toggle
        )
        self._stab_switch.pack(anchor="w", padx=12, pady=(0, 6))

        self._oled_switch = ctk.CTkSwitch(
            c3, text="Ahorro OLED (oscurecer iPhone)", font=ctk.CTkFont(size=12), command=self._on_oled_toggle
        )
        self._oled_switch.pack(anchor="w", padx=12, pady=(0, 12))

    def _build_image_tab(self, parent: ctk.CTkScrollableFrame) -> None:
        c1 = self._card(parent, "Presets de Color (Estilo Camo)")

        grid = ctk.CTkFrame(c1, fg_color="transparent")
        grid.pack(fill="x", padx=10, pady=(10, 6))
        for col in range(3):
            grid.grid_columnconfigure(col, weight=1)

        preset_names = list(COLOR_PRESETS.keys())
        for idx, pname in enumerate(preset_names):
            r, col = divmod(idx, 3)
            btn = ctk.CTkButton(
                grid,
                text=pname,
                height=30,
                corner_radius=8,
                font=ctk.CTkFont(size=11, weight="bold"),
                fg_color="#242C40",
                hover_color="#334155",
                command=lambda n=pname: self._apply_color_preset(n),
            )
            btn.grid(row=r, column=col, padx=3, pady=3, sticky="ew")
            self._preset_buttons[pname] = btn

        self._bypass_switch = ctk.CTkSwitch(
            c1,
            text="Comparar Original (desactivar color)",
            font=ctk.CTkFont(size=12),
            command=self._on_bypass_toggle,
        )
        self._bypass_switch.pack(anchor="w", padx=12, pady=(4, 10))

        c2 = self._card(parent, "Encuadre y Orientación (PC)")
        rot_row = ctk.CTkFrame(c2, fg_color="transparent")
        rot_row.pack(fill="x", padx=12, pady=(10, 6))
        ctk.CTkLabel(rot_row, text="Rotar:", font=ctk.CTkFont(size=12), text_color="#CBD5E1").pack(side="left")
        self._rot_seg = ctk.CTkSegmentedButton(
            rot_row,
            values=["0°", "90°", "180°", "270°"],
            command=self._on_rotation_change,
        )
        self._rot_seg.set("0°")
        self._rot_seg.pack(side="right")

        flip_row = ctk.CTkFrame(c2, fg_color="transparent")
        flip_row.pack(fill="x", padx=12, pady=4)
        self._mirror_h_sw = ctk.CTkSwitch(
            flip_row, text="Espejo H", font=ctk.CTkFont(size=12), command=self._on_mirror_change
        )
        self._mirror_h_sw.pack(side="left", padx=(0, 12))
        self._mirror_v_sw = ctk.CTkSwitch(
            flip_row, text="Espejo V", font=ctk.CTkFont(size=12), command=self._on_mirror_change
        )
        self._mirror_v_sw.pack(side="left")

        self._crop_slider, self._crop_val_lbl = self._add_slider(
            c2, "Recorte / Reencuadre", 1.0, 2.0, 1.0, "{:.2f}x", self._on_image_slider
        )

        c3 = self._card(parent, "Ajustes Finos")
        self._bright_slider, self._bright_val_lbl = self._add_slider(
            c3, "Brillo", -40.0, 40.0, 0.0, "{:+.0f}", self._on_image_slider
        )
        self._contrast_slider, self._contrast_val_lbl = self._add_slider(
            c3, "Contraste", 0.6, 1.6, 1.0, "{:.2f}", self._on_image_slider
        )
        self._sat_slider, self._sat_val_lbl = self._add_slider(
            c3, "Saturación", 0.0, 2.0, 1.0, "{:.2f}", self._on_image_slider
        )
        self._warmth_slider, self._warmth_val_lbl = self._add_slider(
            c3, "Temperatura", -30.0, 30.0, 0.0, "{:+.0f}", self._on_image_slider
        )
        self._sharp_slider, self._sharp_val_lbl = self._add_slider(
            c3, "Nitidez", 0.0, 1.0, 0.0, "{:.2f}", self._on_image_slider
        )
        self._vignette_slider, self._vignette_val_lbl = self._add_slider(
            c3, "Viñeta cine", 0.0, 1.0, 0.0, "{:.2f}", self._on_image_slider
        )

        ctk.CTkButton(
            c3,
            text="Restablecer Imagen",
            height=30,
            fg_color="#2D3748",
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
        row.pack(fill="x", padx=12, pady=(5, 0))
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

    def _rebuild_lens_pills(self, lenses: list[dict[str, str]]) -> None:
        for child in self._lenses_container.winfo_children():
            child.destroy()
        self._lens_buttons.clear()
        cols = max(1, min(4, len(lenses)))
        for c in range(cols):
            self._lenses_container.grid_columnconfigure(c, weight=1)
        for idx, item in enumerate(lenses):
            lid = str(item.get("id", ""))
            short = str(item.get("short") or item.get("label") or lid)
            r, col = divmod(idx, cols)
            btn = ctk.CTkButton(
                self._lenses_container,
                text=short,
                height=32,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color="#2563EB" if lid == self._active_lens_id else "#242C40",
                hover_color="#1D4ED8" if lid == self._active_lens_id else "#334155",
                command=lambda x=lid: self._on_lens_click(x),
            )
            btn.grid(row=r, column=col, padx=3, pady=3, sticky="ew")
            self._lens_buttons[lid] = btn

    def _highlight_active_lens(self, active_id: str) -> None:
        self._active_lens_id = active_id
        for lid, btn in self._lens_buttons.items():
            if lid == active_id:
                btn.configure(fg_color="#2563EB", hover_color="#1D4ED8")
            else:
                btn.configure(fg_color="#242C40", hover_color="#334155")

    def _highlight_active_preset(self, preset_name: str) -> None:
        self._active_preset = preset_name
        for name, btn in self._preset_buttons.items():
            if name == preset_name:
                btn.configure(fg_color="#2563EB", hover_color="#1D4ED8")
            else:
                btn.configure(fg_color="#242C40", hover_color="#334155")
        self._footer_right.configure(text=f"Preset: {preset_name}")

    def _restore_ui_from_config(self) -> None:
        if self._config.last_wifi_ip:
            self._ip_entry.insert(0, self._config.last_wifi_ip)
        if self._auto_usb:
            self._auto_usb_switch.select()
        if self._auto_vcam:
            self._auto_vcam_switch.select()
        if self._config.codec in ("H.264 (Baja Latencia)", "HEVC H.265 (Mejor para 4K Wi-Fi)"):
            self._codec_menu.set(self._config.codec)
        if self._config.bitrate_label in (
            "8 Mbps (Wi-Fi Fluido)",
            "12 Mbps (Equilibrado)",
            "20 Mbps (Alta 4K)",
            "25 Mbps (Máxima USB)",
        ):
            self._bitrate_menu.set(self._config.bitrate_label)
        if self._config.output_scale in (
            "Nativa (Igual al iPhone)",
            "1080p (Ultra fluido para 4K)",
            "720p (Máximo FPS)",
        ):
            self._out_res_menu.set(self._config.output_scale)
        if self._grid_overlay:
            self._grid_btn.configure(fg_color="#2563EB", hover_color="#1D4ED8")

        s = self._image_settings
        self._rot_seg.set(f"{s.rotation_deg % 360}°")
        if s.mirror_h:
            self._mirror_h_sw.select()
        if s.mirror_v:
            self._mirror_v_sw.select()
        self._sync_image_sliders_from_settings()
        self._highlight_active_preset(self._active_preset)

    def _sync_image_sliders_from_settings(self) -> None:
        s = self._image_settings
        self._crop_slider.set(s.crop_zoom)
        self._crop_val_lbl.configure(text=f"{s.crop_zoom:.2f}x")
        self._bright_slider.set(s.brightness)
        self._bright_val_lbl.configure(text=f"{s.brightness:+.0f}")
        self._contrast_slider.set(s.contrast)
        self._contrast_val_lbl.configure(text=f"{s.contrast:.2f}")
        self._sat_slider.set(s.saturation)
        self._sat_val_lbl.configure(text=f"{s.saturation:.2f}")
        self._warmth_slider.set(s.warmth)
        self._warmth_val_lbl.configure(text=f"{s.warmth:+.0f}")
        self._sharp_slider.set(s.sharpness)
        self._sharp_val_lbl.configure(text=f"{s.sharpness:.2f}")
        self._vignette_slider.set(s.vignette)
        self._vignette_val_lbl.configure(text=f"{s.vignette:.2f}")

    def _save_config(self) -> None:
        self._config.auto_usb = self._auto_usb
        self._config.auto_vcam = self._auto_vcam
        self._config.grid_overlay = self._grid_overlay
        self._config.color_preset = self._active_preset
        self._config.image = self._image_settings.to_dict()
        self._config.save()

    # ------------------------------------------------------------------ Tab & Chrome actions

    def _on_tab_change(self, name: str) -> None:
        for k, frame in self._tab_frames.items():
            if k == name:
                frame.grid(row=2, column=0, sticky="nsew")
            else:
                frame.grid_forget()

    def _toggle_sidebar(self) -> None:
        self._sidebar_visible = not self._sidebar_visible
        if self._sidebar_visible:
            self._sidebar_container.grid(row=0, column=0, sticky="nsew")
        else:
            self._sidebar_container.grid_forget()

    def _toggle_grid(self) -> None:
        self._grid_overlay = not self._grid_overlay
        if self._grid_overlay:
            self._grid_btn.configure(fg_color="#2563EB", hover_color="#1D4ED8")
        else:
            self._grid_btn.configure(fg_color="#1E2538", hover_color="#2B354E")
        self._save_config()

    def _take_snapshot(self) -> None:
        with self._frame_lock:
            frame = None if self._latest_rgb is None else self._latest_rgb.copy()
        if frame is None:
            self._show_toast("No hay video activo para capturar")
            return
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = get_snapshots_dir() / f"iOSCam_{stamp}.png"
        Image.fromarray(frame).save(out_path, "PNG")
        self._show_toast(f"Foto guardada: {out_path.name}")

    def _show_toast(self, text: str, duration: float = 2.6) -> None:
        self._toast_text = text
        self._toast_until = time.monotonic() + duration
        self._footer_left.configure(text=text, text_color="#10B981")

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
            self._config.last_wifi_ip = ip
            self._save_config()
            self._client.connect_wifi(ip, DEFAULT_TCP_PORT)

    def _on_auto_usb_toggle(self) -> None:
        self._auto_usb = bool(self._auto_usb_switch.get())
        self._save_config()

    def _on_auto_vcam_toggle(self) -> None:
        self._auto_vcam = bool(self._auto_vcam_switch.get())
        self._save_config()

    def _connect_manual_ip(self) -> None:
        ip = self._ip_entry.get().strip()
        if not ip:
            return
        self._config.last_wifi_ip = ip
        self._save_config()
        self._stop_test_stream()
        self._client.connect_wifi(ip, DEFAULT_TCP_PORT)

    def _disconnect_all(self) -> None:
        self._stop_test_stream()
        self._client.disconnect()

    # ------------------------------------------------------------------ Camera commands

    def _on_lens_click(self, lens_id: str) -> None:
        self._highlight_active_lens(lens_id)
        self._client.send_command({"cmd": "set_lens", "lens": lens_id})

    def _on_res_change(self, label: str) -> None:
        if label == "4K":
            w, h = 3840, 2160
        elif label == "720p":
            w, h = 1280, 720
        else:
            w, h = 1920, 1080
        self._client.send_command({"cmd": "set_resolution", "width": w, "height": h})

    def _on_fps_change(self, label: str) -> None:
        fps = 60 if "60" in label else (24 if "24" in label else 30)
        self._target_fps = fps
        self._client.send_command({"cmd": "set_fps", "fps": fps})

    def _on_orientation_change(self, label: str) -> None:
        mode = "portrait" if label == "Vertical" else "landscape"
        self._client.send_command({"cmd": "set_orientation", "mode": mode})

    def _on_codec_change(self, label: str) -> None:
        self._config.codec = label
        self._save_config()
        codec = "hevc" if "HEVC" in label else "h264"
        self._client.send_command({"cmd": "set_codec", "codec": codec})

    def _on_bitrate_change(self, label: str) -> None:
        self._config.bitrate_label = label
        self._save_config()
        try:
            mbps = int(label.split()[0])
        except ValueError:
            mbps = 12
        self._client.send_command({"cmd": "set_bitrate", "mbps": mbps})

    def _apply_output_scale_from_label(self, label: str) -> None:
        if label.startswith("1080p"):
            self._client.set_output_max_height(1080)
        elif label.startswith("720p"):
            self._client.set_output_max_height(720)
        else:
            self._client.set_output_max_height(None)

    def _on_output_scale_change(self, label: str) -> None:
        self._config.output_scale = label
        self._save_config()
        self._apply_output_scale_from_label(label)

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
        self._auto_exp_switch.deselect()
        self._client.send_command({"cmd": "set_exposure", "mode": "bias", "ev": round(float(val), 2)})

    def _on_wb_mode(self) -> None:
        auto = bool(self._auto_wb_switch.get())
        self._client.send_command(
            {"cmd": "set_wb", "mode": "auto" if auto else "manual", "kelvin": int(self._wb_slider.get())}
        )

    def _on_wb_manual(self, val: float) -> None:
        self._auto_wb_switch.deselect()
        self._client.send_command({"cmd": "set_wb", "mode": "manual", "kelvin": int(val)})

    def _on_torch_toggle(self) -> None:
        self._client.send_command({"cmd": "set_torch", "enabled": bool(self._torch_switch.get())})

    def _on_stab_toggle(self) -> None:
        self._client.send_command({"cmd": "set_stabilization", "enabled": bool(self._stab_switch.get())})

    def _on_oled_toggle(self) -> None:
        self._client.send_command({"cmd": "set_oled", "enabled": bool(self._oled_switch.get())})

    # ------------------------------------------------------------------ Image settings & presets

    def _apply_color_preset(self, name: str) -> None:
        values = COLOR_PRESETS.get(name)
        if not values:
            return
        self._image_settings.brightness = values["brightness"]
        self._image_settings.contrast = values["contrast"]
        self._image_settings.saturation = values["saturation"]
        self._image_settings.warmth = values["warmth"]
        self._image_settings.sharpness = values["sharpness"]
        self._image_settings.vignette = values["vignette"]
        self._image_settings.bypass_color = False
        self._bypass_switch.deselect()
        self._sync_image_sliders_from_settings()
        self._highlight_active_preset(name)
        self._save_config()

    def _on_bypass_toggle(self) -> None:
        self._image_settings.bypass_color = bool(self._bypass_switch.get())

    def _on_rotation_change(self, label: str) -> None:
        self._image_settings.rotation_deg = int(label.replace("°", ""))
        self._save_config()

    def _on_mirror_change(self) -> None:
        self._image_settings.mirror_h = bool(self._mirror_h_sw.get())
        self._image_settings.mirror_v = bool(self._mirror_v_sw.get())
        self._save_config()

    def _on_image_slider(self, _val: float) -> None:
        self._image_settings.crop_zoom = float(self._crop_slider.get())
        self._image_settings.brightness = float(self._bright_slider.get())
        self._image_settings.contrast = float(self._contrast_slider.get())
        self._image_settings.saturation = float(self._sat_slider.get())
        self._image_settings.warmth = float(self._warmth_slider.get())
        self._image_settings.sharpness = float(self._sharp_slider.get())
        self._image_settings.vignette = float(self._vignette_slider.get())
        self._highlight_active_preset("Personalizado")
        self._save_config()

    def _reset_image_settings(self) -> None:
        self._rot_seg.set("0°")
        self._mirror_h_sw.deselect()
        self._mirror_v_sw.deselect()
        self._bypass_switch.deselect()
        self._image_settings = ImageSettings()
        self._sync_image_sliders_from_settings()
        self._highlight_active_preset("Natural")
        self._save_config()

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
                    text="Cámara Virtual ACTIVA",
                    fg_color="#059669",
                    hover_color="#047857",
                )
            else:
                self._show_toast(self._vcam.last_error or "Error al abrir OBS Virtual Camera", duration=4.0)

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

    def _handle_telemetry(self, mbps: float, rtt_ms: float, codec: str) -> None:
        self._measured_mbps = mbps
        self._measured_rtt_ms = rtt_ms
        self._active_codec = codec

    def _handle_status(self, status: dict[str, Any]) -> None:
        self.after(0, self._apply_status, status)

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._device_status = status
        lenses = status.get("lenses")
        active = str(status.get("active_lens", self._active_lens_id))
        if isinstance(lenses, list) and lenses:
            self._active_lens_id = active
            self._rebuild_lens_pills(lenses)
        else:
            self._highlight_active_lens(active)

        w = status.get("width")
        if isinstance(w, int):
            self._res_seg.set("4K" if w >= 3840 else ("1080p" if w >= 1920 else "720p"))

        fps = status.get("fps")
        if isinstance(fps, int) and fps in (24, 30, 60):
            self._target_fps = fps
            self._fps_seg.set(f"{fps} FPS")

        codec = status.get("codec")
        if codec == "hevc":
            self._codec_menu.set("HEVC H.265 (Mejor para 4K Wi-Fi)")
        elif codec == "h264":
            self._codec_menu.set("H.264 (Baja Latencia)")

        if isinstance(status.get("portrait"), bool):
            self._orient_seg.set("Vertical" if status["portrait"] else "Horizontal")

        if isinstance(status.get("stabilization"), bool):
            if status["stabilization"]:
                self._stab_switch.select()
            else:
                self._stab_switch.deselect()

        if isinstance(status.get("torch"), bool):
            if status["torch"]:
                self._torch_switch.select()
            else:
                self._torch_switch.deselect()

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
        if state == "connected" and self._auto_vcam and not self._vcam.enabled:
            self._toggle_virtual_cam()

    # ------------------------------------------------------------------ UI tick

    def _ui_tick(self) -> None:
        now = time.monotonic()
        if self._toast_text and now > self._toast_until:
            self._toast_text = ""
            self._footer_left.configure(
                text="OBS Virtual Camera lista para Zoom, Discord, Meet, Teams y OBS",
                text_color="#64748B",
            )

        frame_to_draw: np.ndarray | None = None
        with self._frame_lock:
            if self._preview_dirty and self._latest_rgb is not None:
                frame_to_draw = self._latest_rgb
                self._preview_dirty = False

        if frame_to_draw is not None:
            fh, fw = frame_to_draw.shape[:2]
            pw = max(320, self._preview_frame.winfo_width() - 20)
            ph = max(240, self._preview_frame.winfo_height() - 20)

            sample = frame_to_draw[::2, ::2] if fw >= 2560 else frame_to_draw
            sh, sw = sample.shape[:2]
            scale = min(pw / sw, ph / sh)
            nw, nh = max(1, int(sw * scale)), max(1, int(sh * scale))
            resized = cv2.resize(sample, (nw, nh), interpolation=cv2.INTER_LINEAR)

            # Preview-only rule-of-thirds overlay (never baked into Virtual Camera output)
            if self._grid_overlay:
                overlay = resized.copy()
                color = (220, 230, 245)
                cv2.line(overlay, (nw // 3, 0), (nw // 3, nh), color, 1)
                cv2.line(overlay, (2 * nw // 3, 0), (2 * nw // 3, nh), color, 1)
                cv2.line(overlay, (0, nh // 3), (nw, nh // 3), color, 1)
                cv2.line(overlay, (0, 2 * nh // 3), (nw, 2 * nh // 3), color, 1)
                resized = cv2.addWeighted(overlay, 0.35, resized, 0.65, 0)

            pil_img = Image.fromarray(resized)
            ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(nw, nh))
            self._preview_label.configure(image=ctk_img, text="")
            self._preview_label._img_ref = ctk_img

            parts = [f"{fw}×{fh} @ {self._measured_fps:.1f} FPS"]
            if self._measured_mbps > 0.05:
                parts.append(f"{self._active_codec} {self._measured_mbps:.1f} Mbps")
            if self._measured_rtt_ms > 0.05:
                parts.append(f"Ping {self._measured_rtt_ms:.0f} ms")
            bat = self._device_status.get("battery")
            if isinstance(bat, (int, float)) and bat >= 0:
                parts.append(f"Bat {int(bat * 100)}%")
            self._stats_label.configure(text="   •   ".join(parts))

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
            self._apply_connection_change("connected", "Simulador H.264 (720p)")
            self._test_thread = threading.Thread(target=self._run_test_stream, daemon=True)
            self._test_thread.start()

    def _stop_test_stream(self) -> None:
        self._test_stop.set()
        self._test_running = False
        if self._test_thread is not None and self._test_thread.is_alive():
            self._test_thread.join(timeout=1.0)
        self._test_thread = None
        self._test_btn.configure(text="Simulador Local", fg_color="#2D3748")

    def _run_test_stream(self) -> None:
        decoder = VideoDecoder("h264")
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
            img[:, :] = (16, 22, 36)
            elapsed = time.monotonic() - t0
            cx = int(640 + 380 * math.sin(elapsed * 2.0))
            cy = int(360 + 180 * math.cos(elapsed * 1.4))
            cv2.circle(img, (cx, cy), 72, (37, 99, 235), -1)
            cv2.circle(img, (cx, cy), 34, (16, 185, 129), -1)
            cv2.putText(
                img,
                f"iOS Cam Studio v2.0 | Frame {frame_idx}",
                (44, 72),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.0,
                (248, 250, 252),
                2,
                cv2.LINE_AA,
            )
            cv2.putText(
                img,
                "Prueba Presets de Color, Grid 3x3, Foto PNG y Camara Virtual",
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
        self._save_config()
        self._stop_test_stream()
        self._client.disconnect()
        self._usb_watcher.stop()
        self._wifi_discovery.stop()
        self._vcam.stop()
        self.destroy()
