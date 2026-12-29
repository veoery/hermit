"""Read version 1 recordings, separate tasks within sessions, then group related tasks across sessions."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

from . import judge


EXTRACT = """Find self-contained, repeatable tasks in this CLI session. Each numbered turn is a human
request and the following work. Keep corrections and retries with the original task. Separate changes of goal.
A task starts from the files available just before its first turn. Only the listed files can be restored or
checked. Skip tasks requiring missing private context, unavailable inputs or external actions.
Rewrite the request as a standalone prompt, including clarified requirements but no answers or solution hints.
Infer testable criteria from the user's words and corrections. Cite the user turn for each criterion.
Provide a short hint the learner can use after a failure, without answers or identifying details.
Use equals for exact text, contains for required substrings, reference for an explicitly accepted unique
text file or answer, rubric for a precise natural-language condition. Omit file to check the final reply.
Use accepted and rejected for the turn numbers of the WORK judged by the human, not the feedback turns.
Silence, an agent's claim, and a successful command are not acceptance. Use null and [] for unknown labels.
Return {"tasks":[{"start":1,"end":3,"prompt":"...","inputs":["input.csv"],"accepted":2,"rejected":[1],
"criteria":[{"description":"...","hint":"Check the heading","evidence":2,"check":"contains","file":"report.csv","value":"header"}]}],
"skipped":["reason"]}. Use nonoverlapping inclusive ranges. Only equals and contains require value.
Use empty arrays if nothing qualifies."""

GROUP = """Group these numbered tasks by shared user goal, workflow and relevant evaluation criteria.
Give each group a short descriptive name. Separate unrelated tasks even if they use the same tool.
Each task number must occur exactly once. Include singletons. Return
{"scenarios":[{"name":"Monthly reports","tasks":[1,2]}]}."""


@dataclass
class Recording:
    directory: Path
    meta: dict
    turns: list[dict]

    @classmethod
    def read(cls, root: Path, name: str, *, project: Path | None = None):
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            raise ValueError(f"invalid recording ID {name!r}")
        directory = root / name
        if directory.resolve() != directory:
            raise ValueError(f"recording must be directly inside {root}")
        meta = json.loads((directory / "session.json").read_text())
        if project is not None and meta.get("cwd") != str(project):
            return None
        if meta.get("version") != 1:
            raise ValueError(f"{name}: unsupported recording version")
        turns = []
        path = directory / "events.jsonl"
        if path.is_file() and "finished" in meta:
            for line in path.read_text().splitlines():
                event = json.loads(line)
                kind = event["kind"]
                if kind == "user":
                    turns.append({"turn": len(turns) + 1, "user": event["text"], "tools": []})
                elif turns and kind == "assistant":
                    turns[-1].update(reply=event["text"], snapshot=event.get("snapshot"))
                elif turns and kind in ("tool", "result"):
                    turns[-1]["tools"].append({k: str(event[k])[:1200] for k in ("name", "input", "output", "failed")
                                                if k in event})
        return cls(directory, meta, turns)

    def snapshot(self, turn: int) -> dict[str, str]:
        """Turn zero is the launch state. A missing intermediate snapshot cannot be replaced by a later one."""
        folder = self.turns[turn - 1].get("snapshot") if turn else "before"
        if not folder:
            return {}
        if turn and not re.fullmatch(r"turns/[0-9]+", folder):
            raise ValueError("invalid snapshot path")
        files = {}
        for name in self.meta["files"]:
            path = self.directory / folder / name
            if not path.is_relative_to(self.directory / folder) or ".." in path.parts or path.resolve() != path:
                raise ValueError(f"unsafe recorded path {name!r}")
            if path.is_file():
                try:
                    files[name] = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue  # Only text files are replayable in this format.
        return files


def discover(root: Path, ids: list[str]) -> dict:
    explicit = bool(ids)
    if not explicit:
        ids = sorted(path.parent.name for path in root.glob("*/session.json"))
    tasks, skipped = [], []
    for name in dict.fromkeys(ids):
        recording = Recording.read(root, name, project=None if explicit else Path.cwd())
        if recording is None:
            continue
        if not recording.turns:
            skipped.append({"session": name, "reason": "open recording or no prompts"})
            continue
        turns = [{**turn, "files_after": sorted(recording.snapshot(turn["turn"]))} for turn in recording.turns]
        result = judge.ask(EXTRACT, {"agent": recording.meta["agent"], "files_before": sorted(recording.snapshot(0)),
                                     "turns": turns})
        if not isinstance(result.get("tasks"), list) or not isinstance(result.get("skipped", []), list):
            raise ValueError(f"{name}: model omitted tasks")
        for task in result["tasks"]:
            if not isinstance(task, dict) or not isinstance(task.get("prompt"), str):
                raise ValueError(f"{name}: invalid task")
            tasks.append({**task, "session": name})
        reasons = result.get("skipped") or []
        if not result["tasks"] and not reasons:
            reasons = ["no repeatable tasks"]
        for reason in reasons:
            skipped.append({"session": name, "reason": reason})
    if not tasks:
        return {"version": 1, "scenarios": [], "skipped": skipped}
    summary = [{"number": i, "prompt": task["prompt"], "criteria": task.get("criteria")}
               for i, task in enumerate(tasks, 1)]
    groups = judge.ask(GROUP, summary).get("scenarios")
    if not isinstance(groups, list) or not all(isinstance(group, dict) and isinstance(group.get("tasks"), list)
                                              and group["tasks"] for group in groups):
        raise ValueError("invalid scenarios from model")
    indices = [i for group in groups for i in group["tasks"]]
    if not all(type(i) is int for i in indices) or sorted(indices) != list(range(1, len(tasks) + 1)):
        raise ValueError("each task must appear in exactly one scenario")
    scenarios = [{"name": group["name"], "tasks": [tasks[i - 1] for i in group["tasks"]]} for group in groups]
    scenarios.sort(key=lambda group: len({task["session"] for task in group["tasks"]}), reverse=True)
    return {"version": 1, "scenarios": scenarios, "skipped": skipped}
