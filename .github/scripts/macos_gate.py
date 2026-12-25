# SPDX-License-Identifier: GPL-3.0-or-later
"""Decide on a cheap Linux runner whether a macOS run is worth starting.

Reads only this repository's workflow runs and caches. The spend is an
estimate from run times: GitHub's billing data needs the owner's token.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse
import urllib.request

WORKFLOW = "penguin-macos.yml"
RATE = 0.062          # USD per started macOS minute
LIMIT = 15.0          # of the 18 USD monthly allowance shared with Linux jobs
ALL_LIMIT = 12.0      # keep the rest for selected suites
COST = dict(suites=0.2, build=0.6, all=1.0)
# Everything that ends up in the five rebuilt libraries. Must stay independent
# of the runner, so it uses Git object names instead of hashFiles.
NATIVE = ("src", "build.sh", "version.sh", "penguin/build", "penguin/qmake", "penguin/nix")


def git(*args):
    return subprocess.check_output(("git", *args), text=True)


def native_key(tree):
    names = [line for line in git("ls-tree", "-r", tree, "--", *NATIVE).splitlines()
             if "/unit_tests/" not in line]
    digest = hashlib.sha256("\n".join(names).encode()).hexdigest()
    return f"penguin-native-v3-{digest[:32]}"


def minutes(run, now):
    start, end = (datetime.fromisoformat(run[k].replace("Z", "+00:00")) for k in ("run_started_at", "updated_at"))
    if run["status"] != "completed":
        end = now
    return max(1, math.ceil((end - start).total_seconds() / 60))


def spent(runs, now, this=None):
    month = [r for r in runs if r["id"] != this
             and datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")).strftime("%Y%m") == now.strftime("%Y%m")
             # Refused runs never reached macOS.
             and not (r["conclusion"] == "failure" and minutes(r, now) <= 1)]
    return RATE * sum(minutes(r, now) for r in month)


def covers(run, suites):
    """run-name in the workflow records what each run was asked to test."""
    ran = set(run["display_title"].removeprefix("macOS · ").split())
    return "all" in ran or set(suites.split()) <= ran


def decide(suites, build, force, sha, key, main_key, on_main, cached, runs, now, this=None, free=False):
    """Return (refusal or None, notes). In a public repository the runs are free."""
    used = spent(runs, now, this)
    notes = [] if free else [f"Estimated macOS use this month: ${used:.2f} of ${LIMIT:g} (allowance $18)"]
    wanted = COST["all" if suites == "all" else "suites"] + (0 if cached else COST["build"])
    limit = ALL_LIMIT if suites == "all" else LIMIT
    if used + wanted > limit and not free:
        return (f"This run needs about ${wanted:.2f} and the limit for it is ${limit:g}. "
                "Run it on a local Mac or wait for next month."), notes
    done = [r for r in runs if r["id"] != this and r["head_sha"] == sha and r["conclusion"] == "success"
            and r["event"] == "workflow_dispatch" and covers(r, suites)]
    if done and not force:
        return f"Already passed for this commit: {done[0]['html_url']}. Link that run, or set force to repeat it.", notes
    # The earlier of two simultaneous starts wins.
    active = [r for r in runs if (this is None or r["id"] < this) and r["head_sha"] == sha
              and r["status"] != "completed" and r["event"] == "workflow_dispatch" and covers(r, suites)]
    if active and not force:
        return f"Already running for this commit: {active[0]['html_url']}. Wait for that run.", notes
    if not cached:
        if key == main_key and not on_main:
            return ("The C++ sources equal main, but main has no saved build. Build once for everyone:\n"
                    f"gh workflow run {WORKFLOW} -R {os.environ.get('GITHUB_REPOSITORY', '')} --ref main "
                    "-f suites=test_history -f build=true"), notes
        if not build:
            return ("No saved build for these C++ sources. Building adds up to 8 minutes. "
                    "Finish the C++ change first, then add -f build=true."), notes
    notes.append("Native build: " + ("saved" if cached else "needed"))
    return None, notes


def api(path, **query):
    url = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/{path}?{urllib.parse.urlencode(query)}"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
                                                   "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)


def pages(path, field, **query):
    found, page = [], 1
    while True:
        rows = api(path, per_page=100, page=page, **query)[field]
        found += rows
        if len(rows) < 100:
            return found
        page += 1


def main():
    env = os.environ
    suites = " ".join(sorted(set(env["SUITES"].split())))
    names = suites.split()
    if not names or not all(re.fullmatch(r"all|test_[a-z0-9_]+", n) for n in names) or ("all" in names and len(names) > 1):
        sys.exit("Use all, or suite names separated by spaces.")
    missing = [n for n in names if n != "all" and not Path(f"penguin/tests/{n}.py").is_file()]
    if missing:
        sys.exit("Unknown suites: " + ", ".join(missing))
    now = datetime.now(timezone.utc)
    key, main_key = (native_key(t) for t in ("HEAD", "origin/main"))
    ref = env["GITHUB_REF"]
    # A branch can only read its own caches and those of main.
    cached = any(c["key"] == key and c["ref"] in (ref, "refs/heads/main")
                 for c in pages("actions/caches", "actions_caches", key=key))
    runs = pages(f"actions/workflows/{WORKFLOW}/runs", "workflow_runs", created=now.strftime(">=%Y-%m-01"))
    refusal, notes = decide(suites, env["BUILD"] == "true", env["FORCE"] == "true", env["GITHUB_SHA"], key, main_key,
                            ref == "refs/heads/main", cached, runs, now, int(env["GITHUB_RUN_ID"]),
                            env["PRIVATE"] == "false")
    text = "\n\n".join(notes + ([f"**Not started.** {refusal}"] if refusal else []))
    print(text)
    with open(env["GITHUB_STEP_SUMMARY"], "a") as summary:
        summary.write(text + "\n")
    if refusal:
        sys.exit(1)
    with open(env["GITHUB_OUTPUT"], "a") as output:
        output.write(f"key={key}\nsuites={suites}\n")


if __name__ == "__main__":
    main()
