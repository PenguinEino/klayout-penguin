# SPDX-License-Identifier: GPL-3.0-or-later
"""Work for the first motions of a gesture, done in the pause right after the click.

It only fills what a motion would otherwise compute itself. A motion that comes earlier does
not wait for it, and nothing that a motion shows or a click checks depends on it.
"""
from .tech import pya


class Ahead:
    """Runs a generator, one step for each turn of the event loop, so that input gets its turn in between."""

    def __init__(self):
        self.steps = None
        self.timer = pya.QTimer()
        self.timer.singleShot = True
        self.timer.timeout += self._tick

    def ask(self, steps):
        self.steps = steps
        self.timer.start(0)

    def stop(self):
        self.timer.stop()
        self.steps = None

    def _tick(self):
        steps = self.steps
        if steps is None:
            return
        try:
            next(steps)
        except StopIteration:
            self.stop()
        except Exception as exc:
            # The motion tries the same again and says what is wrong.
            self.stop()
            pya.Logger.info(f"Nothing prepared · {exc}")
        else:
            if self.steps is steps:
                self.timer.start(0)
