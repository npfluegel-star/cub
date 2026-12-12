# overseer/evaluator.py
import subprocess

CONFIDENCE_THRESHOLD = 0.6


def _run_check(worktree_path: str, command: str) -> tuple[bool, str]:
    proc = subprocess.run(
        command, shell=True, cwd=worktree_path, capture_output=True, text=True, timeout=600
    )
    return proc.returncode == 0, f"exit={proc.returncode}\n{proc.stdout}{proc.stderr}"
