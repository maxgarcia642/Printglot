"""Nothing that arrives from outside may break the program.

Print servers sit on networks with other people's devices, and they read what printers, phones
and files say.  hostile.py sends each reader damaged, random and ill-typed input.  A reader may
refuse it in its own proper way; any other error fails the test and names the line.
"""
import random

import pytest

import hostile
import odd_pages


@pytest.mark.parametrize("target", sorted(hostile.TARGETS))
def test_hostile_input(target, monkeypatch):
    monkeypatch.setattr(hostile, "N", 600)
    hostile.found.clear()
    hostile.TARGETS[target](random.Random(20261223))
    what = ["%s in %s line %d: %s" % (kind, where, line, text) for (_, kind, where, line), (text, _) in hostile.found.items()]
    hostile.found.clear()
    assert not what, "\n".join(what)


@pytest.mark.parametrize("language", odd_pages.OWN)
def test_odd_pages_and_settings(language):
    """A page of one dot, tape set as wide as a sheet, settings that are words: print it or say no plainly."""
    odd_pages.found.clear()
    odd_pages.run(language, 4, seed=20261223)
    what = ["%s in %s line %d: %s\n    %s" % (kind, where, line, text, job)
            for (_, kind, where, line), (text, job) in odd_pages.found.items()]
    odd_pages.found.clear()
    assert not what, "\n".join(what)
