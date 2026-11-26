"""One reader class per import source. Register new readers in READERS."""
from processing.source_readers.truist_checking import TruistCheckingReader
from processing.source_readers.truist_credit_card import TruistCreditCardReader
from processing.source_readers.truist_mma import TruistMMAReader
from processing.source_readers.venmo import VenmoReader

# Name used in settings.SOURCES[...]["reader"] -> class
READERS = {
    "TruistCheckingReader": TruistCheckingReader,
    "TruistMMAReader": TruistMMAReader,
    "TruistCreditCardReader": TruistCreditCardReader,
    "VenmoReader": VenmoReader,
}
