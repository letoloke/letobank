"""The app deletes its widgets while the QApplication is still alive.

PySide6 6.12 on Python 3.14 can segfault at interpreter exit when a widget
wrapper outlives the QApplication. The check runs in a subprocess so it does
not disturb the shared QApplication used by the other tests.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

SCRIPT = """
import shiboken6
from PySide6.QtWidgets import QApplication, QWidget
from contapy.app import _dispose_windows

app = QApplication([])
window = QWidget()
window.show()
app.processEvents()
print("before", len(app.topLevelWidgets()))
_dispose_windows(app)
print("after", len(app.topLevelWidgets()), shiboken6.isValid(window))
"""


class ShutdownCleanupTests(unittest.TestCase):
    def test_top_level_widgets_are_deleted_before_exit(self) -> None:
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        result = subprocess.run(
            [sys.executable, "-c", SCRIPT],
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("before 1", result.stdout)
        self.assertIn("after 0 False", result.stdout)


if __name__ == "__main__":
    unittest.main()
