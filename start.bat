@echo off
setlocal EnableExtensions EnableDelayedExpansion

title Krikbuzz Live - Launcher
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

echo ==================================================
echo   Krikbuzz Live - Full Stack Startup
echo ==================================================
echo.

:: 1. Ensure .env exists
if not exist "%ROOT%\.env" (
    if exist "%ROOT%\.env.example" (
        copy "%ROOT%\.env.example" "%ROOT%\.env" >nul
        echo [SETUP] Created .env from .env.example.
        echo [ACTION] Open .env and fill in MONGODB_URI, JWT_SECRET,
        echo          ADMIN_EMAIL, ADMIN_PASSWORD, and BREVO_API_KEY
        echo          before running start.bat again.
        echo.
        pause
        exit /b 1
    ) else (
        echo [ERROR] Neither .env nor .env.example was found.
        pause
        exit /b 1
    )
)

:: 2. Read key settings from .env
set "MONGODB_URI="
set "API_PORT=8000"
set "JWT_SECRET="
set "ADMIN_EMAIL="
set "ADMIN_PASSWORD="
set "RESEND_API_KEY="
set "BREVO_API_KEY="
set "BREVO_SENDER_EMAIL="

for /f "usebackq tokens=1,* delims==" %%A in ("%ROOT%\.env") do (
    set "KEY=%%~A"
    set "VAL=%%B"
    if /I "!KEY!"=="MONGODB_URI" set "MONGODB_URI=!VAL!"
    if /I "!KEY!"=="PORT" set "API_PORT=!VAL!"
    if /I "!KEY!"=="JWT_SECRET" set "JWT_SECRET=!VAL!"
    if /I "!KEY!"=="ADMIN_EMAIL" set "ADMIN_EMAIL=!VAL!"
    if /I "!KEY!"=="ADMIN_PASSWORD" set "ADMIN_PASSWORD=!VAL!"
    if /I "!KEY!"=="RESEND_API_KEY" set "RESEND_API_KEY=!VAL!"
    if /I "!KEY!"=="BREVO_API_KEY" set "BREVO_API_KEY=!VAL!"
    if /I "!KEY!"=="BREVO_SENDER_EMAIL" set "BREVO_SENDER_EMAIL=!VAL!"
)

:: Trim spaces around PORT
set "API_PORT=!API_PORT: =!"
if "!API_PORT!"=="" set "API_PORT=8000"

if "!MONGODB_URI!"=="" (
    echo [ERROR] MONGODB_URI is empty in .env.
    echo         Set a MongoDB Atlas URI or mongodb://127.0.0.1:27017 in .env.
    pause
    exit /b 1
)

echo "!MONGODB_URI!" | findstr /I "<user>:<password> <db_password>" >nul
if not errorlevel 1 (
    echo [ERROR] MONGODB_URI in .env still has placeholder text.
    echo         Replace it with your real MongoDB Atlas URI or local URI.
    pause
    exit /b 1
)

if "!JWT_SECRET!"=="" (
    echo [ERROR] JWT_SECRET is empty in .env.
    pause
    exit /b 1
)

:: Warn about optional/phase-specific missing keys (do not block startup)
if "!ADMIN_EMAIL!"=="" echo [WARN] ADMIN_EMAIL is not set in .env - no admin account will be seeded.
if "!ADMIN_PASSWORD!"=="" echo [WARN] ADMIN_PASSWORD is not set in .env - no admin account will be seeded.
if "!RESEND_API_KEY!"=="" if "!BREVO_API_KEY!"=="" echo [WARN] Neither RESEND_API_KEY nor BREVO_API_KEY is set - OTP emails will return 503.
if defined RESEND_API_KEY echo       Email OTP provider: Resend HTTPS API
if not defined RESEND_API_KEY if defined BREVO_API_KEY echo       Email OTP provider: Brevo HTTPS API

:: 3. Database startup (Atlas cloud vs local mongod)
echo.
echo [1/4] Checking database...
echo "!MONGODB_URI!" | findstr /I "mongodb+srv://" >nul
if not errorlevel 1 (
    echo       Using MongoDB Atlas ^(cloud database^). No local DB process needed.
    goto :setup_python
)

set "IS_LOCAL_MONGO=0"
echo "!MONGODB_URI!" | findstr /I "localhost 127.0.0.1" >nul
if not errorlevel 1 set "IS_LOCAL_MONGO=1"

if "!IS_LOCAL_MONGO!"=="0" (
    echo       Using remote MongoDB URI. Skipping local mongod startup.
    goto :setup_python
)

:: Check if local port 27017 is already listening
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 27017 -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }" >nul 2>&1
if not errorlevel 1 (
    echo       Local MongoDB is already running on port 27017.
    goto :setup_python
)

:: Try starting Windows service "MongoDB" if installed
sc query MongoDB >nul 2>&1
if not errorlevel 1 (
    echo       Starting Windows MongoDB service...
    net start MongoDB
    if errorlevel 1 (
        echo [WARN] Could not start MongoDB service ^(try running start.bat as Administrator^).
    ) else (
        echo       MongoDB service started.
        goto :setup_python
    )
)

:: Try finding mongod.exe on PATH or standard install path
set "MONGOD_EXE="
for /f "delims=" %%P in ('where mongod 2^>nul') do (
    if not defined MONGOD_EXE set "MONGOD_EXE=%%P"
)
if not defined MONGOD_EXE (
    for /d %%D in ("C:\Program Files\MongoDB\Server\*") do (
        if exist "%%D\bin\mongod.exe" set "MONGOD_EXE=%%D\bin\mongod.exe"
    )
)

if defined MONGOD_EXE (
    if not exist "%ROOT%\data\db" mkdir "%ROOT%\data\db"
    echo       Starting local mongod: "!MONGOD_EXE!"
    start "Krikbuzz Live - MongoDB" "!MONGOD_EXE!" --dbpath "%ROOT%\data\db" --bind_ip 127.0.0.1 --port 27017
    timeout /t 2 /nobreak >nul
) else (
    echo [ERROR] Local MongoDB ^(mongod.exe^) is not installed on this PC.
    echo         Options:
    echo         1^) Use MongoDB Atlas: paste your mongodb+srv:// URI into .env
    echo         2^) Install MongoDB Community Server locally and re-run start.bat
    pause
    exit /b 1
)

:setup_python
:: 4. Python virtual environment & backend deps
echo [2/4] Checking Python environment...
if not exist "%ROOT%\.venv\Scripts\python.exe" (
    echo       Creating .venv...
    python -m venv "%ROOT%\.venv"
    if errorlevel 1 (
        echo [ERROR] Failed to create Python virtual environment.
        pause
        exit /b 1
    )
    echo       Installing backend requirements...
    "%ROOT%\.venv\Scripts\pip.exe" install -r "%ROOT%\backend\requirements.txt"
    if errorlevel 1 (
        echo [ERROR] Failed to install backend requirements.
        pause
        exit /b 1
    )
) else (
    echo       .venv found.
)

:: 5. Frontend node_modules
echo [3/4] Checking frontend dependencies...
if not exist "%ROOT%\frontend\node_modules" (
    echo       Installing frontend packages...
    pushd "%ROOT%\frontend"
    call npm install
    if errorlevel 1 (
        popd
        echo [ERROR] npm install failed.
        pause
        exit /b 1
    )
    popd
) else (
    echo       node_modules found.
)

:: 6. Stop any stale processes holding the backend port or Vite port 5173
echo [4/4] Clearing old processes on ports !API_PORT! and 5173...
powershell -NoProfile -Command ^
  "$ports = @(!API_PORT!, 5173); " ^
  "foreach ($p in $ports) { " ^
  "  $conns = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue; " ^
  "  foreach ($c in $conns) { " ^
  "    if ($c.OwningProcess -gt 0) { taskkill /F /T /PID $c.OwningProcess | Out-Null; Write-Host ('      Stopped process tree PID ' + $c.OwningProcess + ' on port ' + $p) } " ^
  "  } " ^
  "}"
timeout /t 1 /nobreak >nul

:: 7. Launch Backend & Frontend in separate windows (synced to PORT from .env)
echo       Starting Backend ^(port !API_PORT!^) and Frontend ^(port 5173^)...
start "Krikbuzz Live - Backend" /D "%ROOT%\backend" cmd /k ""%ROOT%\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port !API_PORT! --reload"
start "Krikbuzz Live - Frontend" /D "%ROOT%\frontend" cmd /k "set "VITE_API_PORT=!API_PORT!" && npm run dev"

:: 8. Wait until the backend health endpoint responds (up to 30s) before opening browser
echo       Waiting for backend to connect to MongoDB Atlas...
powershell -NoProfile -Command ^
  "$url = 'http://127.0.0.1:!API_PORT!/api/health'; " ^
  "for ($i = 1; $i -le 30; $i++) { " ^
  "  try { $r = Invoke-WebRequest -Uri $url -TimeoutSec 2 -UseBasicParsing; if ($r.StatusCode -eq 200) { Write-Host ('      Backend is ready after ' + $i + 's.'); exit 0 } } catch {} " ^
  "  Start-Sleep -Seconds 1 " ^
  "} " ^
  "Write-Host '[WARN] Backend did not respond within 30s. Check the Backend window for errors.'; exit 1"

echo.
echo ==================================================
echo   Krikbuzz Live is ready!
echo   Frontend : http://localhost:5173
echo   Backend  : http://127.0.0.1:!API_PORT!/api/health
echo   API Docs : http://127.0.0.1:!API_PORT!/docs
echo ==================================================
echo.

if not errorlevel 1 (
    start "" "http://localhost:5173"
)

echo Close the Backend / Frontend windows to stop the app.
endlocal
