"""From version 1 recordings to real Hermit rollouts. Scripted Chat Completions replies provide the
only model calls. A local Codex stand-in checks the exported workspace and writes the graded result."""
from io import BytesIO
import json
from pathlib import Path

import pytest

from hermit.agent.acting.agent import load_agent
from hermit.benchmarking import judge
from hermit.cli import main
from hermit.common import load_callable
from hermit.config import Config
from hermit.task import Benchmark
from hermit.trainer.rollout import run_one


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "sessions"
    monkeypatch.setenv("HERMIT_SESSIONS", str(root))
    for i, name in enumerate(("earlier", "middle", "later", "other")):
        session = root / name
        (session / "before").mkdir(parents=True)
        (session / "before/input.csv").write_text("a\na\nb\n")
        meta = {"agent": "claude" if i else "codex", "started": str(i), "finished": str(i + 1),
                "cwd": str(tmp_path if name != "other" else tmp_path.parent),
                "version": 1, "files": ["input.csv", "result.txt"]}
        (session / "session.json").write_text(json.dumps(meta))
        events = []
        for n, (user, answer) in enumerate([("Count entries", "3"), ("Only distinct values.", "2"),
                                             ("Correct, thanks", "OK"), ("What format is input.csv?", "CSV")], 1):
            folder = session / f"turns/{n}"
            folder.mkdir(parents=True)
            (folder / "result.txt").write_text(answer if n <= 2 else "2")
            (folder / "input.csv").write_text("a\na\nb\n")
            events.extend([{"kind": "user", "text": user}, {"kind": "tool", "name": "count"},
                           {"kind": "assistant", "text": answer, "snapshot": f"turns/{n}"}])
        (session / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return root


def count():
    return {"start": 1, "end": 3, "prompt": "Count distinct values in input.csv and write the count to result.txt.",
            "inputs": ["input.csv"], "accepted": 2, "rejected": [1],
            "criteria": [{"check": "reference", "file": "result.txt", "evidence": 2,
                          "description": "Count each distinct value once"}]}


def model(monkeypatch, *responses):
    requests = []
    replies = iter(responses)

    def post(request, timeout):
        assert request.full_url == "https://example.invalid/v1/chat/completions"
        assert request.get_header("Authorization") == "Bearer recording-key"
        requests.append(json.loads(json.loads(request.data)["messages"][1]["content"]))
        reply = {"choices": [{"message": {"content": json.dumps(next(replies))}}]}
        return BytesIO(json.dumps(reply).encode())

    monkeypatch.setenv("HERMIT_BENCHMARK_URL", "https://example.invalid/v1")
    monkeypatch.setenv("HERMIT_BENCHMARK_MODEL", "example")
    monkeypatch.setenv("HERMIT_BENCHMARK_API_KEY", "recording-key")
    monkeypatch.setattr(judge, "urlopen", post)
    return requests


def test_discovery_groups_corrected_tasks_and_the_export_runs_through_the_existing_agent_and_judge(
        sessions, tmp_path, monkeypatch):
    second = {"start": 4, "end": 4, "prompt": "Identify the format of input.csv", "inputs": ["input.csv"],
              "criteria": [{"check": "contains", "value": "CSV", "description": "Identify CSV", "evidence": 4}]}
    calls = model(monkeypatch, {"tasks": [count(), second]}, {"tasks": [count()]}, {"tasks": [count()]},
                  {"scenarios": [{"name": "Formats", "tasks": [2]}, {"name": "Counting", "tasks": [1, 3, 4]}]})
    assert main(["benchmark", "build", "--output", "suite"]) == 0
    assert len(calls) == 4 and calls[0]["turns"][1]["user"] == "Only distinct values."
    assert len(calls[-1]) == 4 and calls[0]["turns"][0]["tools"] == [{"name": "count"}]
    folder = tmp_path / "suite/scenario-01"
    summary = json.loads(Path("suite/summary.json").read_text())
    assert summary[0]["sessions"] == summary[0]["matched"] == 3 and summary[1]["unverified"] == 1
    review = json.loads((folder / "review.json").read_text())[0]
    assert [a["passed"] for a in review["attempts"]] == [False, True]
    assert review["evidence"] == [{"turn": 2, "user": "Only distinct values."}]
    assert "recording-key" not in (folder / "run.yaml").read_text()
    config = Config.load(folder / "run.yaml")
    bench = Benchmark.from_config(config)
    assert not bench.overlaps() and [len(bench.split(i)) for i in ("train", "val", "test")] == [1, 1, 1]
    task, = bench.split("train")
    assert task.id == "task-0001" and task.private["criteria"][0]["value"] == "2"
    assert set(task.given()) == {"id", "prompt", "inputs", "outputs"}
    binary = tmp_path / "codex"
    binary.write_text("""#!/bin/sh
set -eu
test -f input.csv
test ! -e result.txt
sort -u input.csv | wc -l | tr -d ' ' > result.txt
while [ "$1" != "-o" ]; do shift; done
echo done > "$2"
echo '{"type":"thread.started","thread_id":"t"}'
echo '{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}'
""")
    binary.chmod(0o700)
    params = dict(config.data["agent"]["params"], bin=str(binary), workspaces=str(tmp_path / "work"))
    params.pop("login", None)
    agent = load_agent(config.data["agent"]["name"], params, folder)
    score = load_callable("judge.py:score", folder)
    record = run_one(task, None, agent.run, score)
    assert record["status"] == "ok" and record["judge"]["score"] == 1, record
    assert "_private" not in record["input"]


def test_a_disagreement_excludes_the_case_and_a_reviewed_plan_can_be_repacked_offline(sessions, monkeypatch):
    task = count()
    task["criteria"][0].update(check="equals", value="3")
    model(monkeypatch, {"tasks": [task]}, {"scenarios": [{"name": "Counts", "tasks": [1]}]})
    assert main(["benchmark", "discover", "earlier", "--output", "draft"]) == 0
    monkeypatch.delenv("HERMIT_BENCHMARK_MODEL")
    assert main(["benchmark", "pack", "draft/plan.json", "--output", "bad"]) == 2
    assert json.loads(Path("bad/summary.json").read_text())[0]["conflict"] == 1
    assert not Path("bad/scenario-01/run.yaml").exists()
    plan = json.loads(Path("draft/plan.json").read_text())
    plan["scenarios"][0]["tasks"][0]["criteria"][0]["value"] = "2"
    Path("reviewed.json").write_text(json.dumps(plan))
    assert main(["benchmark", "pack", "reviewed.json", "--output", "ok"]) == 0
    assert Path("ok/scenario-01/train.txt").read_text().strip() == "task-0001"
    assert Path("ok/scenario-01/test.txt").read_text() == ""
    assert main(["benchmark", "pack", "reviewed.json", "--output", "ok"]) == 2


def test_a_rubric_requires_a_boolean_and_never_sends_the_original_recording(monkeypatch):
    calls = model(monkeypatch, {"pass": False}, {"pass": "false"})
    rules = [{"description": "Explain the result", "check": "rubric"}]
    assert not judge.evaluate("Explain", rules, "No", {})["score"]
    assert calls[0] == {"task": "Explain", "criterion": "Explain the result", "submission": "No"}
    with pytest.raises(ValueError, match="boolean"):
        judge.evaluate("Explain", rules, "No", {})


def test_a_failed_check_returns_only_the_hint_and_no_reference_or_expert_message():
    rules = [{"description": "private instruction", "check": "equals", "value": "private answer",
              "hint": "Check the count."}]
    result = judge.evaluate("Count", rules, "wrong", {})
    assert result == {"score": 0, "checks": [False], "feedback": "Check 1 failed. Check the count."}


def test_discovery_preserves_skip_reasons_and_does_not_send_open_sessions(sessions, monkeypatch):
    pending = sessions / "middle"
    (pending / "session.json").write_text(json.dumps({"version": 1, "cwd": str(Path.cwd())}))
    (pending / "events.jsonl").write_text('{"partial":')
    calls = model(monkeypatch, {"tasks": [], "skipped": ["Requires a live database."]})
    assert main(["benchmark", "discover", "earlier", "middle", "--output", "draft"]) == 2
    assert len(calls) == 1
    plan = json.loads(Path("draft/plan.json").read_text())
    assert plan["skipped"][0]["reason"] == "Requires a live database."
    assert plan["skipped"][1]["session"] == "middle"


def test_a_grouping_that_duplicates_or_drops_tasks_is_refused(sessions, monkeypatch):
    model(monkeypatch, {"tasks": [count()]}, {"tasks": [count()]},
          {"scenarios": [{"name": "duplicates", "tasks": [1, 1]}]})
    assert main(["benchmark", "build", "earlier", "later", "--output", "suite"]) == 2
    assert not Path("suite").exists()


@pytest.mark.parametrize("change", [{"inputs": ["../outside"]}, {"inputs": ["absent"]}, {"end": 99},
                                    {"criteria": []}, {"accepted": 1}, {"session": "../other"}])
def test_an_invalid_plan_cannot_export_an_unreplayable_task(sessions, change):
    task = {**count(), "session": "earlier", **change}
    Path("plan").write_text(json.dumps({"version": 1, "scenarios": [{"name": "test", "tasks": [task]}]}))
    assert main(["benchmark", "pack", "plan", "--output", "bad"]) == 2
    assert not Path("bad/scenario-01/run.yaml").exists()
