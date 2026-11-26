@echo off
setlocal
cd /d "%~dp0"
echo.
echo  === SheeshifyClipz setup (run once) ===
echo.

where uv >nul 2>nul
if %errorlevel%==0 (
  echo [1/4] Python environment via uv...
  uv venv .venv --python 3.12 --allow-existing || goto :fail
  uv pip install --python .venv\Scripts\python.exe -r backend\requirements.txt || goto :fail
) else (
  echo [1/4] Python environment via pip...
  if not exist .venv\Scripts\python.exe (py -3.12 -m venv .venv || python -m venv .venv || goto :fail)
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r backend\requirements.txt || goto :fail
)

echo [2/4] Building the interface...
pushd ui
call npm install --no-audit --no-fund || (popd & goto :fail)
call npm run build || (popd & goto :fail)
popd

echo [3/4] Installing the desktop shell...
pushd desktop
call npm install --no-audit --no-fund || (popd & goto :fail)
popd

echo [4/4] Checking tools...
where ffmpeg >nul 2>nul || echo  ! FFmpeg not found on PATH. Install it with:  winget install Gyan.FFmpeg
where deno >nul 2>nul || echo  ! Deno not found (needed for YouTube). Install it with:  winget install DenoLand.Deno

echo.
echo  Done. Start the app with SheeshifyClipz.bat
echo.
exit /b 0

:fail
echo.
echo  Setup failed. Scroll up to see which step reported an error.
exit /b 1
