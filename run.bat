@echo off
setlocal
cd /d "%~dp0"
python -X utf8 streamlit_sac.py %*
endlocal
