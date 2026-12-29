# Brands and models

Made by `python scripts/make_brands.py` for version 0.4.0.

`printglot find BRAND MODEL` tells you what a printer speaks, or whose driver it needs, from its name alone. It knows 369 brands. When a printer says itself which languages it takes, that comes first, and the guide only fills in the rest.

## Checked against a public list

The [OpenPrinting database](https://github.com/OpenPrinting/foomatic-db) lists 6,023 printers from 63 brands, with the languages and drivers people have reported for them. This was measured with its state of 2026-12-11, commit a097433. It has few label or receipt printers.

- **5,494 models (91.2%)** take a language Printglot writes by itself.
- **484 (8.0%)** use a private format, so Printglot borrows an existing driver. It finds an installed one by itself on Linux.
- **45 (0.7%)** have no working driver in that database at all.
- Of those last two groups together, **184** have a driver inside Ghostscript, so they print from Linux and from a Mac without any other driver. **47** of them print from Windows too. The usual Ghostscript for Windows comes without the drivers for the rest. The database names the same driver for 140 of the 184. The others are lasers for Japan and a few more, where Ghostscript itself names the model.
- The guide is right for **5,937 of 5,978 (99.3%)**. Right means that a language it names is listed for that model, or that it rightly says a borrowed driver is needed.
- The rules were written while looking at one half of the list. On the other half, before anything was corrected with it, they were right for **2,874 of 2,977 (96.5%)**. That is the fairer figure for a model nobody has checked.

| Brand | Models | Own language | Borrowed driver | Neither | Guide right |
| --- | ---: | ---: | ---: | ---: | ---: |
| Epson | 901 | 838 | 60 | 3 | 896 of 898 |
| Ricoh | 745 | 735 | 9 | 1 | 744 of 744 |
| HP | 580 | 476 | 100 | 4 | 564 of 576 |
| Lexmark | 491 | 458 | 27 | 6 | 484 of 485 |
| NRG | 362 | 362 | 0 | 0 | 362 of 362 |
| Lanier | 353 | 353 | 0 | 0 | 353 of 353 |
| Savin | 334 | 334 | 0 | 0 | 334 of 334 |
| Gestetner | 311 | 311 | 0 | 0 | 311 of 311 |
| Sharp | 278 | 278 | 0 | 0 | 278 of 278 |
| Infotec | 227 | 227 | 0 | 0 | 227 of 227 |
| Canon | 203 | 125 | 75 | 3 | 183 of 200 |
| Samsung | 188 | 153 | 34 | 1 | 187 of 187 |
| Kyocera | 164 | 161 | 3 | 0 | 164 of 164 |
| Xerox | 160 | 139 | 15 | 6 | 154 of 154 |
| Brother | 155 | 143 | 8 | 4 | 146 of 151 |
| Oki | 103 | 74 | 27 | 2 | 100 of 101 |
| Toshiba | 55 | 55 | 0 | 0 | 55 of 55 |
| Oce | 52 | 52 | 0 | 0 | 51 of 52 |
| Konica Minolta | 37 | 21 | 16 | 0 | 37 of 37 |
| Panasonic | 37 | 32 | 0 | 5 | 32 of 32 |
| NEC | 32 | 23 | 6 | 3 | 29 of 29 |
| Apple | 22 | 12 | 10 | 0 | 22 of 22 |
| Minolta | 22 | 9 | 11 | 2 | 20 of 20 |
| IBM | 20 | 20 | 0 | 0 | 19 of 20 |
| Tektronix | 16 | 12 | 4 | 0 | 16 of 16 |
| Generic | 13 | 10 | 3 | 0 | 13 of 13 |
| Kodak | 13 | 2 | 11 | 0 | 13 of 13 |
| DEC | 12 | 6 | 6 | 0 | 12 of 12 |
| Dymo | 10 | 10 | 0 | 0 | 10 of 10 |
| Olympus | 10 | 0 | 9 | 1 | 9 of 9 |
| Seiko | 10 | 1 | 9 | 0 | 10 of 10 |
| Star | 10 | 7 | 2 | 1 | 9 of 9 |
| Alps | 9 | 0 | 9 | 0 | 9 of 9 |
| Fujitsu | 9 | 4 | 5 | 0 | 9 of 9 |
| Dell | 8 | 4 | 4 | 0 | 8 of 8 |
| Texas Instruments | 8 | 8 | 0 | 0 | 8 of 8 |
| Citizen | 6 | 6 | 0 | 0 | 6 of 6 |
| Fuji Xerox | 5 | 1 | 4 | 0 | 5 of 5 |
| Olivetti | 5 | 4 | 1 | 0 | 5 of 5 |
| QMS | 5 | 4 | 0 | 1 | 4 of 4 |
| Compaq | 4 | 0 | 4 | 0 | 4 of 4 |
| Genicom | 4 | 4 | 0 | 0 | 4 of 4 |
| Casio | 3 | 0 | 3 | 0 | 3 of 3 |
| InfoPrint | 3 | 3 | 0 | 0 | 3 of 3 |
| Sony | 3 | 1 | 2 | 0 | 3 of 3 |
| Tally | 3 | 3 | 0 | 0 | 3 of 3 |
| Xante | 3 | 3 | 0 | 0 | 3 of 3 |
| Avery | 2 | 2 | 0 | 0 | 2 of 2 |
| Fujifilm | 2 | 0 | 2 | 0 | 2 of 2 |
| Pentax | 2 | 0 | 2 | 0 | 2 of 2 |
| Anitech | 1 | 1 | 0 | 0 | 1 of 1 |
| CalComp | 1 | 1 | 0 | 0 | 0 of 1 |
| CItoh | 1 | 1 | 0 | 0 | 1 of 1 |
| Heidelberg | 1 | 1 | 0 | 0 | 1 of 1 |
| Hitachi | 1 | 1 | 0 | 0 | 1 of 1 |
| Imagen | 1 | 0 | 1 | 0 | 1 of 1 |
| Imagistics | 1 | 1 | 0 | 0 | 1 of 1 |
| LaserMaster | 1 | 0 | 0 | 1 | nothing to compare |
| Mitsubishi | 1 | 0 | 1 | 0 | 1 of 1 |
| PCPI | 1 | 1 | 0 | 0 | 1 of 1 |
| Printrex | 1 | 0 | 0 | 1 | nothing to compare |
| Raven | 1 | 1 | 0 | 0 | 1 of 1 |
| SiPix | 1 | 0 | 1 | 0 | 1 of 1 |

## Label printers looked up by hand

The database has almost no label printers, so one model of each of these 12 brands was looked up. Each page agrees with the guide.

| Brand | Model | Languages on the page | Whose page |
| --- | --- | --- | --- |
| Argox | CP-2140EX Pro | PPLA, PPLB, PPLZ | [Maker](https://www.argox.com/docfile/brochure/CP-2140EX%20Pro%20brochure%20en%20v2.4.pdf) |
| Arkscan | 2054N | TSPL, EPL, ZPL, DPL | [Maker](https://www.arkscan.com/product/shipping-label-printer/shipping-label-printer/2054n-thermal-shipping-label-printer) |
| Bixolon | XL5-40 | SLCS, BPL-Z (ZPL II), BPL-E (EPL) | [Maker](https://www.bixolon.com/_upload/product/BR_XL5-40_EN_JAN22_V1[0].pdf) |
| Citizen | CL-S521 | ZPL II, Datamax, switches by itself | [Maker](https://www.citizen-systems.com/en/products/printer/label/cl-s521/) |
| GoDEX | EZ2250i | EZPL, GEPL, GZPL, switches by itself | [Maker's manual](https://www.koncept-l.pl/file/19841/godex-ez2250i-ez2350i-user-manual-en.pdf) |
| Honeywell | PC42t | ESim (EPL), ZSim (ZPL II), DPL, Direct Protocol | [Maker](https://sps.honeywell.com/us/en/products/productivity/printers/desktop/pc42t-desktop-thermal-transfer-barcode-printer) |
| iDPRT | SP410 | TSPL | [Maker](https://hr.idprt.com/Products/4x6-Shipping-Label-Printer.html) |
| Munbyn | ITPP941 | TSPL | [Maker](https://pos.munbyn.com/munbyn-itpp941-series-thermal-label-printer) |
| Polono | PL60 | TSPL (it is an HPRT N41 inside) | [A programmer who wrote a driver for it](https://dans-blog.pages.dev/articles/writing-a-printer-driver-in-javascript.html) |
| Postek | all | PPLE; its N, q, Q, D and GW commands match EPL2 | [Maker's manual](https://www.manualslib.com/manual/923085/Postek-Pple.html) |
| Rollo | X1038 | TSPL | [The LPrint driver](https://github.com/michaelrsweet/lprint) |
| Xprinter | XP-420B | TSPL, EPL, ZPL, DPL | [A shop](https://egyptlaptop.com/xprinter-xp-420b-barcode-printer) |

## Not checked

These brands are in neither list above. Their answers come from how these families usually work. Treat them as a good first guess.

| Usual answer | Brands |
| --- | --- |
| A borrowed driver | Afinia, Aurora, Avery Dennison, Avision, Brady, Carl Valentin, Ciaat, Cognitive, Colorspan, Copal, Datacard, Deli, DNP, Duplo, Durst, Edikio, EFI, Entrust, Evolis, Fargo, Founder, G&G, Gerber, Hannto, HellermannTyton, HiTi, Huawei, Ideal, IDP, Katusha, King Jim, Kornit, Kroy, Lenovo, Logopak, Magicard, Matica, Max Letatwin, Microcom, Mimaki, Monarch, Nidec, Nisca, Noritsu, Novexx, Panduit, Pantum, Partex, Paxar, Phoenix Contact, Pointman, Primera, Riso, Roland, Sagem, Sawgrass, Screen, Shinko, Sinfonia, Stryker, Swecoin, Swiftcolor, Toec, Ultra Electronics, Versatec, VIPColor, Vutek, Weber Marking, Weidmueller, Xiaomi |
| ESC/POS receipt | Aures, Axiohm, Bematech, Black Copper, Cashino, Core Innovations, Custom, Daruma, Datecs, Elgin, Epos Now, Everycom, Firich, Goojprt, Gprinter, Hengstler, Hoin, HSPOS, iMin, Infinite Peripherals, Ithaca, Logic Controls, Masung, Metapace, Milestone, Nanoptix, NCR, Netum, NGX, Nippon Primex, OCOM, Partner Tech, POS-X, Posiflex, Pyramid, Retsol, Rongta, Sam4s, Sewoo, SNBC, SPRT, Sunmi, Telpo, TransAct, Tysso, Urovo, Volcora, Wincor, Woosim, Zjiang, Zonerich, Zywell |
| Plain text | Anadex, Bull, Burroughs, Centronics, Daisywriter, Data General, Diablo, Dynax, Facit, Integral Data Systems, Juki, Nakajima, Nixdorf, Olympia, Philips, Qume, Siemens, Silver Reed, Smith Corona, Transtar, Unisys, Wang |
| PostScript | Agfa, Compugraphic, Creo, Dataproducts, Digimaster, Fiery, GCC, Indigo, Linotronic, Linotype, NewGen, Printware, Scitex, Splash, Varityper, Xeikon |
| Epson ESC/P, 9-pin or IBM Proprinter | Amstrad, Compuprint, Kaga, Lipi, Mannesmann, Micronics, Printek, PSi, Riteman, Seikosha, Shinwa, Tandy, Taxan, TVS, WeP |
| TSC TSPL or Zebra ZPL II | Asprink, Beeprt, HPRT, Itari, Jadens, Jiose, K Comer, LabelRange, MFLabel, Offnova, Omezizy, TSC, Vretti, Wasp |
| HP-GL pen plotter | Houston Instrument, Ioline, Liyu, Mutoh, Redsail, Refine, Secabo, Seikitech, Summa, Summagraphics, USCutter, Vevor, Zund |
| PCL 6 / PCL XL or HP PCL 5 | Danka, Murata, Muratec, Pitney Bowes, Sindoh, Source Technologies, Triumph-Adler, Troy, Utax |
| Braille embosser (BRF) | American Thermoform, Braillo, Enabling Technologies, Harpo, Index Braille, Nippon Telesoft, Thiel, ViewPlus |
| Epson ESC/P, 24-pin or IBM Proprinter | Dascom, Jolimark, Nantian |
| TSC TSPL or Zebra ZPL II, but not for every model | Nelko, Phomemo |
| Graphtec GP-GL pen plotter or HP-GL pen plotter | Graphtec, Watanabe |
| FGL (tickets) | Boca, Practical Automation |
| Cab JScript or Zebra ZPL II | cab, Tharo |
| HP-GL/2 + RTL (large format) or PostScript | Encad, KIP |
| Epson ESC/P, 9-pin or IBM Proprinter, but not for every model | Commodore |
| IBM Proprinter or Epson ESC/P, 9-pin | Printronix |
| Zebra ZPL II or Eltron EPL2 | Zebra |
| Teletype | Teletype |
| Apple ImageWriter / C.Itoh 8510 | C.Itoh |
| Graphtec GP-GL pen plotter | Silhouette |
| Niimbot | Niimbot |
| PeriPage | Peripage |
| Paperang | Paperang |
| JPEG, but not for every model | Polaroid |
| Cat printer | Cat printer |
| SATO SBPL | SATO |
| Not possible: it is made for its maker's phone app | Katasymbol, Kodak Step, LG, Liene, Lifeprint, Luck Jingle, Makeid, Marklife, Memobird, Poooli, Supvan, Vixic |
| Not possible: this is a 3D printer | Anycubic, Bambu Lab, Creality, Elegoo, Flashforge, Formlabs, MakerBot, Prusa, Qidi, Sovol, Stratasys, Ultimaker |
| Not possible: this machine marks products on a line and is run from its maker's program | Citronix, Domino, Imaje, KGK, Leibinger, Linx, Markem, Matthews, Rea Jet, Squid Ink, Videojet |
| Not possible: it plugs into a home computer's own bus, which no modern computer has | Alphacom, Atari, Coleco, Mattel, Sinclair, Timex |
| Not possible: a franking machine | Francotyp, Hasler, Neopost, Quadient |
| Not possible: a medical imager that takes jobs by DICOM, a hospital protocol that Printglot does not speak | Carestream, Codonics, Drystar, DryView |
| Not possible: this is a cutter that only works with its maker's program | Cricut, Pazzles, ScanNCut, Sizzix |
| Not possible: mobile receipt printers with their own graphics commands, which Printglot does not speak | Blue Bamboo, Extech, Martel |
| Not possible: a pen plotter with its own motor commands | AxiDraw, Bantam Tools, NextDraw |
| Not possible: airline printers speak AEA or their maker's language, which are not public | IER, Unimark, Vidtronix |
