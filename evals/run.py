"""The evaluation suite: one command runs the sections and writes the results the report is built from.

    python evals/run.py --sections planning,baselines,intake,chat,setup,search,firmness,safety,features,tests,report

Each section replaces its own file in evals/results/, removes the test accounts and store projects it created, and
its services end with this process. The isolated services need the local Nextcloud and the test
Firestore emulator on 127.0.0.1:8086, and the provider and search keys in .env.
"""

import argparse
import importlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from experiments.m5a_planning import ENV_FILE, end_children_with_this_process, require_disk  # noqa: E402

SECTIONS = ("tests", "planning", "baselines", "intake", "chat", "setup", "search", "firmness", "safety", "features",
            "report")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sections", default=",".join(SECTIONS))
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--repetitions", type=int, default=3, help="runs of each planning and baseline case")
    parser.add_argument("--workers", type=int, default=3, help="planning runs at once")
    parser.add_argument("--nebius-first", action="store_true",
                        help="route to Nebius first, for sections run beside another that is using the NIM rate limit")
    parser.add_argument("--run", help="named case set and results folder, such as v2; earlier runs stay in place")
    args = parser.parse_args()
    if args.run:
        os.environ["EVAL_RUN"] = args.run
    sections = args.sections.split(",")
    unknown = set(sections) - set(SECTIONS)
    if unknown:
        parser.error(f"unknown sections: {', '.join(sorted(unknown))}")
    load_dotenv(ENV_FILE)
    os.environ.setdefault("PYTHONUTF8", "1")
    if args.nebius_first:
        os.environ["EVAL_NEBIUS_FIRST"] = "1"
    require_disk()
    end_children_with_this_process()
    only = set(args.only.split(",")) if args.only else None
    for section in sections:
        module = importlib.import_module(f"evals.suite.{'conversation' if section in ('intake', 'chat', 'setup') else section}")
        options = {"only": only}
        if section in ("planning", "baselines"):
            options["repetitions"] = args.repetitions
        if section == "planning":
            options["workers"] = args.workers
        if section in ("intake", "chat", "setup"):
            module.run(section, **options)
        else:
            module.run(**options)


if __name__ == "__main__":
    main()
