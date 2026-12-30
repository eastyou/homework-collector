@echo off
chcp 65001 >nul
setlocal
rem ============================================================
rem 科代表收作业助手 - Windows 打包脚本（第88轮健壮性优化）
rem 在 Windows 10/11 上运行：双击本文件即可（需先装 Python 3.10+ 并勾选 Add to PATH）
rem 注意：本脚本在 Linux 云端编写，未在 Windows 真机实测；首次打包请按 README 核对。
rem 每一步失败立即停止并说明原因，不带病继续；打包后自动跑 exe --self-test 验证。
rem ============================================================
cd /d %~dp0

echo [0/6] 检查项目文件...
for %%F in (app.py core.py tts.py requirements.txt homework_collector.spec) do (
    if not exist %%F (
        echo 缺少文件 %%F，请确认整个文件夹完整拷过来了。
        goto :fail
    )
)

echo [1/6] 检查 Python...
set "PYTHON=python"
python --version >nul 2>&1
if errorlevel 1 (
    py -3 --version >nul 2>&1
    if errorlevel 1 (
        echo 没找到 Python。请先到 python.org 装 Python 3.10+，安装时勾选 Add Python to PATH。
        goto :fail
    )
    set "PYTHON=py -3"
)
%PYTHON% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo Python 版本太低，需要 3.10 或更高。当前版本：
    %PYTHON% --version
    goto :fail
)
for /f %%v in ('%PYTHON% -c "import core; print(core.__version__)"') do set "APPVER=%%v"
echo Python 正常，应用版本 v%APPVER%

echo [2/6] 安装依赖（edge-tts 云端语音 + openpyxl + Pillow + PyInstaller）...
%PYTHON% -m pip install --upgrade pip
if errorlevel 1 goto :pipfail
%PYTHON% -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :pipfail

echo [3/6] 打包前源码自检...
%PYTHON% app.py --self-test
if errorlevel 1 (
    echo 源码自检没通过，先别打包，把上方 FAIL 项发给维护者。
    goto :fail
)

echo [4/6] 打包单文件 exe...
%PYTHON% -m PyInstaller --noconfirm --clean homework_collector.spec
if errorlevel 1 goto :fail

echo [5/6] 校验产物...
if not exist "dist\科代表收作业助手.exe" (
    echo 打包结束但没找到 dist\科代表收作业助手.exe，请看上方 PyInstaller 报错。
    goto :fail
)
for %%F in ("dist\科代表收作业助手.exe") do echo exe 大小：%%~zF 字节

echo [6/6] 运行 exe 自检（无界面，报告写 dist\selftest-result.txt）...
"dist\科代表收作业助手.exe" --self-test
if errorlevel 1 (
    echo exe 自检没通过，打开 dist\selftest-result.txt 看 FAIL 项。
    goto :fail
)
echo.
echo 全部完成：dist\科代表收作业助手.exe（v%APPVER%）
echo 把 exe 拷到教室电脑双击即可运行（无需装 Python）；名单数据保存在 exe 同目录 data.json。
pause
exit /b 0

:pipfail
echo 依赖安装失败。常见原因：网络无法访问 PyPI / 代理问题。可换网络或配置 pip 镜像后重试。
pause
exit /b 1

:fail
echo 打包失败，请看上方提示。
pause
exit /b 1
