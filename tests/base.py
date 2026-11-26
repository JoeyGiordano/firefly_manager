"""Shared test base: isolated temp data dirs + repo + fake Firefly."""
import tempfile
import unittest
from pathlib import Path

import settings
from firefly.metadata import MetadataStore
from services.batch_service import BatchService
from storage.repository import Repository
from tests.fixtures import FakeFirefly


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._saved = {k: getattr(settings, k) for k in ("PENDING_BATCHES_DIR", "PROCESSED_DIR", "REJECTED_DIR", "DATA_DIR")}
        settings.DATA_DIR = self.tmp
        settings.PENDING_BATCHES_DIR = self.tmp / "pending"
        settings.PROCESSED_DIR = self.tmp / "processed"
        settings.REJECTED_DIR = self.tmp / "rejected"
        self.repo = Repository(self.tmp / "t.db")
        self.fake = FakeFirefly()
        self.metadata = MetadataStore(lambda: self.fake)
        self.service = BatchService(self.repo, self.metadata)

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(settings, k, v)

    def make_batch(self, files: list[tuple[Path, str]]) -> str:
        bid = self.service.create_batch()
        for path, source in files:
            fid = self.service.add_file(bid, path.name, path.read_bytes())["id"]
            self.service.set_file_source(bid, fid, source)
        self.service.prepare(bid)
        return bid
