from __future__ import annotations

import csv
import io
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select

from app.api.deps import Ctx, get_ctx, require_admin
from app.api.schemas import KeyIn, PromptCsvIn, PromptIn, SettingsIn
from app.models import (INTENTS, Citation, Prompt, ProviderKey, RawAnswer, Run, WeeklyMetric, utcnow)
from app.providers.base import ProviderError
from app.providers.registry import get_provider, list_providers
from app.security.crypto import encrypt_secret
from app.services.runner import RunConfigError, plan_run, run_label_now

router = APIRouter(prefix="/api", tags=["data"])


# ---------------------------------------------------------------- providers & keys
@router.get("/providers")
def providers(ctx: Ctx = Depends(get_ctx)):
    return [{"id": p.id, "label": p.label, "default_model": p.default_model,
             "models": p.suggested_models, "key_hint": p.key_hint,
             "can_search": p.can_search, "can_read": p.can_read} for p in list_providers()]


def _key_out(k: ProviderKey) -> Dict[str, Any]:
    return {"provider": k.provider, "last4": k.last4, "status": k.status, "last_error": k.last_error,
            "validated_at": k.validated_at.isoformat() if k.validated_at else None}


@router.get("/keys")
def list_keys(ctx: Ctx = Depends(get_ctx)):
    rows = ctx.db.scalars(select(ProviderKey).where(ProviderKey.tenant_id == ctx.tenant_id))
    return [_key_out(k) for k in rows]  # never returns ciphertext or plaintext


@router.put("/keys/{provider}")
def put_key(provider: str, body: KeyIn, ctx: Ctx = Depends(require_admin)):
    try:
        prov = get_provider(provider)
    except KeyError:
        raise HTTPException(404, "Unknown provider")
    status, err = "valid", ""
    try:
        prov.validate(body.api_key)
    except ProviderError as e:
        if e.auth:
            raise HTTPException(400, "The provider rejected this key. Check it and try again.")
        status, err = "unverified", str(e)[:300]  # provider hiccup: store, flag, user can re-test
    row = ctx.db.scalar(select(ProviderKey).where(ProviderKey.tenant_id == ctx.tenant_id,
                                                  ProviderKey.provider == provider))
    if not row:
        row = ProviderKey(tenant_id=ctx.tenant_id, provider=provider, ciphertext="", last4="")
        ctx.db.add(row)
    row.ciphertext = encrypt_secret(body.api_key, ctx.tenant_id, provider)
    row.last4, row.status, row.last_error = body.api_key[-4:], status, err
    row.validated_at = utcnow() if status == "valid" else None
    ctx.audit("key.set", provider)  # never log the key itself
    ctx.db.commit()
    return _key_out(row)


@router.post("/keys/{provider}/test")
def test_key(provider: str, ctx: Ctx = Depends(require_admin)):
    from app.security.crypto import CryptoError, decrypt_secret
    row = ctx.db.scalar(select(ProviderKey).where(ProviderKey.tenant_id == ctx.tenant_id,
                                                  ProviderKey.provider == provider))
    if not row:
        raise HTTPException(404, "No key saved")
    try:
        get_provider(provider).validate(decrypt_secret(row.ciphertext, ctx.tenant_id, provider))
        row.status, row.last_error, row.validated_at = "valid", "", utcnow()
    except ProviderError as e:
        row.status, row.last_error = ("invalid" if e.auth else "unverified"), str(e)[:300]
    except CryptoError:
        row.status, row.last_error = "invalid", "stored key unreadable; re-enter it"
    ctx.db.commit()
    return _key_out(row)


@router.get("/keys/{provider}/models")
def key_models(provider: str, ctx: Ctx = Depends(require_admin)):
    """Models the tenant's saved key can use right now (live from the provider)."""
    from app.security.crypto import CryptoError, decrypt_secret
    try:
        prov = get_provider(provider)
    except KeyError:
        raise HTTPException(404, "Unknown provider")
    row = ctx.db.scalar(select(ProviderKey).where(ProviderKey.tenant_id == ctx.tenant_id,
                                                  ProviderKey.provider == provider))
    if not row:
        return {"provider": provider, "live": False, "models": prov.suggested_models}
    try:
        models = prov.list_models(decrypt_secret(row.ciphertext, ctx.tenant_id, provider))
        return {"provider": provider, "live": True, "models": models}
    except (ProviderError, CryptoError) as e:
        return {"provider": provider, "live": False, "models": prov.suggested_models,
                "error": str(e)[:200]}


@router.delete("/keys/{provider}", status_code=204)
def delete_key(provider: str, ctx: Ctx = Depends(require_admin)):
    row = ctx.db.scalar(select(ProviderKey).where(ProviderKey.tenant_id == ctx.tenant_id,
                                                  ProviderKey.provider == provider))
    if row:
        ctx.db.delete(row)
        ctx.audit("key.delete", provider)
        ctx.db.commit()


# ---------------------------------------------------------------- settings
def _settings_out(t) -> Dict[str, Any]:
    return {"brand_name": t.brand_name, "brand_domain": t.brand_domain, "brand_aliases": t.brand_aliases,
            "competitors": t.competitors, "platforms": t.platforms, "reader_provider": t.reader_provider,
            "reader_model": t.reader_model, "samples_per_prompt": t.samples_per_prompt,
            "max_calls_per_run": t.max_calls_per_run, "schedule_enabled": t.schedule_enabled,
            "schedule_weekday": t.schedule_weekday, "schedule_hour_utc": t.schedule_hour_utc,
            "alert_threshold_pts": t.alert_threshold_pts}


@router.get("/settings")
def get_settings_(ctx: Ctx = Depends(get_ctx)):
    return _settings_out(ctx.tenant)


@router.put("/settings")
def put_settings(body: SettingsIn, ctx: Ctx = Depends(require_admin)):
    known = {p.id: p for p in list_providers()}
    for pl in body.platforms:
        if pl.provider not in known or not known[pl.provider].can_search:
            raise HTTPException(422, "Provider %s cannot be tracked" % pl.provider)
    if len({p.provider for p in body.platforms}) != len(body.platforms):
        raise HTTPException(422, "Each provider can only be added once")
    if body.reader_provider and (body.reader_provider not in known or not known[body.reader_provider].can_read):
        raise HTTPException(422, "Provider %s cannot be used as the reader" % body.reader_provider)
    t = ctx.tenant
    t.brand_name, t.brand_domain = body.brand_name.strip(), body.brand_domain.strip().lower()
    t.brand_aliases, t.competitors = body.brand_aliases, body.competitors
    t.platforms = [p.model_dump() for p in body.platforms]
    t.reader_provider, t.reader_model = body.reader_provider, body.reader_model
    t.samples_per_prompt, t.max_calls_per_run = body.samples_per_prompt, body.max_calls_per_run
    t.schedule_enabled, t.schedule_weekday = body.schedule_enabled, body.schedule_weekday
    t.schedule_hour_utc, t.alert_threshold_pts = body.schedule_hour_utc, body.alert_threshold_pts
    ctx.audit("settings.update")
    ctx.db.commit()
    return _settings_out(t)


# ---------------------------------------------------------------- prompts
def _p_out(p: Prompt) -> Dict[str, Any]:
    return {"id": p.id, "code": p.code, "text": p.text, "intent": p.intent, "active": p.active}


@router.get("/prompts")
def list_prompts(ctx: Ctx = Depends(get_ctx)):
    return [_p_out(p) for p in ctx.db.scalars(select(Prompt).where(Prompt.tenant_id == ctx.tenant_id)
                                              .order_by(Prompt.code))]


@router.post("/prompts", status_code=201)
def add_prompt(body: PromptIn, ctx: Ctx = Depends(require_admin)):
    if ctx.db.scalar(select(Prompt.id).where(Prompt.tenant_id == ctx.tenant_id, Prompt.code == body.code)):
        raise HTTPException(409, "Prompt code already exists")
    p = Prompt(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(p)
    ctx.db.commit()
    return _p_out(p)


def _own_prompt(ctx: Ctx, pid: int) -> Prompt:
    p = ctx.db.get(Prompt, pid)
    if not p or p.tenant_id != ctx.tenant_id:  # same response for missing and foreign rows
        raise HTTPException(404, "Prompt not found")
    return p


@router.put("/prompts/{pid}")
def update_prompt(pid: int, body: PromptIn, ctx: Ctx = Depends(require_admin)):
    p = _own_prompt(ctx, pid)
    clash = ctx.db.scalar(select(Prompt.id).where(Prompt.tenant_id == ctx.tenant_id,
                                                  Prompt.code == body.code, Prompt.id != pid))
    if clash:
        raise HTTPException(409, "Prompt code already exists")
    p.code, p.text, p.intent, p.active = body.code, body.text, body.intent, body.active
    ctx.db.commit()
    return _p_out(p)


@router.delete("/prompts/{pid}", status_code=204)
def delete_prompt(pid: int, ctx: Ctx = Depends(require_admin)):
    ctx.db.delete(_own_prompt(ctx, pid))
    ctx.db.commit()


@router.post("/prompts/import")
def import_prompts(body: PromptCsvIn, ctx: Ctx = Depends(require_admin)):
    """CSV headers: prompt_id,prompt,intent,active (matches the original guide's sheet)."""
    reader = csv.DictReader(io.StringIO(body.csv))
    if not reader.fieldnames or not {"prompt_id", "prompt", "intent"} <= {f.strip() for f in reader.fieldnames}:
        raise HTTPException(422, "CSV needs headers: prompt_id, prompt, intent[, active]")
    added = updated = 0
    errors: List[str] = []
    for i, row in enumerate(reader, start=2):
        try:
            item = PromptIn(code=(row.get("prompt_id") or "").strip(), text=(row.get("prompt") or "").strip(),
                            intent=(row.get("intent") or ""),
                            active=(row.get("active") or "TRUE").strip().upper() != "FALSE")
        except Exception as e:
            errors.append("row %d: %s" % (i, str(e).splitlines()[-1][:80]))
            continue
        p = ctx.db.scalar(select(Prompt).where(Prompt.tenant_id == ctx.tenant_id, Prompt.code == item.code))
        if p:
            p.text, p.intent, p.active = item.text, item.intent, item.active
            updated += 1
        else:
            ctx.db.add(Prompt(tenant_id=ctx.tenant_id, **item.model_dump()))
            added += 1
    ctx.db.commit()
    return {"added": added, "updated": updated, "errors": errors[:20]}


# ---------------------------------------------------------------- runs
def _run_out(r: Run) -> Dict[str, Any]:
    return {"id": r.id, "label": r.run_label, "status": r.status, "stage": r.stage,
            "planned_calls": r.planned_calls, "done_calls": r.done_calls, "failed_calls": r.failed_calls,
            "error": r.error, "triggered_by": r.triggered_by,
            "created_at": r.created_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None}


@router.get("/runs")
def list_runs(ctx: Ctx = Depends(get_ctx)):
    rows = ctx.db.scalars(select(Run).where(Run.tenant_id == ctx.tenant_id).order_by(Run.id.desc()).limit(50))
    return [_run_out(r) for r in rows]


@router.post("/runs", status_code=202)
def start_run(ctx: Ctx = Depends(require_admin)):
    active = ctx.db.scalar(select(Run.id).where(Run.tenant_id == ctx.tenant_id,
                                                Run.status.in_(["queued", "running"])))
    if active:
        raise HTTPException(409, "A run is already in progress")
    try:
        _, planned = plan_run(ctx.db, ctx.tenant)
    except RunConfigError as e:
        raise HTTPException(422, str(e))
    run = Run(tenant_id=ctx.tenant_id, run_label=run_label_now(), planned_calls=planned, triggered_by="manual")
    ctx.db.add(run)
    ctx.audit("run.start", "%d calls" % planned)
    ctx.db.commit()
    return _run_out(run)


@router.get("/runs/{rid}")
def get_run(rid: int, ctx: Ctx = Depends(get_ctx)):
    r = ctx.db.get(Run, rid)
    if not r or r.tenant_id != ctx.tenant_id:
        raise HTTPException(404, "Run not found")
    out = _run_out(r)
    out["errors"] = [{"platform": a.platform, "error": a.error} for a in ctx.db.scalars(
        select(RawAnswer).where(RawAnswer.run_id == rid, RawAnswer.tenant_id == ctx.tenant_id,
                                RawAnswer.status.in_(["error", "extract_failed"])).limit(20))]
    return out


@router.get("/runs/{rid}/answers")
def run_answers(rid: int, ctx: Ctx = Depends(get_ctx), limit: int = 50, offset: int = 0):
    limit = max(1, min(limit, 200))
    rows = ctx.db.scalars(select(RawAnswer).where(RawAnswer.run_id == rid, RawAnswer.tenant_id == ctx.tenant_id)
                          .order_by(RawAnswer.id).limit(limit).offset(max(offset, 0)))
    return [{"id": a.id, "prompt_id": a.prompt_id, "platform": a.platform, "sample_no": a.sample_no,
             "status": a.status, "error": a.error, "answer_text": a.answer_text, "citations": a.citations}
            for a in rows]


# ---------------------------------------------------------------- metrics
def _m_out(m: WeeklyMetric) -> Dict[str, Any]:
    return {"run_id": m.run_id, "run_label": m.run_label, "platform": m.platform, "answers": m.answers,
            "mention_rate": m.mention_rate, "unprompted_mention_rate": m.unprompted_mention_rate,
            "unprompted_answers": m.unprompted_answers, "avg_position": m.avg_position,
            "recommendation_rate": m.recommendation_rate, "share_of_voice": m.share_of_voice,
            "citation_share": m.citation_share, "gap_prompts": m.gap_prompts, "by_intent": m.by_intent,
            "alert": m.alert}


@router.get("/metrics")
def metrics(ctx: Ctx = Depends(get_ctx)):
    rows = ctx.db.scalars(select(WeeklyMetric).where(WeeklyMetric.tenant_id == ctx.tenant_id)
                          .order_by(WeeklyMetric.run_id, WeeklyMetric.platform))
    return [_m_out(m) for m in rows]


@router.get("/metrics/top-citations")
def top_citations(ctx: Ctx = Depends(get_ctx), run_id: int = 0):
    if not run_id:
        run_id = ctx.db.scalar(select(func.max(WeeklyMetric.run_id)).where(WeeklyMetric.tenant_id == ctx.tenant_id)) or 0
    rows = ctx.db.execute(select(Citation.domain, Citation.is_own_domain, func.count().label("n"))
                          .where(Citation.tenant_id == ctx.tenant_id, Citation.run_id == run_id)
                          .group_by(Citation.domain, Citation.is_own_domain)
                          .order_by(func.count().desc()).limit(10)).all()
    return {"run_id": run_id, "items": [{"domain": d, "own": bool(o), "count": n} for d, o, n in rows]}


@router.get("/metrics/gaps")
def gaps(ctx: Ctx = Depends(get_ctx)):
    m = ctx.db.scalar(select(WeeklyMetric).where(WeeklyMetric.tenant_id == ctx.tenant_id,
                                                 WeeklyMetric.platform == "all")
                      .order_by(WeeklyMetric.run_id.desc()))
    if not m:
        return []
    ps = {p.code: p for p in ctx.db.scalars(select(Prompt).where(Prompt.tenant_id == ctx.tenant_id))}
    return [{"code": c, "text": ps[c].text if c in ps else "", "intent": ps[c].intent if c in ps else ""}
            for c in m.gap_prompts]


@router.get("/export/metrics.csv", response_class=PlainTextResponse)
def export_metrics(ctx: Ctx = Depends(get_ctx)):
    out = io.StringIO()
    w = csv.writer(out)
    cols = ["run_label", "platform", "answers", "mention_rate", "unprompted_mention_rate", "avg_position",
            "recommendation_rate", "share_of_voice", "citation_share"]
    w.writerow(cols)
    for m in ctx.db.scalars(select(WeeklyMetric).where(WeeklyMetric.tenant_id == ctx.tenant_id)
                            .order_by(WeeklyMetric.run_id)):
        w.writerow([getattr(m, c) for c in cols])
    return PlainTextResponse(out.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=weekly_metrics.csv"})
