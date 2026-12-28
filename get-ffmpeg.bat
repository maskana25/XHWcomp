@echo off
cd /d "%~dp0"
curl.exe -L --fail -o ffmpeg-release-essentials.zip https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip
powershell -NoProfile -Command "Expand-Archive -Force ffmpeg-release-essentials.zip ffmpeg-extract"
for /d %%D in (ffmpeg-extract\ffmpeg-*) do (
  copy /y "%%D\bin\ffmpeg.exe" dist\
  copy /y "%%D\bin\ffprobe.exe" dist\
)
echo.
echo FFMPEG READY: %~dp0dist\ffmpeg.exe
pause
