"""The repository's own automated tests and the web build, run as one section with their counts recorded."""

import os
import re
import shutil
import subprocess
import sys
import time

from evals.suite import stack
from experiments import m5a_planning as m5a

WEB = stack.ROOT / "web"
BACKEND = ["-m", "pytest", "coordinator/tests", "representative/tests", "evals/test_m5a_planning.py",
           "evals/test_single_planner.py", "evals/test_commitments.py", "-q", "-p",
           "no:cacheprovider"]


def commands():
    """(name, command, directory) of every check. The plug-ins run in their own environments."""
    npm = shutil.which("npm") or "npm"
    return [
        ("coordinator and representative", [sys.executable, *BACKEND], stack.ROOT),
        ("ADK plug-in", [str(m5a.ADK_PYTHON), "-m", "pytest", "plugins/adk-agent/tests", "-q", "-p",
                         "no:cacheprovider"], stack.ROOT),
        ("text plug-in", [sys.executable, "-m", "pytest", "plugins/text-agent/tests", "-q", "-p", "no:cacheprovider"],
         stack.ROOT),
        ("web app", [npm, "test"], WEB),
        ("web build", [npm, "run", "build"], WEB),
    ]


def counts(name, output):
    if name == "web app":
        found = {k: re.search(rf"^# {k} (\d+)", output, re.M) for k in ("pass", "fail")}
    else:
        found = {k: re.search(rf"(\d+) {k}(?:ed)?\b", output) for k in ("pass", "fail")}
    return {("passed" if k == "pass" else "failed"): int(v.group(1)) if v else 0 for k, v in found.items()}


def run(only=None):
    environment = {**os.environ, "FIRESTORE_EMULATOR_HOST": stack.EMULATOR, "PYTHONUTF8": "1", "FORCE_COLOR": "0",
                   "NO_COLOR": "1"}
    report = {"section": "tests", "source_revision": stack.load_revision(), "started": stack.now().isoformat(),
              "results": []}
    logs = stack.RUNS / "tests"
    logs.mkdir(parents=True, exist_ok=True)
    for name, command, directory in commands():
        if only and name not in only:
            continue
        began = time.monotonic()
        done = subprocess.run(command, cwd=directory, env=environment, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        output = done.stdout + done.stderr
        (logs / f"{name.replace(' ', '-')}.txt").write_text(output, encoding="utf-8")
        row = {"name": name, "passed_run": done.returncode == 0, "seconds": round(time.monotonic() - began, 1),
               "summary": output.strip().splitlines()[-1][:200] if output.strip() else ""}
        if name != "web build":
            row.update(counts(name, output))
        report["results"].append(row)
        stack.save(stack.RESULTS / "tests.json", report)
        print(f"tests {name}: {'pass' if row['passed_run'] else 'FAIL'} {row.get('passed', '')} {row['summary']}",
              flush=True)
    report["finished"] = stack.now().isoformat()
    stack.save(stack.RESULTS / "tests.json", report)
    return report
