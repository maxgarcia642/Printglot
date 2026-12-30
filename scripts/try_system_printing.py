"""Prints through this computer's own print system, as any program does, and looks at what comes out.

    python scripts/try_system_printing.py              through a print queue of Windows, macOS or CUPS
    python scripts/try_system_printing.py --ios        from an app in Apple's iPhone simulator, on a Mac with Xcode;
                                                       CHECK_IOS=18 takes that version instead of the newest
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

SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path.insert(0, SOURCE)
from printglot.ipp import codec  # noqa: E402
from printglot.ipp.client import GET_JOB, IppClient  # noqa: E402
from printglot.page import ONE_SIDED  # noqa: E402
from printglot.rasterfmt import RasterFile  # noqa: E402

SERVICE = "http://localhost:8631"
NAME = "System check"
BEGAN = time.time()
RED, BLUE = (220, 0, 0), (0, 0, 220)
A4 = (827, 1169)                                             # at 100 dots per inch

# Two pages: a red mark at the top left of the first, a blue one at the bottom right of the second.
FROM_WINDOWS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Before = @(Get-Printer | ForEach-Object Name)
try { Add-Printer -IppURL $env:CHECK_ADDRESS }       # Windows Server 2025 adds the printer, and then complains all the same
catch { "Windows complains: $($_.Exception.Message) $($_.FullyQualifiedErrorId)" }
foreach ($Second in 1..30) {
    $New = Get-Printer | Where-Object { $Before -notcontains $_.Name } | Select-Object -First 1
    if ($New) { break }
    Start-Sleep 1
}
if (-not $New) { 'Windows added no printer.'; exit 1 }
"Windows calls it '$($New.Name)' and uses $($New.DriverName) through $($New.PortName): $($New.PrinterStatus)"
$Came = $false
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
        $Came = [bool](Get-ChildItem $env:CHECK_FOLDER -ErrorAction SilentlyContinue)
        $Waiting = @(Get-PrintJob -PrinterName $New.Name -ErrorAction SilentlyContinue)
        if ($Came -and -not $Waiting) { break }
        Start-Sleep 1
    }
    $Waiting | ForEach-Object { "still in Windows' queue: $($_.DocumentName), $($_.JobStatus)" }
    "Something came out of it: $Came"
}
catch { "It does not print: $($_.Exception.Message)" }
finally {
    Remove-Printer -Name $New.Name
    foreach ($Second in 1..20) {
        if (-not (Get-PrinterPort -Name $New.PortName -ErrorAction SilentlyContinue)) { break }
        try { Remove-PrinterPort -Name $New.PortName } catch { Start-Sleep 1 }
    }
}
if (-not $Came) { exit 1 }
"""

# What Windows wrote down about it.
ABOUT_WINDOWS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'
Get-Service Spooler, DsmSvc, DeviceAssociationService, DeviceInstall, *Print* | Sort-Object Name -Unique | Format-Table Name, Status, StartType | Out-String -Width 200
Get-PrinterDriver | Format-Table Name, MajorVersion, InfPath | Out-String -Width 200
Get-PnpDevice -Class Printer, PrintQueue, SoftwareDevice | Format-Table Status, Problem, FriendlyName, InstanceId | Out-String -Width 200
foreach ($Log in 'PrintService/Operational', 'PrintService/Admin', 'DeviceSetupManager/Admin') {
    "---- $Log"
    Get-WinEvent -LogName "Microsoft-Windows-$Log" -MaxEvents 100 | Sort-Object TimeCreated | ForEach-Object {
        "$($_.TimeCreated.ToString('HH:mm:ss.fff')) $($_.Id) $($_.LevelDisplayName): $($_.Message -replace '\s+', ' ')" }
}
'---- setupapi.dev.log'
Get-Content "$env:windir\INF\setupapi.dev.log" -Tail 150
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


def jobs_of(address, seconds=180):
    """The jobs that came to this printer since the check began, once all of them have ended or the time is up."""
    end, jobs = time.time() + seconds, []
    while time.time() < end:
        jobs = [j for j in ask("GET", "/api/state")["jobs"] if j["printer"] == address.rsplit("/", 1)[1] and j["created"] >= BEGAN]
        if jobs and all(j["state"] in ("done", "failed", "canceled") for j in jobs):
            break
        time.sleep(1)
    return jobs


def sides_asked(printer, job):
    """On how many sides the sender wants this job, in IPP's words."""
    client = IppClient(SERVICE.replace("http:", "ipp:") + "/ipp/print/" + printer)
    return client.call(client.message(GET_JOB, codec.integer("job-id", job))).group(codec.JOB).get("sides")


def document(path, size=A4):
    pages, (across, down) = [], (size[0] // 8, size[1] // 8)
    for color, corner in ((RED, 1), (BLUE, 5)):
        page = Image.new("RGB", size, "white")
        page.paste(color, (across * corner, down * corner, across * (corner + 2), down * (corner + 2)))
        pages.append(page)
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=100)


def from_windows(address, folder, out):
    def powershell(text):
        script = os.path.join(folder, "check.ps1")
        with open(script, "w", encoding="ascii") as f:
            f.write(text)
        return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script],
                              env=dict(os.environ, CHECK_ADDRESS=shown, CHECK_FOLDER=out), timeout=1200).returncode == 0

    shown = re.sub("^ipp", "http", address)                  # as on the control page
    print("---- Add-Printer -IppURL '%s'" % shown, flush=True)
    automatic = "CI" in os.environ                           # then this computer is thrown away, and may be changed
    if automatic:
        powershell("wevtutil sl Microsoft-Windows-PrintService/Operational /e:true")
    if not powershell(FROM_WINDOWS):
        if automatic:
            powershell(ABOUT_WINDOWS)
        raise SystemExit("Windows does not print with the command that the control page shows.")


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


def xcrun(*command, **more):
    return run("xcrun", *command, stdout=subprocess.PIPE, text=True, **more).stdout.strip()


def ios_app(folder):
    """iOS has no driver to install and no command to print with, so a small app does it."""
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
    return app


def iphone():
    """Starts an iPhone simulator."""
    known = json.loads(xcrun("simctl", "list", "-j", "devices", "available"))["devices"]
    phones = [(runtime, d["name"], d["udid"]) for runtime in known if ".iOS-" + os.environ.get("CHECK_IOS", "") in runtime
              for d in known[runtime] if "iPhone" in d["name"]]
    if not phones:
        raise SystemExit("There is no such iPhone simulator here, only %s." % ", ".join(known))
    runtime, name, phone = max(phones, key=lambda p: [int(n) for n in p[0].split("iOS-")[1].split("-")])
    print("%s with %s" % (name, runtime.split(".")[-1]))
    xcrun("simctl", "bootstatus", phone, "-b", timeout=900)
    began, idle = time.time(), 0.0                       # a phone that starts for the first time is busy with itself for minutes
    while idle < 50 and time.time() - began < 600:
        load = subprocess.run(["top", "-l", "2", "-n", "0", "-s", "5"], stdout=subprocess.PIPE, text=True, check=True).stdout
        idle = float(re.findall(r"([\d.]+)% idle", load)[-1])
    print("After %d seconds this Mac is %d%% idle." % (time.time() - began, idle), flush=True)
    return phone


def print_from_ios(phone, app, address):
    """What the app says about it."""
    xcrun("simctl", "install", phone, app)
    said = subprocess.run(["xcrun", "simctl", "launch", "--console-pty", phone, "io.github.printglot.check"], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, timeout=900, env=dict(os.environ, SIMCTL_CHILD_CHECK_ADDRESS=address)).stdout
    print(said, flush=True)
    return said


def from_ios(address, folder):
    app, phone = ios_app(folder), iphone()
    try:
        if "iOS has printed: true" not in print_from_ios(phone, app, address) or not jobs_of(address, 600):      # it comes after the app has ended
            about_ios(phone)
            raise SystemExit("iOS did not print.")
    finally:
        xcrun("simctl", "shutdown", phone)


# What the phone's log says about printing.
IOS_LOG = ('subsystem == "com.apple.printing" OR (process CONTAINS[c] "print" AND process != "PrintCheck")'
           ' OR (process == "PrintCheck" AND (messageType == error OR messageType == fault))'
           ' OR (process IN {"SpringBoard", "runningboardd"} AND eventMessage CONTAINS "io.github.printglot.check" AND eventMessage CONTAINS[c] "terminat")')


def about_ios(phone):
    """Why the app ended, and what Apple's print service noted.  Also makes ios.png, a picture of the phone's screen."""
    subprocess.run(["xcrun", "simctl", "io", phone, "screenshot", "ios.png"], capture_output=True)
    time.sleep(20)                                           # a report about a crash takes macOS a moment
    for report in Path.home().glob("Library/Logs/DiagnosticReports/PrintCheck*.ips"):
        text = report.read_text("utf-8", "replace")
        print("----", report.name)
        try:
            about = json.loads(text.partition("\n")[2])
            print(json.dumps({k: about.get(k) for k in ("exception", "termination", "asi")}))
            for frame in about.get("lastExceptionBacktrace") or about["threads"][about.get("faultingThread", 0)]["frames"]:
                print("   ", about["usedImages"][frame["imageIndex"]].get("name"), frame.get("symbol"))
        except (ValueError, LookupError, TypeError, AttributeError):         # another kind of report
            print(text[:5000])
    print("---- the phone's log")
    lines = subprocess.run(["xcrun", "simctl", "spawn", phone, "log", "show", "--last", "5m", "--info", "--debug", "--style", "compact",
                            "--predicate", IOS_LOG], capture_output=True, text=True, errors="replace").stdout.splitlines()
    print(*[line[:400] for line in lines[-250:]], sep="\n", flush=True)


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
            nodes = [dict(re.findall(r' ([\w-]+)="([^"]*)"', node)) for node in re.findall(r"<node [^>]*>", screen)]
            for n in nodes:
                n["names"] = [html.unescape(n.get(k, "")) for k in ("text", "content-desc", "resource-id")]
            hung = any("isn't responding" in name for n in nodes for name in n["names"])     # some app, in front of everything
            for n in nodes:
                if n.get("enabled") == "true" and any(re.search("^Wait$" if hung else what, name) for name in n["names"]):
                    left, top, right, bottom = map(int, re.findall(r"\d+", n["bounds"]))
                    if tap or hung:
                        adb("shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2))
                    if not hung:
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
    adb("shell", "until touch /sdcard/Download/check.pdf; do sleep 1; done")     # the storage comes a little later than the phone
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
    print("Printglot %s on %s %s, shared: %s, announced: %s" % (state["version"], platform.platform(), platform.machine(), state["shared"], state["bonjour"]))
    folder = tempfile.mkdtemp()
    out = os.path.join(folder, "printed")
    printer = ask("POST", "/api/printers", {"uri": Path(out).as_uri() + "/", "name": NAME, "language": "pwg", "duplex": True, "color": True,
                                            "media": "letter", "media_ready": ["a4", "4x6"]})
    pid, address = printer["id"], printer["address"]
    try:
        if phone:
            phone(address, folder)
        elif os.name == "nt":
            from_windows(address, folder, out)
        else:
            from_cups(address, pid, folder)
        asked = set()
        for j in jobs_of(address):
            sides = sides_asked(pid, j["id"])
            asked.add(sides)
            print("'%s' came as %s, %d copies, %d pages, %s: %s %s" % (
                j["title"], j["format"], j["copies"], j["pages"], sides, j["state"], j["message"]))
        files = sorted(Path(out).iterdir(), key=os.path.getmtime) if os.path.isdir(out) else []
        pages = [n for f in files for n in look(str(f))]
        two_sided = [struct.unpack_from(">I", f.read_bytes(), 4 + 272)[0] == 1 for f in files]
        print("%d files with the pages %s, two-sided: %s" % (len(files), pages, two_sided))
        both = phone is not from_ios or asked != {ONE_SIDED}     # iOS 18 wants both sides and iOS 26 one, whatever the app says
        if pages != ([1, 2] if phone else [1, 2, 1, 2]) or any(t != both for t in two_sided):
            raise SystemExit("That is not what was printed.")
        print("Right: %s of two pages, on %s, in color and the right way up." % (
            "one copy" if phone else "two copies", "both sides" if both else "one side"))
    except BaseException:
        print("What Printglot noted:", *ask("GET", "/api/log")["lines"], sep="\n    ", flush=True)
        raise
    finally:
        ask("DELETE", "/api/printers/" + pid)


if __name__ == "__main__":
    main({"--ios": from_ios, "--android": from_android}[sys.argv[1]] if sys.argv[1:] else None)
