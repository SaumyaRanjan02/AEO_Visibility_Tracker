from __future__ import annotations

import re
from typing import Iterable, List, Optional
from urllib.parse import urlparse


def domain_of(url: str) -> str:
    try:
        host = urlparse(url if "//" in url else "//" + url).hostname or ""
    except ValueError:
        return ""
    host = host.lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def is_own_domain(domain: str, own: str) -> bool:
    own = domain_of(own) if own else ""
    return bool(own) and (domain == own or domain.endswith("." + own))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s.lower())).strip()


class BrandMatcher:
    """Maps free-text brand strings to a canonical name using tenant aliases/competitors."""

    def __init__(self, brand: str, aliases: Iterable[str], competitors: Iterable[str]):
        self.target = brand
        self._target_keys = {_norm(x) for x in [brand, *aliases] if x.strip()}
        self._comp = {_norm(c): c for c in competitors if c.strip()}

    def canonical(self, raw: str) -> Optional[str]:
        k = _norm(raw)
        if not k:
            return None
        if k in self._target_keys:
            return self.target
        if k in self._comp:
            return self._comp[k]
        return raw.strip()[:200]

    def text_mentions_target(self, text: str) -> bool:
        low = _norm(text)
        return any(re.search(r"(?<!\w)%s(?!\w)" % re.escape(k), low) for k in self._target_keys if k)

    def canonicalize_list(self, raws: Iterable[str], cap: int = 25) -> List[str]:
        out: List[str] = []
        for r in raws:
            if not isinstance(r, str):
                continue
            c = self.canonical(r)
            if c and c not in out:
                out.append(c)
            if len(out) >= cap:
                break
        return out
