# SPDX-License-Identifier: GPL-3.0-or-later
"""Processes, locks and file replacement, where Windows differs from macOS and Linux."""
import os
import shutil
import signal
import subprocess
import time

WINDOWS = os.name == "nt"

if WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel.CreateJobObjectW.argtypes = wintypes.LPVOID, wintypes.LPCWSTR
    _kernel.SetInformationJobObject.argtypes = wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
    _kernel.AssignProcessToJobObject.argtypes = wintypes.HANDLE, wintypes.HANDLE
    _kernel.TerminateJobObject.argtypes = wintypes.HANDLE, wintypes.UINT
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel.GetFileInformationByHandleEx.argtypes = wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
    _resume = ctypes.WinDLL("ntdll").NtResumeProcess
    _resume.argtypes = (wintypes.HANDLE,)
    _SUSPENDED = 0x4  # CREATE_SUSPENDED, which subprocess does not name.
    _KILL_ON_CLOSE = 0x2000
    _EXTENDED_LIMITS = 9

    class _BasicInfo(ctypes.Structure):
        _fields_ = [("created", ctypes.c_int64), ("accessed", ctypes.c_int64), ("written", ctypes.c_int64),
                    ("changed", ctypes.c_int64), ("attributes", wintypes.DWORD)]

    class _Limits(ctypes.Structure):
        """JOBOBJECT_EXTENDED_LIMIT_INFORMATION. Only the flags are set."""
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("sets", ctypes.c_size_t * 2),
                    ("active", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2),
                    ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

    class _Group:
        """A job object: all that a process starts. Windows ends them when this process ends, even by a crash."""
        def __init__(self):
            self.handle = _kernel.CreateJobObjectW(None, None)
            if not self.handle:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = _Limits(flags=_KILL_ON_CLOSE)
            if not _kernel.SetInformationJobObject(self.handle, _EXTENDED_LIMITS, ctypes.byref(limits),
                                                   ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())

        def add(self, process):
            if not _kernel.AssignProcessToJobObject(self.handle, int(process._handle)):
                raise ctypes.WinError(ctypes.get_last_error())

        def close(self, close=_kernel.CloseHandle):
            # Only this process holds a handle to the job. KILL_ON_JOB_CLOSE
            # still covers descendants after the original child exited.
            if self.handle:
                close(self.handle)
                self.handle = None

        __del__ = close


def start(command, **options):
    """A process in a group of its own, so that kill() also reaches what it starts."""
    if not WINDOWS:
        return subprocess.Popen(command, start_new_session=True, **options)
    group = _Group()
    # It must not run, and start others, before it is in the group. No console window appears for it.
    process = subprocess.Popen(command, creationflags=_SUSPENDED | subprocess.CREATE_NO_WINDOW, **options)
    try:
        group.add(process)
        process.group = group
        status = _resume(int(process._handle))
        if status < 0:
            raise OSError(f"NtResumeProcess failed: {status:#x}")
    except BaseException:
        process.kill()
        process.wait()
        raise
    return process


def kill(process):
    """End a process of start() and all it started. Reaping it is left to the caller."""
    if WINDOWS:
        if process.group.handle:
            _kernel.TerminateJobObject(process.group.handle, 1)  # A deliberate cancellation has a failure status.
        return process.group.close()
    try:
        # The group id is the child's PID, which stays reserved until wait() reaps it,
        # so the signal cannot reach an unrelated group.
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        # Not a group leader, or a group Darwin is still reaping.
        if process.poll() is None:
            process.kill()


def worker_status(process):
    """Observe a restore worker without releasing its group ID before cleanup."""
    if WINDOWS or process.returncode is not None:
        # Windows owns a job handle independent of the leader's lifetime.
        return process.poll()
    event = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    # Darwin can also report CLD_STOPPED despite WEXITED.
    if event and event.si_pid == process.pid and event.si_code in (os.CLD_EXITED, os.CLD_KILLED, os.CLD_DUMPED):
        return event.si_status if event.si_code == os.CLD_EXITED else -event.si_status


def run(command, timeout, **options):
    """Synchronous probes and exports. On Windows their helpers share the same lifetime."""
    if not WINDOWS:
        return subprocess.run(command, timeout=timeout, **options)
    with start(command, **options) as process:
        try:
            out, err = process.communicate(timeout=timeout)
            return subprocess.CompletedProcess(command, process.returncode, out, err)
        finally:
            kill(process)


def orphaned(parent):
    """Whether the process that started this one is gone. Windows ends this one with it, see _Group."""
    return not WINDOWS and os.getppid() != parent


def file_version(path):
    """Catch same-size rewrites even if a tool restores the modification time."""
    if WINDOWS:
        # st_ctime is creation time on Windows. FileBasicInfo also gives the
        # last change time, in 100 ns ticks from 1601.
        info = _BasicInfo()
        with open(path, "rb") as stream:
            st = os.fstat(stream.fileno())
            handle = msvcrt.get_osfhandle(stream.fileno())
            if not _kernel.GetFileInformationByHandleEx(handle, 0, ctypes.byref(info), ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
        changed = (info.changed - 116444736000000000) * 100
    else:
        st = os.stat(path)
        changed = st.st_ctime_ns
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, changed


def lock(stream):
    """Lock an open file until it is closed, also by a crash. OSError when another process has it."""
    if WINDOWS:
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def remove_locked(folder, stream):
    """Delete a folder with the lock file that this process holds."""
    # Clear the copies while still locked. Windows leaves the open lock
    # behind, so remove that file and the empty folder after closing it.
    shutil.rmtree(folder, ignore_errors=True)
    stream.close()
    if WINDOWS:
        try:
            unlink(folder / "lock")
            folder.rmdir()
        except OSError:
            pass  # A later scan can remove an empty recovery folder.


def _patiently(action):
    """On Windows, a virus scanner or the other end of a mailbox can hold a file for a moment."""
    for _ in range(25 if WINDOWS else 0):
        try:
            return action()
        except PermissionError:
            time.sleep(.02)
    return action()


def replace(source, target):
    return _patiently(lambda: source.replace(target))


def unlink(path):
    """Delete a file, if it exists."""
    _patiently(lambda: path.unlink(missing_ok=True))


def keep(source, backup):
    """Keep the contents of a file under a second name."""
    try:
        os.link(source, backup)
    except OSError:
        if not WINDOWS:
            raise
        shutil.copy2(source, backup)  # FAT and some network drives have no links.
