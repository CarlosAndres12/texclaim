"""Statistics for the held-out set: agreement between labelers and document-level intervals.

- `psa`: positive specific agreement between two sets of directed links, 2|A∩B| / (|A|+|B|)
  (the F1 of one labeler against the other).
- `kappa`: Cohen's kappa over paired labels.
- `cluster`: a pooled ratio sum(k)/sum(n) over documents with a cluster (document) bootstrap,
  the Wilson interval on the pooled counts, the per-document range and the leave-one-document-out
  minimum.
"""

from __future__ import annotations

import math
import random
from collections import Counter


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - half), min(1.0, centre + half))


def psa(a: set, b: set) -> float | None:
    if not a and not b:
        return None
    return 2 * len(a & b) / (len(a) + len(b))


def kappa(pairs: list[tuple[str, str]]) -> float | None:
    n = len(pairs)
    if n == 0:
        return None
    po = sum(x == y for x, y in pairs) / n
    ca, cb = Counter(x for x, _ in pairs), Counter(y for _, y in pairs)
    pe = sum(ca[c] * cb[c] for c in set(ca) | set(cb)) / (n * n)
    if pe >= 1.0:
        return 1.0 if po == 1.0 else 0.0
    return (po - pe) / (1 - pe)


def cluster(per_doc: dict[str, tuple[float, float]], draws: int = 10_000, seed: int = 7) -> dict:
    """per_doc: doc -> (k, n). Pooled value with a 95% document bootstrap interval."""
    docs = [d for d, (_k, n) in per_doc.items() if n > 0]
    k = sum(per_doc[d][0] for d in docs)
    n = sum(per_doc[d][1] for d in docs)
    out = {"k": k, "n": n, "docs": len(docs), "value": (k / n) if n else None,
           "boot95": None, "wilson95": None, "range": None, "loo_min": None}  # fmt: skip
    if not n:
        return out
    rng = random.Random(seed)
    vals = []
    for _ in range(draws):
        pick = [docs[rng.randrange(len(docs))] for _ in docs]
        kk = sum(per_doc[d][0] for d in pick)
        nn = sum(per_doc[d][1] for d in pick)
        if nn:
            vals.append(kk / nn)
    vals.sort()
    if vals:
        out["boot95"] = (vals[int(0.025 * (len(vals) - 1))], vals[int(0.975 * (len(vals) - 1))])
    if isinstance(k, int) and isinstance(n, int):
        out["wilson95"] = wilson(k, n)
    per = [per_doc[d][0] / per_doc[d][1] for d in docs]
    out["range"] = (min(per), max(per))
    if len(docs) > 1:
        loo = []
        for d in docs:
            kk, nn = k - per_doc[d][0], n - per_doc[d][1]
            if nn:
                loo.append(kk / nn)
        out["loo_min"] = min(loo) if loo else None
    return out


def stratified_precision(per_doc: dict[str, tuple], draws: int = 10_000, seed: int = 7) -> dict:
    """Precision of the candidates the checks verify, estimated from samples (the fast tier).

    per_doc: doc -> (gold candidates, wrong candidates, gold sampled verified, gold sampled
    answered, wrong sampled verified, wrong sampled answered). With the pooled acceptance rates
    a_g and a_w: precision = G·a_g / (G·a_g + W·a_w), G and W the candidate counts. The interval
    is a document bootstrap of the whole estimate. k and n are the expected counts (floats)."""

    def est(docs: list[str]) -> tuple[float, float] | None:
        g = sum(per_doc[d][0] for d in docs)
        w = sum(per_doc[d][1] for d in docs)
        vg, ag = sum(per_doc[d][2] for d in docs), sum(per_doc[d][3] for d in docs)
        vw, aw = sum(per_doc[d][4] for d in docs), sum(per_doc[d][5] for d in docs)
        if not ag or (w and not aw):
            return None
        k = g * vg / ag
        n = k + (w * vw / aw if w else 0.0)
        return (k, n) if n else None

    docs = sorted(per_doc)
    out = {"k": 0.0, "n": 0.0, "docs": len(docs), "value": None, "boot95": None,
           "wilson95": None, "range": None, "loo_min": None}  # fmt: skip
    got = est(docs)
    if got is None:
        return out
    out["k"], out["n"] = got
    out["value"] = got[0] / got[1]
    rng = random.Random(seed)
    vals = []
    for _ in range(draws):
        e = est([docs[rng.randrange(len(docs))] for _ in docs])
        if e is not None:
            vals.append(e[0] / e[1])
    vals.sort()
    if vals:
        out["boot95"] = (vals[int(0.025 * (len(vals) - 1))], vals[int(0.975 * (len(vals) - 1))])
    return out


def fmt(c: dict, digits: int = 2) -> str:
    """'0.93 [0.88, 0.97] (k/n, d docs)' for a `cluster` result."""
    if c.get("value") is None:
        return "n/a"
    f = f"{{:.{digits}f}}"
    k, n = c["k"], c["n"]
    kn = f"{k}/{n}" if isinstance(k, int) else f"{k:.1f}/{n:.1f}"
    s = f.format(c["value"])
    if c.get("boot95"):
        s += f" [{f.format(c['boot95'][0])}, {f.format(c['boot95'][1])}]"
    return s + f" ({kn})"
