# Turn everyday work into a benchmark

Use this when you have examples of a recurring job and the corrections that made the results useful.
The builder reads [recorded sessions](interactive.md), separates requests from retries, groups similar
tasks across sessions and proposes checks. You can edit the proposal before using it. Each group becomes
a separate [Hermit benchmark](../framework/task.md).

Recording, construction and training are separate commands. Nothing trains or deploys an adapter when
you exit the agent or build a benchmark.

## Try it with a small report

1. In a scratch project, create a small `input.csv` with one identifier per line and some repeated identifiers.
2. Start `hermit codex --record-file input.csv --record-file count.txt`. You can substitute `claude` or `copilot`.
3. Ask the agent to count entries and write the number to `count.txt`. If it counts duplicates, explain that
   you need distinct identifiers. Confirm the correct result, then exit. Start new sessions with different
   inputs for more cases.
4. Run `hermit sessions` to see the recorded launches.

### Choose a model for discovery

Point the builder at a Chat Completions endpoint that supports JSON object responses. For example, for a
local server listening on port 8000, substitute the model ID your server provides.

```bash
export HERMIT_BENCHMARK_URL=http://127.0.0.1:8000/v1
export HERMIT_BENCHMARK_MODEL=your-model-id
```

Set `HERMIT_BENCHMARK_API_KEY` in your environment if your endpoint needs a bearer token.
The builder does not use the agent's login. There is no default destination for recordings.

**What leaves the machine if you choose a remote endpoint?** Discovery sends user turns, assistant replies,
tool names and excerpts of arguments and results, plus recorded file names. Tool data can include file contents.
A grouping request includes proposed prompts and criteria. Rubric checks send a task, criterion and submitted
text, which may be a whole output file. Model requests can incur charges. Use a suitable endpoint for the data.

### Build

From the same project directory, run the following.

```bash
hermit benchmark build --output ~/hermit-reports
```

With no IDs, discovery uses finished recordings launched in **this directory**. To choose specific recordings,
pass their IDs from `hermit sessions` as positional arguments, even across projects. Each selected recording
with prompts gets one extraction request. A final request groups the proposed tasks by goal and criteria.
The builder lists scenarios seen in more recordings first, saves a plan, checks it against the recorded
attempts and writes the benchmarks.

Use a new output directory on every run. The output contains private work, including reference results.
Keep it outside the project you give the agent.

### Review before packaging

For more control, split the same operation into two steps.

```bash
hermit benchmark discover --output ~/report-draft
# Review and edit ~/report-draft/plan.json
hermit benchmark pack ~/report-draft/plan.json --output ~/reviewed-reports
```

You can also edit the `plan.json` from `build` and run `pack` again. Keep the source recordings available
under the same `HERMIT_SESSIONS` directory until packaging finishes. A plan with only text comparisons
can be packed offline. A plan with rubric checks needs the endpoint when it grades historical attempts.

## Read the plan

A version 1 plan contains `scenarios`, each with a name and tasks, and a list of `skipped` items with reasons.
Here is one possible task in the report scenario.

```json
{
  "session": "replace-with-recording-id",
  "start": 1,
  "end": 3,
  "prompt": "Write the number of distinct identifiers in input.csv to count.txt.",
  "inputs": ["input.csv"],
  "accepted": 2,
  "rejected": [1],
  "criteria": [
    {
      "description": "The file contains the distinct count.",
      "evidence": 2,
      "hint": "Check whether repeated identifiers were counted twice.",
      "check": "reference",
      "file": "count.txt"
    }
  ]
}
```

Turn numbers start at 1. Each user message starts a turn. Here the first reply was wrong, the second was
correct and the third user message confirmed it. `accepted` points to the **work**, and `evidence` points to
the **user message** supporting a rule. Use `null` for an unknown accepted attempt and `[]` for no known
rejections. Silence is inconclusive. The inclusive task ranges within a recording must be disjoint.

The standalone prompt can incorporate clarifications. Check that it contains enough information to solve the
task without revealing the answer. Inputs come from the launch snapshot or the reply immediately preceding
the task. File checks use the snapshot of the specified attempt during construction, and the files the new
agent produces during evaluation. Omit `file` to check the final reply.

| Check | What passes |
|---|---|
| `equals` | The text equals `value` after trimming surrounding whitespace |
| `contains` | The text contains the exact substring in `value` |
| `reference` | The text matches the accepted work after trimming surrounding whitespace. Use only for a unique answer. |
| `rubric` | A model judges that the submission satisfies `description` |

Every check must pass. A missing file fails its check. A failed model request or invalid verdict raises an
error. The generated judge exposes failed check numbers and optional `hint` text to the learner. Check that
hints do not reveal private answers. The builder uses fixed checks and never executes model-generated code.

## Inspect the result

Read `summary.json` for the scenario names, counts and splits. In each `scenario-01/`, `scenario-02/`, etc.,
`review.json` links the original request and supporting messages to the proposed task. It reports whether
historical grades agreed with the proposed labels.

- **matched** means the checks agreed on all labeled attempts. Even one labeled attempt qualifies.
- **unverified** means there were no labeled attempts. The task is included for review.
- **conflict** means the checks disagreed with at least one label. The task is excluded. If every task in
  a group conflicts, the group has a review file only.

The model inferred those labels too. Review a sample, especially for rules requiring expert judgment.
A structurally invalid proposal stops packaging. Correct the saved plan and pack it into a fresh directory.

Each group with usable tasks has `tasks.jsonl`, split files, `workspace.py`, `judge.py`, `task-info/README.md` and
`run.yaml`. The task rows include the input text and a judge-only `_private` field. Treat the full file as
private. The installed Hermit framework can run this folder without the original recordings or discovery service.
Rubric grading still needs the configured endpoint.

The newest recording or roughly the latest fifth of recordings forms the test set. With three or more
recordings, the preceding group forms validation. The remainder is training. One recording gives training
only. Multiple tasks from one recording stay together within each scenario.

## Use the existing training workflow

The generated example configuration uses a signed-in Codex CLI with `gpt-5.4` for acting and learning,
the prompt-only adapter and one epoch with a one-hour budget. You can change [agents and models](../framework/configuration.md)
independently of the CLI that produced the recording. Check the software and inputs before training.
These commands can use the configured model accounts. Run evaluation only with a nonempty test split.

```bash
cd ~/hermit-reports/scenario-01
hermit check --config run.yaml
hermit eval --config run.yaml --adapter none
hermit train --config run.yaml
hermit eval --config run.yaml --adapter final
```

## Initial scope

Start with small collections of text-based tasks. Each session must fit the discovery model's context.
The builder handles UTF-8 text files explicitly selected during recording. It does not reinstall the original
software, recreate a database or simulate further human interaction. Configure any additional
[environment access](sandbox.md) the software needs. Leave cases with missing context in the draft.
The `after/` copy is for inspection. It never substitutes for the state of an earlier attempt.
