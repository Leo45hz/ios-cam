@echo off
cd /d "%~dp0windows-app"
python -m PyInstaller ^
  --noconfirm ^
  --onefile ^
  --windowed ^
  --name iOSCam ^
  --icon assets\icon.ico ^
  --add-data "assets;assets" ^
  --collect-all customtkinter ^
  --collect-all pyvirtualcam ^
  --distpath "%~dp0" ^
  --workpath "%~dp0build_exe" ^
  --specpath "%~dp0build_exe" ^
  main.py
echo.
echo Listo! Ejecutable generado en: "%~dp0iOSCam.exe"
pause
