"""Errors that carry a plain-language message for the person printing."""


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
