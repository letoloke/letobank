"""One LetoBank per user; later launches talk to the running copy."""

from __future__ import annotations

import unittest
import uuid

from PySide6.QtCore import QLockFile
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from unittest import mock

from contapy.single_instance import SingleInstance


def mock_send_false(instance):
    return mock.patch.object(instance, "_send", return_value=False)


class SingleInstanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.name = f"letobank-test-{uuid.uuid4().hex}"
        self.instance = SingleInstance(self.name)
        self.addCleanup(self.instance.close)

    def test_second_copy_is_rejected(self) -> None:
        self.assertTrue(self.instance.acquire())
        second = SingleInstance(self.name)
        self.assertFalse(second.acquire())

    def test_requested_database_is_forwarded(self) -> None:
        self.assertTrue(self.instance.acquire())
        received: list[object] = []
        self.instance.activation_requested.connect(received.append)
        second = SingleInstance(self.name)

        self.assertFalse(second.acquire("/tmp/example.db"))

        for _ in range(100):
            self.app.processEvents()
            if received:
                break
            QTest.qWait(5)
        self.assertEqual(received, ["/tmp/example.db"])

    def test_external_lock_blocks_acquire_even_without_a_listening_server(self) -> None:
        blocker = QLockFile(str(self.instance.lock_path))
        self.assertTrue(blocker.tryLock(0))
        self.addCleanup(blocker.unlock)
        second = SingleInstance(self.name)
        self.addCleanup(second.close)
        with mock_send_false(second):
            self.assertFalse(second.acquire())

    def test_closed_instance_releases_the_lock(self) -> None:
        self.assertTrue(self.instance.acquire())
        self.instance.close()
        replacement = SingleInstance(self.name)
        self.addCleanup(replacement.close)
        self.assertTrue(replacement.acquire())

    def test_plain_relaunch_forwards_no_database(self) -> None:
        self.assertTrue(self.instance.acquire())
        received: list[object] = []
        self.instance.activation_requested.connect(received.append)
        second = SingleInstance(self.name)

        self.assertFalse(second.acquire())

        for _ in range(100):
            self.app.processEvents()
            if received:
                break
            QTest.qWait(5)
        self.assertEqual(received, [None])


if __name__ == "__main__":
    unittest.main()
