"""The update command pulls main and refreshes the per-user install."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class UpdateScriptTests(unittest.TestCase):
    def test_update_script_is_executable(self) -> None:
        path = REPO / "update.sh"
        self.assertTrue(path.is_file())
        self.assertTrue(os.access(path, os.X_OK))

    def test_update_script_only_fast_forwards_main(self) -> None:
        text = (REPO / "update.sh").read_text(encoding="utf-8")
        self.assertIn("--check", text)
        self.assertIn("origin/main", text)
        self.assertIn("--ff-only", text)

    def test_install_and_uninstall_manage_the_update_command(self) -> None:
        install = (REPO / "install.sh").read_text(encoding="utf-8")
        uninstall = (REPO / "uninstall.sh").read_text(encoding="utf-8")
        self.assertIn("letobank-update", install)
        self.assertIn("letobank-update", uninstall)


if __name__ == "__main__":
    unittest.main()
