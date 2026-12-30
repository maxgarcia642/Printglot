"""Writes docs/coverage.md from the program's own lists and the test evidence.

    python scripts/make_coverage.py [FILE ...]

Each FILE comes from  python -m pytest --write-evidence FILE  on one computer.  What it holds is put into
docs/test-evidence.json first.  No computer has every tool, so an entry stays until its test has run again somewhere.
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from printglot import __version__, langs                       # noqa: E402
from printglot.transports import transports                    # noqa: E402

STORE = ROOT / "docs" / "test-evidence.json"


def still_there(test):
    path, _, name = test.partition("::")
    return (ROOT / path).is_dir() or (ROOT / path).is_file() and "def %s(" % name.split("[")[0] in (ROOT / path).read_text(encoding="utf-8")


def put_together(stored, runs):
    """What these runs found, and from the stored entries those whose test was not among them."""
    fresh = {(key, e["test"]) for run in runs for key in run for e in run[key]}
    out = {key: [e for e in stored[key] if (key, e["test"]) not in fresh and still_there(e["test"])] for key in stored}
    for run in runs:
        for key in run:
            out.setdefault(key, []).extend(e for e in run[key] if e not in out.get(key, []))
    return {key: out[key] for key in out if out[key]}


evidence = json.loads(STORE.read_text(encoding="utf-8"))
if sys.argv[1:]:
    evidence = put_together(evidence, [json.loads(pathlib.Path(f).read_text(encoding="utf-8")) for f in sys.argv[1:]])
    with open(STORE, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(evidence, indent=1, sort_keys=True) + "\n")
NAMES = {"tests:windows": "The whole test suite on Windows", "tests:macos": "The whole test suite on macOS",
         "tests:linux": "The whole test suite on Linux",
         "windows:raw-queue": "Raw data through a Windows print queue", "windows:driver": "Pages drawn through a Windows driver",
         "windows:com-lpt": "COM and LPT ports", "windows:service": "The service tests under Wine",
         "windows:no-console": "The service without a console window, as the installer starts it",
         "ipp-server": "The virtual printer that computers and phones see",
         "intake:socket": "Receiving on port 9100", "intake:lpd": "Receiving over LPD", "bonjour": "Bonjour announcements",
         "snmp": "SNMP questions to network printers"}


def checks(key):
    """(what checked it, strongest first; how strong: 2 other software, 1 proven decoder, 0 own decoder)"""
    entries = sorted(evidence.get(key, []), key=best_first, reverse=True)
    seen = {}
    for e in entries:
        text = "%s: %s" % (e["checked_with"], e["result"])
        seen.setdefault(text[0].upper() + text[1:], e["version"])        # the newest, if several say the same
    texts = [text + ("" if version == __version__ else " (version %s)" % version) for text, version in seen.items()]
    return texts, strength(entries[0]) if entries else 0


def strength(e):
    return 2 if e["independent_software"] else 1 if e.get("second_driver") else 0


def best_first(e):
    return strength(e), e["version"] == __version__


def row(*cells):
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


out = ["# Coverage", "",
       "Made by `python scripts/make_coverage.py` for version %s. The checks come from `docs/test-evidence.json`, which the test "
       "suite writes only when every test passes. A version in brackets means that the check needs a tool which was not at hand "
       "since. **None of this has been printed on a physical printer.**" % __version__, "",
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
