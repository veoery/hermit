"""Check the proposed criteria on historical work and write a normal Hermit benchmark per scenario."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

import yaml

from . import judge, workspace
from .discovery import Recording


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing or empty {label}")
    return value


def _task(recording: Recording, task: dict, key: str):
    start, end = task["start"], task["end"]
    if not (type(start) is type(end) is int and 1 <= start <= end <= len(recording.turns)):
        raise ValueError(f"{key}: invalid turn range")
    turns = recording.turns
    prompt = _text(task["prompt"], "prompt")
    accepted, rejected = task.get("accepted"), task.get("rejected", [])
    labels = [(n, False) for n in rejected]
    if accepted is not None:
        labels.append((accepted, True))
    if len(set(n for n, _ in labels)) != len(labels):
        raise ValueError(f"{key}: duplicate or conflicting judgments")
    for n, _ in labels:
        if type(n) is not int or not start <= n <= end or "reply" not in turns[n - 1]:
            raise ValueError(f"{key}: invalid labeled attempt {n}")

    inputs = {}
    before = recording.snapshot(start - 1)
    for name in task["inputs"]:
        workspace.relative(name)
        if name not in before:
            raise ValueError(f"{key}: missing input {name} before turn {start}")
        inputs[name] = before[name]

    criteria, outputs, evidence = [], set(), []
    for rule in task["criteria"]:
        check, n, name = rule["check"], rule["evidence"], rule.get("file")
        if type(n) is not int or not start <= n <= end:
            raise ValueError(f"{key}: invalid evidence turn {n}")
        evidence.append({"turn": n, "user": turns[n - 1]["user"]})
        item = {"description": _text(rule["description"], "criterion"), "check": check}
        if rule.get("hint"):
            item["hint"] = _text(rule["hint"], "feedback hint")
        if name is not None:
            workspace.relative(name)
            if name not in recording.meta["files"]:
                raise ValueError(f"{key}: unrecorded file {name}")
            item["file"] = name
            outputs.add(name)
        if check == "reference":
            if accepted is None:
                raise ValueError(f"{key}: reference requires an accepted attempt")
            expected = recording.snapshot(accepted).get(name) if name else turns[accepted - 1]["reply"]
            item["value"] = _text(expected, "accepted reference")
        elif check in ("equals", "contains"):
            item["value"] = _text(rule.get("value"), "comparison text")
        elif check != "rubric":
            raise ValueError(f"{key}: unknown check {check}")
        criteria.append(item)
    if not criteria:
        raise ValueError(f"{key}: no criteria")

    trials = []
    for n, expected in labels:
        verdict = judge.evaluate(prompt, criteria, turns[n - 1]["reply"], recording.snapshot(n))
        trials.append({"turn": n, "expected": expected, "passed": bool(verdict["score"]), "checks": verdict["checks"]})
    status = "unverified"
    if any(t["passed"] != t["expected"] for t in trials):
        status = "conflict"
    elif trials:
        status = "matched"
    row = {"id": key, "prompt": prompt, "inputs": inputs, "outputs": sorted(outputs),
           "_private": {"criteria": criteria}}
    review = {"id": key, "session": task["session"], "agent": recording.meta["agent"],
              "start": start, "end": end, "original": turns[start - 1]["user"], "evidence": evidence,
              "validation": status, "attempts": trials}
    return row, review


def _config():
    def model():
        return {"name": "gpt-5.4", "login": "chatgpt"}
    return {
        "data": {"tasks": "tasks.jsonl", "train": "train.txt", "val": "val.txt", "test": "test.txt",
                 "step_size": 1, "shuffle": False},
        "task_info": "task-info",
        "agent": {"base": "codex", "model": model(), "codex": {"web_search": False}, "concurrency": 1,
                  "params": {"prepare": "workspace.py:prepare", "collect": "workspace.py:collect"}},
        "environment": {"read": ["workspace.py"]},
        "judge": {"path": "judge.py"},
        "template": "prompt-only@1.0",
        "evolver": {"name": "codex", "base": "codex", "model": model(), "codex": {"web_search": False}},
        "sandbox": {"evolver": {"allowed_hosts": ["chatgpt.com", "auth.openai.com"]}},
        "trainer": {"run_name": "recorded", "output_dir": "runs", "epochs": 1, "budget": {"hours": 1}},
    }


def _export(folder: Path, name: str, rows: list, sources: dict):
    """Hold back later recordings together. Never split corrections to one session across train and test."""
    sessions = sorted(set(sources.values()), key=lambda s: (s[0], s[1]))
    count = max(1, len(sessions) // 5)
    test = sessions[-count:] if len(sessions) >= 2 else []
    val = sessions[-2 * count:-count] if len(sessions) >= 3 else []
    splits = {"train": [], "val": [], "test": []}
    for key in sorted(sources, key=sources.get):
        source = sources[key]
        splits["test" if source in test else "val" if source in val else "train"].append(key)
    for split, keys in splits.items():
        (folder / f"{split}.txt").write_text("".join(f"{key}\n" for key in keys))
    (folder / "tasks.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    (folder / "task-info").mkdir()
    (folder / "task-info/README.md").write_text(
        f"# {name}\n\nComplete the request using the provided files. All checks must pass. "
        "Feedback identifies failed checks and may give hints. Each task starts in a fresh workspace.\n")
    for module in (workspace, judge):
        shutil.copyfile(module.__file__, folder / Path(module.__file__).name)
    (folder / "run.yaml").write_text(yaml.safe_dump(_config(), sort_keys=False))
    return {split: len(keys) for split, keys in splits.items()}


def pack(plan: dict, root: Path, dest: Path):
    if plan.get("version") != 1 or not plan.get("scenarios"):
        raise ValueError("expected a version 1 plan with scenarios")
    recordings, used, summary = {}, set(), []
    for index, scenario in enumerate(plan["scenarios"], 1):
        name = _text(scenario["name"], "scenario name")
        folder = dest / f"scenario-{index:02d}"
        folder.mkdir()
        rows, reviews, sources = [], [], {}
        for i, task in enumerate(scenario["tasks"], 1):
            session = task["session"]
            if session not in recordings:
                recordings[session] = Recording.read(root, session)
            recording = recordings[session]
            key = f"task-{i:04d}"
            row, review = _task(recording, task, key)
            span = {(session, n) for n in range(task["start"], task["end"] + 1)}
            if used.intersection(span):
                raise ValueError(f"{session}: overlapping task ranges")
            used.update(span)
            reviews.append(review)
            if review["validation"] != "conflict":
                rows.append(row)
                sources[key] = (recording.meta["started"], session)
        (folder / "review.json").write_text(json.dumps(reviews, indent=2, ensure_ascii=False) + "\n")
        splits = _export(folder, name, rows, sources) if rows else {}
        summary.append({"name": name, "directory": folder.name, "splits": splits,
                        "sessions": len({review["session"] for review in reviews}),
                        **{status: sum(r["validation"] == status for r in reviews)
                           for status in ("matched", "unverified", "conflict")}})
    (dest / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    return summary
