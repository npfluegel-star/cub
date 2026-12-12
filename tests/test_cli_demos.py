# tests/test_cli_demos.py
"""Tests for `cub demos-select` and the eval-gating documentation for demo sets.

demos-select:
  - --query surfaces the most relevant examples first (keyword overlap)
  - --k caps the number of results
  - diversity filter skips a near-duplicate of an already-selected demo
  - only GOLD examples (graded_by='human', held_out=1, human_competence='backed') are eligible
  - reviewer-graded / unsure rows are NOT selectable as demos

structural:
  - the eval-gating note for demos appears in the cub-optimize or cub-eval skill
"""
import json
import pathlib

import pytest

from overseer.store import Store
from overseer.cli import _select_demos, _token_overlap_count
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _seed(store, id, task_context, artifact, human_label="done",
          reviewer_confidence=0.9, graded_by="human",
          human_competence="backed", held_out=1, created_at=None):
    """Insert a dataset_example row, optionally overriding created_at for ordering tests."""
    import time as _time
    store.add_dataset_example(
        id, task_context, artifact,
        "done",  # reviewer_state
        reviewer_confidence,
        human_label,
        None,    # quality
        "real_run",
        held_out,
        graded_by=graded_by,
        human_competence=human_competence,
    )
    if created_at is not None:
        # Patch created_at so we control recency ordering
        with store._connect() as conn:
            conn.execute(
                "UPDATE dataset_examples SET created_at=? WHERE id=?",
                (created_at, id),
            )


# ---------------------------------------------------------------------------
# Unit tests for _select_demos helper
# ---------------------------------------------------------------------------

class TestSelectDemosHelper:
    """Pure-unit tests — no DB, no CLI."""

    def _make_ex(self, id, task_context, artifact, human_label="done",
                 reviewer_confidence=0.9, created_at=1000.0):
        return {
            "id": id,
            "task_context": task_context,
            "artifact": artifact,
            "human_label": human_label,
            "reviewer_confidence": reviewer_confidence,
            "created_at": created_at,
        }

    def test_empty_pool_returns_empty(self):
        assert _select_demos([], query=None, k=5) == []

    def test_k_caps_results(self):
        examples = [
            self._make_ex(f"e{i}", f"context {i}", f"artifact {i}", created_at=float(i))
            for i in range(10)
        ]
        result = _select_demos(examples, query=None, k=3)
        assert len(result) <= 3

    def test_result_fields(self):
        """Each returned item must have id, task_context, artifact, human_label, score."""
        examples = [self._make_ex("e1", "build widget", "diff here")]
        result = _select_demos(examples, query=None, k=5)
        assert len(result) == 1
        item = result[0]
        assert set(item.keys()) >= {"id", "task_context", "artifact", "human_label", "score"}

    def test_query_ranks_relevant_first(self):
        """An example with more query-token overlap must rank before a less relevant one."""
        relevant = self._make_ex("rel", "widget build deploy", "fix the widget code", created_at=1.0)
        irrelevant = self._make_ex("irr", "database migration schema", "alter table", created_at=2.0)
        result = _select_demos([irrelevant, relevant], query="widget build", k=5)
        ids = [r["id"] for r in result]
        assert ids.index("rel") < ids.index("irr")

    def test_no_query_recency_ordering(self):
        """Without a query, newer examples (higher created_at) rank first."""
        old = self._make_ex("old", "ctx", "art", created_at=1.0)
        new = self._make_ex("new", "ctx2", "art2", created_at=999.0)
        result = _select_demos([old, new], query=None, k=5)
        ids = [r["id"] for r in result]
        assert ids[0] == "new"

    def test_diversity_skips_near_duplicate(self):
        """A candidate that is nearly identical to an already-selected demo should be skipped."""
        # First demo: "alpha beta gamma delta epsilon"
        first = self._make_ex("e1", "alpha beta gamma delta epsilon",
                               "alpha beta gamma delta epsilon", created_at=10.0)
        # Near-duplicate: same tokens — should be skipped
        dup = self._make_ex("e2", "alpha beta gamma delta epsilon",
                             "alpha beta gamma delta epsilon", created_at=5.0)
        # Diverse: completely different tokens
        diverse = self._make_ex("e3", "xyz abc qrs tuv wxy", "one two three", created_at=1.0)

        result = _select_demos([first, dup, diverse], query=None, k=3)
        ids = [r["id"] for r in result]
        # Near-duplicate (e2) must be excluded; e1 and e3 included
        assert "e2" not in ids
        assert "e1" in ids
        assert "e3" in ids

    def test_decisive_confidence_preferred(self):
        """High-confidence (decisive) examples should score higher than ambiguous ones."""
        decisive = self._make_ex("d", "unique topic here", "artifact text", reviewer_confidence=0.95)
        ambiguous = self._make_ex("a", "unique topic here", "artifact text", reviewer_confidence=0.51)
        # Both have equal relevance (same text); decisive should win on clarity tiebreak
        result = _select_demos([ambiguous, decisive], query="unique topic here", k=5)
        ids = [r["id"] for r in result]
        assert ids[0] == "d"

    def test_deterministic_ordering(self):
        """Calling _select_demos twice with same inputs yields same result."""
        examples = [
            self._make_ex(f"e{i}", f"context {i} foo bar", f"artifact {i}", created_at=float(i))
            for i in range(8)
        ]
        r1 = _select_demos(examples, query="foo bar", k=4)
        r2 = _select_demos(examples, query="foo bar", k=4)
        assert [x["id"] for x in r1] == [x["id"] for x in r2]


# ---------------------------------------------------------------------------
# CLI integration tests (demos-select via _run)
# ---------------------------------------------------------------------------

class TestDemosSelectCLI:
    """End-to-end tests via the CLI entry-point."""

    def test_demos_select_basic(self, tmp_path):
        """demos-select returns a JSON list."""
        db = str(tmp_path / "o.db")
        store = Store(db)
        _seed(store, "e1", "build widget", "implement widget", created_at=1000.0)
        rc, out = _run(["demos-select", "--db", db])
        assert rc == 0
        result = json.loads(out)
        assert isinstance(result, list)

    def test_k_flag_caps_results(self, tmp_path):
        """--k 2 must return at most 2 items from a pool of 5."""
        db = str(tmp_path / "o.db")
        store = Store(db)
        for i in range(5):
            _seed(store, f"e{i}", f"context alpha {i}", f"artifact {i}", created_at=float(i))
        rc, out = _run(["demos-select", "--db", db, "--k", "2"])
        assert rc == 0
        result = json.loads(out)
        assert len(result) <= 2

    def test_query_surfaces_relevant_first(self, tmp_path):
        """--query should surface the most-relevant example first."""
        db = str(tmp_path / "o.db")
        store = Store(db)
        _seed(store, "irr", "database schema migration", "alter table add column",
              created_at=200.0)
        _seed(store, "rel", "widget build deploy pipeline", "fix widget and deploy",
              created_at=100.0)
        rc, out = _run(["demos-select", "--db", db, "--query", "widget deploy"])
        assert rc == 0
        result = json.loads(out)
        ids = [r["id"] for r in result]
        assert ids[0] == "rel", f"Expected 'rel' first, got {ids}"

    def test_diversity_skip_near_duplicate(self, tmp_path):
        """A near-duplicate of an already-selected demo must be skipped."""
        db = str(tmp_path / "o.db")
        store = Store(db)
        # Two near-identical examples (same tokens, high overlap)
        _seed(store, "dup1", "alpha beta gamma delta epsilon zeta",
              "alpha beta gamma delta epsilon zeta", created_at=300.0)
        _seed(store, "dup2", "alpha beta gamma delta epsilon zeta",
              "alpha beta gamma delta epsilon zeta", created_at=200.0)
        # One diverse example
        _seed(store, "div", "utterly different tokens xyz abc qrs",
              "one two three four five", created_at=100.0)

        rc, out = _run(["demos-select", "--db", db, "--k", "3"])
        assert rc == 0
        result = json.loads(out)
        ids = [r["id"] for r in result]
        # Only one of the duplicates should appear
        dup_count = sum(1 for i in ids if i in ("dup1", "dup2"))
        assert dup_count == 1, f"Expected exactly 1 near-duplicate selected, got ids={ids}"
        assert "div" in ids

    def test_only_gold_eligible(self, tmp_path):
        """Non-gold examples (reviewer-graded, unsure human_competence, not held-out) must not appear."""
        db = str(tmp_path / "o.db")
        store = Store(db)

        # GOLD (eligible)
        _seed(store, "gold1", "build feature X", "implement feature",
              graded_by="human", human_competence="backed", held_out=1, created_at=100.0)

        # NOT eligible: graded_by='reviewer' (not human)
        _seed(store, "rev1", "build feature Y", "implement Y",
              graded_by="reviewer", human_competence="backed", held_out=1, created_at=200.0)

        # NOT eligible: human_competence='unsure' (not backed)
        _seed(store, "unsure1", "build feature Z", "implement Z",
              graded_by="human", human_competence="unsure", held_out=1, created_at=300.0)

        # NOT eligible: held_out=0 (not in eval pool)
        _seed(store, "noheld", "build feature W", "implement W",
              graded_by="human", human_competence="backed", held_out=0, created_at=400.0)

        rc, out = _run(["demos-select", "--db", db, "--k", "10"])
        assert rc == 0
        result = json.loads(out)
        ids = [r["id"] for r in result]
        assert "gold1" in ids, f"Gold example must be selected; got {ids}"
        assert "rev1" not in ids, f"Reviewer-graded must NOT be selected; got {ids}"
        assert "unsure1" not in ids, f"Unsure competence must NOT be selected; got {ids}"
        assert "noheld" not in ids, f"Not-held-out must NOT be selected; got {ids}"

    def test_result_schema(self, tmp_path):
        """Each returned item must have id, task_context, artifact, human_label, score."""
        db = str(tmp_path / "o.db")
        store = Store(db)
        _seed(store, "e1", "build a widget", "widget diff here", created_at=100.0)
        rc, out = _run(["demos-select", "--db", db])
        assert rc == 0
        items = json.loads(out)
        assert len(items) == 1
        item = items[0]
        for key in ("id", "task_context", "artifact", "human_label", "score"):
            assert key in item, f"Missing key '{key}' in result item"

    def test_empty_pool_returns_empty_list(self, tmp_path):
        """When there are no gold examples, demos-select returns []."""
        db = str(tmp_path / "o.db")
        Store(db)
        rc, out = _run(["demos-select", "--db", db])
        assert rc == 0
        assert json.loads(out) == []

    def test_default_k_is_5(self, tmp_path):
        """Without --k, the default of 5 is applied (returns at most 5 results)."""
        db = str(tmp_path / "o.db")
        store = Store(db)
        # Seed 8 gold examples (all unique enough not to be diversity-skipped)
        for i in range(8):
            _seed(store, f"e{i}", f"unique context number {i} foo",
                  f"unique artifact {i} bar", created_at=float(i))
        rc, out = _run(["demos-select", "--db", db])
        assert rc == 0
        result = json.loads(out)
        assert len(result) <= 5


# ---------------------------------------------------------------------------
# Structural: eval-gating for demos documented in cub-optimize or cub-eval skill
# ---------------------------------------------------------------------------

class TestDemosEvalGatingDoc:
    """The eval-gating discipline for demo sets must be documented in a skill file."""

    def _skill_text(self, name: str) -> str:
        path = pathlib.Path(__file__).parents[1] / "cub" / "skills" / name / "SKILL.md"
        if path.exists():
            return path.read_text()
        return ""

    def test_demos_eval_gate_mentioned_in_optimize_or_eval_skill(self):
        """The word 'demos' AND 'eval-gate' (or eval_gate) must appear in the optimize or eval skill."""
        optimize_text = self._skill_text("cub-optimize").lower()
        eval_text = self._skill_text("cub-eval").lower()
        combined = optimize_text + eval_text

        has_demos = "demos" in combined or "demo" in combined
        has_gate = "eval-gate" in combined or "eval_gate" in combined or "demos-select" in combined
        assert has_demos and has_gate, (
            "Neither cub-optimize nor cub-eval SKILL.md mentions demos + eval-gate. "
            "Add a note that a selected demo set is a CANDIDATE change and must be "
            "eval-gated (like principles) before use."
        )
