# iOS Cam Studio v2.0 — Webcam 4K / 60 FPS para iPhone en Windows

Alternativa gratuita y de código abierto estilo Camo para usar toda la calidad real de los lentes de tu iPhone en **Zoom, Discord, Google Meet, Teams u OBS** sin marcas de agua ni suscripciones.

---

## Novedades v2.0

### Windows ([iOSCam.exe](iOSCam.exe) / `windows-app/`)
* **Interfaz de Estudio con 3 pestañas (`Conexión` | `Cámara` | `Imagen`)** y barra colapsable (`☰`).
* **Doble Codec en vivo:** **H.264** (decodificación 4K en ~6 ms) y **HEVC / H.265** (~45 % menos ancho de banda para 4K en Wi-Fi).
* **Telemetría real:** FPS, Mbps, Codec, **Ping en ms** y batería del iPhone en la barra superior.
* **Presets de Color de 1 clic:** `Natural`, `Estudio`, `Cine`, `Cálido`, `Frío Tech`, `B&N Pro` + comparación **Original (A/B)**, recorte digital, viñeta, nitidez y temperatura.
* **Control remoto total:** Lentes, 720p/1080p/4K, 24/30/60 FPS, orientación Horizontal/Vertical, Zoom, Enfoque, Exposición EV, Balance de Blancos Kelvin (`2800K–8000K`), Linterna, Estabilización y **Ahorro OLED remoto** (oscurece la pantalla del iPhone desde la PC).
* **Herramientas de estudio:** Captura de foto **PNG** a máxima resolución (`Imágenes\iOSCam`), **Grid 3×3** en la vista previa (no sale en la cámara virtual), **Auto-activar Cámara Virtual al conectar** y guardado automático de configuración (`%APPDATA%\iOSCam\config.json`).

### iPhone (`ios-app/`)
* **Icono nativo de app** (`Assets.xcassets/AppIcon`).
* **Controles táctiles tipo cámara pro:** **Tocar para enfocar y exponer** con retícula animada, **pellizcar para hacer zoom**, **Grid 3×3** y feedback háptico.
* **Dock inferior de estudio:** Selector rápido de **720p / 1080p / 4K**, **24 / 30 / 60 FPS**, **H.264 / HEVC** y lentes físicos (`0.5x`, `1x`, `Tele`, `Frontal`) + hoja de **Ajustes de Estudio** (Bitrate, Orientación, Balance de Blancos Kelvin, Enfoque, EV, Estabilización).
* **Control de congestión inteligente:** Límite de frames en vuelo antes de `VideoToolbox` + alerta térmica de iOS + modo **Ahorro OLED** para transmitir en 4K60 sin retraso acumulado.

---

## Cómo actualizar tu iPhone (v2.0)
1. Entra a `https://github.com/Leo45hz/ios-cam/actions` y descarga el artefacto **`iOSCam-unsigned-ipa`** del último build en verde.
2. Instálalo con **Sideloadly** en Windows (con el mismo Apple ID se actualiza encima sin perder permisos).
3. En Windows, abre directamente **`iOSCam.exe`**.
