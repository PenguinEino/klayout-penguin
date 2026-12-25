# SPDX-License-Identifier: GPL-3.0-or-later
"""The clocks of a busy computer, the same in every run and on every machine."""
from types import SimpleNamespace
from unittest.mock import patch

from penguin import budget


def busy(wall=.04, cpu=.001):
    """Each look at the CPU time finds this many more seconds gone."""
    now = [0, 0]

    def thread_time():
        now[0] += cpu
        now[1] += wall
        return now[0]
    return patch.object(budget, "time", SimpleNamespace(thread_time=thread_time, monotonic=lambda: now[1]))
