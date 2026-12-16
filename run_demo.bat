@echo off
cd /d "%~dp0"
.venv\Scripts\python -m forensibot run samples\mixed_case %*
