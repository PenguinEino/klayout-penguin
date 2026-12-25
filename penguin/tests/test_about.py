# SPDX-License-Identifier: GPL-3.0-or-later
"""The About window: a modified version, where to report, and the notices of KLayout."""
import unittest

import pya

from penguin import ui

ISSUES = "https://github.com/PenguinEino/klayout-penguin/issues"


class About(unittest.TestCase):
    def test_window(self):
        seen = []
        timer = pya.QTimer()

        def read(*_):
            dialog = pya.QApplication.activeModalWidget()
            if dialog is not None:
                timer.stop()
                # An exception here would end KLayout.
                try:
                    seen.append((dialog.windowTitle,
                                 " ".join(w.text for w in dialog.findChildren() if w.inherits("QLabel"))))
                except Exception as error:
                    seen.append((repr(error), ""))
                dialog.reject()

        timer.timeout = read
        timer.start(50)
        ui.panel.window.show()
        ui.panel.window.call_menu("cm_help_about")
        (title, text), = seen
        self.assertEqual(title, "About KLayout Penguin")
        for part in ("KLayout Penguin", "modified version of KLayout 0.30.13", "Not made or endorsed by", ISSUES,
                     "without any warranty", "Matthias K", "Copyright (C) 2006-", "either version 2 of the License"):
            self.assertIn(part, text)
        self.assertNotIn("contact@klayout.de", text)


if not unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(About)).wasSuccessful():
    raise RuntimeError("The About window is wrong")
