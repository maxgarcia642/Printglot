"""Writes docs/coverage.md from the program's own lists and the test evidence."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from printglot import __version__, langs                       # noqa: E402
from printglot.transports import transports                    # noqa: E402

evidence = json.loads((ROOT / "docs" / "test-evidence.json").read_text(encoding="utf-8"))
NAMES = {"windows:raw-queue": "Raw data through a Windows print queue", "windows:driver": "Pages drawn through a Windows driver",
         "windows:com-lpt": "COM and LPT ports", "windows:service": "The service tests",
         "windows:no-console": "The service without a console window, as the installer starts it",
         "ipp-server": "The virtual printer that computers and phones see",
         "intake:socket": "Receiving on port 9100", "intake:lpd": "Receiving over LPD", "bonjour": "Bonjour announcements",
         "snmp": "SNMP questions to network printers"}


def checks(key):
    """(what checked it, strongest first; how strong: 2 other software, 1 proven decoder, 0 own decoder)"""
    entries = sorted(evidence.get(key, []), key=strength, reverse=True)
    seen = []
    for e in entries:
        text = "%s: %s" % (e["checked_with"], e["result"])
        text = text[0].upper() + text[1:]
        if text not in seen:
            seen.append(text)
    return seen, strength(entries[0]) if entries else 0


def strength(e):
    return 2 if e["independent_software"] else 1 if e.get("second_driver") else 0


def row(*cells):
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


out = ["# Coverage", "",
       "Made by `python scripts/make_coverage.py` for version %s. The checks come from `docs/test-evidence.json`, which the test "
       "suite writes only when every test passes. **None of this has been printed on a physical printer.**" % __version__, "",
       "- **Other software:** the output was read back, or produced identically, by a program somebody else wrote, such as "
       "Ghostscript or CUPS.",
       "- **Proven decoder:** it was read back by a decoder written for this project, and that same decoder also reads what "
       "somebody else made, with every dot right: a printer driver's output, a recorded job, or the example in the maker's manual.",
       "- **Own decoder:** only a decoder written for this project from the published format read it. That catches slips in "
       "the encoder, but not a misreading of the manual.", "", "## Printer languages", ""]
group = None
tally = [0, 0, 0]
for x in langs.everything():
    if x.group != group:
        group = x.group
        out += ["", "### " + group, "", row("ID", "Language", "Printers", "Checked by"), row(*["---"] * 4)]
    seen, level = checks(x.id)
    if seen:
        tally[level] += 1
    label = "**Not tested**" if not seen else ("Own decoder. ", "Proven decoder. ", "Other software. ")[level] + \
        "; ".join(seen[:3]) + ("; and %d more" % (len(seen) - 3) if len(seen) > 3 else "") + "."
    out.append(row("`%s`" % x.id, x.title, x.examples, label))
total = len(langs.everything())
out[4:4] = ["Of %d languages, %d were checked by other software, %d by a decoder proven on what somebody else made, and %d only "
            "by our own decoder.%s" % (total, tally[2], tally[1], tally[0], "" if sum(tally) == total else
                                      " %d have no test." % (total - sum(tally))), ""]
out += ["", "## Connections", "", row("Address", "Connection", "Checked by"), row(*["---"] * 3)]
for scheme, t in transports().items():
    seen, _ = checks("connection:" + scheme)
    note = {"usb": "Not tested: no USB printer was available",
            "bluetooth": "Not tested: no Bluetooth device was available", "file": "Used by most tests",
            "parallel": "The LPT port under Wine; the Linux device was not available"}.get(scheme, "**Not tested**")
    out.append(row("`%s://`" % scheme, t.title, ("; ".join(seen[:4]) if seen else note) + "."))
out += ["", "## Service and Windows", "", row("Part", "Checked by"), row("---", "---")]
for key, title in NAMES.items():
    seen, _ = checks(key)
    out.append(row(title, ("; ".join(seen) if seen else "**Not tested**") + "."))
with open(ROOT / "docs" / "coverage.md", "w", encoding="utf-8", newline="\n") as f:      # the same bytes on every system
    f.write("\n".join(out) + "\n")
print("docs/coverage.md: %d languages: %d other software, %d proven decoder, %d own decoder" % (total, *tally[::-1]))
