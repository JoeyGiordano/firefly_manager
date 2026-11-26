"""Truist Money Market (…6946). Same layout as Checking; also has 'Interest' rows."""
from processing.source_readers.truist_checking import TruistCheckingReader


class TruistMMAReader(TruistCheckingReader):
    """'Interest' is suggested as income by settings.TYPE_SUGGESTION, not here."""
