"""Run orchestration: collect -> extract -> score. Idempotent and resumable:
re-running a run skips answers already saved (unique slot per prompt/platform/sample)."""
from __future__ import annotations

import datetime as dt
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionFactory
from app.models import (Citation, Mention, Prompt, ProviderKey, RawAnswer, Run, Tenant,
                        WeeklyMetric, utcnow)
from app.providers.base import ProviderError
from app.providers.registry import get_provider
from app.security.crypto import CryptoError, decrypt_secret
from app.services import extraction, scoring
from app.services.normalize import BrandMatcher, domain_of, is_own_domain

log = logging.getLogger("aeo.runner")


QUOTA_ABORT_AFTER = 3


class RunConfigError(Exception):
    pass


def _get_key(db: Session, tenant_id: int, provider: str) -> str:
    row = db.scalar(select(ProviderKey).where(ProviderKey.tenant_id == tenant_id,
                                              ProviderKey.provider == provider))
    if not row:
        raise RunConfigError("No API key saved for %s" % provider)
    try:
        return decrypt_secret(row.ciphertext, tenant_id, provider)
    except CryptoError:
        raise RunConfigError("Stored key for %s cannot be decrypted; please re-enter it" % provider)


def plan_run(db: Session, tenant: Tenant) -> Tuple[List[Prompt], int]:
    """Validate config and return (active prompts, planned call count). Raises RunConfigError."""
    prompts = list(db.scalars(select(Prompt).where(Prompt.tenant_id == tenant.id, Prompt.active.is_(True))
                              .order_by(Prompt.code)))
    if not prompts:
        raise RunConfigError("No active prompts")
    if not tenant.platforms:
        raise RunConfigError("No platforms selected in Settings")
    if not tenant.reader_provider or not tenant.reader_model:
        raise RunConfigError("No extraction reader model selected in Settings")
    if any(not (p.get("model") or "").strip() for p in tenant.platforms):
        raise RunConfigError("Choose a model for every platform in Settings")
    needed = {p["provider"] for p in tenant.platforms} | {tenant.reader_provider}
    have = {k.provider for k in db.scalars(select(ProviderKey).where(ProviderKey.tenant_id == tenant.id))}
    missing = sorted(needed - have)
    if missing:
        raise RunConfigError("Missing API key for: " + ", ".join(missing))
    planned = len(prompts) * len(tenant.platforms) * tenant.samples_per_prompt
    cap = min(tenant.max_calls_per_run, get_settings().max_calls_per_run)
    if planned > cap:
        raise RunConfigError("Planned %d calls exceeds your cap of %d. Reduce prompts/samples or raise the cap."
                             % (planned, cap))
    return prompts, planned


def _ask_with_retry(provider, question: str, model: str, key: str):
    s = get_settings()
    for attempt in range(s.max_retries + 1):
        try:
            return provider.ask(question, model, key)
        except ProviderError as e:
            if e.fatal or not e.retryable or attempt == s.max_retries:
                raise
            time.sleep(s.retry_backoff_s * (2 ** attempt))


def _collect_one(run_id: int, tenant_id: int, prompt: Prompt, platform: Dict[str, str], sample_no: int,
                 key: str, abort: Dict[str, str]) -> None:
    pid = platform["provider"]
    if pid in abort:
        db = SessionFactory()
        try:
            db.execute(update(Run).where(Run.id == run_id).values(
                done_calls=Run.done_calls + 1, failed_calls=Run.failed_calls + 1))
            db.commit()
        finally:
            db.close()
        return
    db = SessionFactory()
    try:
        existing = db.scalar(select(RawAnswer).where(
            RawAnswer.run_id == run_id, RawAnswer.prompt_id == prompt.id,
            RawAnswer.platform == pid, RawAnswer.sample_no == sample_no))
        if existing and existing.status != "error":
            return  # already collected (resume); only failed slots are retried
        row = existing or RawAnswer(tenant_id=tenant_id, run_id=run_id, prompt_id=prompt.id,
                                    intent=prompt.intent, platform=pid, sample_no=sample_no,
                                    model=platform["model"])
        try:
            ans = _ask_with_retry(get_provider(pid), prompt.text, platform["model"], key)
            row.answer_text, row.citations = ans.text, ans.citations
            row.input_tokens, row.output_tokens = ans.input_tokens, ans.output_tokens
            row.status, row.error = ("new", "") if ans.text else ("error", "empty answer")
        except ProviderError as e:
            row.status, row.error = "error", str(e)[:300]
            if e.fatal:
                abort[pid] = str(e)[:300]
            elif e.quota:
                # Quota errors that survive retries are almost always a hard cap (billing off,
                # free tier = 0). Stop after a few so we don't burn time or trip abuse limits.
                n = abort.setdefault("_quota_" + pid, 0) + 1  # type: ignore[operator]
                abort["_quota_" + pid] = n  # type: ignore[assignment]
                if n >= QUOTA_ABORT_AFTER:
                    abort[pid] = str(e)[:300]
        else:
            abort.pop("_quota_" + pid, None)  # a success resets the streak
        if not existing:
            db.add(row)
        db.execute(update(Run).where(Run.id == run_id).values(
            done_calls=Run.done_calls + 1, failed_calls=Run.failed_calls + (1 if row.status == "error" else 0)))
        db.commit()
    except IntegrityError:
        db.rollback()
    finally:
        db.close()
    time.sleep(get_settings().call_delay_s)


def _extract_one(answer_id: int, tenant: Tenant, matcher: BrandMatcher, key: str,
                 abort: Dict[str, str]) -> None:
    if "reader" in abort:
        return
    db = SessionFactory()
    try:
        a = db.get(RawAnswer, answer_id)
        if not a or a.tenant_id != tenant.id:
            return
        provider = get_provider(tenant.reader_provider)
        system = extraction.build_system_prompt(tenant.brand_name, tenant.brand_aliases, tenant.competitors)
        user = "<answer>\n%s\n</answer>" % a.answer_text[:12000]
        try:
            res = None
            for attempt in range(get_settings().max_retries + 1):
                try:
                    res = provider.complete_json(system, user, tenant.reader_model, key)
                    break
                except ProviderError as e:
                    if e.fatal or not e.retryable or attempt == get_settings().max_retries:
                        raise
                    time.sleep(get_settings().retry_backoff_s * (2 ** attempt))
            ex = extraction.finalize(extraction.parse_reader_json(res.text), a.answer_text, matcher)
        except (ProviderError, ValueError) as e:
            if isinstance(e, ProviderError) and e.fatal:
                abort["reader"] = "Reader model: " + str(e)[:280]
            elif isinstance(e, ProviderError) and e.quota:
                n = abort.setdefault("_quota_reader", 0) + 1  # type: ignore[operator]
                abort["_quota_reader"] = n  # type: ignore[assignment]
                if n >= QUOTA_ABORT_AFTER:
                    abort["reader"] = "Reader model: " + str(e)[:280]
            a.status, a.error = "extract_failed", str(e)[:300]
            db.commit()
            return
        db.execute(delete(Mention).where(Mention.answer_id == a.id))
        db.execute(delete(Citation).where(Citation.answer_id == a.id))
        for i, b in enumerate(ex.brands, start=1):
            is_t = b == tenant.brand_name
            db.add(Mention(tenant_id=tenant.id, run_id=a.run_id, answer_id=a.id, prompt_id=a.prompt_id,
                           intent=a.intent, platform=a.platform, brand=b, position=i, is_target=is_t,
                           recommended=is_t and ex.target_recommended,
                           sentiment=ex.sentiment if is_t else "",
                           claims="; ".join(ex.claims) if is_t else ""))
        for url in a.citations or []:
            d = domain_of(url)
            if d:
                db.add(Citation(tenant_id=tenant.id, run_id=a.run_id, answer_id=a.id, platform=a.platform,
                                url=url[:2000], domain=d[:300],
                                is_own_domain=is_own_domain(d, tenant.brand_domain)))
        a.status, a.error = "done", ""
        db.commit()
    finally:
        db.close()


def score_run(db: Session, tenant: Tenant, run: Run) -> None:
    prompts = {p.id: p for p in db.scalars(select(Prompt).where(Prompt.tenant_id == tenant.id))}
    answers = list(db.scalars(select(RawAnswer).where(RawAnswer.run_id == run.id,
                                                      RawAnswer.tenant_id == tenant.id,
                                                      RawAnswer.status == "done")))
    mentions: Dict[int, List[Mention]] = {}
    for m in db.scalars(select(Mention).where(Mention.run_id == run.id, Mention.tenant_id == tenant.id)):
        mentions.setdefault(m.answer_id, []).append(m)
    cites: Dict[int, List[Citation]] = {}
    for c in db.scalars(select(Citation).where(Citation.run_id == run.id, Citation.tenant_id == tenant.id)):
        cites.setdefault(c.answer_id, []).append(c)
    facts = []
    for a in answers:
        ms = sorted(mentions.get(a.id, []), key=lambda m: m.position)
        tm = next((m for m in ms if m.is_target), None)
        cs = cites.get(a.id, [])
        facts.append(scoring.AnswerFacts(
            answer_id=a.id, prompt_id=a.prompt_id, prompt_code=prompts[a.prompt_id].code, intent=a.intent,
            platform=a.platform, target_named=tm is not None, target_position=tm.position if tm else None,
            target_recommended=bool(tm and tm.recommended), brands=[m.brand for m in ms],
            citation_domains=[c.domain for c in cs], own_citations=sum(1 for c in cs if c.is_own_domain)))
    metrics = scoring.compute(facts, tenant.brand_name)
    prev = {}
    for m in db.scalars(select(WeeklyMetric).where(WeeklyMetric.tenant_id == tenant.id,
                                                   WeeklyMetric.run_id < run.id)
                        .order_by(WeeklyMetric.run_id.desc())):
        prev.setdefault(m.platform, m)
    db.execute(delete(WeeklyMetric).where(WeeklyMetric.run_id == run.id))
    for plat, m in metrics.items():
        p = prev.get(plat)
        db.add(WeeklyMetric(
            tenant_id=tenant.id, run_id=run.id, run_label=run.run_label, platform=plat, answers=m["answers"],
            mention_rate=m["mention_rate"], unprompted_mention_rate=m["unprompted_mention_rate"],
            unprompted_answers=m["unprompted_answers"], avg_position=m["avg_position"],
            recommendation_rate=m["recommendation_rate"], share_of_voice=m["share_of_voice"],
            citation_share=m["citation_share"], gap_prompts=m["gap_prompts"], by_intent=m["by_intent"],
            alert=scoring.alert_for(m["unprompted_mention_rate"], p.unprompted_mention_rate if p else None,
                                    tenant.alert_threshold_pts)))


def _fail(db: Session, run: Run, msg: str) -> None:
    run.status, run.error, run.finished_at = "failed", msg[:500], utcnow()
    db.commit()


def execute_run(run_id: int) -> None:
    db = SessionFactory()
    try:
        run = db.get(Run, run_id)
        if not run:
            return
        tenant = db.get(Tenant, run.tenant_id)
        try:
            prompts, planned = plan_run(db, tenant)
            keys = {p: _get_key(db, tenant.id, p)
                    for p in {pl["provider"] for pl in tenant.platforms} | {tenant.reader_provider}}
        except RunConfigError as e:
            return _fail(db, run, str(e))
        run.status, run.stage, run.planned_calls = "running", "collect", planned
        run.started_at = run.started_at or utcnow()
        db.commit()
        # ---- collect
        abort: Dict[str, str] = {}
        s = get_settings()
        with ThreadPoolExecutor(max_workers=s.collect_concurrency) as ex:
            futs = [ex.submit(_collect_one, run.id, tenant.id, p, pl, n, keys[pl["provider"]], abort)
                    for p in prompts for pl in tenant.platforms for n in range(1, tenant.samples_per_prompt + 1)]
            for f in futs:
                f.result()
        db.expire_all()
        # ---- extract
        run = db.get(Run, run_id)
        run.stage = "extract"
        db.commit()
        matcher = BrandMatcher(tenant.brand_name, tenant.brand_aliases, tenant.competitors)
        pending = [i for i in db.scalars(select(RawAnswer.id).where(
            RawAnswer.run_id == run.id, RawAnswer.status.in_(["new", "extract_failed"])))]
        with ThreadPoolExecutor(max_workers=s.collect_concurrency) as ex:
            for f in [ex.submit(_extract_one, i, tenant, matcher, keys[tenant.reader_provider], abort)
                      for i in pending]:
                f.result()
        db.expire_all()
        # ---- score
        run = db.get(Run, run_id)
        run.stage = "score"
        score_run(db, tenant, run)
        ok = db.scalar(select(func.count()).select_from(RawAnswer).where(
            RawAnswer.run_id == run.id, RawAnswer.status == "done")) or 0
        bad = (run.planned_calls or 0) - ok
        run.finished_at = utcnow()
        if ok == 0:
            run.status = "failed"
            run.error = ("; ".join(v for k, v in abort.items() if not k.startswith("_"))
                         or "No answers could be collected/extracted")[:500]
        else:
            run.status = "completed" if bad == 0 else "completed_with_errors"
            run.error = "" if bad == 0 else "%d of %d answers failed%s" % (
                bad, run.planned_calls,
                "".join(": " + v for k, v in abort.items() if not k.startswith("_")))
        db.commit()
    except Exception as e:  # never leave a run stuck in "running"
        log.exception("run %s crashed", run_id)
        db.rollback()
        run = db.get(Run, run_id)
        if run:
            _fail(db, run, "internal error: %s" % type(e).__name__)
    finally:
        db.close()


def run_label_now(now: Optional[dt.datetime] = None) -> str:
    return (now or dt.datetime.utcnow()).strftime("%Y-%m-%d")
