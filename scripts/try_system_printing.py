"""Prints through this computer's own print system, as any program does, and looks at what comes out.

    python scripts/try_system_printing.py              through a print queue of Windows, macOS or CUPS
    python scripts/try_system_printing.py --ios        from an app in Apple's iPhone simulator, on a Mac with Xcode
    python scripts/try_system_printing.py --android    from an Android emulator that is running

Printglot has to be running.  This gives it a printer that saves files, has Windows, macOS or CUPS set up a queue for
that printer with the command from the control page, and prints two copies on both sides.  The files must then hold the
right pages in the right order.  Whatever was added is removed again.  It is made for the automatic checks: on macOS
and Linux it uses sudo.
"""
import html
import json
import os
import platform
import plistlib
import re
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from printglot.rasterfmt import RasterFile  # noqa: E402

SERVICE = "http://localhost:8631"
NAME = "System check"
RED, BLUE = (220, 0, 0), (0, 0, 220)

# Two pages: a red mark at the top left of the first, a blue one at the bottom right of the second.
FROM_WINDOWS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Before = @(Get-Printer | ForEach-Object Name)

# The first way is what the control page shows.  The others only tell what would help if that fails.
$Address = $env:CHECK_ADDRESS
$Other = $Address -replace '^http', 'ipp'
$Ways = @(@{ IppURL = $Address }, @{ IppURL = $Address; Name = $env:CHECK_NAME }, @{ IppURL = $Other }, @{ IppURL = $Other; Name = $env:CHECK_NAME })
function Add-OneWay {
    foreach ($Way in $Ways) {
        $How = ($Way.Keys | Sort-Object | ForEach-Object { "-$_ '$($Way[$_])'" }) -join ' '
        try { Add-Printer @Way; return $How }
        catch { Write-Host "Add-Printer ${How}: $($_.Exception.Message)" }
    }
}
$How = Add-OneWay
if (-not $How -and $env:CI -and (Get-Command Install-WindowsFeature -ErrorAction SilentlyContinue)) {
    Write-Host "Now with the Internet Printing Client, an extra of Windows Server: $((Install-WindowsFeature Internet-Print-Client).ExitCode)"
    $How = Add-OneWay
}
if (-not $How) { throw 'Windows added no printer.' }
"This worked: Add-Printer $How"
$New = Get-Printer | Where-Object { $Before -notcontains $_.Name } | Select-Object -First 1
if (-not $New) { throw 'Windows added no printer.' }
"Windows calls it '$($New.Name)' and uses $($New.DriverName)"
try {
    Add-Type -AssemblyName System.Drawing
    $Doc = New-Object Drawing.Printing.PrintDocument
    $Set = $Doc.PrinterSettings
    $Set.PrinterName = $New.Name
    "two-sided: $($Set.CanDuplex), color: $($Set.SupportsColor), copies up to $($Set.MaximumCopies), $($Set.PaperSizes.Count) paper sizes"
    $Set.Copies = 2
    $Set.Duplex = 'Vertical'
    $Doc.DefaultPageSettings.Color = $true
    $Doc.DocumentName = 'From Windows'
    $Doc.PrintController = New-Object Drawing.Printing.StandardPrintController
    $script:Page = 0
    $Doc.add_PrintPage({
        param($From, $To)
        $Area = $To.PageBounds
        if ($script:Page++ -eq 0) {
            $To.Graphics.FillRectangle((New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(220, 0, 0))), $Area.Width / 8, $Area.Height / 8, $Area.Width / 4, $Area.Height / 4)
        }
        else {
            $To.Graphics.FillRectangle((New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(0, 0, 220))), $Area.Width * 5 / 8, $Area.Height * 5 / 8, $Area.Width / 4, $Area.Height / 4)
        }
        $To.HasMorePages = $script:Page -lt 2
    })
    $Doc.Print()
    foreach ($Second in 1..180) {
        if (Get-ChildItem $env:CHECK_FOLDER -ErrorAction SilentlyContinue) { break }
        Start-Sleep 1
    }
    Get-PrintJob -PrinterName $New.Name | ForEach-Object { "still in Windows' queue: $($_.DocumentName), $($_.JobStatus)" }
}
finally {
    Remove-Printer -Name $New.Name
}
if ($How -ne "-IppURL '$Address'") { throw 'The control page shows another command than the one that worked.' }
"""


def ask(method, path, data=None, seconds=60):
    request = urllib.request.Request(SERVICE + path, None if data is None else json.dumps(data).encode(), {"X-Printglot": "1"}, method=method)
    with urllib.request.urlopen(request, timeout=seconds) as answer:
        return json.load(answer)


def wait_for_service():
    end = time.time() + 120
    while time.time() < end:
        try:
            return ask("GET", "/api/state", seconds=10)
        except OSError:                                      # it has only just been started
            time.sleep(1)
    raise SystemExit("Printglot does not answer at %s." % SERVICE)


def run(*command, **more):
    print("$", " ".join(command), flush=True)
    try:
        return subprocess.run(command, check=True, **more)
    except subprocess.SubprocessError as e:                  # it failed, or took too long
        print(e.stdout or "", flush=True)
        raise


def document(path):
    pages = []
    for color, corner in ((RED, 1), (BLUE, 5)):
        page = Image.new("RGB", (827, 1169), "white")        # A4 at 100 dots per inch
        page.paste(color, (103 * corner, 146 * corner, 103 * corner + 206, 146 * corner + 292))
        pages.append(page)
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=100)


def from_windows(address, folder, out):
    script = os.path.join(folder, "print.ps1")
    with open(script, "w", encoding="ascii") as f:
        f.write(FROM_WINDOWS)
    run("powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script,
        env=dict(os.environ, CHECK_ADDRESS=re.sub("^ipp", "http", address), CHECK_NAME=NAME, CHECK_FOLDER=out))


def from_cups(address, pid, folder):
    run("sudo", "lpadmin", "-p", pid, "-E", "-v", address, "-m", "everywhere")
    try:
        run("lpoptions", "-p", pid, "-l")
        paper = os.path.join(folder, "two pages.pdf")
        document(paper)
        run("lp", "-d", pid, "-n", "2", "-o", "sides=two-sided-long-edge", "-o", "media=A4", "-o", "print-color-mode=color", paper)
        for _ in range(180):
            if not subprocess.run(["lpstat", "-o", pid], capture_output=True, text=True).stdout.strip():
                break
            time.sleep(1)
        else:
            run("lpstat", "-l", "-p", pid)
    finally:
        run("sudo", "lpadmin", "-x", pid)


def from_ios(address, folder):
    """iOS has no driver to install and no command to print with, so a small app does it."""
    def xcrun(*command, **more):
        return run("xcrun", *command, stdout=subprocess.PIPE, text=True, **more).stdout.strip()
    app = os.path.join(folder, "PrintCheck.app")
    os.mkdir(app)
    document(os.path.join(app, "document.pdf"))
    with open(os.path.join(app, "Info.plist"), "wb") as f:
        plistlib.dump({"CFBundleIdentifier": "io.github.printglot.check", "CFBundleName": "PrintCheck", "CFBundleExecutable": "PrintCheck",
                       "CFBundlePackageType": "APPL", "CFBundleVersion": "1", "CFBundleShortVersionString": "1", "MinimumOSVersion": "17.0",
                       "LSRequiresIPhoneOS": True, "UIDeviceFamily": [1], "UILaunchScreen": {}, "NSLocalNetworkUsageDescription": "To print",
                       "UIApplicationSceneManifest": {"UIApplicationSupportsMultipleScenes": False, "UISceneConfigurations": {}}}, f)
    source = os.path.join(os.path.dirname(os.path.abspath(__file__)), "print_from_ios.swift")
    xcrun("--sdk", "iphonesimulator", "swiftc", "-swift-version", "5", "-parse-as-library", "-target",
          platform.machine() + "-apple-ios17.0-simulator", "-sdk", xcrun("--sdk", "iphonesimulator", "--show-sdk-path"),
          "-o", os.path.join(app, "PrintCheck"), source)
    run("codesign", "--force", "--sign", "-", app)
    known = json.loads(xcrun("simctl", "list", "-j", "devices", "available"))["devices"]
    phones = [(runtime, d["name"], d["udid"]) for runtime in known if ".iOS-" in runtime for d in known[runtime] if "iPhone" in d["name"]]
    if not phones:
        raise SystemExit("There is no iPhone simulator here.")
    runtime, name, phone = max(phones, key=lambda p: [int(n) for n in p[0].split("iOS-")[1].split("-")])
    print("%s with %s" % (name, runtime.split(".")[-1]))
    xcrun("simctl", "bootstatus", phone, "-b", timeout=900)
    try:
        xcrun("simctl", "install", phone, app)
        print(xcrun("simctl", "launch", "--console-pty", phone, "io.github.printglot.check", timeout=600,
                    env=dict(os.environ, SIMCTL_CHILD_CHECK_ADDRESS=address)))
    finally:
        xcrun("simctl", "shutdown", phone)


def from_android(address, folder):
    """The print service that is part of Android sends the job.  Its buttons are pressed from here."""
    def adb(*command):
        return run("adb", *command, stdout=subprocess.PIPE, text=True, timeout=300).stdout

    def press(what, seconds=120, needed=True, tap=True):
        """Taps on the thing on the screen whose text, description or name fits, as soon as there is one."""
        end, shown = time.time() + seconds, []
        while time.time() < end:
            screen = subprocess.run(["adb", "shell", "rm -f /sdcard/screen.xml; uiautomator dump /sdcard/screen.xml; cat /sdcard/screen.xml"],
                                    capture_output=True, text=True, timeout=120).stdout
            nodes = [dict(re.findall(r'([\w-]+)="([^"]*)"', node)) for node in re.findall(r"<node [^>]*>", screen)]
            for n in nodes:
                n["names"] = [html.unescape(n.get(k, "")) for k in ("text", "content-desc", "resource-id")]
                if n.get("enabled") == "true" and any(re.search(what, name) for name in n["names"]):
                    left, top, right, bottom = map(int, re.findall(r"\d+", n["bounds"]))
                    if tap:
                        adb("shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2))
                    return
            shown = [name for n in nodes for name in n["names"][:2] if name] or shown
            time.sleep(1)
        if needed:
            with open("android.png", "wb") as f:
                subprocess.run(["adb", "exec-out", "screencap", "-p"], stdout=f, timeout=60)
            raise SystemExit("Android does not show '%s' but %s (see android.png)" % (what, shown))

    paper = os.path.join(folder, "check.pdf")
    document(paper)
    adb("shell", "settings", "put", "global", "hide_error_dialogs", "1")     # "... isn't responding", on a slow computer
    adb("push", paper, "/sdcard/Download/check.pdf")
    adb("shell", "content call --uri content://media --method scan_file --arg /sdcard/Download/check.pdf")
    row = adb("shell", "content query --uri content://media/external/file --projection _id --where \"_display_name='check.pdf'\"")
    print("Android", adb("shell", "getprop", "ro.build.version.release").strip(), row.strip())
    shared = "content://media/external/file/" + re.search(r"_id=(\d+)", row).group(1)
    # Android looks for printers with Bonjour.  That does not get through to an emulator, so it is told the address, in
    # which 10.0.2.2 is the computer that the emulator runs on.  Only the settings may open that screen, or root.
    adb("shell", "su", "0", "am", "start", "-W", "-n", "com.android.bips/.ui.AddPrintersActivity")
    press("^Add printer by IP")
    press("/hostname$", tap=False)
    adb("shell", "input", "text", re.sub(r"^\w+://[^:/]+", "10.0.2.2", address))
    press("^(?i:add)$")
    time.sleep(10)
    # The document is shared with the print service as any app shares one.
    adb("shell", "am", "start", "-W", "-a", "android.intent.action.SEND", "-d", shared, "-t", "application/pdf",
        "--eu", "android.intent.extra.STREAM", shared, "--grant-read-uri-permission", "-n", "com.android.bips/.PdfPrintActivity")
    press("/destination_spinner$")
    press("^All printers")
    press("^" + NAME)
    press("/expand_collapse_handle$")
    press("/duplex_spinner$")
    press("^Long edge")
    press("/print_button$")
    press("^OK$", 30, needed=False)                          # yes, use this print service, if it asks


def look(path):
    """The pages that came out: 1 for the first of the document, 2 for the second, and the reason for any other."""
    seen = []
    f = RasterFile(path)
    for page in f.pages():
        quarters = np.asarray(page.image.convert("RGB").resize((2, 2), Image.BOX)).reshape(4, 3).astype(int)
        inked = [i for i in range(4) if quarters[i].min() < 225]
        r, g, b = quarters[inked[0]] if inked else (255, 255, 255)
        seen.append(1 if inked == [0] and r > b + 30 and r > g + 30 else 2 if inked == [3] and b > r + 30 and b > g + 30 else quarters.tolist())
    f.close()
    return seen


def main(phone=None):
    state = wait_for_service()
    print("Printglot %s, shared: %s, announced: %s" % (state["version"], state["shared"], state["bonjour"]))
    folder, began = tempfile.mkdtemp(), time.time()
    out = os.path.join(folder, "printed")
    printer = ask("POST", "/api/printers", {"uri": Path(out).as_uri() + "/", "name": NAME, "language": "pwg", "duplex": True, "color": True})
    pid, address = printer["id"], printer["address"]
    try:
        if phone:
            phone(address, folder)
        elif os.name == "nt":
            from_windows(address, folder, out)
        else:
            from_cups(address, pid, folder)
        for _ in range(180):
            jobs = [j for j in ask("GET", "/api/state")["jobs"] if j["printer"] == pid and j["created"] >= began]
            if jobs and all(j["state"] in ("done", "failed", "canceled") for j in jobs):
                break
            time.sleep(1)
        for j in jobs:
            print("'%s' came as %s, %d copies, %d pages: %s %s" % (j["title"], j["format"], j["copies"], j["pages"], j["state"], j["message"]))
        files = sorted(Path(out).iterdir(), key=os.path.getmtime) if os.path.isdir(out) else []
        pages = [n for f in files for n in look(str(f))]
        two_sided = [struct.unpack_from(">I", f.read_bytes(), 4 + 272)[0] == 1 for f in files]
        print("%d files with the pages %s, two-sided: %s" % (len(files), pages, two_sided))
        if pages != ([1, 2] if phone else [1, 2, 1, 2]) or not all(two_sided):
            raise SystemExit("That is not what was printed.")
        print("Right: %s of two pages, on both sides, in color and the right way up." % ("one copy" if phone else "two copies"))
    except BaseException:
        print("What Printglot noted:", *ask("GET", "/api/log")["lines"], sep="\n    ", flush=True)
        raise
    finally:
        ask("DELETE", "/api/printers/" + pid)


if __name__ == "__main__":
    main({"--ios": from_ios, "--android": from_android}[sys.argv[1]] if sys.argv[1:] else None)
