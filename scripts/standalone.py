"""Where Printglot starts when it brings its own Python (see build_standalone.py)."""
import os
import sys


def leave_others_alone():
    """Such a build tells the system to look for libraries in its own folder first.

    Programs that Printglot starts, such as Ghostscript or lp, would inherit that and load the wrong ones.
    """
    if os.name == "nt":
        import ctypes
        ctypes.WinDLL("kernel32").SetDllDirectoryW(None)
    elif "LD_LIBRARY_PATH" in os.environ:
        before = os.environ.pop("LD_LIBRARY_PATH_ORIG", "")
        if before:
            os.environ["LD_LIBRARY_PATH"] = before
        else:
            del os.environ["LD_LIBRARY_PATH"]


if __name__ == "__main__":
    from printglot import cli, worker
    leave_others_alone()
    sys.exit(worker.main() if sys.argv[1:] == [worker.WORK] else cli.main())
