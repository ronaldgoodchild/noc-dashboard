"""Build dist/NOC-Dashboard-<version>-win64.exe.   pip install pyinstaller -r desktop/requirements.txt"""
import os
import subprocess
import sys

from noc_desktop import APP_VERSION

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(os.path.dirname(HERE), "web")
FILES = [(HERE, "start.html", "."), (HERE, "desktop.js", "."), (HERE, "noc_icon.ico", "."),
         (WEB, "templates", "templates"), (WEB, "static", "static")]

command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
           "--name", f"NOC-Dashboard-{APP_VERSION}-win64", "--icon", os.path.join(HERE, "noc_icon.ico"),
           "--paths", WEB, "--hidden-import", "noc_web", "--hidden-import", "speedtest", "--hidden-import", "paramiko", "--hidden-import", "segno"]
for folder, name, target in FILES:
    command += ["--add-data", f"{os.path.join(folder, name)}{os.pathsep}{target}"]
subprocess.run([*command, *sys.argv[1:], os.path.join(HERE, "noc_desktop.py")], check=True)
