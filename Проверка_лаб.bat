@echo off
chcp 65001 >nul
if "%~1"=="" (
    echo Перетащите .docx файл на этот скрипт!
    pause
    exit /b
)
python "%~dp0main.py" "%~1" "%~dp0config_lab.yaml" -o "%~dpn1_Отчет.txt"
pause