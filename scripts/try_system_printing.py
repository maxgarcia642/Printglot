"""Prints through this computer's own print system, as any program does, and looks at what comes out.

    python scripts/try_system_printing.py

Printglot has to be running.  This gives it a printer that saves files, has Windows, macOS or CUPS set up a queue for
that printer with the command from the control page, and prints two copies on both sides.  The files must then hold the
right pages in the right order.  Whatever was added is removed again.  It is made for the automatic checks: on macOS
and Linux it uses sudo.
"""
import json
import os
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
Add-Printer -IppURL $env:CHECK_ADDRESS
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
"""


def ask(method, path, data=None):
    request = urllib.request.Request(SERVICE + path, None if data is None else json.dumps(data).encode(), {"X-Printglot": "1"}, method=method)
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.load(answer)


def wait_for_service():
    for _ in range(60):
        try:
            return ask("GET", "/api/state")
        except OSError:                                      # it has only just been started
            time.sleep(1)
    raise SystemExit("Printglot does not answer at %s." % SERVICE)


def run(*command, **more):
    print("$", " ".join(command), flush=True)
    return subprocess.run(command, check=True, **more)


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
        env=dict(os.environ, CHECK_ADDRESS=address, CHECK_FOLDER=out))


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


def main():
    state = wait_for_service()
    print("Printglot %s, shared: %s, announced: %s" % (state["version"], state["shared"], state["bonjour"]))
    folder, began = tempfile.mkdtemp(), time.time()
    out = os.path.join(folder, "printed")
    printer = ask("POST", "/api/printers", {"uri": Path(out).as_uri() + "/", "name": NAME, "language": "pwg", "duplex": True, "color": True})
    pid, address = printer["id"], printer["address"]
    try:
        if os.name == "nt":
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
        if pages != [1, 2, 1, 2] or not all(two_sided):
            raise SystemExit("That is not what was printed.")
        print("Right: two copies of two pages, on both sides, in color and the right way up.")
    finally:
        ask("DELETE", "/api/printers/" + pid)


if __name__ == "__main__":
    main()
