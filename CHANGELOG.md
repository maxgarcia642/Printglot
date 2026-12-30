# Changelog

What changed in each version, newest first. The layout follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the numbers follow [Semantic Versioning](https://semver.org/). Before 1.0, any version may change how things work.

## [0.5.0] - 2026-12-29

Many cheap lasers print without a borrowed driver, any phone prints from its browser, and waiting jobs outlive a restart. Printglot
also comes as a download that needs no Python. Still checked against software only: nothing has been printed on a physical printer.

### Added

- The private languages of host-based lasers: ZjStream, XQX, QPDL, HBPL 2, LAVAFLOW, HIPERC, OAKT and SLX. Small lasers by HP,
  Samsung, Konica Minolta, Oki, Dell, Epson, Kyocera, Lexmark and Xerox that needed a driver on Linux or a Mac now print from every
  system. Their compression, JBIG, is written from the standard.
- HP LaserJets that forget their firmware when they are switched off get it from the file you name, before the first job. See
  [docs/printers.md](docs/printers.md).
- A page that prints from any phone's browser, with nothing to install. The control page shows a QR code that opens it, and prints a
  sign with that code. A phone can do no more there than it could over AirPrint. `printglot setting no_print_page yes` switches it off.
- Downloads that bring their own Python, for Windows, macOS and Linux. `scripts/build_standalone.py` makes them, with the licenses of
  everything inside. On Windows, `install.cmd` installs with a double-click.
- `scripts/try_system_printing.py` adds a printer to Windows, macOS or CUPS with the command that the control page shows, prints
  through it and compares the pages. It does the same from Apple's iPhone simulator and from an Android emulator. The checks on GitHub
  run all of these and both installers.

### Changed

- Jobs that wait outlive a restart, a crash and an update. Each lies on the disk with a record of what was asked for. One that may
  already have reached the printer is reported and never sent twice. After three days a waiting job is given up.
- USB on a Mac no longer needs Homebrew. The part called `libusb-package` brings what was missing. On Macs with Apple processors,
  Python from python.org did not find Homebrew's copy at all.
- Of the 6,023 models in the OpenPrinting database, 5,582 now take a language Printglot writes. It was 5,494.
- The log says what a phone or computer asked for, such as `Print-Job`, and why it was refused.
- Printers say what they are good for: documents, envelopes, photos, labels. All but label and receipt printers and plotters said
  "documents" only, and an app for photos may leave such a printer out.
- An iPhone can choose any paper that is loaded. It offers only what a printer says it has, and Printglot always named one size. Now
  it also names what the printer reported when it was added, and what you tick in its settings (`printglot set office --loaded 4x6`).
- A phone or computer that has announced a job has four minutes to send the document, no longer two. A busy phone may need them.
- While a printer is out of paper, or stands still for another reason, the phone or computer that sent the job is told so in IPP's own
  terms, such as `media-empty-error`. Until now it only got the sentence that the control page shows.

### Fixed

- Printers that fetch their jobs (Star CloudPRNT, Epson Server Direct Print) never got any from the running service.
- When a printer went away after some of several copies, all of them were printed again.
- An IPP printer that was busy, or cannot take a job of unknown length, was reported as a lost connection when the job was large.
  Printglot now asks before it sends, listens while it sends, and waits or sends the length. A job for a printer that was out of
  paper for ten minutes was lost. Now it waits, and the message says what the printer says is wrong with it.
- A printer that stops in the middle of a job is now reported on every connection. On USB, LPT and COM ports of Windows nothing was
  said at all, and nothing about a serial printer that stopped during the last bytes. Such a job could not be canceled either, and
  with Python 3.9 on a Mac everything else in that process stood still too.
- A mail server that hung up while it took a message could get the same message twice.
- A file from the watched folder that took more than an hour was filed as failed, while it was still waiting to print.
- What was left of a refused upload was taken for the sender's next request.
- A printer that saves to a folder told other devices which folder.
- On a Mac whose network could not look up the Mac's own name, the control page and every print job waited, for up to a minute and a
  half each. Printglot asks the system for its addresses now, and no longer the network.
- On Linux and a Mac with a VPN, the control page could show the VPN's address, which a phone at home cannot reach.
- The command for adding a printer to Windows names an `http://` address now, no longer `ipp://`.
- The borrowed-driver route could choose a driver whose programs are not installed, though another one would have worked. When a
  borrowed driver fails, the message now says why.
- Since macOS 15, a Mac asks before a program may use the local network. The installer, `printglot doctor` and the message about a
  printer that does not answer now say so. While the Mac says no, the control page and `printglot discover` say that too, and once it
  is allowed, phones find the printers within seconds.
- 39 of Brother's small lasers were said to take PCL 6, though they name only Brother's own format. Printglot now borrows brlaser
  for them, or sends PCL 5 where people report that it prints.
- With Python 3.13 on Windows, a folder without a drive letter, such as `file:///prints/`, was refused.
- On Windows, a job that Netatalk, OpenCBM or another helper refused ended in a fault inside instead of the reason they gave.
- With Git for Windows, a copy of the source had other line ends, which spoiled the recorded printer data in the tests.
- The control page did not say that the command for adding a printer to Windows needs PowerShell to run as administrator.

## [0.4.0] - 2026-12-23

A review of the whole service: what it does with two requests at once, with careless or hostile senders, with printers that answer
nonsense, with settings that do not fit, and when a disk fills up. Every fault below has a test that fails on 0.3.0. Still checked
against software only: nothing has been printed on a physical printer.

### Added

- `printglot setting` shows and changes the service's own settings. They existed before, but only in the file. A running service
  takes a change at once.
- Network printers from before about 2010, which speak IPP 1.1 or 1.0 only. They turned away every job, because it was marked 2.0.
- Tests that send damaged, random and ill-typed input to every reader (`tests/hostile.py`), and odd pages with odd settings to
  every language (`tests/odd_pages.py`). They found most of what is listed here.

### Changed

- Office documents and web pages that arrive over the network are refused. Opening one starts LibreOffice on this computer, and
  any device on the network can send a job. Those from this computer (the control page, the command line, the print folder) are
  opened as before. `printglot setting office_from_network yes` brings the old behavior back.
- Web pages cannot print. A job that names the web page it came from is refused, and programs on this computer must use one of
  the service's real names.
- Every call of the control page now carries its mark, reading included. Before, another web page could make the service search
  the network or try addresses for it.
- LPD serves shared printers only, as IPP does.
- When remote management is switched on, other computers cannot set addresses that write files or open ports on this one.

### Fixed

- Two requests at the same moment could get each other's host name in their answers. A phone could be sent to `localhost` for
  its own job while the control page was open.
- A job that was announced but whose document never came stayed "receiving" for ever, and 500 of them blocked the queue. Such a job
  now ends after two minutes, as the service always told clients it would.
- One job with a setting that could not be written back made every later request for the job list fail.
- Requests the service could not handle (a job number that is no number, for one) closed the connection without an answer. They
  now get a proper error, and the fault is noted in the log.
- Three copies on an IPP printer that cannot count copies printed one. The job is now sent once for each copy.
- LPD: a length below zero made the service read without end, a job with several documents printed only the last, a job the
  sender gave up on was printed anyway, and each of these left files behind.
- The print folder stopped for good when a file vanished while it was looked at, and printed a file again every two seconds, for
  ever, when another program still held it open.
- ZIP containers were looked into without limits, inside the service. One small upload could use up the computer's memory.
- A setting of the wrong kind sent to the service (a number as a location, for one) was saved, and the control page and the
  printer's description failed from then on. Settings are now checked or mended when they are saved and when the file is read.
- With the service and the command line running together, a change to the settings file could be missed or, on Windows, fail to
  save.
- A service that started without any settings never saw settings added later.
- A printer answering nonsense about itself could break adding it. Paper sizes written with hundreds of digits, a cut-off Apple
  Raster file and a few more such inputs ended in a fault instead of a refusal.
- A printer option that should be a number but was not (`head_dots=wide`) made the printer impossible to add from a phone or PC.
- Paper far larger than a label or tape printer takes ended in a fault inside. It now says which printer and paper to check.
- A page range that matched no page "printed" nothing on text printers and reported success.
- Spool files were left behind when a job was refused because the queue was full.
- New documents are refused while less than 200 MB of disk is free, instead of filling the disk.
- One device could hold all of the service's connections. It now gets 24 at most.
- A job called `CON`, `NUL` or `COM1` could not be saved to a folder on Windows.
- `printglot serve --port 99999` ended in a traceback.
- No more warnings from Pillow 11 about a parameter it is retiring.

## [0.3.0] - 2026-12-21

The gaps that a second look found: pocket printers, tickets, more label makers, old printers on systems other than Linux, and
printers that fetch their jobs. Still checked against software only: nothing has been printed on a physical printer.

### Added

- Bluetooth Low Energy (`ble://`), and jobs that wait for the printer's answers. The same works over serial ports and Bluetooth.
- Pocket printers: cat printers in both of their dialects, Niimbot, Phomemo, PeriPage, Paperang and Fujifilm Instax Link.
- Ticket printers in FGL (Boca, Practical Automation).
- Label printers: Toshiba TEC (TPCL), cab (JScript), Intermec (IPL), Dymo LabelManager and LetraTag 200B.
- Apple ImageWriter and C.Itoh 8510 dot matrix printers, and Graphtec's GP-GL, which Silhouette cutters draw with.
- About 200 drivers inside Ghostscript, as a language of its own. 184 models in the OpenPrinting database have one. That covers
  Linux and Macs. On Windows it covers 47 of them, because the usual Ghostscript for Windows has fewer drivers. The model name is enough to
  pick the driver.
- Printers that fetch their jobs: Star CloudPRNT and Epson Server Direct Print (`pickup://`).
- AppleTalk (`appletalk://`, through Netatalk), and printers on Commodore's own bus (`cbm://`, through OpenCBM and a USB adapter), with
  the language of the MPS-801 and MPS-803.
- Canon's own network protocol for older PIXMAs (`bjnp://`), FTP, e-mail to printers with an address, and Bluetooth object push.
- The guide grew from 221 to 369 brands. For 62 of them it says why nothing here can print to them.
- `discover` also looks for pocket printers, Canon's protocol, and USB printers that Linux's ipp-usb service has taken over.

### Changed

- Toshiba TEC and cab printers are now addressed in their first language, not in ZPL. Choose `zpl` if yours is set to it.
- Labels and tape that are designed lying on their side are turned by themselves, on tape printers too.

### Fixed

- 40 wrong answers in the guide. It is now right for 5,937 of the 5,978 models that the database has an answer for.

## [0.2.0] - 2026-12-21

Every brand, not only the ones the first version happened to cover well. Still checked against software only: nothing has
been printed on a physical printer.

### Added

- ESC/P-R, the language of most Epson inkjets since about 2005. Version 0.1.0 recognized 464 of them in the OpenPrinting
  database and then named a language it did not have. The output matches Epson's own Linux driver, dot for dot.
- Datamax DPL label printers.
- A guide to 221 brands: `printglot find "BRAND MODEL"` says which language a printer speaks, or whose driver it needs. The
  control page has the same thing under "Add a printer". [docs/brands.md](docs/brands.md) says how often it is right.
- `--model` for printers that cannot say what they are.
- An installed driver made for exactly your model is now borrowed without asking for its name.

### Fixed

- HP inkjets over USB: two-sided pages used another command than HP's own driver, and the back was not turned around, so it
  could come out upside down.
- HP inkjets over USB: several copies of a two-sided document put the same page on both sides of a sheet.
- HP inkjets over USB: gray jobs were mixed from color ink instead of black, and only the OfficeJet 5740 had its own settings. All 349 models in HP's
  list that use this language now have theirs, and their output matches HP's own Linux driver.
- Some HP inkjets on a cable were sent a format meant for printing over a network.
- Dell and Xerox lasers that say "DPL" mean a private format of their own, not Datamax's.

## [0.1.0] - 2026-12-21

The first version. It has been checked against software only. Nobody has yet tried it with a physical printer, with
Windows 10 or 11 adding the virtual printer, with an iPhone, iPad, Mac or Android device, or over USB or Bluetooth.

### Added

- A virtual printer for each printer you add. Computers and phones find it by itself and print to it over IPP.
- 31 printer languages and 11 kinds of connection. [docs/coverage.md](docs/coverage.md) lists them and what checked each.
- A control page, a command line, and `printglot doctor` for finding out what is wrong.
- Port 9100, LPD and print folders for programs and machines that do not speak IPP.
- Installers for Windows, macOS and Linux that need no administrator rights.
- A test suite that writes down what it proved, and a [test sheet](docs/test-sheet.md) for physical printers.
