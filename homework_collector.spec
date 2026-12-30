# PyInstaller 打包配置（在 Windows 上运行 build_windows.bat 使用）
# 说明：Linux 云端无法生成 Windows exe，本文件未经 Windows 真机验证。
# 第89轮完善：隐藏导入补 Pillow（未交图片）、带示例名单数据文件、
# icon.ico 存在才用（没有不报错）、exe 版本资源走 core 单源生成。
# -*- mode: python ; coding: utf-8 -*-
import os
import sys

sys.path.insert(0, SPECPATH)  # 让 spec 能 import core 读版本号单源

_datas = []
if os.path.exists(os.path.join(SPECPATH, "sample_roster.csv")):
    _datas.append(("sample_roster.csv", "."))  # 示例名单随 exe 分发

_icon = os.path.join(SPECPATH, "icon.ico")
_icon = _icon if os.path.exists(_icon) else None  # 有图标放 icon.ico 即自动生效

_version_file = None
try:
    import core as _core
    _version_file = os.path.join(SPECPATH, "build", "version_info.txt")
    os.makedirs(os.path.dirname(_version_file), exist_ok=True)
    with open(_version_file, "w", encoding="utf-8") as _f:
        _f.write(_core.windows_version_info_text())
except Exception:
    _version_file = None  # 版本资源生成失败不阻断打包

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=[],
    datas=_datas,
    # 可选依赖是运行时动态 import 的，必须显式声明否则 exe 里缺失：
    # edge_tts=云端语音，openpyxl=Excel导出，PIL=未交名单图片
    hiddenimports=["edge_tts", "openpyxl", "PIL", "PIL.Image",
                   "PIL.ImageDraw", "PIL.ImageFont"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter.test"],  # 不打 Tk 自带测试，减小体积
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="科代表收作业助手",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # 无黑框窗口（--self-test 报告写 selftest-result.txt）
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=_icon,
    version=_version_file,
)
