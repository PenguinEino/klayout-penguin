# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the Nix Xschem binary on an authenticated, private X server."""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import time


def programs():
    # The shell wrapper can launch XQuartz. Only run the underlying X11 binary
    # on our test server. Discover executables through the very same Nix closure.
    closure = subprocess.check_output(["nix", "path-info", "-r",
                                       str(Path(shutil.which("xschem")).parent.parent)], text=True)
    roots = [Path(line) / "bin" for line in closure.splitlines()]
    def find(name):
        for directory in roots:
            candidate = directory / name
            if candidate.is_file():
                with candidate.open("rb") as f:
                    if f.read(2) != b"#!":
                        return str(candidate)
        raise RuntimeError(f"Missing {name} in TR-1um's Xschem closure")
    return {key: find(key) for key in ("Xvfb", "xauth", "xset", "xschem")}


@contextmanager
def framebuffer(root, tools):
    display = ":" + str(1000 + secrets.randbelow(20000))
    auth = root / ".Xauthority"
    auth.touch(mode=0o600)
    env = dict(os.environ, HOME=str(root), XAUTHORITY=str(auth), DISPLAY=display)
    subprocess.run([tools["xauth"]], input=f"add {display} MIT-MAGIC-COOKIE-1 {secrets.token_hex(16)}\n",
                   env=env, text=True, check=True)
    server = subprocess.Popen([tools["Xvfb"], display, "-auth", str(auth), "-nolisten", "tcp",
                               "-screen", "0", "1280x1024x24"], env=env, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 12
        while server.poll() is None and time.monotonic() < deadline:
            if not subprocess.run([tools["xset"], "q"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  env=env, timeout=2).returncode:
                yield env
                return
            time.sleep(0.05)
        raise RuntimeError("Xvfb did not become ready")
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
