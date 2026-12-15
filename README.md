# iOS Cam — Tu iPhone como Webcam 4K/60fps en Windows (estilo Camo, 100 % gratis)

Sistema completo dividido en dos partes:
1. **`iOSCam.exe` / `windows-app/`**: Programa de escritorio para Windows (CustomTkinter + PyAV multi-hilo + OpenCV + OBS Virtual Camera) que detecta automáticamente el iPhone por **USB (`usbmuxd`)** o **Wi-Fi**, decodifica H.264 4K en ~6 ms/frame, permite controlar lente/resolución/FPS/bitrate/zoom/enfoque/exposición/color en vivo y lo envía a **OBS Virtual Camera** para **Zoom, Discord, Google Meet, Teams u OBS**.
2. **`ios-app/`**: App nativa de iOS en Swift (`AVFoundation` + `VideoToolbox` H.264 por hardware con control de congestión para cero acumulación de retraso), controles de resolución (`720p / 1080p / 4K`), FPS (`24 / 30 / 60 Hz`), lentes, bitrate, zoom, enfoque, exposición, linterna y modo Ahorro OLED.

---

## Parte 1 — Cómo ejecutar en Windows

1. Asegúrate de tener **OBS Studio** instalado (su driver **OBS Virtual Camera** ya viene incluido).
2. *(Solo si vas a usar cable USB)* Instala **Dispositivos Apple** (*Apple Devices*) gratis desde la **Microsoft Store** para habilitar el servicio USB `usbmuxd`. Si usas Wi-Fi, no es necesario.
3. Abre **`iOSCam.exe`** directamente (o `start_ios_cam.bat` si prefieres ejecutar desde Python).
   *(Para recompilar el `.exe` si modificas el código Python, ejecuta `build_exe.bat`)*.

---

## Parte 2 — Consejos para 4K 60 FPS sin lag

* **Conexión:** Para 4K 60 FPS usa preferiblemente **cable USB** o **Wi-Fi 5 GHz** cerca del router. Si notas tirones en Wi-Fi, baja el **Bitrate** a `8 Mbps` o `12 Mbps` desde la app del iPhone (botón de ajustes) o desde Windows.
* **Salida PC / Cámara Virtual:** Si quieres la nitidez del sensor 4K del iPhone pero Discord/Zoom no necesitan 4K, selecciona **`1080p (Ultra fluido para 4K)`** en el selector *Salida PC / Cámara Virtual* de Windows.

---

## Parte 3 — Cómo compilar e instalar la app en tu iPhone (PASO A PASO)

### Camino A: Sin tener Mac (GitHub Actions gratuito + Sideloadly en Windows)
1. En GitHub, ve a la pestaña **Actions** → selecciona **"Build Unsigned iOS IPA"** → descarga el último artefacto **`iOSCam-unsigned-ipa`** (contiene `iOSCam-unsigned.ipa`).
2. Abre **Sideloadly** en Windows (`sideloadly.io`), conecta tu iPhone por USB y arrastra `iOSCam-unsigned.ipa`.
3. Ingresa tu Apple ID y pulsa **Start**.
4. En tu iPhone ve a **Ajustes → General → VPN y gestión de dispositivos**, toca tu cuenta y pulsa **"Confiar"**.
5. *(Si es tu primera vez)* Activa **Ajustes → Privacidad y seguridad → Modo de desarrollador** y reinicia el iPhone.

### Camino B: Si tienes acceso a una Mac con Xcode
1. Copia la carpeta `ios-app/` a la Mac.
2. Ejecuta `xcodegen generate` dentro de `ios-app/`.
3. Abre `iOSCam.xcodeproj` en **Xcode**, elige tu Team en **Signing & Capabilities** y pulsa **Run (▶)**.
