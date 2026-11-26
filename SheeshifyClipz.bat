@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: installing... this takes a few minutes.
  call setup.bat || exit /b 1
)
if not exist "ui\dist\index.html" (
  pushd ui & call npm run build & popd
)
if not exist "desktop\node_modules\electron\dist\electron.exe" (
  pushd desktop & call npm install --no-audit --no-fund & popd
)
start "" "%~dp0desktop\node_modules\electron\dist\electron.exe" "%~dp0desktop"
