from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse
from ..store import Store
from . import view_models as vm


def register_routes(app):
    def store() -> Store:
        return Store(app.state.db_path)

    @app.get("/", response_class=HTMLResponse)
    def job_board(request: Request):
        s = store()
        rows = [vm.job_row(j, s.latest_iteration(j["job_id"])) for j in s.list_jobs()]
        return app.state.templates.TemplateResponse(request, "jobs.html", {"jobs": rows})

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_detail(request: Request, job_id: str):
        s = store()
        job = s.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="no such job")
        its = [vm.iteration_row(it) for it in s.get_iterations(job_id)]
        return app.state.templates.TemplateResponse(request, "job_detail.html",
            {"job": job, "iterations": its})

    @app.get("/inbox", response_class=HTMLResponse)
    def inbox(request: Request):
        import os
        from ..cli import build_briefing, _resolve_activity_db, _resolve_review_db
        from ..store import Store as _Store
        s = store()

        # O4: wire in the home-level activity store so patterns appear.
        # Fail-safe: any error → pass None (briefing must never crash).
        act_store = None
        _now_dow = None
        _now_bucket = None
        try:
            from datetime import datetime as _dt, timezone as _tz
            from ..patterns import _DOW_NAMES as _dn, _hour_bucket as _hb
            _act_db = _resolve_activity_db()
            if os.path.exists(_act_db):
                act_store = _Store(_act_db)
                _now = _dt.now(tz=_tz.utc)
                _now_dow = _dn[_now.weekday()]
                _now_bucket = _hb(_now.hour)
        except Exception:
            act_store = None

        # P3: wire in the global review store for learning-readiness block.
        # Fail-safe: if absent/errors → pass None (backward-compat; never crashes).
        rev_store = None
        try:
            _rev_db = _resolve_review_db()
            if os.path.exists(_rev_db):
                rev_store = _Store(_rev_db)
        except Exception:
            rev_store = None

        briefing = build_briefing(s, activity_store=act_store,
                                  _now_dow=_now_dow, _now_bucket=_now_bucket,
                                  review_store=rev_store)
        return app.state.templates.TemplateResponse(request, "inbox.html", briefing)

    register_review_routes(app, store)  # defined in Task 4; stub below


def register_review_routes(app, store):
    from fastapi import Form
    from fastapi.responses import RedirectResponse
    from ..goldset import gold_from_feedback
    from ..probes import grade_probe
    import uuid

    @app.get("/review", response_class=HTMLResponse)
    def review(request: Request):
        s = store()
        reviewable = s.list_reviewable()
        probes = [vm.probe_row(p) for p in s.list_probes(status="surfaced")]
        return app.state.templates.TemplateResponse(request, "review.html",
            {"reviewable": reviewable, "probes": probes})

    @app.post("/review/feedback")
    def post_feedback(job_id: str = Form(...), n: int = Form(...),
                      verdict: str = Form(...), note: str = Form("")):
        s = store()
        fid = "f_" + uuid.uuid4().hex[:10]
        s.add_feedback(fid, job_id, n, verdict, note=note)
        gold_from_feedback({"id": fid, "job_id": job_id, "n": n, "human_verdict": verdict}, s)
        return RedirectResponse("/review", status_code=303)

    @app.post("/review/grade")
    def post_grade(probe_id: str = Form(...), verdict: str = Form(...)):
        grade_probe(probe_id, verdict, store())
        return RedirectResponse("/review", status_code=303)

    @app.get("/principles", response_class=HTMLResponse)
    def principles(request: Request):
        s = store()
        summary = vm.principle_summary(s.list_active_principles())
        return app.state.templates.TemplateResponse(request, "principles.html",
            {"summary": summary, "stats": s.get_principle_stats()})
