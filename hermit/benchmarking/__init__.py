"""Construct benchmarks from local recordings. The only handoff to training is the exported directory."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from hermit.interactive import sessions_dir

from .discovery import discover
from .package import pack


def main(argv) -> int:
    parser = argparse.ArgumentParser(prog="hermit benchmark", description="Turn recorded CLI work into benchmarks.")
    sub = parser.add_subparsers(dest="command", required=True)
    for command, text in (("build", "discover and export tasks"), ("discover", "draft a plan for review"),
                          ("pack", "validate and export an existing plan")):
        p = sub.add_parser(command, help=text)
        p.add_argument("--output", type=Path, required=True, help="new output directory")
        if command == "pack":
            p.add_argument("plan", type=Path, help="reviewed plan.json")
        else:
            p.add_argument("ids", metavar="ID", nargs="*", help="recording IDs (default: this directory's sessions)")
    args = parser.parse_args(argv)
    root, dest = sessions_dir(), args.output.expanduser()
    try:
        if dest.exists():
            raise ValueError(f"{dest} already exists, choose a new output directory")
        plan = (json.loads(args.plan.read_text()) if args.command == "pack" else discover(root, args.ids))
        dest.mkdir(parents=True, mode=0o700)
        (dest / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n")
        print(f"Plan saved to {dest / 'plan.json'}")
        if not plan.get("scenarios"):
            raise ValueError("no scenarios found. Check hermit sessions and the skipped entries in plan.json")
        if args.command == "discover":
            for scenario in plan["scenarios"]:
                print(f"{scenario['name']}  {len(scenario['tasks'])} tasks")
            return 0
        summary = pack(plan, root, dest)
        for row in summary:
            print(f"{row['directory']}  {row['name']}  {row['sessions']} recordings  {row['splits']}  "
                  f"{row['unverified']} unverified, {row['conflict']} conflicts excluded")
        if not any(row["splits"] for row in summary):
            raise ValueError("no tasks exported, review the plan and historical checks")
        return 0
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        print(f"hermit benchmark: {error}", file=sys.stderr)
        return 2
