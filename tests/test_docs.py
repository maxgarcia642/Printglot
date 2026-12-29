"""The documentation must not promise what the program does not do."""
import json
import os
import pathlib
import re
import shlex

import pytest

from printglot import __version__, cli, guide, langs
from printglot.config import Store
from printglot.media import lookup
from printglot.transports import open_transport, transports

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILES = [ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted((ROOT / "docs").glob("*.md"))]


def commands():
    for f in FILES:
        for block in re.findall(r"```(?:sh)\n(.*?)```", f.read_text(encoding="utf-8"), re.S):
            for line in block.splitlines():
                if line.startswith("printglot "):
                    yield f.name, line
        for line in re.findall(r"`(printglot [^`]+)`", f.read_text(encoding="utf-8")):
            yield f.name, line


def here(uri):
    """The same kind of address on this computer.  The examples name ports the way Linux does."""
    if os.name != "nt":
        return uri
    return re.sub(r"^serial:///dev/\w+", "serial://COM3", re.sub(r"^parallel:///dev/\w+", "parallel://LPT1", uri))


@pytest.mark.parametrize("where,line", list(commands()))
def test_every_command_in_the_docs_is_valid(where, line):
    try:
        a = cli.parser().parse_args(shlex.split(line)[1:])
    except SystemExit as e:                          # --version and --help print something and stop
        assert e.code == 0
        return
    if getattr(a, "language", None) not in (None, "ID"):
        assert langs.get(a.language)
        for item in getattr(a, "option", None) or []:
            assert item.split("=")[0] in langs.get(a.language).options, item
    if getattr(a, "uri", None):
        open_transport(here(a.uri))
    if getattr(a, "media", None):
        lookup(a.media)


def test_links_between_documents_work():
    for f in FILES:
        for target in re.findall(r"\]\((?!https?:)([^)#]+)?(?:#([\w-]+))?\)", f.read_text(encoding="utf-8")):
            other = (f.parent / target[0]).resolve() if target[0] else f
            assert other.exists(), "%s links to %s" % (f.name, target[0])
            if target[1]:
                heads = [re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-")
                         for h in re.findall(r"^#+ (.+)$", other.read_text(encoding="utf-8"), re.M)]
                assert target[1] in heads, "%s has no heading %s" % (other.name, target[1])


def test_numbers_in_the_readme_match_the_program():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "covers %d printer languages" % len(langs.everything()) in text
    assert "over %d kinds of connection" % len(transports()) in text
    assert "(%d encoders)" % len(langs.everything()) in text


def test_the_numbers_about_brands_match_the_measurement():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    m = json.loads((ROOT / "docs" / "brands.json").read_text(encoding="utf-8"))
    assert "knows %d brands" % guide.count() in text
    assert "Of the %s printers from %d brands" % (format(m["models"], ","), len(m["brands"])) in text
    for key, words in (("own", "a language they take"), ("borrowed", "a driver somebody else wrote"), ("neither", "Neither")):
        share = "under 1%" if m[key] < m["models"] / 100 else "%.0f%%" % (100 * m[key] / m["models"])
        assert re.search(r"%s \| %s \(%s\)" % (words, format(m[key], ","), share), text), key
    assert "%d of the %s models" % (m["neither"], format(m["models"], ",")) in text


def test_the_changelog_starts_with_this_version():
    versions = re.findall(r"^## \[([^\]]+)\]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
    assert versions[0] == __version__


def test_data_files_named_in_the_docs_exist(tmp_path):
    known = {f.name for d in ("docs", "tests/fixtures") for f in (ROOT / d).glob("*.json")} | {pathlib.Path(Store(str(tmp_path)).path).name}
    for f in FILES:
        for name in re.findall(r"`[\w./-]*?([\w-]+\.json)`", f.read_text(encoding="utf-8")):
            assert name in known, "%s mentions %s" % (f.name, name)
