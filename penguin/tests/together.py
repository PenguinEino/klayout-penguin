# SPDX-License-Identifier: GPL-3.0-or-later
"""Run independent official checks side by side.

Every check still runs, from the beginning and on its own files. Only the waiting is shared.
The results are judged in the order in which the checks were given.
PENGUIN_DECKS limits how many run at once. By default fewer when suites run side by side already.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import os
import time

from penguin import verify

_ALONE = os.environ.get("PENGUIN_JOBS", "1") == "1"
LIMIT = int(os.environ.get("PENGUIN_DECKS") or (3 if _ALONE else min(6, max(2, os.cpu_count() // 8))))


def in_order(work, items, judge):
    """Call work(*item) in threads and judge(result, *item) here. Work must not use pya."""
    with ThreadPoolExecutor(LIMIT) as pool:
        futures = [(pool.submit(work, *item), item) for item in items]
        try:
            for future, item in futures:
                judge(future.result(), *item)
        finally:
            for future, _ in futures:
                future.cancel()


class Verifications:
    """verify.run for several layouts. The input of each one is written at once, as verify.run does.

    ``judge`` gets the result. ``finish`` waits for all of them.
    """
    def __init__(self):
        self.waiting, self.running = deque(), []

    def finish(self):
        while self.waiting:
            self._step()

    def cancel(self):
        for job in self.running:
            job.cancel()

    def run(self, top, project, folder, judge):
        while len(self.running) >= LIMIT:
            self._step()
        job = verify.Job(top, project, folder)
        self.running.append(job)
        self.waiting.append((job, judge))

    def _step(self):
        try:
            for job in list(self.running):
                if job.poll():
                    self.running.remove(job)
            while self.waiting and self.waiting[0][0].result:
                job, judge = self.waiting.popleft()
                judge(job.result)
        except BaseException:
            self.cancel()
            raise
        if self.running:
            time.sleep(.02)
