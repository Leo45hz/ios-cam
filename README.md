# iOS Cam — Tu iPhone como Webcam 4K/60fps en Windows (estilo Camo, 100 % gratis)

Sistema completo dividido en dos partes:
1. **`windows-app/`**: Programa de escritorio para Windows (CustomTkinter + PyAV + OpenCV + OBS Virtual Camera) que detecta automáticamente el iPhone por **USB (`usbmuxd`)** o **Wi-Fi**, decodifica H.264 con baja latencia, permite ajustar lente/resolución/FPS/zoom/enfoque/exposición/color en vivo y lo envía a **OBS Virtual Camera** para usarlo en **Zoom, Discord, Google Meet, Teams u OBS**.
2. **`ios-app/`**: App nativa de iOS en Swift (`AVFoundation` + `VideoToolbox` H.264 por hardware) para usar todos los lentes del iPhone a máxima calidad sin marcas de agua ni suscripciones.

---

## Parte 1 — Cómo ejecutar en Windows

1. Asegúrate de tener **OBS Studio** instalado (su driver **OBS Virtual Camera** ya viene incluido y sirve para que todas las apps detecten tu cámara).
2. *(Solo si vas a usar cable USB)* Instala **Dispositivos Apple** (*Apple Devices*) gratis desde la **Microsoft Store** (esto instala el servicio USB `usbmuxd` en Windows). Si usas Wi-Fi, no es necesario.
3. Haz doble clic en **`start_ios_cam.bat`** (o ejecuta `python main.py` dentro de `windows-app/`).
4. Para verificar que todo funciona antes de instalar la app en el iPhone:
   - Pulsa **"Probar Simulador Local"** en la barra izquierda.
   - Pulsa **"Activar Cámara Virtual"** arriba a la derecha.
   - Abre Discord / Zoom / Google Meet / OBS y elige **"OBS Virtual Camera"**.

---

## Parte 2 — Cómo compilar e instalar la app en tu iPhone (PASO A PASO)

Como Apple no permite compilar código Swift de iOS directamente en Windows, tienes **dos caminos**:

### Camino A: Sin tener Mac (usando GitHub Actions gratuito + Sideloadly en Windows)
1. Crea un repositorio en **GitHub** (puede ser privado) y sube toda esta carpeta `ios-cam` (`git init`, `git add .`, `git commit`, `git push`).
2. En GitHub, ve a la pestaña **Actions** → selecciona **"Build Unsigned iOS IPA"** → pulsa **"Run workflow"**.
3. Espera ~2 minutos a que termine en verde y descarga el archivo **`iOSCam-unsigned-ipa`** (contiene `iOSCam-unsigned.ipa`).
4. Descarga e instala **Sideloadly** en Windows (`sideloadly.io`).
5. Conecta tu iPhone por cable USB a la PC (pulsa **"Confiar"** en el iPhone si te lo pide).
6. Abre **Sideloadly**, arrastra `iOSCam-unsigned.ipa`, pon tu **Apple ID** (puede ser uno gratuito o secundario) y pulsa **Start**.
7. En tu iPhone ve a **Ajustes → General → VPN y gestión de dispositivos**, toca tu Apple ID y pulsa **"Confiar"**.
8. Abre **iOS Cam** en tu iPhone y acepta los permisos de Cámara y Red Local.
   *(Nota de Apple: con Apple ID gratuito debes repetir el paso 6 cada 7 días, o activar el refresco automático por Wi-Fi de Sideloadly).*

### Camino B: Si tienes acceso a una Mac con Xcode
1. Copia la carpeta `ios-app/` a la Mac.
2. Instala XcodeGen si no lo tienes: `brew install xcodegen`
3. Dentro de `ios-app/`, ejecuta: `xcodegen generate`
4. Abre `iOSCam.xcodeproj` en **Xcode**.
5. En **Signing & Capabilities**, elige tu Team (tu Apple ID) y cambia el *Bundle Identifier* a algo único (ej. `com.tunombre.ioscam`).
6. Conecta tu iPhone por USB, selecciónalo arriba y pulsa **Run (▶)**.

---

## Cómo conectar iPhone y PC cada vez que la uses

### Por cable USB (recomendado, latencia mínima)
1. Conecta el iPhone por USB a la PC (con *Dispositivos Apple* instalado).
2. Abre **`start_ios_cam.bat`** en Windows y abre **iOS Cam** en tu iPhone.
3. ¡Listo! Windows lo detectará solo y empezará el video en vivo.

### Por Wi-Fi (sin cables)
1. Asegúrate de que tu iPhone y PC estén en el mismo Wi-Fi.
2. Abre **iOS Cam** en tu iPhone (verás su **IP Wi-Fi** en la parte superior, ej. `192.168.1.45`).
3. En Windows aparecerá automático en el menú desplegable como `[Wi-Fi] iPhone (...)`, o escribe la IP y pulsa **Conectar**.
