"""The cascade: effective verdicts from unit verdicts, human verdicts and dependency links
(PLAN_V4 §5, rules R1-R22).

`compute(claims, unit_results, human, links)` is pure: no database, no files, no clock. It is run
every time a report is built, so a verdict or link change shows at once and Undo costs nothing.

Values (R2): C(1) < N(2) < P(3) < S(4); U (neutral: UNCHECKABLE or not checked) is ignored by
`min`, and ⊤ (no cap) is the identity. Only the links handed in are used: the caller passes the
active links (automatic active ones and those a person added or confirmed); suggested and rejected
links never cascade. Kinds: repeats, restates and derives cap their dependent (R8); basis links
never cap but put the premise in the dependent's context (R15).

One reading of the plan is recorded in DECISIONS.md: when a ranked result exists for a claim's
exact current context (R13), it replaces the plain result instead of being capped by it, so a
re-check can raise a claim above its plain check (R12's exception, R15 "raising a premise can
help"); without such a result E never exceeds O_plain.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

S, P, N, C, U = "SUPPORTED", "PARTIALLY_SUPPORTED", "NOT_FOUND", "CONTRADICTED", "UNCHECKABLE"
RANK = {C: 1, N: 2, P: 3, S: 4}
NAME = {v: k for k, v in RANK.items()}
TOP = 5  # ⊤: no cap
CASCADING = ("repeats", "restates", "derives")
BASIS = "basis"
SOURCES_DISAGREE = "SOURCES_DISAGREE"
SELF = "@self"

# R22 (a): claim kinds a person can set. These three are neutral for their own verdict.
# The claim types of non-academic profiles (texclaim.profiles.TYPES) are kinds too: a detected
# type is a proposal, a kind set by a person is binding (PLAN_V4 §6.2, one concept).
KINDS = ("fact", "result", "assumption", "definition", "opinion", "forecast", "obligation",
         "procedure", "number", "date", "quote", "entity")  # fmt: skip
NEUTRAL_KINDS = {"assumption": "rests_on_assumption", "opinion": "rests_on_opinion",
                 "forecast": "rests_on_opinion"}  # fmt: skip

# notes (R5, R7, R8, R10, R15, R16, R18, R22) and the codes of `cascade` findings (R20)
FINDING_CODES = ("premise_failed", "premise_weak", "premise_conflict", "restatement_contradicted")


@dataclass(frozen=True)
class ContextResult:
    """A stored `@self` result under a premise context (R13)."""

    hash: str
    premises: Mapping[str, str]  # premise key -> its value (verdict) when the check ran
    verdict: str


@dataclass(frozen=True)
class UnitIn:
    """One unit of a claim as the cascade sees it. `verdict` is the unit verdict of R3 except
    for `@self`, whose plain (context-free) result it is; `contexts` are its context results."""

    bib_key: str
    verdict: str | None
    human: bool = False  # a person set this unit's verdict (source scope)
    citation_function: str | None = None
    covers: bool = False  # the attributed span covers the whole claim (R10)
    contexts: tuple[ContextResult, ...] = ()


@dataclass(frozen=True)
class ClaimIn:
    key: str
    label: str = ""  # how chains name it: "L52", "main.tex:52"
    text: str = ""
    kind: str | None = None  # R22 (a), set by a person


@dataclass(frozen=True)
class LinkIn:
    dependent: str
    premise: str
    kind: str  # repeats | restates | derives | basis
    group: str | None = None
    human: bool = False  # added or confirmed by a person


@dataclass
class Status:
    key: str
    effective: str | None = None  # E(c)
    own: str | None = None  # O(c), R4 (neutral for "Can't tell" and neutral kinds)
    own_reason: str | None = None
    own_plain: str | None = None  # O_plain(c): R4 over the plain unit verdicts
    source: str | None = None  # human | model | cascade
    cap: str | None = None  # the lowest cap (None = ⊤)
    because: list[dict] = field(default_factory=list)  # R17
    root: list[str] = field(default_factory=list)
    notes: list[dict] = field(default_factory=list)
    context: dict[str, dict] = field(default_factory=dict)  # R13: premise -> value, source, ...
    context_hash: str = ""
    exact: bool = False  # a result exists for the exact current context
    recheck: bool = False  # R14: its @self unit is offered for a re-check
    person: bool = False  # the offer comes from a person's verdict or link
    self_verdict: str | None = None  # the @self verdict R13 chose (None: no @self unit)
    self_context: str = ""  # the context hash of that result ('' = plain)
    cycle: bool = False

    def to_json(self) -> dict:
        return {
            "effective": self.effective, "own": self.own, "own_reason": self.own_reason,
            "own_plain": self.own_plain, "source": self.source, "cap": self.cap,
            "because": self.because, "root": self.root, "notes": self.notes,
            "context": self.context, "context_hash": self.context_hash, "exact": self.exact,
            "recheck": self.recheck, "person": self.person, "self_verdict": self.self_verdict,
            "self_context": self.self_context,
        }  # fmt: skip


# ---- values -----------------------------------------------------------------------------------
def rank(verdict: str | None) -> int | None:
    """C=1 .. S=4; None for neutral (UNCHECKABLE, not checked)."""
    return RANK.get(verdict or "")


def vmin(*values: int | None) -> int | None:
    """R2: the lowest ranked value; neutral values (None) are ignored; TOP is the identity.
    Returns None when nothing is ranked, TOP when only TOP was given."""
    ranked = [v for v in values if v is not None]
    return min(ranked) if ranked else None


def own_verdict(verdicts: Iterable[str | None]) -> tuple[str | None, str | None]:
    """R4: any C and any S -> P (sources disagree); else any C -> C; else S, P, N; only neutral
    units -> UNCHECKABLE; no unit at all -> None."""
    verdicts = list(verdicts)
    if not verdicts:
        return None, None
    ranked = {v for v in verdicts if v in RANK}
    if not ranked:
        return U, None
    if C in ranked and S in ranked:
        return P, SOURCES_DISAGREE
    if C in ranked:
        return C, None
    for v in (S, P, N):
        if v in ranked:
            return v, None
    return U, None  # pragma: no cover


def link_cap(kind: str, value: int | None) -> tuple[int, str | None]:
    """R8: the cap one premise puts on its dependent, and the note it adds."""
    if value is None:
        return TOP, "premise_unverified"
    if value == RANK[S]:
        return TOP, None
    if value == RANK[C]:
        if kind == "repeats":
            return RANK[C], None
        if kind == "restates":
            return RANK[N], "premise_contradicted"
        return RANK[N], None
    return value, None  # P -> P, N -> N for every kind


# ---- the PREMISE STATUS block (R13) -------------------------------------------------------------
_PHRASE = {C: "FALSE", N: "NOT SUPPORTED", P: "ONLY PARTLY TRUE", S: "TRUE"}
_ADVICE = {
    C: "do not count it as support",
    N: "do not count it as support",
    P: "count it as support only for the part that holds",
}


def render_context(context: Mapping[str, dict], texts: Mapping[str, str]) -> str:
    """The PREMISE STATUS block sent with a re-check; its hash is the context hash."""
    if not context:
        return ""
    lines = ["PREMISE STATUS (statements this one rests on, as judged since the last check; "
             "use them with the SOURCE blocks)"]  # fmt: skip
    for key in sorted(context):
        e = context[key]
        text = " ".join((texts.get(key) or "").split())[:400]
        phrase = _PHRASE.get(e["value"], e["value"])
        rel = e.get("relation")
        if e["source"] == "human":
            who = f"was marked {phrase} by the author"
        elif e["source"] == "cascade":
            roots = ", ".join(e.get("root") or []) or "another statement"
            who = f"is {phrase} because it rests on {roots}"
        else:
            who = f"was judged {phrase} by its own check"
        if rel == BASIS:
            line = (f'- [{key}] "{text}" was quoted against this statement before; it {who}; '
                    "do not count it as evidence against this statement unless the rest of the "
                    "document still shows it")  # fmt: skip
        elif rel == "restated_by":
            line = (f'- [{key}] "{text}" repeats or restates this statement and {who}; check '
                    "again whether the rest of the document supports this statement")  # fmt: skip
        else:
            line = f'- [{key}] "{text}" {who}; {_ADVICE.get(e["value"], "")}'
        lines.append(line)
    return "\n".join(lines)


def context_hash(block: str) -> str:
    return hashlib.sha256(block.encode()).hexdigest()[:16] if block else ""


# ---- compute ----------------------------------------------------------------------------------
@dataclass
class _Val:
    rank: int | None  # E as a rank (None = neutral)
    source: str | None
    root: tuple[str, ...]
    human_root: bool  # the value comes, at its root, from a person


@dataclass
class _Ctx:
    claims: dict[str, ClaimIn]
    units: dict[str, list[UnitIn]]
    human: dict[str, str]
    prem: dict[str, list[LinkIn]]  # cascading links by dependent
    basis: dict[str, list[LinkIn]]
    reverse: dict[str, dict[str, dict]]  # R16 entries by premise
    shielded: dict[str, bool]
    plain: dict[str, tuple[str | None, str | None]]  # O_plain verdict and reason
    neutral: dict[str, bool]


def _plain_units(units: list[UnitIn]) -> list[str | None]:
    return [u.verdict for u in units]


def _with_self(units: list[UnitIn], verdict: str | None) -> list[str | None]:
    return [verdict if (u.bib_key == SELF and not u.human) else u.verdict for u in units]


def _self_unit(units: list[UnitIn]) -> UnitIn | None:
    return next((u for u in units if u.bib_key == SELF and not u.human), None)


def _shielded(units: list[UnitIn]) -> bool:
    """R10: an independent unit says S, credits the claim to the source, and covers it all. A
    figure of the manuscript (`@fig:`) is not independent support: it never shields."""
    for u in units:
        if u.bib_key == SELF or u.bib_key.startswith("@fig:") or u.verdict != S:
            continue
        if u.bib_key.startswith("@corpus"):
            return True
        if u.citation_function == "SUPPORTS_CLAIM" and u.covers:
            return True
    return False


def _note(notes: list[dict], code: str, about: str | None = None) -> None:
    for n in notes:
        if n["code"] == code:
            if about and about not in n["about"]:
                n["about"].append(about)
            return
    notes.append({"code": code, "about": [about] if about else []})


def _human_rank(ctx: _Ctx, key: str) -> int | None:
    return rank(ctx.human.get(key))


def _evaluate(ctx: _Ctx, key: str, vals: Mapping[str, _Val], skip: frozenset = frozenset()):
    """E(c) and its explanation from the current values of its premises. Premises in `skip`
    (members of the strongly connected component on the first pass of R18) are left out."""
    units = ctx.units.get(key, [])
    st = Status(key)
    o_plain, o_reason = ctx.plain[key]
    st.own_plain = o_plain
    h = ctx.human.get(key)
    h_rank = rank(h)
    if ctx.neutral[key] or h == U:
        st.own, st.own_reason = (U if units or ctx.neutral[key] else None), None
    else:
        st.own, st.own_reason = o_plain, o_reason
    neutral_own = ctx.neutral[key] or h == U

    # R8, R9, R10: caps from cascading premises
    groups: dict[str, list[tuple[int, LinkIn]]] = {}
    shield = ctx.shielded[key]
    for ln in ctx.prem.get(key, []):
        if ln.premise in skip or ln.premise not in vals:
            continue
        pv = vals[ln.premise]
        cap, note = link_cap(ln.kind, pv.rank)
        if note == "premise_unverified":
            kind = (ctx.claims.get(ln.premise) or ClaimIn("")).kind
            if kind not in NEUTRAL_KINDS:
                _note(st.notes, note, ln.premise)
        elif note:
            _note(st.notes, note, ln.premise)
        if shield and cap < TOP:
            if ln.kind == "derives":
                cap = TOP
                _note(st.notes, "premise_conflict", ln.premise)
            elif not pv.human_root and cap < RANK[P]:
                cap = RANK[P]
                _note(st.notes, SOURCES_DISAGREE, ln.premise)
        gid = f"g:{ln.group}" if (ln.kind == "derives" and ln.group) else f"p:{ln.premise}"
        groups.setdefault(gid, []).append((cap, ln))
    group_caps = {g: max(cap for cap, _ in members) for g, members in groups.items()}
    cap_all = min(group_caps.values(), default=TOP)
    st.cap = NAME.get(cap_all)

    # R13: the context, and the @self result it selects
    relations: dict[str, str] = {}
    for ln in ctx.prem.get(key, []):
        if ln.premise in vals and ln.premise not in skip:
            relations[ln.premise] = ln.kind
    for ln in ctx.basis.get(key, []):
        if ln.premise in vals and ln.premise not in skip:
            relations.setdefault(ln.premise, BASIS)
    for ln in ctx.prem.get(key, []) + ctx.basis.get(key, []):
        p = ln.premise
        if p not in relations or p in st.context:
            continue
        pv = vals[p]
        if pv.rank is None or pv.rank == RANK[S]:
            continue
        rel = relations[p]
        st.context[p] = {
            "value": NAME[pv.rank], "source": pv.source or "model", "relation": rel,
            "root": list(pv.root) if pv.source == "cascade" else [],
            "person": pv.human_root or ln.human,
        }  # fmt: skip
        if rel == BASIS:
            _note(st.notes, "counter_evidence_changed", p)
    for p, entry in ctx.reverse.get(key, {}).items():
        st.context.setdefault(p, dict(entry))
        relations.setdefault(p, "restated_by")
    texts = {k: v.text for k, v in ctx.claims.items()}
    st.context_hash = context_hash(render_context(st.context, texts))

    self_u = _self_unit(units)
    exact = None
    applicable: list[ContextResult] = []
    if self_u is not None:
        st.self_verdict, st.self_context = self_u.verdict, ""
        if st.context:
            for r in self_u.contexts:
                if r.hash == st.context_hash:
                    exact = r
                elif _applicable(r, st.context, relations):
                    applicable.append(r)
        st.exact = exact is not None or not st.context
        if exact is not None:
            st.self_verdict, st.self_context = exact.verdict, exact.hash
    o_ks = [rank(own_verdict(_with_self(units, r.verdict))[0]) for r in applicable]
    if neutral_own:
        o_ks = []

    # R11-R13: combine
    if exact is not None and rank(exact.verdict) is not None and not neutral_own:
        o_exact = rank(own_verdict(_with_self(units, exact.verdict))[0])
        outside = [
            cap for g, members in groups.items() for cap, ln in members
            if ln.premise not in st.context
        ]  # fmt: skip
        cands = [(o_exact, "model"), *[(v, "model") for v in o_ks]]
        cands += [(cap, "cascade") for cap in outside if cap < TOP]
        base_rank = o_exact
    else:
        base_rank = None if neutral_own else rank(o_plain)
        cands = [(base_rank, "model"), *[(v, "model") for v in o_ks]]
        # A cap is an upper bound, not evidence: an unchecked claim takes it only when a premise
        # failed (NOT_FOUND or worse), never a "partly true" it was not checked for.
        if cap_all < TOP and (base_rank is not None or o_ks or cap_all <= rank("NOT_FOUND")):
            cands.append((cap_all, "cascade"))
    ranked = [(v, s) for v, s in cands if v is not None and v < TOP]
    computed: int | None = None
    computed_source: str | None = None
    if ranked:
        lowest = min(v for v, _ in ranked)
        computed = lowest
        sources = {s for v, s in ranked if v == lowest}
        computed_source = "model" if "model" in sources else "cascade"

    if h_rank is not None:  # R5
        st.effective, st.source = h, "human"
        if computed is not None and computed < h_rank:
            for members in groups.values():
                for cap, ln in members:
                    if cap < h_rank:
                        _note(st.notes, "premise_conflict", ln.premise)
    elif computed is not None:
        st.effective, st.source = NAME[computed], computed_source
    else:  # R11: nothing ranked and no cap
        st.effective = st.own
        st.source = ("human" if h == U else "model") if st.own is not None else None

    # R17: because and root
    if any(cap < TOP for members in groups.values() for cap, _ in members):
        binding = [ln for g, members in groups.items() if cap_all < TOP
                   and group_caps[g] == cap_all for cap, ln in members]  # fmt: skip
        others = [ln for g, members in groups.items() for cap, ln in members
                  if cap < TOP and ln not in binding]  # fmt: skip
        for ln in binding + others:
            pv = vals[ln.premise]
            cap = next(cap for cap, x in groups[_gid(ln)] if x is ln)
            st.because.append({
                "premise": ln.premise, "kind": ln.kind, "group": ln.group,
                "value": NAME.get(pv.rank) if pv.rank else None, "cap": NAME.get(cap),
                "source": pv.source, "binding": ln in binding,
            })  # fmt: skip
    if st.source == "cascade":
        roots: list[str] = []
        for b in st.because:
            if not b["binding"]:
                continue
            pv = vals[b["premise"]]
            for r in pv.root if pv.source == "cascade" else (b["premise"],):
                if r not in roots:
                    roots.append(r)
        st.root = roots
    return st


def _gid(ln: LinkIn) -> str:
    return f"g:{ln.group}" if (ln.kind == "derives" and ln.group) else f"p:{ln.premise}"


def _applicable(r: ContextResult, context: Mapping[str, dict], relations: Mapping[str, str]):
    """A context result applies while every premise it was told about is still a premise and is
    now at most as good as it was then (R13)."""
    if not r.premises:
        return False
    for p, then in r.premises.items():
        if p not in relations:
            return False
        now = context.get(p)
        if now is None:  # the premise is now S or neutral: better than (or unlike) then
            return False
        if rank(now["value"]) is None or rank(then) is None or rank(now["value"]) > rank(then):
            return False
    return True


def _val(st: Status, human: Mapping[str, str], vals: Mapping[str, _Val]) -> _Val:
    r = rank(st.effective)
    if st.source == "cascade":
        human_root = any(rank(human.get(k)) is not None or (vals.get(k) and vals[k].human_root)
                         for k in st.root)  # fmt: skip
        return _Val(r, "cascade", tuple(st.root), human_root)
    if st.source == "human":
        return _Val(r, "human", (st.key,), True)
    return _Val(r, st.source, (st.key,), False)


def _sccs(nodes: list[str], edges: Mapping[str, list[str]]) -> list[list[str]]:
    """Tarjan's algorithm (iterative), components in reverse topological order of `edges`
    (dependent -> premise): premises come first."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on: set[str] = set()
    stack: list[str] = []
    out: list[list[str]] = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(edges.get(root, ())))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            nxt = next(it, None)
            if nxt is not None:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on.add(nxt)
                    work.append((nxt, iter(edges.get(nxt, ()))))
                elif nxt in on:
                    low[v] = min(low[v], index[nxt])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(sorted(comp))
    return out


def compute(
    claims: Iterable[ClaimIn],
    unit_results: Mapping[str, Iterable[UnitIn]],
    human: Mapping[str, str],
    links: Iterable[LinkIn],
) -> dict[str, Status]:
    """Effective verdicts of every claim (R1-R22). `human` holds claim-scope verdicts by key
    (source-scope ones are unit verdicts, marked `human` on the unit). `links` are the links that
    cascade: active automatic links and the person's added or confirmed ones."""
    cl = {c.key: c for c in claims}
    order = sorted(cl)
    units = {k: list(unit_results.get(k, ())) for k in order}
    hum = {k: v for k, v in human.items() if k in cl and v}
    prem: dict[str, list[LinkIn]] = {}
    basis: dict[str, list[LinkIn]] = {}
    seen: set[tuple[str, str]] = set()
    prec = {"repeats": 0, "restates": 1, "derives": 2, BASIS: 3}
    # the same pair twice (only in hand-made inputs): strongest kind, then a person's link,
    # then the group, so the input order never matters
    for ln in sorted(links, key=lambda x: (x.dependent, x.premise, prec.get(x.kind, 9),
                                           not x.human, x.group or "")):  # fmt: skip
        if ln.dependent == ln.premise or ln.dependent not in cl or ln.premise not in cl:
            continue
        if ln.kind not in prec or (ln.dependent, ln.premise) in seen:
            continue
        seen.add((ln.dependent, ln.premise))
        group = ln.group if ln.kind == "derives" else None
        x = LinkIn(ln.dependent, ln.premise, ln.kind, group, ln.human)
        (basis if ln.kind == BASIS else prem).setdefault(ln.dependent, []).append(x)
    plain = {k: own_verdict(_plain_units(units[k])) for k in order}
    neutral = {k: (cl[k].kind in NEUTRAL_KINDS) for k in order}

    # R16: a restatement that fails on its own puts a note on what it restates
    reverse: dict[str, dict[str, dict]] = {}
    rev_notes: dict[str, list[str]] = {}
    for dep, lns in prem.items():
        h = rank(hum.get(dep))
        own = h if h is not None else (None if neutral[dep] else rank(plain[dep][0]))
        if own is None or own > RANK[N]:
            continue
        for ln in lns:
            if ln.kind not in ("repeats", "restates"):
                continue
            reverse.setdefault(ln.premise, {})[dep] = {
                "value": NAME[own], "source": "human" if h is not None else "model",
                "relation": "restated_by", "root": [], "person": h is not None,
            }  # fmt: skip
            rev_notes.setdefault(ln.premise, []).append(dep)

    ctx = _Ctx(cl, units, hum, prem, basis, reverse,
               {k: _shielded(units[k]) for k in order}, plain, neutral)  # fmt: skip
    edges = {k: [ln.premise for ln in prem.get(k, []) + basis.get(k, [])] for k in order}
    casc_edges = {k: [ln.premise for ln in prem.get(k, [])] for k in order}
    cyclic = {m for comp in _sccs(order, casc_edges) if len(comp) > 1 for m in comp}

    vals: dict[str, _Val] = {}
    out: dict[str, Status] = {}
    for comp in _sccs(order, edges):
        if len(comp) == 1 and comp[0] not in edges.get(comp[0], ()):
            k = comp[0]
            out[k] = _evaluate(ctx, k, vals)
            vals[k] = _val(out[k], hum, vals)
            continue
        # R18: start from the caps from outside, then sweep until stable (greatest fixpoint)
        members = frozenset(comp)
        cur = {k: _evaluate(ctx, k, vals, skip=members) for k in comp}
        for k in comp:
            vals[k] = _val(cur[k], hum, vals)
        for _ in range(3 * len(comp) + 1):
            new = {k: _evaluate(ctx, k, vals) for k in comp}
            stable = all(rank(new[k].effective) == rank(cur[k].effective)
                         and new[k].source == cur[k].source for k in comp)  # fmt: skip
            cur = new
            for k in comp:
                vals[k] = _val(cur[k], hum, vals)
            if stable:
                break
        out.update(cur)

    # notes that need the whole picture
    for k in order:
        st = out[k]
        if k in cyclic:
            st.cycle = True
            _note(st.notes, "dependency_cycle")
        for dep in rev_notes.get(k, []):
            _note(st.notes, "restatement_contradicted", dep)
    for dep, lns in prem.items():  # R5: two different human verdicts on one proposition
        for ln in lns:
            if ln.kind in ("repeats", "restates"):
                a, b = rank(hum.get(dep)), rank(hum.get(ln.premise))
                if a is not None and b is not None and a != b:
                    _note(out[dep].notes, "human_inconsistent", ln.premise)
                    _note(out[ln.premise].notes, "human_inconsistent", dep)
    for k, code in _rests_on(order, prem, cl).items():  # R22 (a)
        for note, about in code:
            _note(out[k].notes, note, about)

    # R14: re-check offers
    for k in order:
        st = out[k]
        u = _self_unit(units[k])
        if u is None or rank(hum.get(k)) is not None or neutral[k] or not st.context:
            continue
        if any(r.hash == st.context_hash for r in u.contexts):
            continue
        st.recheck = True
        st.person = any(e.get("person") for e in st.context.values())
    return {k: out[k] for k in order}


def _rests_on(order: list[str], prem: Mapping[str, list[LinkIn]], cl: Mapping[str, ClaimIn]):
    """R22 (a): every claim resting, directly or through a chain, on an assumption, an opinion
    or a forecast gets a note naming it."""
    users: dict[str, list[str]] = {}
    for dep, lns in prem.items():
        for ln in lns:
            users.setdefault(ln.premise, []).append(dep)
    out: dict[str, list[tuple[str, str]]] = {}
    for k in order:
        note = NEUTRAL_KINDS.get(cl[k].kind or "")
        if not note:
            continue
        stack, seen = list(users.get(k, [])), {k}
        while stack:
            d = stack.pop()
            if d in seen:
                continue
            seen.add(d)
            out.setdefault(d, []).append((note, k))
            stack.extend(users.get(d, []))
    return out


# ---- explanations and previews ------------------------------------------------------------------
LABEL_WORD = {S: "True", P: "Partly true", N: "Not supported", C: "False", U: "Can't tell"}


def chain(statuses: Mapping[str, Status], key: str) -> list[list[str]]:
    """R17 chains as lists of keys from the claim to a root: [[L90, L88, L52], ...]."""
    out: list[list[str]] = []

    def walk(k: str, path: list[str]) -> None:
        st = statuses.get(k)
        if st is None or st.source != "cascade" or k in path[:-1]:
            out.append(path)
            return
        binding = [b["premise"] for b in st.because if b["binding"]]
        if not binding:
            out.append(path)
            return
        for p in binding[:3]:
            if p in path:
                out.append(path)
                continue
            walk(p, [*path, p])

    walk(key, [key])
    return out[:5]


def chain_text(statuses: Mapping[str, Status], key: str, labels: Mapping[str, str],
               human: Mapping[str, str], words: Mapping[str, str] | None = None,
               you: str = "set by you", check: str = "its own check") -> list[str]:  # fmt: skip
    """ "L90 ← L88 ← L52 (False, set by you)" for every chain of a claim."""
    words = words or LABEL_WORD
    lines = []
    for path in chain(statuses, key):
        end = statuses.get(path[-1])
        tail = ""
        if end is not None and end.effective:
            who = you if rank(human.get(path[-1])) is not None else check
            tail = f" ({words.get(end.effective, end.effective)}, {who})"
        lines.append(" ← ".join(labels.get(k, k) for k in path) + tail)
    return lines


def diff(before: Mapping[str, Status], after: Mapping[str, Status]) -> list[str]:
    """Claims whose effective verdict, source or notes differ (what-if previews)."""
    out = []
    for k in sorted(set(before) | set(after)):
        a, b = before.get(k), after.get(k)
        if a is None or b is None:
            out.append(k)
            continue
        if (a.effective, a.source) != (b.effective, b.source) or _codes(a) != _codes(b):
            out.append(k)
    return out


def _codes(st: Status) -> list[tuple[str, tuple[str, ...]]]:
    return sorted((n["code"], tuple(sorted(n["about"]))) for n in st.notes)
