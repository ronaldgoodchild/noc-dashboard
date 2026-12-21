"""Build dist/NOC-Portable-<version>-win64.exe  (REGTeches / Ronald Goodchild)

    py -3.13 -m pip install pyinstaller -r portable/requirements.txt
    py -3.13 portable/build_portable.py

The EXE carries web/ (noc_web.py + templates + static). It writes its data to a
NOC-Data folder next to itself, so copy the EXE anywhere and run it.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(os.path.dirname(HERE), "web")
ICONS = os.path.join(os.path.dirname(HERE), "desktop")
VERSION = re.search(r'^APP_VERSION = "([^"]+)"', open(os.path.join(HERE, "noc_portable.py"), encoding="utf-8").read(), re.M).group(1)
NAME = f"NOC-Portable-{VERSION}-win64"

command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
           "--name", NAME, "--icon", os.path.join(ICONS, "noc_icon.ico"),
           "--distpath", os.path.join(HERE, "dist"), "--workpath", os.path.join(HERE, "build"),
           "--specpath", os.path.join(HERE, "build"),
           "--paths", WEB, "--collect-data", "customtkinter",
           "--hidden-import", "noc_web", "--hidden-import", "speedtest", "--hidden-import", "paramiko", "--hidden-import", "segno",
           "--add-data", f"{os.path.join(WEB, 'templates')}{os.pathsep}templates",
           "--add-data", f"{os.path.join(WEB, 'static')}{os.pathsep}static",
           "--add-data", f"{os.path.join(ICONS, 'noc_icon.ico')}{os.pathsep}.",
           "--add-data", f"{os.path.join(ICONS, 'noc_icon.png')}{os.pathsep}.",
           "--hidden-import", "pystray._win32", "--hidden-import", "PIL.Image",
           os.path.join(HERE, "noc_portable.py")]
subprocess.run(command, check=True)
print(f"\nBuilt: {os.path.join(HERE, 'dist', NAME + '.exe')}")
