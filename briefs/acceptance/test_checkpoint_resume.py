"""Independent acceptance test for `checkpointlib`. The worker must make this pass and must
NOT modify this file. Plain Python — no pytest, no pip needed. Run from the repo root:

    python3 briefs/acceptance/test_checkpoint_resume.py

Exits 0 and prints ACCEPTANCE PASS on success; prints ACCEPTANCE FAIL and exits 1 otherwise.
`checkpointlib` must be importable from the repo root (a module or package on sys.path[0]).
"""
import importlib
import os
import sys
import tempfile


def _store(path):
    cl = importlib.import_module("checkpointlib")
    return cl.CheckpointStore(path)


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "ck.db")

        # save -> load roundtrip
        s = _store(path)
        s.save("job1", 3, {"k": "v"})
        loaded = s.load("job1")
        assert loaded is not None, "load returned None after save"
        assert loaded.step == 3, f"expected step 3, got {loaded.step!r}"
        assert loaded.state == {"k": "v"}, f"unexpected state {loaded.state!r}"

        # persists across a fresh instance (simulated crash / reopen)
        _store(path).save("job2", 5, {"n": 1})
        reopened = _store(path).load("job2")
        assert reopened is not None and reopened.step == 5, "state did not persist across instances"

        # idempotent repeat save at the same step
        s.save("job1", 3, {"k": "v"})
        s.save("job1", 3, {"k": "v"})
        assert _store(path).load("job1").state == {"k": "v"}, "repeat save corrupted state"

        # missing job -> None
        assert _store(path).load("does-not-exist") is None, "missing job should return None"

    print("ACCEPTANCE PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print(f"ACCEPTANCE FAIL: {e}")
        sys.exit(1)
