"""Exported acting-agent callbacks. Only the public task and its selected text files are needed."""
from pathlib import Path


def relative(name):
    path = Path(name)
    if (not path.parts or path.is_absolute() or ".." in path.parts or str(path) != name
            or path.parts[0] in {".git", ".codex", ".claude", ".mcp.json", ".agents", "hermit", "AGENTS.md", "CLAUDE.md"}):
        raise ValueError(f"unsafe or reserved workspace path {name!r}")
    return path


def prepare(task, workspace):
    for name, text in task["inputs"].items():
        path = workspace / relative(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(text)


def collect(task, workspace, log):
    files = {}
    for name in task["outputs"]:
        path = workspace / relative(name)
        if path.is_file() and path.resolve() == workspace.resolve() / name:
            files[name] = path.read_text(encoding="utf-8")
    return {"files": files}
