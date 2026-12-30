import json
import os
import platform
import socket
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path[:0] = [os.path.join(HERE, "..", "src"), HERE]

EVIDENCE = {}


@pytest.fixture
def sample():
    return os.path.join(HERE, "fixtures", "sample.pdf")


@pytest.fixture(autouse=True)
def no_name_server(monkeypatch):
    """Looking up its own name can take a Mac half a minute, and Python's web server does that for every pretend printer."""
    monkeypatch.setattr(socket, "getfqdn", lambda name="": name or "localhost")


@pytest.fixture(autouse=True)
def first_byte(monkeypatch):
    """Every connection has to call begin() before its first byte leaves, and not leave that to the count of bytes sent."""
    from printglot.transports import Sending
    plain = Sending.sent

    def count(self, n):
        who = sys._getframe(1).f_globals["__name__"]
        assert self.begun or not n or not who.startswith(("printglot.transports", "printglot.ipp")), who + " sent before begin()"
        plain.fset(self, n)
    monkeypatch.setattr(Sending, "sent", property(plain.fget, count))


@pytest.fixture
def evidence(request):
    """Record what actually checked an encoder.  Only a passing test may call this last.

    independent: software somebody else wrote read our output.
    second_driver: our decoder read the output of a driver somebody else wrote.
    """
    def note(lang, checker, result, independent=False, second_driver=False):
        record(lang, checker, result, request.node.nodeid, independent, second_driver)
    return note


def record(key, checker, result, test, independent=False, second_driver=False):
    from printglot import __version__
    EVIDENCE.setdefault(key, []).append(
        {"checked_with": checker, "result": result, "independent_software": independent,
         "second_driver": second_driver, "test": test, "version": __version__})


def pytest_addoption(parser):
    parser.addoption("--write-evidence", metavar="FILE",
                     help="if every test passes, save what checked each language, for scripts/make_coverage.py")


def this_system():
    """The name that a Linux gives itself, or something like Windows 11 or macOS-26.7.3."""
    if sys.platform == "win32":                              # an older Python calls every newer Windows Windows 10
        v = sys.getwindowsversion()
        names = [(22000, "11"), (0, "10")] if v.product_type == 1 else [
            (26100, "Server 2025"), (20348, "Server 2022"), (17763, "Server 2019"), (0, "Server 2016")]
        return "Windows " + next(name for build, name in names if v.build >= build)
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            return dict(line.strip().split("=", 1) for line in f if "=" in line)["PRETTY_NAME"].strip('"')
    except (OSError, LookupError):
        return platform.platform(terse=True)


def pytest_sessionfinish(session, exitstatus):
    path = session.config.getoption("--write-evidence")
    if path and exitstatus == 0:
        stats = session.config.pluginmanager.get_plugin("terminalreporter").stats
        system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
        if "deselected" not in stats and all(map(os.path.isdir, session.config.args)):       # these were all the tests there are
            record("tests:" + system, "%s, Python %s" % (this_system(), platform.python_version()),
                   "%d passed, %d skipped for want of a tool or a system" % (len(stats.get("passed", [])), len(stats.get("skipped", []))), "tests")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(EVIDENCE, f, indent=1, sort_keys=True)
            f.write("\n")
