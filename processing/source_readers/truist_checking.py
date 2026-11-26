"""Truist Checking (…6814). Signs in the export are already correct; parentheses = negative."""
from processing.source_readers.base import BaseSourceReader


class TruistCheckingReader(BaseSourceReader):
    """Everything is driven by settings.SOURCES['truist_checking']; no overrides needed."""
