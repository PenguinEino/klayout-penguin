# SPDX-License-Identifier: GPL-3.0-or-later
"""Time limits of searches while the user waits.

The answer must not depend on what else the computer does. So a search counts
the CPU time of its own thread. Real time only stops it before the window hangs.
"""
import time

WALL = 5  # Real seconds for each CPU second, on a busy computer.


class Budget:
    def __init__(self, seconds):
        self.cpu = time.thread_time() + seconds
        self.wall = time.monotonic() + WALL * seconds
        self.out = False  # Something was left untried.

    def spent(self):
        self.out = self.out or time.thread_time() > self.cpu or time.monotonic() > self.wall
        return self.out
