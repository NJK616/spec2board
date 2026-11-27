@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PATH=C:\iverilog\bin;%~dp0tools\yosys\bin;%PATH%
where python >nul 2>nul || (echo 未找到 Python，请先安装 Python 3.10+ 并勾选 Add to PATH & pause & exit /b 1)
python -m streamlit version >nul 2>nul || (echo 依赖未安装，请先双击 install.bat & pause & exit /b 1)
echo 启动 Spec2Board 网页版（首次启动约 10 秒，浏览器自动打开 http://localhost:8501）
python -m streamlit run app/streamlit_app.py
pause
