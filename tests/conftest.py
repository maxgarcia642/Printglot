import json
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path[:0] = [os.path.join(HERE, "..", "src"), HERE]

EVIDENCE = {}


@pytest.fixture
def sample():
    return os.path.join(HERE, "fixtures", "sample.pdf")


@pytest.fixture
def evidence(request):
    """Record what actually checked an encoder.  Only a passing test may call this last.

    independent: software somebody else wrote read our output.
    second_driver: our decoder read the output of a driver somebody else wrote.
    """
    def note(lang, checker, result, independent=False, second_driver=False):
        EVIDENCE.setdefault(lang, []).append(
            {"checked_with": checker, "result": result, "independent_software": independent,
             "second_driver": second_driver, "test": request.node.nodeid})
    return note


def pytest_addoption(parser):
    parser.addoption("--write-evidence", action="store_true",
                     help="save docs/test-evidence.json from this run's passing tests")


def pytest_sessionfinish(session, exitstatus):
    if session.config.getoption("--write-evidence") and exitstatus == 0 and EVIDENCE:
        path = os.path.join(HERE, "..", "docs", "test-evidence.json")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(EVIDENCE, f, indent=1, sort_keys=True)
