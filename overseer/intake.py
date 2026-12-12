import hashlib
import json, re, subprocess, tempfile, os, shutil
from dataclasses import dataclass

@dataclass
class TaskSpec:
    id: str
    title: str
    goal: str
    constraints: list
    depends_on: list

@dataclass
class CheckPlan:
    check_command: str
    test_files: dict

def _parse_json(text):
    text = text.strip()
    # Direct parse
    try:
        return json.loads(text)
    except Exception:
        pass
    # Strip markdown fences and retry
    stripped = text
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[a-zA-Z]*\n?", "", stripped)
        stripped = re.sub(r"\n?```$", "", stripped).strip()
    try:
        return json.loads(stripped)
    except Exception:
        pass
    # Balanced bracket extraction: find first { or [ and find its matching close
    openers = {'{': '}', '[': ']'}
    for start_idx, ch in enumerate(stripped):
        if ch not in openers:
            continue
        close_ch = openers[ch]
        depth = 0
        for end_idx in range(start_idx, len(stripped)):
            c = stripped[end_idx]
            if c == ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    candidate = stripped[start_idx:end_idx + 1]
                    try:
                        return json.loads(candidate)
                    except Exception:
                        break
    raise ValueError(f"no JSON found in model output: {text[:200]}")

def order_tasks(tasks):
    by_id = {t.id: t for t in tasks}
    for t in tasks:
        for d in t.depends_on:
            if d not in by_id:
                raise ValueError(f"task {t.id} depends on unknown task {d}")
    indeg = {t.id: len(t.depends_on) for t in tasks}
    ordered, ready = [], [t for t in tasks if indeg[t.id] == 0]
    while ready:
        n = ready.pop(0); ordered.append(n)
        for t in tasks:
            if n.id in t.depends_on:
                indeg[t.id] -= 1
                if indeg[t.id] == 0:
                    ready.append(t)
    if len(ordered) != len(tasks):
        raise ValueError("dependency cycle detected")
    return ordered

def baseline_fails(check_plan, target_dir):
    wt = tempfile.mkdtemp(prefix="cub-baseline-")
    try:
        subprocess.run(["git", "-C", target_dir, "worktree", "add", "--detach", wt, "HEAD"],
                       check=True, capture_output=True)
        for path, contents in check_plan.test_files.items():
            full = os.path.join(wt, path)
            parent = os.path.dirname(full)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(full, "w") as f:
                f.write(contents)
        rc = subprocess.run(check_plan.check_command, shell=True, cwd=wt, capture_output=True).returncode
        return rc != 0
    finally:
        subprocess.run(["git", "-C", target_dir, "worktree", "remove", "--force", wt], capture_output=True)
        shutil.rmtree(wt, ignore_errors=True)


def _oracle_checksums(test_files: dict) -> dict:
    """Compute sha256 of each oracle file's FROZEN content (as-materialized ground truth).

    Args:
        test_files: {path: contents} dict (the oracle ground truth).

    Returns:
        {path: sha256hex} deterministic checksum of each file's bytes.
    """
    checksums = {}
    for path, contents in test_files.items():
        h = hashlib.sha256(contents.encode("utf-8")).hexdigest()
        checksums[path] = h
    return checksums


def _materialize(target_dir, test_files):
    if not test_files:
        return
    for path, contents in test_files.items():
        full = os.path.join(target_dir, path)
        if os.path.dirname(full):
            os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(contents)
    subprocess.run(["git", "-C", target_dir, "add", "-A"], check=True, capture_output=True)
    status = subprocess.run(["git", "-C", target_dir, "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    if status:
        subprocess.run(["git", "-C", target_dir, "commit", "-q", "-m", "intake: acceptance check"], check=True, capture_output=True)


