"""User-facing errors shared by the local reader components."""


class ReaderError(Exception):
    """A request could not be completed. Its message is safe to display."""
