from dataclasses import dataclass
import yaml


@dataclass
class Brief:
    goal: str
    acceptance_criteria: list[str]
    check_command: str
    target_dir: str
    constraints: list[str]
    max_iterations: int
    max_wall_seconds_per_iteration: int | None = None
    max_wall_seconds_total: int | None = None
    max_turns_per_iteration: int | None = None


def load_brief(path: str) -> Brief:
    with open(path) as f:
        data = yaml.safe_load(f) or {}
    for key in ("goal", "check_command", "target_dir"):
        if key not in data or data[key] in (None, ""):
            raise ValueError(f"brief is missing required key: {key}")
    return Brief(
        goal=data["goal"],
        acceptance_criteria=list(data.get("acceptance_criteria") or []),
        check_command=data["check_command"],
        target_dir=data["target_dir"],
        constraints=list(data.get("constraints") or []),
        max_iterations=int(data.get("max_iterations", 5)),
        max_wall_seconds_per_iteration=int(data["max_wall_seconds_per_iteration"]) if "max_wall_seconds_per_iteration" in data else None,
        max_wall_seconds_total=int(data["max_wall_seconds_total"]) if "max_wall_seconds_total" in data else None,
        max_turns_per_iteration=int(data["max_turns_per_iteration"]) if "max_turns_per_iteration" in data else None,
    )
