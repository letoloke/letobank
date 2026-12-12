"""Global theme stylesheet rules."""

from __future__ import annotations

import unittest

from contapy.theme import C, stylesheet


class CheckboxFocusStylesheetTests(unittest.TestCase):
    def test_focused_indicator_uses_the_hover_border(self) -> None:
        css = stylesheet()
        focus_selector = "QCheckBox::indicator:focus"
        checked_selector = "QCheckBox::indicator:checked"

        self.assertIn(focus_selector, css)
        self.assertNotIn("QCheckBox:focus::indicator", css)
        self.assertLess(
            css.index(checked_selector),
            css.index(focus_selector),
        )

        rule = css.split(focus_selector, 1)[1].split("}", 1)[0]
        self.assertIn(f"border-color: {C.CHECK_HOVER};", rule)


if __name__ == "__main__":
    unittest.main()
