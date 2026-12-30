# Testing

```sh
pip install ".[test]"
python -m pytest
```

Tests whose tools are missing are skipped, and pytest says which. On an Ubuntu 24.04 that exists only for tests,
`sh tests/bench.sh FOLDER` fetches nearly all of them, and the checks on GitHub run there too. To use everything:

| Tool | What it checks | How to get it |
|---|---|---|
| Ghostscript | PostScript and PDF output | your package manager |
| GhostPCL | PCL 5 and PCL XL output | ghostscript.com; set `GPCL6` to the program |
| CUPS (`ipptool`, `ippeveprinter`, filters) | the virtual printer, IPP to a simulated printer, PCLm, borrowed drivers | your package manager |
| `tests/rasdump.c` | PWG and Apple raster, with CUPS's own library | `cc -o rasdump tests/rasdump.c -lcupsimage -lcups`; set `RASDUMP` |
| PWG self-certification suite | IPP Everywhere, printing real raster samples | set `PWG_SUITE` to a folder with `ipp-everywhere.test` and the sample files |
| CUPS sample drivers (`cups-ppdc`), `printer-driver-ptouch` | our decoders, by reading other people's printer data | your package manager |
| `printer-driver-escpr`, `printer-driver-hpcups`, `printer-driver-gutenprint` | ESC/P-R, PCL 3 GUI and Datamax output, against Epson's, HP's and Gutenprint's own | your package manager |
| `printer-driver-all` | borrowed drivers for 23 models | your package manager |
| the OpenPrinting database | the brand guide | `git clone https://github.com/OpenPrinting/foomatic-db`; set `FOOMATIC_DB` |
| a receipt made by escpos-php | our receipt decoder, by reading somebody else's output | `git clone https://github.com/mike42/escpos-php`; set `ESCPOS_PHP` |
| liblouis (`lou_translate`) | braille | your package manager |
| hp2xx | HP-GL pen plotting | your package manager |
| foo2zjs's programs (`foo2zjs`, `zjsdecode` and the others) | the private formats of host-based lasers: whole jobs compared byte for byte, and pages read back by its decoders | your package manager, or [its source](https://github.com/mikerr/foo2zjs) |
| JBIG-KIT (`jbgtopbm`) | the compression in those formats | your package manager |
| `cups-backend-bjnp` | our stand-in for a Canon network printer, by sending it a job from somebody else's program | your package manager |
| `obexpushd`, `pyftpdlib` | Bluetooth object push and FTP, with somebody else's receiver | your package manager, `pip` |
| net-snmp | SNMP queries | your package manager |
| `avahi-daemon` and CUPS's `ippfind` | whether the search that Linux programs use finds Printglot's printers; Windows and macOS have their own | your package manager |
| Samba | printing to a Windows share | set `SMB_PRINTER` and `SMB_OUTPUT`, see `tests/test_bench.py` |
| a Windows PC where tests may add printers | print queues and drivers of Windows | set `WINDOWS_BENCH=1` and run as administrator |
| Wine with Windows Python | COM and LPT ports, and the Windows code without Windows | set `WINE_PYTHON` and `WINE_PREFIX`, see `tests/test_bench.py` |

## Who checks the checker

Where no program exists that can read a printer language back, `tests/decoders.py` does it. Those decoders were written
from the makers' manuals by the same author as the encoders, so one misreading could sit in both. To catch that,
`tests/test_second_driver.py` prints the same page with drivers that other people wrote (CUPS, Ghostscript,
printer-driver-ptouch) and makes the same decoders read the result. Every dot has to match what those drivers were given.

`tests/test_new_languages.py` does the same for later additions: labels that another program wrote in TSPL, SBPL and JScript, a
receipt from escpos-php, a job that was recorded on its way to a real Niimbot, and Ghostscript's drivers for the ImageWriter and the
C.Itoh 8510. Intermec's and Commodore's manuals explain a small picture byte by byte, so those pictures are tests as well.

For the host-based lasers, foo2zjs's programs printed the same small pages. `tests/fixtures/foo2zjs.json` keeps a checksum of each job,
so every test run compares with them, also where foo2zjs is not installed. `python tests/hostlaser_reference.py DIR` makes that file anew.

For the inkjets, `tests/test_maker_drivers.py` goes one step further. It gives the same dots to the maker's own driver and
to Printglot, and compares the results: every paper size, two-sided jobs, copies, trays and quality settings. That is how
version 0.1.0's mistakes with two-sided pages on HP inkjets were found.

The decoders also refuse what a real printer would refuse or drop: a picture field longer than the manual allows, a
raster block of the wrong height, a job without its end code, and neighboring dots in modes where the pins cannot fire
twice in a row.

## Bad input and odd settings

A print service reads what other people's devices send: jobs, announcements, a printer's description of itself. None of that may
break it. `tests/hostile.py` sends damaged, random and ill-typed input to each of those readers. A reader may refuse in its own
proper way; any other error fails the test and names the line. The same goes for a fault that the service catches and answers
politely: the test counts it all the same. `tests/odd_pages.py` prints a picture of one dot, a page a meter long, tape set as wide
as a sheet and settings that are words where numbers belong, in every language. Each job has to come out or be refused in plain
words.

The tests run both briefly. For a long run, and to keep the input that broke something:

```sh
HOSTILE_CASES=cases python tests/hostile.py --n 3000 --seed 1
python tests/odd_pages.py --n 40 --seed 1
```

`tests/test_hardening.py` holds what the first long runs and a review of version 0.3.0 found, one test for each fault.

This is not proof against attack. It shows that the readers hold up against the input these two programs can think of.

## Printers that stop

`tests/test_patience.py` plays printers that run out of paper in the middle of a job, turn it down before they have all of it, or
answer only after the last page. On each kind of connection the job has to say what is wrong, take that back when the printer goes
on, lose nothing, and end soon after it is canceled.

## The print queue of each system

A test inside Printglot cannot see whether Windows, macOS or CUPS accept it as a printer. This program can. Start Printglot, then run:

```sh
python scripts/try_system_printing.py
```

It adds a printer that saves to a folder, has the system add it with the command that the control page shows, prints two copies of a
two-sided page through the system's own queue, and compares pages, order, color and sides. Then it removes both again. On Linux and a
Mac it uses `sudo` to add the queue.

Phones have no such queue, so there the same document takes another way. The service has to run with `--share`:

- `--ios`, on a Mac with Xcode: a small app in Apple's iPhone simulator prints it with the AirPrint that is part of iOS. iOS 18 asks
  for both sides and iOS 26 for one, so the check compares with what the phone asked for. A simulator's first start takes minutes.
- `--android`, with an Android emulator running: it is shared with the print service that is part of Android, whose buttons the program
  presses. An emulator knows its computer as 10.0.2.2, so allow that name first: `printglot setting allowed_hosts 10.0.2.2`.

The checks on GitHub do this on Windows, macOS and Ubuntu, twice each: with Printglot installed from the source, and from the download
that `scripts/build_standalone.py` makes, this time for one computer only. So they try the installers as well. They also print from
both phones, with iOS 26, iOS 18 and Android 15.

Windows Server lacks the Internet Printing Client, which Windows 10 and 11 have from the start. Add it with
`Install-WindowsFeature Internet-Print-Client` and restart the print spooler. On Windows Server 2025 the command from the control page
then ends with a complaint about a parameter. The printer is there all the same, and prints.

## The evidence file

`python -m pytest --write-evidence FILE` saves what checked each language and connection. It writes nothing unless every test
passed. No single computer has every tool, so `python scripts/make_coverage.py FILE ...` puts the files of several into
`docs/test-evidence.json`, and turns that into `docs/coverage.md`. Neither is edited by hand. The checks on GitHub keep such a file for
each system, under Artifacts.
`python scripts/make_brands.py --database DIR` does the same for the brand guide and `docs/brands.md`.

## What still needs a real machine

Everything above runs without a printer. These are the gaps it leaves, in the order worth closing:

1. **Any physical printer.** Start with the one you have: add it, print the test page, and fill in the
   [test sheet](test-sheet.md).
2. **A real phone.** Apple's simulator and Android's emulator were both told the printer's address. That a phone finds the
   printer by itself, over Wi-Fi, has not been tried. The searches of Windows, macOS and Linux do find it.
3. **Other kinds of Windows.** The checks use Windows 11 and Windows Server 2025. Windows 10 has not been tried, and COM and LPT
   ports only under Wine. Windows protected print mode is open too: with its policy set, Windows 11 still added the printer and
   printed, but nothing showed that the mode was really on.
   If a Windows refuses to add the printer, one thing to try is `printglot setting announce_mopria yes`, which gives the same signal
   as a Mopria certified printer. Then remove the printer in Windows and add it again. Use this only to find out whether that signal
   is what Windows was missing, and switch it off again with `printglot setting announce_mopria no`. Printglot is not certified, so a
   release must never announce it.
4. **USB and Bluetooth.** The code follows each system's documented interface. No USB or Bluetooth printer was attached.
   Bluetooth Low Energy ran against a stand-in for the radio library and for the printers. That shows the right bytes go to the
   right channel in the right order, not that a radio link holds.
5. **Encoders checked only by our own decoder.** `docs/coverage.md` marks them. An error in reading the manual would
   be in both places, so a real printer of each kind is the only proof.
6. **Print quality.** Software compares dots. It cannot see ink density, banding, head alignment or paper handling.
