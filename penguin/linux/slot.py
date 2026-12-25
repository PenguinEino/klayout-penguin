# SPDX-License-Identifier: GPL-3.0-or-later
"""Run one suite when the machine has room for it.

slot.py <directory> <slots> <line> <command...>

All runs on the machine share the lock files of one directory, so the number of
suites side by side stays the same however many runs there are. The locks vanish
with their process. The suites of one run wait in one line. Lines go in the order
of their names, see line(), so a run that began earlier also ends earlier, instead
of all runs ending together at the very end.

With PENGUIN_TIMED=1 the suite judges a speed. A few processor cores, with both their
threads, are kept free of all other suites and builds. Such a suite has one of them to
itself, and waits in a line of its own. It uses none of the slots, so nobody else waits.
"""
import ctypes
import fcntl
import os
import subprocess
import sys
import tempfile
import time

# Below this the services that share the machine could run out of memory.
SPARE_KIB = 12 << 20
# As many suites judge a speed. The slots leave these processors idle anyway, see SLOTS in job.py.
KEPT = 3
# So many seconds later than a full run, a run of named suites still goes first.
AHEAD = 1800


def line(started, urgent, name):
    """The name of the line of a run. The smallest one goes first.

    An urgent run counts as begun AHEAD earlier. It passes the full runs that are new, but not one
    that has waited longer than that, or a steady flow of urgent runs would hold it back forever.
    The 1 is from the time when urgent runs had a 0 and always went first. Runs of old commits still do.
    """
    return f"1-{int(started) - AHEAD * urgent}-{name}"


def cores():
    """The processors for ordinary work, and those of each core kept for a suite that judges a speed."""
    before = os.sched_getaffinity(0)
    os.sched_setaffinity(0, range(4096))  # The kernel leaves only what this container may use.
    usable = os.sched_getaffinity(0)
    os.sched_setaffinity(0, before)
    whole = set()
    for number in usable:
        with open(f"/sys/devices/system/cpu/cpu{number}/topology/thread_siblings_list") as file:
            parts = [part.split("-") for part in file.read().strip().split(",")]
        core = frozenset(n for part in parts for n in range(int(part[0]), int(part[-1]) + 1))
        if core <= usable:  # Otherwise a stranger may use its other thread.
            whole.add(core)
    if len(whole) <= KEPT:
        raise RuntimeError("Too few processor cores to keep some for the suites that judge a speed")
    kept = sorted(whole, key=min)[-KEPT:]
    return usable.difference(*kept), kept


def settle(kept=None):
    """Keep this process, and all that it starts from now on, on its processors."""
    ordinary, timed = cores()
    os.sched_setaffinity(0, ordinary if kept is None else timed[kept])


def available():
    with open("/proc/meminfo") as info:
        return next(int(line.split()[1]) for line in info if line.startswith("MemAvailable:"))


def lock(path):
    """The open file if its lock could be taken at once, else None."""
    file = open(path, "a")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return file
    except BlockingIOError:
        file.close()
        return None


def waited(path):
    """Whether a suite stands in this line."""
    try:
        with open(path) as file:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    except FileNotFoundError:
        return False


def take(folder, slots, line):
    """The lock of a free slot, and its number."""
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "line-" + line), "a") as turn:
        # Only the first of each line goes on from here and looks for a free slot.
        fcntl.flock(turn, fcntl.LOCK_EX)
        while True:
            before = [name for name in os.listdir(folder) if name.startswith("line-") and name < "line-" + line]
            if available() > SPARE_KIB and not any(waited(os.path.join(folder, name)) for name in before):
                for number in range(slots):
                    slot = lock(os.path.join(folder, f"slot-{number}"))
                    if slot:
                        return slot, number
            time.sleep(0.05)


def private_tmp(folder):
    """Show this process and its children a /tmp of their own.

    Xschem names its folders there after the second it starts in. Two that start in the same
    second want the same folder, and one of them crashes.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    user, group = os.getuid(), os.getgid()
    new_user, new_mounts, bind = 0x10000000, 0x20000, 0x1000
    if libc.unshare(new_user | new_mounts):
        raise OSError(ctypes.get_errno(), "unshare")
    for name, text in (("setgroups", "deny"), ("uid_map", f"{user} {user} 1"), ("gid_map", f"{group} {group} 1")):
        with open(f"/proc/self/{name}", "w") as file:
            file.write(text)
    if libc.mount(folder.encode(), b"/tmp", None, bind, None):
        raise OSError(ctypes.get_errno(), "mount")


def main():
    folder, slots, line, *command = sys.argv[1:]
    timed = os.environ.get("PENGUIN_TIMED") == "1"
    slot, number = take(os.path.join(folder, "timed"), KEPT, line) if timed else take(folder, int(slots), line)
    settle(number if timed else None)
    # The child does not inherit the lock, so a process it leaves behind cannot keep the slot.
    temp = tempfile.mkdtemp(prefix="suite-")
    code = subprocess.call(command, preexec_fn=lambda: private_tmp(temp))
    slot.close()
    sys.exit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main()
