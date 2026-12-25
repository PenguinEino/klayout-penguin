# SPDX-License-Identifier: GPL-3.0-or-later
"""The part of penguin/remote-test that runs on the Linux machine.

It comes from the tested commit, so the machine keeps no copy that could be stale.
Progress goes to stderr and a tar of the results to stdout. The caller holds stdin
open: when it closes, the caller is gone and everything here stops.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

HOME = Path.home() / "penguin-ci"         # on disk: kept between runs, and small
FAST = Path("/dev/shm/penguin-ci")        # in memory: everything a run writes
REPO = HOME / "repo.git"
DISK_LIMIT_MIB = 2500                     # without the Nix store
# Suites side by side. More of them end no sooner, and the time limits inside Penguin then run out.
SLOTS = max(1, os.cpu_count() * 85 // 100)
BUILD_NICE, SUITE_NICE = 10, 19
KEEP_BUILDS = 6
KEEP_DAYS = 14                            # of refs/runs/<date>/<commit>, which hold the pushed commits
NIX = Path.home() / ".nix-profile/bin"
# What the native libraries are made from. The Python sources are not part of it.
NATIVE = ["src", "build.sh", "version.sh", "penguin/build", "penguin/qmake", "penguin/nix/compile",
          "penguin/nix/flake.nix", "penguin/nix/flake.lock"]


def say(*words):
    # After a broken connection nobody reads this. Stopping and cleaning up must go on.
    with contextlib.suppress(OSError):
        print(*words, file=sys.stderr, flush=True)


def git(*args):
    return subprocess.check_output(["git", "-C", str(REPO), *args], text=True).strip()


@contextlib.contextmanager
def lock(name):
    HOME.mkdir(exist_ok=True)
    with open(HOME / f"{name}.lock", "a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def children():
    """All living descendants. Orphans come back to this process, see main()."""
    parents = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                state, parent = Path(f"/proc/{entry}/stat").read_text().rpartition(")")[2].split()[:2]
            except OSError:
                continue
            if state != "Z":
                parents.setdefault(int(parent), []).append(int(entry))
    found, pending = [], [os.getpid()]
    while pending:
        below = parents.get(pending.pop(), [])
        found += below
        pending += below
    return found


def stop_children():
    for number, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 3)):
        deadline = time.monotonic() + wait
        while (alive := children()) and time.monotonic() < deadline:
            for pid in alive:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, number)
            time.sleep(0.2)


def watch_caller(folder):
    while os.read(0, 4096):
        pass
    say("The caller is gone. Stopping.")
    stop_children()
    shutil.rmtree(folder, ignore_errors=True)
    os._exit(70)


def checkout(commit, folder):
    folder.mkdir(parents=True)
    # The upstream test data is large, and neither the build nor Penguin's suites read it.
    archive = subprocess.Popen(["git", "-C", str(REPO), "archive", commit, ".", ":(exclude)testdata"],
                               stdout=subprocess.PIPE)
    subprocess.run(["tar", "-xf", "-", "-C", str(folder)], stdin=archive.stdout, check=True)
    if archive.wait():
        raise RuntimeError("git archive failed")


def environment(commit):
    """Where the Nix environment of this commit's flake.lock lives."""
    key = hashlib.sha256()
    for name in ("flake.nix", "flake.lock"):
        key.update(git("show", f"{commit}:penguin/nix/{name}").encode())
    return HOME / "eda" / key.hexdigest()[:16]


def nix_settings():
    os.environ.update(PATH=f"{NIX}:{os.environ['PATH']}", NIX_USER_CONF_FILES=str(HOME / "nix.conf"))


def setup(commit):
    eda = environment(commit)
    with lock("setup"):
        if not (eda / "env.sh").exists():
            eda.mkdir(parents=True, exist_ok=True)
            for name in ("flake.nix", "flake.lock"):
                (eda / name).write_text(git("show", f"{commit}:penguin/nix/{name}") + "\n")
            # The profile keeps the environment from being collected as garbage.
            subprocess.run(["nix", "develop", "--no-update-lock-file", "--profile", str(eda / "tr1um"),
                            f"path:{eda}#tr1um", "-c", "klayout", "-v"], stdout=sys.stderr, check=True)
            subprocess.run(["nix", "build", "--no-update-lock-file", "--out-link", str(eda / "ccache"),
                            f"path:{eda}#ccache"], stdout=sys.stderr, check=True)
            text = subprocess.check_output(["nix", "print-dev-env", str(eda / "tr1um")], text=True)
            (eda / "env.tmp").write_text(text)
            (eda / "env.tmp").rename(eda / "env.sh")
    say(f"Ready: {eda}")


def used_mib(path):
    return int(subprocess.check_output(["du", "-sm", str(path)], text=True).split()[0])


def native_key(commit):
    names = git("rev-parse", *(f"{commit}:{name}" for name in NATIVE))
    return hashlib.sha256(names.encode()).hexdigest()[:16]


def fetch_build(key, target):
    """Copy a finished build into the run, so that cleaning up never touches a run."""
    source = HOME / "builds" / key
    with lock("builds"):
        if not source.is_dir():
            return False
        os.utime(source)
        shutil.copytree(source, target, symlinks=True)
    return True


def store_build(key, made):
    builds = HOME / "builds"
    builds.mkdir(exist_ok=True)
    with lock("builds"):
        part = Path(tempfile.mkdtemp(prefix="new-", dir=builds))
        for file in made.glob("*.so*"):
            shutil.copy2(file, part / file.name, follow_symlinks=False)
        shutil.copytree(made / "db_plugins", part / "db_plugins", symlinks=True)
        shutil.copy2(made / ".penguin-base", part)
        part.rename(builds / key)
        for old in sorted(builds.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP_BUILDS:]:
            shutil.rmtree(old)


def build(commit, key, eda, jobs, log):
    """Always at the same path, one at a time, so that ccache recognizes the sources."""
    if used_mib(HOME) > DISK_LIMIT_MIB:
        raise RuntimeError(f"{HOME} uses more than {DISK_LIMIT_MIB} MiB")
    place = FAST / "build"
    shutil.rmtree(place, ignore_errors=True)
    checkout(commit, place)
    env = dict(os.environ, PENGUIN_EDA=str(eda), PENGUIN_CCACHE=str(eda / "ccache/bin"), JOBS=str(jobs),
               CCACHE_DIR=str(HOME / "ccache"), CCACHE_MAXSIZE="600M", CCACHE_TEMPDIR=str(FAST / "ccache-tmp"))
    try:
        with open(log, "wb") as out:
            if subprocess.call(["./penguin/build"], cwd=place, env=env, stdin=subprocess.DEVNULL,
                               stdout=out, stderr=subprocess.STDOUT):
                say(subprocess.check_output(["tail", "-40", str(log)], text=True, errors="replace"))
                raise RuntimeError("The build failed")
        store_build(key, place / "build-release")
    finally:
        shutil.rmtree(place, ignore_errors=True)


def clean():
    """Remove what killed runs left in memory. A living run holds the lock of its folder."""
    for folder in (FAST / "runs").iterdir():
        with contextlib.suppress(OSError), open(folder / "lock", "a") as file:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            shutil.rmtree(folder, ignore_errors=True)
    for line in (FAST / "slots").rglob("line-*"):
        if not (FAST / "runs" / line.name.split("-", 3)[3]).exists():
            line.unlink()
    oldest = time.strftime("%Y%m%d", time.localtime(time.time() - KEEP_DAYS * 86400))
    for ref in git("for-each-ref", "--format=%(refname)", "refs/runs/").splitlines():
        if ref.split("/")[2] < oldest:
            git("update-ref", "-d", ref)


def run(args, folder):
    started = time.time()
    commit = git("rev-parse", "--verify", args.commit + "^{commit}")
    eda = environment(commit)
    if not (eda / "env.sh").exists():
        raise RuntimeError("No environment for this flake.lock yet. Run penguin/remote-test --setup first.")
    results, log = folder / "results", folder / "native-build.log"
    record = dict(commit=commit, key=native_key(commit), suites=args.suites, whole=args.whole, shuffle=args.shuffle, slots=args.slots, queue=args.queue,
                  built=False)
    source = folder / "src"
    checkout(commit, source)
    # The build and everything else stay off the cores of the suites that judge a speed.
    sys.path.insert(0, str(source / "penguin/linux"))
    import slot
    slot.settle()
    if not fetch_build(record["key"], source / "build-release"):
        say("Waiting for the build", record["key"])
        with lock("build"):
            if not fetch_build(record["key"], source / "build-release"):
                say("Building", record["key"])
                began = time.time()
                build(commit, record["key"], eda, os.cpu_count(), log)
                record.update(built=True, build_seconds=round(time.time() - began, 1))
                say(f"Built in {record['build_seconds']} s")
                if not fetch_build(record["key"], source / "build-release"):
                    raise RuntimeError("The finished build is missing")
    home, temp = folder / "home", folder / "tmp"
    home.mkdir()
    temp.mkdir()
    slots = FAST / "slots"
    slots.mkdir(exist_ok=True)
    line = slot.line(started, args.queue == "high", folder.name)
    env = {k: v for k, v in os.environ.items()
           if k in ("PATH", "USER", "LOGNAME", "SHELL", "NIX_USER_CONF_FILES")}
    env.update(HOME=str(home), TMPDIR=str(temp), PENGUIN_JOBS=str(args.slots),
               PENGUIN_TIMES=str(HOME / "test-times.json"), PENGUIN_WHOLE=str(int(args.whole)),
               PENGUIN_SHUFFLE=args.shuffle,
               PENGUIN_SLOT=f"python3 {source}/penguin/linux/slot.py {slots} {args.slots} {line}")
    began = time.time()
    code = subprocess.call(["bash", "-c", '. "$1"; shift; exec "$@"', "_", str(eda / "env.sh"),
                            "./penguin/test", str(results), *args.suites],
                           cwd=source, env=env, stdin=subprocess.DEVNULL, stdout=sys.stderr,
                           preexec_fn=lambda: os.nice(SUITE_NICE - BUILD_NICE))
    record.update(code=code, test_seconds=round(time.time() - began, 1), seconds=round(time.time() - started, 1))
    stop_children()
    if log.exists():
        shutil.copy(log, results)
    (results / "remote.json").write_text(json.dumps(record, indent=2) + "\n")
    subprocess.run(["tar", "-czf", "-", "-C", str(results), "."], check=True)
    return code


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("setup", "run"))
    parser.add_argument("commit")
    parser.add_argument("--slots", type=int, default=SLOTS)
    parser.add_argument("--queue", choices=("high", "low"), default="low")
    parser.add_argument("--whole", action="store_true")
    parser.add_argument("--shuffle", default="")
    parser.add_argument("suites", nargs="*")
    args = parser.parse_args()
    # The services of this machine come first, for processor, disk and memory alike.
    # A build comes before the suites: it is short, and whoever waits for it can do nothing else.
    os.nice(BUILD_NICE)
    subprocess.run(["ionice", "-c", "3", "-p", str(os.getpid())], check=True)
    Path("/proc/self/oom_score_adj").write_text("800")
    # Orphans of a suite become children of this process, so stop_children() finds them.
    import ctypes
    ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)
    nix_settings()
    if args.action == "setup":
        setup(args.commit)
        return 0
    (FAST / "runs").mkdir(parents=True, exist_ok=True)
    with lock("runs"):
        clean()
        folder = Path(tempfile.mkdtemp(prefix=time.strftime("%H%M%S-"), dir=FAST / "runs"))
        alive = open(folder / "lock", "a")
        fcntl.flock(alive, fcntl.LOCK_EX)
    with alive:
        threading.Thread(target=watch_caller, args=(folder,), daemon=True).start()
        try:
            return run(args, folder)
        except (RuntimeError, subprocess.CalledProcessError, OSError) as error:
            say("FAILED:", error)
            return 71
        finally:
            stop_children()
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
