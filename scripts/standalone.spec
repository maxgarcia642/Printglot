# How PyInstaller puts the program together.  Run it through build_standalone.py.
import os
import sys

from PyInstaller.utils.hooks import collect_data_files

root = os.path.dirname(SPECPATH)
sys.path.insert(0, os.path.join(root, "src"))
from printglot import __version__

icon = os.path.join(root, "src", "printglot", "web", "icon-512.png")
unused = ["tkinter", "PIL.ImageTk", "PIL.ImageQt", "numpy.f2py", "IPython", "pdb", "doctest"]
unused += ["readline"]                                     # only for typing into Python, and its library is under the GPL
if sys.platform != "darwin":
    unused += ["usb"]                                      # Linux and Windows reach USB printers through their own drivers
version = None
if sys.platform == "win32":                                 # the name that Windows shows, for example when it asks about the network
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct,
                                                     VSVersionInfo)
    number = tuple(int(n) for n in __version__.split(".")) + (0,)
    text = {"FileDescription": "Printglot", "ProductName": "Printglot", "FileVersion": __version__, "ProductVersion": __version__,
            "LegalCopyright": "MIT License", "OriginalFilename": "printglot.exe", "InternalName": "printglot"}
    version = VSVersionInfo(ffi=FixedFileInfo(filevers=number, prodvers=number), kids=[
        StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in text.items()])]),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])])])

a = Analysis([os.path.join(SPECPATH, "standalone.py")], pathex=[os.path.join(root, "src")],
             datas=collect_data_files("printglot"), excludes=unused)
# Every Windows that Printglot runs on has these. What is found here are copies that other programs brought.
a.binaries = [b for b in a.binaries if not b[0].lower().startswith(("api-ms-win-", "ucrtbase."))]
pyz = PYZ(a.pure)


def program(name, console):
    return EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, console=console, icon=icon, version=version, upx=False)


# On Windows a second one runs without a window, for the service that starts at sign-in.
programs = [program("printglot", True)] + ([program("printglotw", False)] if sys.platform == "win32" else [])
COLLECT(*programs, a.binaries, a.datas, name="program", upx=False)

with open(os.path.join(workpath, "libraries.txt"), "w", encoding="utf-8") as out:      # for build_standalone.py
    out.writelines(b[1] + "\n" for b in a.binaries)
