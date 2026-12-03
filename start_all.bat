@echo off
title Swasthya Launcher
echo ========================================================
echo          SWASTHYA LOCAL APPLICATION LAUNCHER          
echo ========================================================
echo.
echo Launching services:
echo   1. Django Backend API on http://127.0.0.1:8000
echo   2. Vite React Frontend on http://127.0.0.1:5173
echo.
echo Starting Django Backend...
start "Swasthya - Django Backend (Port 8000)" cmd /k "cd /d "%~dp0backend" && .venv\Scripts\activate.bat && python manage.py runserver 0.0.0.0:8000"

echo Starting React Frontend...
start "Swasthya - React Frontend (Port 5173)" cmd /k "cd /d "%~dp0frontend" && npm run dev"

echo.
echo ========================================================
echo All windows launched! Keep them open while working.
echo - Web App:        http://127.0.0.1:5173
echo - Backend API:    http://127.0.0.1:8000
echo - Admin Login:    admin@swasthya.local / admin123
echo ========================================================
timeout /t 5 >nul
