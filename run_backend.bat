@echo off
title Swasthya - Django Backend
cd /d "%~dp0backend"
call .venv\Scripts\activate.bat
python manage.py runserver 0.0.0.0:8000
pause
