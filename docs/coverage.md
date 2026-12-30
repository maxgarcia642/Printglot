# Coverage

Made by `python scripts/make_coverage.py` for version 0.5.0. The checks come from `docs/test-evidence.json`, which the test suite writes only when every test passes. A version in brackets means that the check needs a tool which was not at hand since. **None of this has been printed on a physical printer.**

Of 59 languages, 26 were checked by other software, 19 by a decoder proven on what somebody else made, and 14 only by our own decoder.

- **Other software:** the output was read back, or produced identically, by a program somebody else wrote, such as Ghostscript or CUPS.
- **Proven decoder:** it was read back by a decoder written for this project, and that same decoder also reads what somebody else made, with every dot right: a printer driver's output, a recorded job, or the example in the maker's manual.
- **Own decoder:** only a decoder written for this project from the published format read it. That catches slips in the encoder, but not a misreading of the manual.

## Printer languages


### Driverless

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `urf` | Apple Raster (AirPrint) | AirPrint printers, including the HP OfficeJet 5740 | Other software. CUPS raster library (libcupsimage): 2 pages identical, duplex flags correct. |
| `pwg` | PWG Raster (IPP Everywhere) | IPP Everywhere and Mopria printers | Other software. CUPS raster library (libcupsimage): 2 pages identical, duplex flags correct. |
| `pclm` | PCLm | Wi-Fi Direct and Mopria inkjets, many HP models | Other software. Cups-filters pclmtoraster: 2 pages, every pixel identical. |
| `pdf` | PDF | Printers with PDF Direct, print-to-file, and any app that opens PDF | Other software. Ghostscript 10.02.1: 2 pages, 0 differing pixels. |
| `jpeg` | JPEG | Photo printers and most inkjets with IPP; one picture per job | Other software. Pillow / libjpeg: 0 differing pixels. |

### Page printers

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `pclxl` | PCL 6 / PCL XL | Many office lasers: HP, Xerox, Ricoh, Canon, Konica Minolta, Samsung, Brother | Other software. GhostPCL 10.0.0: 2 pages, 0 differing pixels. |
| `pcl5` | HP PCL 5 | HP LaserJet, Brother HL, Kyocera, Lexmark, OKI, Ricoh lasers | Other software. GhostPCL 10.0.0: 2 pages, 0 differing pixels. |
| `postscript` | PostScript | Apple LaserWriter, office lasers and copiers from almost every maker | Other software. Ghostscript 10.02.1: 2 pages, 0 differing pixels. |
| `pcl3gui2` | HP PCL 3 GUI (modern inkjet) | HP DeskJet, OfficeJet, ENVY, Photosmart, PSC, Smart Tank and Business Inkjet models since about 2000 | Other software. HP's hpcups 3.23.12 driver output for the OfficeJet 5740: same job setup commands, same picture; our dots identical to the page; HP's own driver (hpcups 3.23.12), given the same dots: identical commands and dots for 29 models, one from each family; HP's own driver (hpcups 3.23.12), given the same dots: identical two-sided jobs. |
| `pcl3` | HP PCL 3 (DeskJet) | HP DeskJet 500 to 1600 series, early OfficeJet, Apollo P-series | Proven decoder. CUPS's rastertohp, read by the same decoder: every dot of all four inks; Decoder written from the command format: every ink plane identical. |

### Inkjet

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `escpr` | Epson ESC/P-R | Epson EcoTank ET and L, WorkForce, Expression XP, Stylus and Artisan, and most Epson inkjets since about 2005 | Other software. Epson's own driver (epson-inkjet-printer-escpr 1.7.17), given the same dots: identical job commands and identical dots on 19 paper sizes at 300 and 360 dpi; Epson's own driver, given the same dots: identical two-sided, gray, draft, high, photo and tray jobs; Epson's own driver, given the same dots: copies repeat whole sheets; blank sides kept; and 1 more. |
| `escp2` | Epson ESC/P 2 raster | Epson Stylus Color and Photo, LQ-570 and later 24-pin, and Epson-compatible inkjets | Proven decoder. Ghostscript's stcolor and st800 drivers, read by the same decoder: every dot, all four inks; Decoder written from Epson's ESC/P Reference Manual: every ink plane identical. |

### Dot matrix

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `escp24` | Epson ESC/P, 24-pin | Epson LQ and SQ, NEC Pinwriter, Panasonic KX-P2xxx, Fujitsu DL, OKI in Epson mode | Proven decoder. CUPS's rastertoepson, read by the same decoder: every dot of both pages; Decoder written from Epson's ESC/P Reference Manual: every dot in place. |
| `escp9` | Epson ESC/P, 9-pin | Epson MX, FX, LX, RX; Star Gemini, Citizen, Panasonic KX-P1xxx, OKI in Epson mode | Proven decoder. CUPS's rastertoepson, read by the same decoder: every dot of both pages; Decoder written from Epson's ESC/P Reference Manual: every dot in place. |
| `proprinter` | IBM Proprinter | IBM Proprinter and Graphics Printer, Lexmark Forms Printer, OKI and TallyGenicom in IBM mode | Proven decoder. Ghostscript's ibmpro driver, read by the same decoder: every dot; Decoder written from the command format: every dot in place. |

### Impact

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `imagewriter` | Apple ImageWriter / C.Itoh 8510 | Apple ImageWriter, ImageWriter II, ImageWriter LQ and DMP; C.Itoh 8510 and 1550; NEC PC-8023 | Proven decoder. Our decoder, which reads Ghostscript's own iwlo driver without a wrong dot: fast: 2 pages, 0 differing dots; Our decoder, which reads Ghostscript's own iwhi driver without a wrong dot: dense: 2 pages, 0 differing dots; Our decoder, which reads Ghostscript's own iwlq driver without a wrong dot: lq: 2 pages, 0 differing dots; and 1 more. |
| `commodore` | Commodore 7-pin graphics | Commodore MPS-801, MPS-803 and VIC-1525, and printers that imitate them on Commodore's serial bus | Proven decoder. Our decoder, which also reads the example in Commodore's own manual: 6 pages, 0 differing dots, no drift. |

### Host-based lasers

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `zjs` | ZjStream | HP LaserJet 1000, 1005, 1018, 1020, 1022, P1102, P1566, P1606, P2035, M1319, Color LaserJet 1600, 2600n, CP1025, CP1215, Minolta magicolor 2200, 2300, 2430 DL | Other software. Foo2zjs's own program (foo2zjs): the same bytes for the same dots; Foo2zjs's own program (foo2hp): the same bytes for the same dots; Foo2zjs's own decoder (zjsdecode): reads the page, every dot in its place; and 1 more. |
| `xqx` | XQX | HP LaserJet P1005, P1006, P1007, P1008, P1505, P2014, M1005, M1120, M1212nf | Other software. Foo2zjs's own program (foo2xqx): the same bytes for the same dots; Foo2zjs's own decoder (xqxdecode): reads the page, every dot in its place; Separate readers for the format and for JBIG: every dot of a Letter page is back in its place. |
| `qpdl` | QPDL (Samsung SPL-C) | Samsung CLP-300, CLP-310, CLP-315, CLP-325, CLP-365, CLP-600, CLP-610, CLP-620, CLX-2160, CLX-3160, CLX-3175, CLX-3185, Xerox Phaser 6110 | Other software. Foo2zjs's own program (foo2qpdl): the same bytes for the same dots; Foo2zjs's own decoder (qpdldecode): reads the page, every dot in its place; Separate readers for the format and for JBIG: every dot of a Letter page is back in its place. |
| `hbpl` | HBPL 2 | Dell 1355, C1765, Epson AcuLaser M1400, CX17, Fuji Xerox DocuPrint CM205, M215, P205, Xerox Phaser 3010, 3040, WorkCentre 3045, 6015 | Other software. Foo2zjs's own program (foo2hbpl2): the same bytes for the same dots; Foo2zjs's own decoder (hbpldecode): reads the page, every dot in its place; Separate readers for the format and for JBIG: every dot of a Letter page is back in its place. |
| `lavaflow` | LAVAFLOW | Konica Minolta magicolor 1600W, 1680MF, 1690MF, 2480MF, 2490MF, 2530DL, 4690MF, Xerox Phaser 6115MFP, 6121MFP, Oki C110 | Other software. Foo2zjs's own program (foo2lava): the same bytes for the same dots; Foo2zjs's own decoder (lavadecode): reads the page, every dot in its place; Foo2zjs's own decoder (opldecode): reads the page, every dot in its place; and 1 more. |
| `hiperc` | HIPERC | Oki C301, C310, C511, C3100, C3200, C3300, C3400, C3530, C5100, C5200, C5500, C5600, C5650, C5800, C810, Olivetti d-Color P160W | Other software. Foo2zjs's own program (foo2hiperc): the same bytes for the same dots; Foo2zjs's own decoder (hipercdecode): reads the page, every dot in its place; Separate readers for the format and for JBIG: every dot of a Letter page is back in its place. |
| `oakt` | OAKT | HP Color LaserJet 1500, Kyocera KM-1635, KM-2035 | Other software. Foo2zjs's own program (foo2oak): the same bytes for the same dots; Foo2zjs's own decoder (oakdecode): reads the page, every dot in its place; Separate readers for the format and for JBIG: every dot of a Letter page is back in its place. |
| `slx` | SLX | Lexmark C500 | Other software. Foo2zjs's own program (foo2slx): the same bytes for the same dots; Foo2zjs's own decoder (slxdecode): reads the page, every dot in its place; Separate readers for the format and for JBIG: every dot of a Letter page is back in its place. |

### Receipt

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `escpos` | ESC/POS receipt | Epson TM-T20/T88, Bixolon, Citizen CT, Rongta, Xprinter, most 58 and 80 mm printers | Proven decoder. Our decoder, which also reads a receipt that escpos-php made: 2 pages, 0 differing dots; Decoder written from the command format: every dot in place, cut at the end. |
| `starprnt` | StarPRNT / Star raster | Star TSP100/143, TSP650II, mC-Print, SM-L | Own decoder. Decoder that insists on the command order of Star's CUPS driver: every dot in place, cut at the end. |
| `epos` | Epson ePOS-Print XML | Epson TM-i printers, TM-T88VI and VII, TM-m30 and TM-m50 that fetch jobs with Server Direct Print | Own decoder. Python's XML reader and our decoder: 2 pages, 0 differing dots. |
| `png` | PNG picture | Star mC-Print, mC-Label3, TSP100IV and TSP650II that fetch jobs with CloudPRNT | Other software. Pillow: 2 pages in one picture, 0 differing dots. |

### Ticket

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `fgl` | FGL (tickets) | Boca Lemur, Mini, Micro and Ghostwriter; Practical Automation ITX and LTX; other printers in FGL or BOCA mode | Own decoder. Our decoder: 2 tickets, 0 differing dots. |

### Label

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `zpl` | Zebra ZPL II | Zebra GK, ZD, ZT, QLn; Honeywell, TSC, Bixolon and Godex in ZPL mode | Proven decoder. CUPS's rastertolabel, read by the same decoder: every dot of both pages; Decoder written from Zebra's ZPL II Programming Guide: every dot in place, every field within its size limit. |
| `epl2` | Eltron EPL2 | Zebra LP 2844, TLP 2844, GC420, LP 2824; older UPS and FedEx label printers | Proven decoder. CUPS's rastertolabel, read by the same decoder: every dot of both pages; Decoder that follows the commands CUPS and LPrint send: every dot in place. |
| `tspl` | TSC TSPL | TSC TTP and TE, Rollo, Munbyn, Xprinter XP-4xx, many low-cost shipping-label printers | Proven decoder. Our decoder, which also reads the same label out of Plakette's EPL2, TSPL and SBPL files: 2 pages, 0 differing dots; Decoder written from the command format: every dot in place. |
| `cpcl` | CPCL | Zebra QL, RW, MZ and iMZ mobile printers, Comtec, many Bluetooth label printers | Proven decoder. CUPS's rastertolabel, read by the same decoder: every dot of both pages; Decoder written from the CPCL Command Manual: every dot in place. |
| `sbpl` | SATO SBPL | SATO CL, CG, WS4 and M84 series | Proven decoder. Our decoder, which also reads the same label out of Plakette's EPL2, TSPL and SBPL files: 2 pages, 0 differing dots; Decoder written from the command format: every dot in place. |
| `dpl` | Datamax DPL | Datamax-O'Neil E, H, I, M and W class, and Honeywell label printers in DPL mode | Other software. Gutenprint's Datamax driver, given the same dots: identical commands and dots; Gutenprint's Datamax driver, read by the same decoder: every dot of both labels; Decoder written from the command format: every dot in place. |
| `tpcl` | Toshiba TEC TPCL | Toshiba TEC B-EV4, B-FV4, B-SA4, B-SX, BA400, B-852, B-EX and newer models that are not set to ZPL | Own decoder. Our decoder: packed pictures at 203 dpi: 2 labels, 0 differing dots; Our decoder: plain pictures at 203 dpi: 2 labels, 0 differing dots; Our decoder: packed pictures at 300 dpi: 2 labels, 0 differing dots; and 1 more. |
| `jscript` | cab JScript | cab SQUIX, MACH 4S, EOS, A+, Hermes and XC; older cab Apollo | Proven decoder. Our decoder, which also reads a cab label that Plakette made: 2 pages, 0 differing dots. |
| `ipl` | Intermec IPL | Intermec EasyCoder 3400, 3440, 4420, 4440, PD41 and PM4i with IPL firmware | Proven decoder. Our decoder, which also reads the example in Intermec's own manual: 2 labels, 0 differing dots. |
| `brother_ql` | Brother QL raster | Brother QL-500 to QL-820NWB (62 mm); QL-1050/1060N/1100 (102 mm, set head_dots 1296) | Proven decoder. Printer-driver-ptouch, read by the same decoder: every dot of both labels; Decoder written from Brother's Raster Command Reference: every dot in place. |
| `ptouch` | Brother P-touch raster | Brother PT-P700, PT-P750W, PT-H500, PT-E550W and other 128-dot tape printers | Proven decoder. Printer-driver-ptouch, read by the same decoder: every dot of both labels; Decoder written from the command format: every dot in place. |
| `dymo` | Dymo LabelWriter | Dymo LabelWriter 300, 400, 450 and 4XL (set head_dots 1248). Not the 550 series, which checks its labels. | Proven decoder. CUPS's rastertolabel, read by the same decoder: every dot of both pages; Decoder written from the command format: every dot in place. |
| `dymo_lm` | Dymo LabelManager | Dymo LabelManager PnP, PC, PC II, 280, 420P and Wireless PnP, LabelPOINT 350, MobileLabeler | Own decoder. Our decoder: 12 mm tape, 0 differing dots; Our decoder: 19 mm tape, 0 differing dots; Our decoder: 6 mm tape, 0 differing dots. |
| `letratag` | Dymo LetraTag 200B | Dymo LetraTag 200B, over Bluetooth Low Energy | Own decoder. Our stand-in for the printer: a label arrives upright, 0 differing dots. |

### Pocket

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `cat` | Cat printer | GB01, GB02, GB03, GT01, MX05, MX06, MX08, MX10, YT01, Peripage look-alikes; MXW01 with dialect 22 | Own decoder. Our decoder and frames published by others: 384 dots wide, 0 differing dots; Our decoder and frames published by others: 576 dots wide, 0 differing dots; Our decoder and frames published by others: 1728 dots wide, 0 differing dots; and 1 more. |
| `niimbot` | Niimbot | Niimbot B1, B21, B3S, B18, D11, D110, D101 and N1; name yours in the model option | Proven decoder. A job recorded on its way from another program to a real Niimbot B1: the same label gives the same messages, all but the dot count in each row; Our decoder: B1: 2 labels, 0 differing dots; Our decoder: D11: 2 labels, 0 differing dots; and 6 more. |
| `phomemo` | Phomemo | Phomemo M02, M02S, M02 Pro, T02; M110, M120, M200, M220 (kind m110); D30, D35, Q30 (kind d30) | Own decoder. Our decoder: m02: the page, dot for dot; Our decoder: m110: the page, dot for dot; Our decoder: d30: the page, dot for dot. |
| `peripage` | PeriPage | PeriPage A6 and P6, A6+ (head_dots 576), A40 (head_dots 1728), A40+ (head_dots 1848) | Own decoder. Our decoder: 1 page, 0 differing dots. |
| `paperang` | Paperang | Paperang P1 and P1S; P2 and P2S with head_dots 576 and 300 dpi | Own decoder. Our decoder: 1 page, 0 differing dots, all checksums right. |
| `instax` | Fujifilm Instax Link | Instax mini Link 1 to 3, Instax Square Link, Instax Link Wide | Own decoder. Our stand-in and Pillow: mini: the picture arrives whole, 600 x 800; Our stand-in and Pillow: square: the picture arrives whole, 800 x 800; Our stand-in and Pillow: wide: the picture arrives whole, 1260 x 840. |

### Plotter

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `hpgl` | HP-GL pen plotter | HP 7470A, 7475A, 7550A, DraftPro; Roland DXY, Graphtec, many vinyl cutters | Other software. Hp2xx 3.4.4: same drawing; Stroke replay: every dot covered by a pen stroke. |
| `gpgl` | Graphtec GP-GL pen plotter | Graphtec MP and FP, CE5000 and FC in GP-GL mode; Silhouette Cameo, Portrait and Curio with a sketch pen | Own decoder. Our decoder: 1 page of pen strokes, 0 differing dots. |
| `hprtl` | HP-GL/2 + RTL (large format) | HP DesignJet, and Canon, Epson, Oce and KIP wide-format printers in HP mode | Other software. GhostPCL 10.0.0 in RTL mode: same page. |

### Text only

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `text` | Plain text | Daisy-wheel printers (Diablo 630, Qume), line printers, printing terminals, anything in text mode | Own decoder. Text comparison: all 14 lines present and in order. |
| `teletype` | Teletype | Teletype Model 33 and 35 (ASCII); Model 15, 19, 28 and 32, Siemens T100, Creed (five-bit) | Own decoder. Separate Baudot decoder that unshifts on space: all 14 lines readable. |
| `braille` | Braille embosser (BRF) | Index Basic-D, ViewPlus, Enabling Technologies and Braillo embossers | Other software. Liblouis, Unified English Braille grade 1: the same cells for 74 words; Separate grade 1 decoder: all 14 lines readable. |

### Borrowed driver

| ID | Language | Printers | Checked by |
| --- | --- | --- | --- |
| `ghostscript` | A driver inside Ghostscript | Older Canon, Epson, HP, Lexmark, NEC, Oki, Ricoh, Samsung and Tektronix printers; on Linux and macOS, some also on Windows | Other software. Ghostscript: its ljet4 driver prints the page through us; GhostPCL 10.0.0: its ljet4 driver prints the page through us. |
| `ppd` | Existing Linux/macOS driver | Host-based lasers through brlaser, foo2zjs, SpliX, c2esp; inkjets through Gutenprint, HPLIP, ESC/P-R | Other software. Brother HL-2140 series, using brlaser v6: 199 KB of printer data; Brother HL-L2300D series, using brlaser v6: 199 KB of printer data; Samsung ML-2010, 2.0.0: 160 KB of printer data; and 20 more. |
| `system` | This computer's own driver | Any printer this computer can already print to; use it with a queue:// address | Other software. CUPS with its generic PostScript driver: both pages match the document. |

## Connections

| Address | Connection | Checked by |
| --- | --- | --- |
| `ipp://` | Network, IPP (AirPrint, IPP Everywhere, Mopria) | CUPS ippeveprinter, accepting only image/urf,image/jpeg: job accepted, page matches; CUPS ippeveprinter, accepting only application/pdf: job accepted, page matches; CUPS ippeveprinter, accepting only image/pwg-raster: job accepted, page matches; CUPS ippeveprinter, accepting only image/jpeg: job accepted, page matches. |
| `ipps://` | Network, secure IPP | CUPS ippeveprinter over TLS: job accepted; refused after the certificate changed; A stand-in for a printer that runs out of paper in the middle of a job: the user was told why, and the job arrived whole. |
| `socket://` | Network, raw port 9100 (JetDirect, AppSocket) | A TCP listener: every byte arrived in order. |
| `usb://` | USB | Not tested: no USB printer was available. |
| `lpd://` | Network, LPD/LPR (RFC 1179) | CUPS's LPD server (cups-lpd): printer data arrived unchanged; This program's own LPD server: job, title and document arrived. |
| `serial://` | Serial port (RS-232, current loop with an adapter) | A pseudo terminal: all 256 byte values passed unchanged at 9600 baud. |
| `parallel://` | Parallel port (Centronics, LPT) | The LPT port under Wine; the Linux device was not available. |
| `bluetooth://` | Bluetooth (serial port profile) | Not tested: no Bluetooth device was available. |
| `ble://` | Bluetooth Low Energy (pocket printers, small label makers) | Stand-ins for the radio and for a cat printer: the page arrived whole, and nothing was sent while the printer asked to wait; Stand-ins for the radio and for a Niimbot D110: two pages, each message sent only after the last answer; Stand-ins for the radio and for a LetraTag 200B: two labels arrived whole. |
| `obex://` | Bluetooth object push (Polaroid PoGo and other small photo printers) | Obexpushd, without a radio: the picture arrived unchanged. |
| `bjnp://` | Canon's own network protocol (BJNP), for older PIXMA printers | Our stand-in for a Canon printer, which also takes a job from CUPS's own BJNP backend: the job arrived unchanged. |
| `ftp://` | Network, FTP upload (many office, label and mainframe printers) | Pyftpdlib's FTP server: the file arrived unchanged. |
| `smb://` | Printer shared by a Windows computer | A Samba print share: printer data arrived unchanged. |
| `appletalk://` | AppleTalk (old LaserWriters and ImageWriters on a network), through Netatalk | A stand-in for Netatalk's pap: the job arrived unchanged, under the right name. |
| `cbm://` | Commodore's serial bus, through a USB adapter such as ZoomFloppy and OpenCBM | A stand-in for OpenCBM's cbmctrl: the job arrived unchanged, between the commands its manual gives. |
| `mail://` | E-mail to a printer that has its own address (Epson Email Print, HP ePrint) | A stand-in for a mail server: the PDF arrived unchanged, and no password went out unencrypted. |
| `pickup://` | The printer fetches its jobs (Star CloudPRNT, Epson Server Direct Print) | A stand-in for a Star printer with CloudPRNT: it asked, fetched the page and reported the end; A stand-in for an Epson printer with Server Direct Print: it asked, fetched the page and reported the end. |
| `queue://` | A printer already set up on this computer | A CUPS raw queue: printer data arrived unchanged. |
| `file://` | Save to a file or folder | Used by most tests. |

## Service and Windows

| Part | Checked by |
| --- | --- |
| The whole test suite on Windows | Windows Server 2025, Python 3.9.13: 885 passed, 227 skipped for want of a tool or a system; Windows Server 2025, Python 3.13.17: 885 passed, 227 skipped for want of a tool or a system; Windows 11, Python 3.12.10: 915 passed, 197 skipped for want of a tool or a system. |
| The whole test suite on macOS | MacOS-26.7.3, Python 3.9.13: 893 passed, 219 skipped for want of a tool or a system; MacOS-26.7.3, Python 3.13.17: 893 passed, 219 skipped for want of a tool or a system. |
| The whole test suite on Linux | Ubuntu 26.04.1 LTS, Python 3.13.18: 909 passed, 203 skipped for want of a tool or a system; Ubuntu 24.04.5 LTS, Python 3.13.18: 1102 passed, 10 skipped for want of a tool or a system; Ubuntu 24.04.5 LTS, Python 3.9.25: 909 passed, 203 skipped for want of a tool or a system. |
| Raw data through a Windows print queue | Windows itself, through a printer that writes to a file: printer data arrived unchanged through winspool; Windows Python under Wine, not Windows itself: printer data arrived unchanged through winspool (version 0.4.0). |
| Pages drawn through a Windows driver | Windows itself, through a printer that writes to a file: both pages drawn through GDI match the document; Windows Python under Wine, not Windows itself: both pages drawn through GDI match the document (version 0.4.0). |
| COM and LPT ports | Windows Python under Wine, not Windows itself: all 256 byte values passed unchanged through COM and LPT (version 0.4.0); Windows Python under Wine, not Windows itself: a conversation over a COM port, one message for each answer (version 0.4.0). |
| The service tests under Wine | Windows Python under Wine, not Windows itself: 29 passed, 11 skipped (version 0.4.0). |
| The service without a console window, as the installer starts it | Windows Python under Wine, not Windows itself: started like the installed shortcut, and both pages of a job match (version 0.4.0). |
| The virtual printer that computers and phones see | CUPS ipptool, ipp-1.1.test: 30 tests passed, 0 failed; CUPS ipptool, ipp-2.0.test: 31 tests passed, 0 failed; CUPS ipptool, ipp-1.1.test: 40 tests passed, 0 failed; CUPS ipptool, ipp-2.0.test: 41 tests passed, 0 failed; PWG IPP Everywhere suite (pcl5 printer): 0 failed; 36 raster print jobs accepted and printed; PWG IPP Everywhere suite (pcl3gui2 printer): 0 failed; 51 raster print jobs accepted and printed. |
| Receiving on port 9100 | CUPS's socket backend: document received and printed. |
| Receiving over LPD | CUPS's lpd backend: document received and printed. |
| Bonjour announcements | Windows' own search for devices: found, with the AirPrint details; MacOS's own Bonjour, asked by CUPS's ippfind: found, with the AirPrint details; Avahi, asked by CUPS's ippfind: found, with the AirPrint details; This program's own browser: found, with the AirPrint details. |
| SNMP questions to network printers | Net-snmp's snmpd: answer read correctly. |
