# SPDX-License-Identifier: GPL-3.0-or-later
"""Read from the deck that ran how it computes each rule. Nothing about a rule is kept here."""
from pathlib import Path
import re

from . import verify

# One rule per line: an expression, .output('CODE:text') and perhaps a comment.
_RULE = re.compile(r"""\s*([^\s.#][^#]*?)\s*\.output\(\s*(['"])(.*?)\2\s*\)\s*(?:#.*)?$""")


def key(name):
    code, _, text = name.partition(":")
    return code, text.strip()


def expressions(database, used):
    """{(code, text): expression} of the deck that wrote ``database``.

    ``used`` are the files recorded with the result. A rule that is missing here
    or computed in two ways has no entry: the reader must not see a guess.
    """
    script = re.search(r"script='([^']+)'", database.generator or "")
    found, unclear = {}, set()
    if script is None:
        return found
    try:
        for path in verify.deck_sources([Path(script[1])]):
            if str(path) not in used:
                return {}
            for line in path.read_text(encoding="utf-8").splitlines():
                match = _RULE.match(line)
                if match is None or match[1].count("(") != match[1].count(")"):
                    continue
                if found.setdefault(key(match[3]), match[1]) != match[1]:
                    unclear.add(key(match[3]))
    except (OSError, UnicodeError):
        return {}
    return {rule: text for rule, text in found.items() if rule not in unclear}
