from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set


@dataclass
class AnswerFacts:
    answer_id: int
    prompt_id: int
    prompt_code: str
    intent: str
    platform: str
    target_named: bool
    target_position: Optional[int]
    target_recommended: bool
    brands: List[str]
    citation_domains: List[str] = field(default_factory=list)
    own_citations: int = 0


def _rate(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 0.0


def compute(facts: Iterable[AnswerFacts], target: str) -> Dict[str, Dict[str, Any]]:
    """Returns metrics per platform plus an 'all' roll-up. Rates are percentages."""
    facts = list(facts)
    groups: Dict[str, List[AnswerFacts]] = defaultdict(list)
    for f in facts:
        groups[f.platform].append(f)
        groups["all"].append(f)
    out: Dict[str, Dict[str, Any]] = {}
    for plat, fs in groups.items():
        n = len(fs)
        named = [f for f in fs if f.target_named]
        unprompted = [f for f in fs if f.intent != "brand"]
        unp_named = [f for f in unprompted if f.target_named]
        positions = [f.target_position for f in named if f.target_position]
        total_brand_mentions = sum(len(f.brands) for f in fs)
        total_cites = sum(len(f.citation_domains) for f in fs)
        own = sum(f.own_citations for f in fs)
        by_intent: Dict[str, Dict[str, Any]] = {}
        for intent in sorted({f.intent for f in fs}):
            ifs = [f for f in fs if f.intent == intent]
            by_intent[intent] = {"answers": len(ifs),
                                 "mention_rate": _rate(sum(1 for f in ifs if f.target_named), len(ifs))}
        # gap prompts: competitors were named for the prompt, we never were
        per_prompt: Dict[str, Dict[str, Any]] = {}
        for f in fs:
            d = per_prompt.setdefault(f.prompt_code, {"named": False, "comp": False})
            d["named"] = d["named"] or f.target_named
            d["comp"] = d["comp"] or any(b != target for b in f.brands)
        gaps = sorted(c for c, d in per_prompt.items() if d["comp"] and not d["named"])
        out[plat] = {
            "answers": n,
            "mention_rate": _rate(len(named), n),
            "unprompted_answers": len(unprompted),
            "unprompted_mention_rate": _rate(len(unp_named), len(unprompted)),
            "avg_position": round(sum(positions) / len(positions), 2) if positions else None,
            "recommendation_rate": _rate(sum(1 for f in fs if f.target_recommended), n),
            "share_of_voice": _rate(len(named), total_brand_mentions),
            "citation_share": _rate(own, total_cites),
            "gap_prompts": gaps,
            "by_intent": by_intent,
        }
    return out


def alert_for(current: Optional[float], previous: Optional[float], threshold: float) -> str:
    if current is None or previous is None:
        return ""
    delta = round(current - previous, 1)
    if abs(delta) > threshold:
        return "Unprompted mention rate %s %.1f pts vs last run (%.1f%% -> %.1f%%)" % (
            "up" if delta > 0 else "down", abs(delta), previous, current)
    return ""
