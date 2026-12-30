"""Builds a Printglot that brings its own Python, for computers that have none.

    python -m pip install pyinstaller ".[usb,ble]"
    python scripts/build_standalone.py

The result is one archive in dist/, for the kind of computer that this runs on.  Unpack it and run install.cmd
(Windows) or scripts/install.sh (macOS, Linux), or start program/printglot from where it lies.  A Linux build needs
a system at least as new as the one that made it.
"""
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import urllib.request
from importlib import metadata

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DIST = os.path.join(ROOT, "dist")
sys.path.insert(0, os.path.join(ROOT, "src"))
LEGAL = re.compile(r"(?i)^(licen[cs]es?|copying|notice|copyright|authors)\b")
LIBUSB = "https://github.com/libusb/libusb/releases/download/v%s/libusb-%s.tar.bz2"
OLDEST_MAC = (14, 0)                                         # as README.md says


def packages(name, found):
    """A package and all that it needs here, by name."""
    try:
        d = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return found                                         # only needed on other systems
    if d.metadata["Name"] not in found:
        found[d.metadata["Name"]] = d
        for need in d.requires or []:
            if "extra ==" not in need:
                packages(re.match(r"[\w.\-]+", need).group(), found)
    return found


def from_this_computer(paths):
    """Libraries that came neither with Python nor with a package, by the Linux package they belong to."""
    known = [os.path.realpath(p) + os.sep for p in (sys.base_prefix, sysconfig.get_path("purelib"), sysconfig.get_path("platlib"))]
    found = {}
    for path in map(os.path.realpath, paths):
        if path.startswith(tuple(known)):
            continue
        said = subprocess.run(["dpkg", "-S", "*/" + os.path.basename(path)], capture_output=True, text=True).stdout if shutil.which(
            "dpkg") else ""
        text = "/usr/share/doc/%s/copyright" % said.split(":")[0]
        if not said or not os.path.exists(text):
            raise SystemExit("%s got into the program, and nothing says under which license it may be passed on." % path)
        found[said.split(":")[0]] = text
    return found


def licenses(into, libraries):
    """Everything that is passed on has a license that wants to be passed on with it."""
    mac = sys.platform == "darwin"
    found = {"pyinstaller": metadata.distribution("pyinstaller")}        # only its small starter is passed on, none of its needs
    for name in ("numpy", "pillow", "pypdfium2", "bleak") + (("pyusb", "libusb-package") if mac else ()):
        packages(name, found)
    for name, d in found.items():
        texts = [f for f in d.files or [] if (LEGAL.match(f.name) or "licenses" in f.parts[:-1]) and f.suffix not in (".py", ".pyc")]
        if not texts and "License" not in d.metadata and "License-Expression" not in d.metadata:
            raise SystemExit("%s does not say under which license it may be passed on." % name)
        os.makedirs(os.path.join(into, name))
        for f in texts:
            shutil.copyfile(d.locate_file(f), os.path.join(into, name, "-".join(f.parts[-2:]) if len(texts) > 1 else f.name))
        with open(os.path.join(into, name, "about.txt"), "w", encoding="utf-8") as out:
            out.write("%s %s\n%s\nLicense: %s\n" % (name, d.version, d.metadata.get("Home-page") or "", d.metadata.get("License-Expression")
                                                    or d.metadata.get("License") or "see the files beside this one"))
    folders = (sys.base_prefix, os.path.dirname(os.__file__))
    python = next(p for p in (os.path.join(d, n) for d in folders for n in ("LICENSE.txt", "LICENSE")) if os.path.exists(p))
    os.makedirs(os.path.join(into, "Python"))
    shutil.copyfile(python, os.path.join(into, "Python", "LICENSE.txt"))
    for name, text in from_this_computer(libraries).items():
        os.makedirs(os.path.join(into, name))
        shutil.copyfile(text, os.path.join(into, name, "copyright.txt"))
    if mac:                                                  # the license of libusb (LGPL) asks that its source comes along
        version = ".".join(found["libusb-package"].version.split(".")[:3])
        urllib.request.urlretrieve(LIBUSB % (version, version), os.path.join(into, "libusb-package", "libusb-%s.tar.bz2" % version))


def macos_needed(folder):
    """The oldest macOS that every library in there runs on."""
    files = [os.path.join(at, name) for at, _, names in os.walk(folder) for name in names]
    said = subprocess.run(["otool", "-l", *files], capture_output=True, text=True, errors="replace").stdout
    found = re.findall(r"(?:minos|LC_VERSION_MIN_MACOSX\n\s*cmdsize \d+\n\s*version) (\d+)\.(\d+)", said)
    return max(tuple(map(int, version)) for version in found)


def main():
    from printglot import __version__
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    machine = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
    name = "printglot-%s-%s-%s" % (__version__, system, machine)
    work, folder = os.path.join(ROOT, "build", "standalone"), os.path.join(DIST, name)
    shutil.rmtree(folder, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--workpath", work,
                    "--distpath", folder, os.path.join(HERE, "standalone.spec")], check=True)
    if system == "macos":
        needed = macos_needed(folder)
        print("This runs on macOS %d.%d or later." % needed)
        if needed > OLDEST_MAC:
            raise SystemExit("README.md promises macOS %d.%d." % OLDEST_MAC)
    os.makedirs(os.path.join(folder, "scripts"))
    for f in ("LICENSE", "NOTICE", "README.md", "CHANGELOG.md") + (("install.cmd",) if system == "windows" else ()):
        shutil.copy(os.path.join(ROOT, f), folder)
    shutil.copy(os.path.join(HERE, "install.ps1" if system == "windows" else "install.sh"), os.path.join(folder, "scripts"))
    shutil.copytree(os.path.join(ROOT, "docs"), os.path.join(folder, "docs"))
    with open(os.path.join(work, "standalone", "libraries.txt"), encoding="utf-8") as f:
        licenses(os.path.join(folder, "licenses"), f.read().splitlines())
    made = shutil.make_archive(folder, "zip" if system == "windows" else "gztar", DIST, name)
    print("%s: %.0f MB" % (made, os.path.getsize(made) / 1e6))


if __name__ == "__main__":
    main()
