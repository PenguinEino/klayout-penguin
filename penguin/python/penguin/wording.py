# SPDX-License-Identifier: GPL-3.0-or-later
"""New on-screen text: Japanese on a Japanese system, English elsewhere."""
import errno
import re

from .tech import pya

language = None  # Tests choose one explicitly. None follows the system.


def pick(japanese, english):
    """Both texts stay next to each other, so neither can be forgotten."""
    current = language
    if not current and hasattr(pya, "QLocale"):  # The batch module has no Qt.
        current = pya.QLocale.system().name()
    return japanese if (current or "").startswith("ja") else english


say = pick


def reason(exc):
    """What stopped an action. The system's own errors name neither the cause nor the way out."""
    if not isinstance(exc, OSError) or not exc.filename:
        return str(exc)
    name = str(exc.filename)
    if exc.errno == errno.ENOENT:
        if "/" not in name:
            return pick(f"{name} が見つかりません。PDK の環境から Penguin を起動し直してください（./penguin/run）",
                        f"{name} not found. Start Penguin again from the PDK shell (./penguin/run)")
        return pick(f"{name} がありません。移したか名前を変えたなら、元に戻してください",
                    f"{name} is missing. If it was moved or renamed, put it back")
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return pick(f"{name} を読み書きできません。ほかの場所を選ぶか、権限を直してください",
                    f"No permission for {name}. Choose another place or change its permissions")
    if exc.errno == errno.ENOSPC:
        return pick(f"ディスクの空きがなく、{name} を書けません", f"No space left on the disk for {name}")
    return f"{name} · {exc.strerror}"


_WORDS = {"space": "間隔", "spacing": "間隔", "notch": "間隔", "separation": "間隔",
          "width": "幅", "enclosure": "包囲"}
_MEASURE = re.compile(r"([\d.]+) ([<>]) ([\d.]+)")


def measure(fault):
    """(sign, limit, measured size) in µm of a dimension fault, or None."""
    known = getattr(fault, "limit", ())
    if known:
        return known if known[2] is not None else None
    found = _MEASURE.search(fault.message)
    return ("≥" if found[2] == "<" else "≤", float(found[3]), float(found[1])) if found else None


def limit(fault):
    """Name the rule and the value to keep, not the deficit that broke it."""
    if fault.rule == "SHORT":
        nets = ", ".join(fault.nets)
        return pick(f"短絡 · {nets}", f"Short · {nets}")
    found = _MEASURE.search(fault.message)
    if not found:
        return fault.message if fault.rule in fault.message else f"{fault.rule} · {fault.message}"
    text = fault.message[:found.start()].lower() + fault.kind
    ja = next((word for key, word in _WORDS.items() if key in text), "")
    en = next((key for key in _WORDS if key in text), "")
    least = found[2] == "<"
    return pick(f"{fault.rule} · {ja + ' ' if ja else ''}{found[3]} µm {'以上' if least else '以下'}",
                f"{fault.rule} · {en + ' ' if en else ''}{'≥' if least else '≤'} {found[3]} µm")
