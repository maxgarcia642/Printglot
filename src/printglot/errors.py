"""Errors that carry a plain-language message for the person printing."""
import sys

# For a printer that does not answer.  Since macOS 15, a program that starts at login needs the user's permission for the network.
CHECK = "Check that it is on and connected." + (
    " On macOS 15 or later, also check that System Settings, Privacy & Security, Local Network allows Printglot or Python." if sys.platform == "darwin" else "")
REFUSED = ("macOS does not let Printglot use your local network. It cannot find printers there, and other devices cannot find the ones here. "
           "Open System Settings, Privacy & Security, Local Network, and switch on Printglot or Python.")


class PrintglotError(Exception):
    """Base class.  str(error) is always safe to show to a user."""


class DocumentError(PrintglotError):
    """The document cannot be read or converted."""


class LanguageError(PrintglotError):
    """The page cannot be expressed in the printer's language."""


class Unreachable(PrintglotError):
    """Nothing has been sent yet, so it is safe to try again."""


class SendFailed(PrintglotError):
    """The link broke after data was sent.  Retrying could print twice."""


class Canceled(PrintglotError):
    """The user canceled the job."""
