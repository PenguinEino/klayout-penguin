# SPDX-License-Identifier: GPL-3.0-or-later
"""Stop just after the real verifier and schematic probes, before consuming a deck."""


def launched(dock):
    job = dock.job
    while job.waiting:
        assert job.waiting.wait(timeout=60) == 0
        dock.check_job()
        assert dock.job is job, dock.status.text
    assert job.process is job.processes[0] and job.stage == 0 and not job.result
    return job
