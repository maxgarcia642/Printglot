# Adding each kind of printer

`printglot discover` finds most printers. This page is for the rest, and for the settings that old or unusual
printers need. `printglot languages ID` explains the options of one language.

## Not sure what your printer speaks?

```sh
printglot find "Canon PIXMA MG3620"
printglot find "Zebra ZD420"
printglot add "Front desk" socket://192.168.1.21:9100 --model "Brother HL-5250DN"
```

`find` answers from the name alone. Most printers say what they are when you add them. For one that cannot, such as a
printer on a parallel or serial cable, give `--model` and Printglot fills in the language, or borrows an installed
driver made for that model. The control page has a field for the same thing.

## Network printers

```sh
printglot discover --host 192.168.1.20
printglot add "Office" ipp://192.168.1.20/ipp/print
printglot add "Older laser" socket://192.168.1.21:9100 --language pcl5 --duplex yes
printglot add "Print server box" lpd://192.168.1.22/lp --language postscript
```

With `ipp://` the printer describes itself, so leave the language out. Ports 9100 and 515 carry any language, so
name it unless `discover` already did.

### Older Canon PIXMAs, FTP and e-mail

```sh
printglot add "Pixma" bjnp://192.168.1.30 --model "Canon PIXMA MP640"
printglot add "Copier" ftp://192.168.1.31/ --language postscript
printglot add "Epson by mail" "mail://my-printer@print.epsonconnect.com?server=smtp.example.com:587&from=me@example.com" --language pdf
```

`bjnp://` is Canon's own way to print over a network, for models that know neither AirPrint nor LPD. The page itself still comes
from a borrowed driver. For FTP and mail, put `username =` and `password =` lines in a file that only you can read, and set
`PRINTGLOT_FTP_AUTH_FILE` or `PRINTGLOT_MAIL_AUTH_FILE` to its path. A mail printer's maker sees what you print.

### Printers that fetch their jobs

Star CloudPRNT and Epson Server Direct Print turn things around: the printer calls a server every few seconds and asks for work.
That gets through firewalls and mobile networks. Make up a name that nobody guesses, because whoever knows it can fetch the job.

```sh
printglot add "Kitchen" pickup://kitchen-7f3a92 --language png
printglot add "Bar" pickup://bar-51c0de --language epos
```

Then open the printer's own web page and set its server address to `http://THIS-COMPUTER:8631/pickup/kitchen-7f3a92`. Use `png` for Star
and `epos` for Epson. The service has to run with `--share`, so that the printer can reach it.

## USB

```sh
printglot discover
printglot add "Desk" usb://HP/OfficeJet%205740%20series
```

Linux uses the kernel's printer device, and Windows uses the USB printing support it ships with. A Mac needs two more parts,
`pyusb` and `libusb-package`. The download that brings its own Python has them. In your own Python they are missing at first, and
`printglot doctor` shows the exact command that adds them. Or add the printer to macOS and use its queue.

Epson and HP inkjets work over USB without the maker's driver. Printglot recognizes them and picks the right settings
for the family. To add one by hand:

```sh
printglot add "EcoTank" usb://EPSON/ET-2850%20Series --language escpr
printglot add "EcoTank" usb://EPSON/ET-2850%20Series --language escpr --option borderless=true
printglot add "DeskJet" usb://HP/DeskJet%202130%20series --model "HP DeskJet 2130"
```

## Printers your computer can already print to

This is the way in for any printer that has a working driver on one machine and nowhere else.

```sh
printglot add "Shared from this PC" "queue://Brother HL-2140" --language system
printglot add "On another PC" smb://frontdesk/laser --language pcl5
```

## Host-based lasers and private inkjets

Printers sold as "GDI", "host-based" or "Windows printer" have a private format, and so do Canon PIXMA and Kodak
inkjets and most photo printers.

Many small lasers among them need no driver on any system, because Printglot writes their format itself: many HP (LaserJet 1000 to
1022, P1005 to P1008, P1102, P1505, P1606, Color LaserJet 1500, 2600n and CP1025), the Samsung CLP and CLX color lasers, Konica Minolta
magicolor 1600 to 2500, Oki C3000 and C5000, and a few by Dell, Epson, Kyocera, Lexmark and Xerox. Add them like any other printer:

```sh
printglot add "Study" usb://Hewlett-Packard/HP%20LaserJet%20P1102w
printglot add "Color" usb://Samsung/CLP-310%20Series --model "Samsung CLP-315"
```

### HP LaserJets that forget their firmware

The LaserJet 1000, 1005, 1018, 1020, P1005 to P1008 and P1505 forget their own software when they are switched off. Until the computer
sends it again they take every job and print nothing. HP's driver on Windows does that, and so does HPLIP on Linux. Without them, give
Printglot the file and it sends it when the printer needs it:

```sh
printglot set study --option firmware=sihp1020.dl
printglot doctor study
```

The file belongs to HP, so Printglot cannot include it. It is part of HP's own driver, where it is called `sihp1020.img` or something
close to that, and of HPLIP's plug-in, as `hp_laserjet_1020.fw.gz`. Either will do. `printglot doctor` says whether the printer has it.

### Borrowed drivers (Linux and macOS)

For the others, if a driver for the exact model is installed, Printglot uses it by itself:

```sh
printglot add "Little laser" usb://Brother/HL-L2300D
printglot add "Photos" usb://Canon/MG3600%20series --model "Canon PIXMA MG3620"
```

To choose one yourself, search the drivers on this computer first:

```sh
printglot drivers HL-L2300D
printglot add "Little laser" usb://Brother/HL-L2300D --language ppd --option driver="drv:///brlaser.drv/brl2300d.ppd"
```

On Debian and Ubuntu, `sudo apt install printer-driver-all hplip` brings most of these drivers. On Windows, install the
maker's driver and add the printer as a `queue://` instead.

There may be a second way on Windows, which nobody has tried yet: run Printglot inside the Windows Subsystem for Linux, where these
drivers can be installed, and print to it from Windows. That should reach printers on the network. A USB printer would first have to be
handed over with [usbipd-win](https://github.com/dorssel/usbipd-win).

### Older printers through Ghostscript

[Ghostscript](https://www.ghostscript.com/) has drivers of its own for about 200 kinds of older printers: Canon Bubble Jets, Samsung ML
and Oki Okipage lasers, Epson's lasers for Japan, NEC, Ricoh, DEC, Tektronix and more. Linux distributions and Homebrew on a Mac ship
all of them. The usual Ghostscript for Windows has a smaller set: Canon BJC, Tektronix, DEC LJ250, old Ricoh and a few others. With
Ghostscript installed, the model name is enough:

```sh
printglot add "Bubble Jet" usb://Canon/BJC-4200 --model "Canon BJC-4200"
printglot drivers --ghostscript          # the ones this computer has
printglot add "Bubble Jet" usb://Canon/BJC-4200 --language ghostscript --option device=bjc600
```

## Receipt printers

```sh
printglot add "Till" socket://192.168.1.40:9100 --language escpos --media roll_80mm --option cut=true
printglot add "Food truck" bluetooth://00:11:22:33:44:55 --language escpos --media roll_58mm
printglot add "Star" usb://Star/TSP143 --language starprnt --media roll_80mm
```

Paper stops after the last printed line, whatever page size the computer asked for. If a cheap printer prints
garbage, try `--option old=true`.

## Pocket printers and small label makers

Most of these use Bluetooth Low Energy, which needs one more part called bleak. `printglot doctor` shows the exact command that adds
it to your installation. Close the printer's phone app first, because these printers talk to one device at a time.

```sh
printglot discover
printglot add "Cat" ble://GB03 --model "GB03"
printglot add "Labels" ble://AA:BB:CC:DD:EE:FF --model "Niimbot D110"
printglot add "Phomemo" ble://M110 --model "Phomemo M110"
printglot add "Instax" ble://INSTAX-12345678 --model "Instax mini Link 2"
printglot add "Tape" "ble://Letratag 58CF79001122" --model "Dymo LetraTag 200B"
```

On a Mac the address is a long code that `discover` shows. A Niimbot on a USB cable is a serial port:
`serial:///dev/ttyACM0?baud=115200&flow=none`. PeriPage, Paperang and some Phomemo models also take classic Bluetooth after pairing:
`bluetooth://00:11:22:33:44:55`. Small photo printers such as the Polaroid PoGo take pictures as files:

```sh
printglot add "PoGo" obex://00:11:22:33:44:55 --model "Polaroid PoGo"
```

If a cat printer stays silent, try `--option dialect=22`, which the MXW01 and a few others need. A label that is wider than high is
turned by itself, so design it the way you read it.

## Ticket printers

```sh
printglot add "Box office" socket://192.168.1.70:9100 --language fgl --media 5.5x2in
```

`fgl` is what Boca and Practical Automation printers speak. Give the ticket's size as you read it, long side first. With
`--option cut=false` the tickets stay in one strip.

## Label printers

```sh
printglot add "Shipping" usb://Zebra%20Technologies/ZTC%20ZD420-203dpi%20ZPL --language zpl --media 4x6 --dpi 203
printglot add "Shelf labels" usb://Brother/QL-800 --language brother_ql --media roll_62mm
printglot add "Address labels" usb://DYMO/LabelWriter%20450 --language dymo
printglot add "Datamax" socket://192.168.1.50:9100 --language dpl --dpi 203
printglot add "Toshiba" lpd://192.168.1.51/lp --language tpcl --dpi 203
printglot add "cab" socket://192.168.1.52:9100 --language jscript --dpi 300
printglot add "Old Intermec" socket://192.168.1.53:9100 --language ipl --dpi 203
printglot add "LabelManager" usb://DYMO/LabelMANAGER%20PnP --language dymo_lm --media roll_12mm
```

Set `--dpi` to the print head: 203, 300 or 600 on Zebra-style printers.

## Dot matrix, daisy wheel and line printers

```sh
printglot add "Invoices" parallel:///dev/lp0 --language escp9 --dpi 120x72
printglot add "Multi-part forms" serial:///dev/ttyUSB0?baud=9600 --language escp24
printglot add "Daisy wheel" serial:///dev/ttyS0?baud=1200 --language text
printglot add "ImageWriter" serial:///dev/ttyUSB0?baud=9600 --language imagewriter
```

On Windows the ports are `parallel://LPT1` and `serial://COM3?baud=9600`. A USB to parallel cable shows up as `usb://`.
`text` sends letters instead of dots. It needs a document with real text, not a scan.

## AppleTalk and Commodore

Two old roads are still open, through free programs that speak them. [Netatalk](https://netatalk.io/) reaches LaserWriters and
ImageWriters on AppleTalk, from Linux or NetBSD. A printer with LocalTalk's round plug also needs a bridge to Ethernet.

```sh
printglot add "LaserWriter" "appletalk://LaserWriter II NTX" --language postscript
printglot add "Upstairs" "appletalk://ImageWriter:ImageWriter@Upstairs" --language imagewriter
```

[OpenCBM](https://github.com/OpenCBM/OpenCBM) reaches printers on Commodore's serial bus through a USB adapter such as ZoomFloppy, on
Windows, macOS and Linux. The number is the one set by the switch on the printer.

```sh
printglot add "MPS-803" cbm://4 --model "Commodore MPS-803"
```

## Plotters

```sh
printglot add "Pen plotter" serial:///dev/ttyUSB0?baud=9600 --language hpgl --media a3
printglot add "DesignJet" socket://192.168.1.60:9100 --language hprtl --media iso_a1_594x841mm
```

Graphtec plotters, and Silhouette cutters with a sketch pen, take `gpgl` instead of `hpgl`. `hpgl` draws the page with pen strokes, which is slow and suits line art. `hprtl` sends pixels, for inkjet plotters.

## Teletypes and braille embossers

```sh
printglot add "Model 33" serial:///dev/ttyUSB0?baud=110&bits=7&parity=e&stop=2 --language teletype
printglot add "Model 15" "serial:///dev/ttyUSB0?baud=45&bits=5&stop=1.5" --language teletype --option code=us
printglot add "Embosser" usb://ViewPlus/Embosser --language braille
```

A teletype also needs a current-loop converter between it and the serial port.

## Other ways to send jobs

The service can listen the way older print servers did, for machines that cannot speak IPP:

```sh
printglot serve --share --raw 9100=office,9101=shipping
printglot serve --share --lpd
printglot serve --folder ~/Print --folder-printer office
```

- `--raw` accepts a document on a port, as a network print box would. Send it PDF, PostScript, pictures or text.
- `--lpd` answers `lpr`. The queue name is the printer's ID. Port 515 may need administrator rights.
- `--folder` prints every file dropped into a folder, then moves it into `printed` or `failed`.

To make a printer-ready file and carry it to another computer, use **Download printer file** on the control page or:

```sh
printglot convert report.pdf report.prn --language pcl5
```

## The service's own settings

A few settings belong to the service, not to one printer. `printglot setting` shows them, and a running service takes a change at
once:

```sh
printglot setting
printglot setting default office
printglot setting office_from_network yes
```

| Setting | What it does |
|---|---|
| `default` | The printer that is used when an address names none |
| `office_from_network` | Opens office documents and web pages that other devices send, with LibreOffice on this computer. Off, because any device on the network can send a job |
| `no_print_page` | Switches off the page from which other devices print in their browser. They can still add the printers |
| `strict_users` | Only the person who sent a job may cancel it. IPP takes a sender's word for who they are, so this stops mistakes, not mischief |
| `allowed_hosts` | Other names this computer is reached by, when the control page says to open it as `http://localhost` |
| `announce_mopria` | Tells Windows that this is a Mopria printer. It is not certified; see [testing.md](testing.md) |
| `remote_admin` | Lets other computers on the network change printers. There is no password, so anyone there can. Addresses that write files or open ports stay for this computer alone |

## When something is wrong

```sh
printglot doctor
printglot doctor office
printglot identify ipp://192.168.1.20/ipp/print
```

| What you see | What to try |
|---|---|
| Pages of symbols or letters | The wrong language. Look in the manual under "emulation", then run `printglot set office --language escp2` |
| Nothing prints, no error | Some printers wait for a paper size they do not have. Set `--media` to what is loaded |
| An iPhone does not offer the paper you want | It offers only what is loaded. Tick it in the printer's settings, or run `printglot set office --loaded 4x6` |
| The right half is missing | The resolution is too high. Try `printglot set office --dpi 150` |
| "Not answering" on a network printer | Its address changed. Give it a fixed one in the router, or use its name |
| A pocket printer is not found | Switch it on, close its phone app, and stay within a few meters. It hides while something else is connected |
| Gray instead of color on a laser | PCL and PostScript cannot say whether a printer has color. Run `printglot set office --color yes` |
