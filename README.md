# Printglot

Printglot is one print service that stands in for the driver of every printer you own. It appears on your
network as a modern driverless printer, takes whatever a phone or computer sends, draws the pages, and rewrites
them in the language your real printer understands. Then it delivers them over whatever connection that printer has.

It is meant for every brand, not one maker's printers. It covers 59 printer languages, from teletypes and daisy wheels
to AirPrint inkjets, cheap host-based lasers, receipt, ticket and label printers, plotters and the tiny Bluetooth printers
made for phones, over 19 kinds of connection.

**Status: version 0.5, alpha. Nothing has been printed on a physical printer yet.** Every language was checked
against software: other people's interpreters where they exist, and otherwise decoders written from the published
formats, most of them proven on something that somebody else made. [docs/coverage.md](docs/coverage.md) says
which is which, line by line.

## Does it work with my printer?

Ask before you connect anything. `find` knows 369 brands and answers from the name alone:

```sh
printglot find "Epson ET-2850"
printglot find "HP LaserJet 1020"
```

Of the 6,023 printers from 63 brands in the public [OpenPrinting database](https://github.com/OpenPrinting/foomatic-db):

| | Printers |
|---|---:|
| Printglot writes a language they take | 5,582 (93%) |
| Their format is private, so Printglot runs a driver somebody else wrote | 396 (7%) |
| Neither | 45 (under 1%) |

The borrowed drivers need Linux or a Mac, with one exception. Ghostscript, a free program, has its own drivers for 183 of the
printers in the last two rows, and the drivers for 47 of those are in its usual Windows version too.

[docs/brands.md](docs/brands.md) has the count for each brand, and how often the answer from the name is right.

## Install

No administrator rights are needed. With [Python](https://www.python.org/downloads/) 3.9 or newer on the computer, run one
command from this folder. Nothing else is installed on your system.

**Windows** (in PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

**macOS and Linux:**

```sh
sh scripts/install.sh
```

Both start the service now and at every login, and open the way for other devices on your network. To keep it to
this computer, add `-ThisComputerOnly` on Windows or `--local` elsewhere. To upgrade, run the same command from the new
folder: your printers stay in the list. To remove Printglot, run it with `-Uninstall` or `--uninstall`. To try it
without installing anything permanently, run `pip install .` and then `printglot serve`.

Since macOS 15, a Mac asks whether Printglot, or Python, may find devices on your local network. Allow it. Otherwise it reaches
no network printers, and phones do not find yours. The switch is under System Settings, Privacy & Security, Local Network.

**Without Python.** The [checks](https://github.com/maxgarcia642/Printglot/actions/workflows/ci.yml) also make downloads that bring
their own Python: for Windows on PCs and on ARM laptops, for Macs with Apple or Intel processors, and for Linux on PCs and on ARM
computers such as the Raspberry Pi. Open the newest run and look under Artifacts. GitHub wants you to be signed in for that. Unpack
the file, then double-click `install.cmd` on Windows, or run `sh scripts/install.sh` in the new folder on the others. They need
Windows 10, macOS 14, or a Linux from 2024 (Ubuntu 24.04, Debian 13) or later. The downloads are not signed, so Windows asks whether
you trust them.

## Print your first page

1. Open <http://localhost:8631>.
2. Choose **Add a printer**. Printglot looks on USB, on your network, and in your computer's own list of printers.
3. Pick yours, then print a test page.
4. Under **Print from your apps and other devices**, follow the steps for Windows, Mac, iPhone, Android or Linux.

The same from a command line:

```sh
printglot discover
printglot add "Office" ipp://192.168.1.20/ipp/print
printglot test office
printglot print report.pdf --printer office --sides 2 --copies 3
```

### From a phone

The phone has to be on the same network as the computer that runs Printglot.

- **iPhone and iPad:** open a photo or document, tap Share, then Print. Your printers are listed like any AirPrint printer. The
  phone offers only paper that is loaded, and picks the size that fits. So tick what you have loaded in the printer's settings.
- **Android:** choose Print from the app's menu. The print service that is part of Android finds them.
- **Any phone, with nothing to set up:** every printer on the control page has a QR code, and prints it as a sign to hang beside the
  printer. Whoever scans it gets a page that prints photos and documents from the browser, and shows how the job is doing.

### Example: an HP OfficeJet 5740 and a Windows PC

This printer works with Macs and iPhones because it speaks AirPrint, so that is what Printglot speaks to it.

1. Connect the printer to Wi-Fi from its own screen, and install Printglot on the PC.
2. On the control page choose **Add a printer**. It should show up as an OfficeJet 5740 that takes Apple Raster.
3. Print a test page. If that works, the printer side is done: any file can be printed from the control page.
4. To print from Windows apps, open PowerShell as administrator and run the command that the page shows, which looks like this:

```powershell
Add-Printer -IppURL "http://localhost:8631/ipp/print/officejet"
```

If the printer is connected by USB instead, Printglot uses `pcl3gui2`, with the settings HP's own Linux driver
has for this model. The checks try step 4 on Windows 11 after every change, with a printer that only saves its pages. If your
Windows refuses to add the printer all the same, use the control page or a [print folder](docs/printers.md#other-ways-to-send-jobs).

## How it works

```mermaid
flowchart LR
  subgraph In["What sends jobs"]
    A["Phones, tablets, computers<br>(IPP, AirPrint, IPP Everywhere)"]
    B["Print page for phones, control page,<br>command line"]
    C["Old machines<br>(port 9100, LPD, print folder)"]
  end
  subgraph S["Printglot"]
    Q["Queue"] --> R["Draw pages as pixels<br>at the printer's resolution"] --> E["Write the printer's language<br>(59 encoders)"]
  end
  subgraph Out["How it reaches the printer"]
    N["Network: IPP, port 9100, LPD, FTP, Canon BJNP, AppleTalk,<br>Windows share, e-mail, or the printer fetches the job"]
    P["Cable: USB, parallel, serial, Commodore bus"]
    X["Bluetooth, Bluetooth Low Energy,<br>a queue this computer has, or a file"]
  end
  A --> Q
  B --> Q
  C --> Q
  E --> N
  E --> P
  E --> X
```

A few ideas do most of the work:

- **Pixels are the common ground.** Fonts, transparency and color are settled before the printer sees anything, so
  an encoder only has to describe dots. That is why a dot matrix from 1985 can print a PDF made today.
- **The computer side needs no driver.** Current systems already know how to print to a standard IPP printer, and
  Microsoft is moving Windows to that model too, under the name Windows Ready Print.
- **Private formats are learned or borrowed, not guessed.** Many cheap lasers, Canon PIXMAs and Kodak inkjets speak a format
  their maker never published. For many small lasers by HP, Samsung, Konica Minolta, Oki, Xerox and others, open-source
  authors have worked it out, so Printglot writes it on every system. For the rest it runs an existing open-source driver on Linux
  and macOS, and picks an installed one by itself. For some older models a driver inside Ghostscript does the same, on
  Windows too. Otherwise, on Windows, it hands the page to the maker's driver.
- **Some printers want a conversation.** Label makers and pocket printers answer each message before they take the next one,
  so Printglot listens as well as talks, over Bluetooth Low Energy, Bluetooth or a serial port.

Each job runs in a process of its own, so printers work in parallel and a damaged document can only spoil itself. Jobs that
wait outlive a restart or a crash. One that may already have reached the printer is reported, not sent a second time.

## What it cannot do

- **Printers with locked supplies.** The Dymo LabelWriter 550 series checks its labels electronically. Printglot does
  not get around that.
- **Printers with a private format and no driver anywhere.** 45 of the 6,023 models in the OpenPrinting database.
- **Pocket printers nobody has taken apart yet.** The common ones work (cat printers, Niimbot, Phomemo, PeriPage, Paperang,
  Instax Link). HP Sprocket, Canon Ivy, Marklife, Memobird and others still keep their format to their own app.
- **Label languages it does not write yet.** Printronix PGL, Monarch MPCL, Novexx Easy Plug, Valentin CVPL, Cognitive CPL and the
  airlines' AEA. Many of these printers can be switched to ZPL, which it does write.
- **Machines that do not print pages.** 3D printers, locked vinyl cutters, franking machines, production line coders, and medical
  imagers, which only take DICOM.
- **Connections your computer has no port for.** Printers on SCSI, twinax or NetWare need a converter first, and so do LocalTalk's
  round plugs. Printers on the bus of an Atari or Sinclair home computer cannot be reached. Commodore's can, with a USB adapter.
- **Scanning, faxing, ink levels and cleaning.** This is a print driver only.
- **Windows protected print mode.** Microsoft made this optional mode for Mopria certified printers, and
  Printglot is not certified. Leave it off (Settings, Bluetooth & devices, Printers & scanners), or print from the
  control page, which does not depend on it.
- **Certified logos.** It follows the public standards but has no AirPrint, Mopria or IPP Everywhere certificate.

## Safety

- Discovery only makes a list. A printer is used after you choose it, never because it announced itself.
- Nothing a printer says about itself is ever run, and driver files are taken only from this computer.
- Other devices can print, but only this computer can change settings. Web pages can do neither: they cannot send the
  service commands, print through it, or make it look around your network.
- The page that phones print from does no more than any AirPrint device can. It lists the shared printers, and a phone sees
  only the jobs it sent. `printglot setting no_print_page yes` switches it off.
- Documents that wait to print lie in your own user folder, so that a restart does not lose them. They are deleted when they are done.
- Documents from the network are drawn by Printglot itself: PDF, pictures, text, and PostScript where Ghostscript is installed.
  Office documents and web pages need LibreOffice, so they are opened only when they come from this computer.
- A printer that uses encrypted IPP is remembered by its certificate, and Printglot stops if that changes.
- Anyone on your network can print to a shared printer, as with any AirPrint printer. There are no passwords. Use
  `printglot serve` without `--share` where that is not acceptable.
- Everything that reads what other devices send is tested with damaged and hostile input. See [docs/testing.md](docs/testing.md).

## More

- [docs/printers.md](docs/printers.md): how to add each kind of printer, with commands
- [docs/brands.md](docs/brands.md): what works, brand by brand
- [docs/coverage.md](docs/coverage.md): every language and connection, and what checked it
- [docs/testing.md](docs/testing.md): running the tests, and what still needs a real machine
- [docs/test-sheet.md](docs/test-sheet.md): a form for checking a physical printer
- [docs/adding-a-language.md](docs/adding-a-language.md): teaching it a new printer language
- [CHANGELOG.md](CHANGELOG.md): what changed in each version

MIT license. See [LICENSE](LICENSE), and [NOTICE](NOTICE) for credits.
