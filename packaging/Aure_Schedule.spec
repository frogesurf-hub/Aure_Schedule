# -*- mode: python ; coding: utf-8 -*-
# Aure Schedule v1.0 PyInstaller 配置。
# 用 packaging/build.ps1 在项目 venv 中执行；输出到项目根 dist/。
# 只打包源码与主题资源；虚拟环境、用户数据、日志、缓存与测试数据
# 一律不进入产物（datas 中只有主题资源目录）。
# 图标：当前暂用 PyInstaller 默认占位图标（assets 中尚无 .ico，见 README）。

from pathlib import Path

project_root = Path(SPECPATH).parent

a = Analysis(
    [str(project_root / "run.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=[
        # Aure Journal 枝条装饰 SVG（缺失时应用会自动降级为细分隔线）
        (str(project_root / "assets" / "theme" / "aure"), "assets/theme/aure"),
    ],
    hiddenimports=["winotify"],  # 可选依赖：无则运行时回退应用内 Toast
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tests"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Aure Schedule",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # GUI 应用，不带控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
