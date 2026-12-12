"""A plan to fix what a check found: a prompt for an AI agent plus the list of problems.

`texclaim fix-plan PAPER` (and `POST /api/projects/{id}/fixplan`) writes two files into the
project folder, built from `texclaim_report.json` with no model call:

- `texclaim_fix_problems.json`: every open problem, one per statement (all the checks of one
  sentence together, since they are fixed by one edit), plus contradictions between documents
  and bibliography entries. Each problem carries what is wrong, what the source says, the
  suggested rewrite, the source file and a drafted question for the user with options.
- `texclaim_fix_plan.md`: the prompt. It tells the agent to ask the user before every change
  (with rules for clear questions), to fix the manuscript, to test each rewrite with a blind
  agent that sees neither the problems nor the old text, and to re-check with the texclaim CLI.

Dismissed, fixed and suppressed findings are left out; accepted ones stay (the author agrees
they are problems). texclaim itself still never edits the manuscript.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

PLAN_MD = "texclaim_fix_plan.md"
PROBLEMS_JSON = "texclaim_fix_problems.json"
FIX_LOG = "texclaim_fix_log.md"

LANGUAGES = {"en": "English", "es": "Spanish"}
VERDICT_WORDS = {
    "CONTRADICTED": "contradicted by the source",
    "PARTIALLY_SUPPORTED": "only partly supported",
    "NOT_FOUND": "not found in the source",
    "UNCHECKABLE": "could not be checked",
    "SUPPORTED": "supported",
}
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
BIB_SEVERITIES = ("error", "warning")
CLOSED_REVIEW = ("dismissed", "fixed")
# a strong model writes the work order and the questions; TEXCLAIM_FIX_MODEL / --model change it
DEFAULT_FIX_MODEL = "cli:claude/opus"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_FIX_EFFORT = "high"
FIX_TIMEOUT = 1800  # seconds: a strong model thinking hard over many problems
DRAFT_HEADING = "## Work order and questions"
MAX_DRAFTED = 80  # problems sent to the model; the rest keep the questions drafted in code


# ---- problems --------------------------------------------------------------------------------
def _closed(f: dict) -> bool:
    if f.get("suppressed"):
        return True
    rv = f.get("review") or {}
    return rv.get("status") in CLOSED_REVIEW


def _source_index(report: dict) -> dict[str, dict]:
    out = {}
    for s in report.get("sources") or []:
        link = s.get("link") or ""
        local = unquote(urlparse(link).path) if link.startswith("file://") else None
        out[s["bib_key"]] = {
            "key": s["bib_key"],
            "title": s.get("title"),
            "doi": s.get("doi"),
            "status": s.get("status"),
            "file": local,
            "link": None if local else (link or None),
        }
    return out


def _short(text: str | None, n: int = 600) -> str | None:
    if not text:
        return None
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _is_outside(bib_key: str) -> bool:
    """A cited work, not the document itself, a folder, a figure or a transcript."""
    return bool(bib_key) and not bib_key.startswith("@")


def _evidence_name(bib_key: str) -> str:
    if bib_key == "@self":
        return "the rest of this document"
    if bib_key == "@corpus":
        return "the project's folder of documents"
    if bib_key == "@doc":
        return "the reference document"
    if bib_key.startswith("@fig:"):
        return f"figure {bib_key[5:]}"
    if bib_key.startswith("@tab:"):
        return f"table {bib_key[5:]}"
    if bib_key == "@quote":
        return "the transcripts"
    if bib_key.startswith("@att-"):
        return "the source the sentence attributes it to"
    return f"[{bib_key}]"


def _issue_from_unit(u: dict, sources: dict[str, dict]) -> dict:
    verdict = u.get("effective_verdict") or u.get("verdict")
    bk = u.get("bib_key") or ""
    return {
        "finding": u.get("id"),
        "type": "check",
        "against": bk,
        "against_name": _evidence_name(bk),
        "verdict": verdict,
        "verdict_by": u.get("verdict_source") or "model",
        "reason": u.get("reason_code"),
        "unsure": bool(u.get("needs_review")) and verdict == "SUPPORTED",
        "what_is_wrong": _short(u.get("what_is_wrong")),
        "source_says": _short(u.get("what_source_says")),
        "quotes": [
            {
                "text": _short(q.get("text"), 400),
                "page": q.get("page"),
                "where": (q.get("doc") or {}).get("ref") or q.get("cell") or q.get("timestamp"),
            }
            for q in (u.get("quotes") or [])[:3]
        ],
        "suggested_fix": u.get("suggested_fix"),
        "evidence_scope": u.get("evidence_scope"),
        "source": sources.get(bk) if _is_outside(bk) else None,
        "review": u.get("review"),
    }


def _claim_index(report: dict) -> dict[str, dict]:
    return {c["key"]: c for c in report.get("claims") or [] if c.get("key")}


def _statement_key(f: dict) -> tuple:
    """One problem per statement: its claim key, else its place and text."""
    if f.get("claim_key"):
        return ("key", f["claim_key"])
    return (f.get("file") or "", f.get("line") or 0, (f.get("claim_latex") or "").strip())


def build_problems(report: dict, folder: Path) -> list[dict]:
    """Open problems, highest severity first, then by file and line."""
    sources = _source_index(report)
    claims = _claim_index(report)
    by_statement: dict[tuple, dict] = {}
    extra: list[dict] = []

    def statement(f: dict) -> dict:
        k = _statement_key(f)
        if k not in by_statement:
            c = claims.get(f.get("claim_key") or "") or {}
            by_statement[k] = {
                "kind": "statement",
                "file": f.get("file"),
                "line": f.get("line"),
                "line_end": f.get("line_end") or f.get("line"),
                "section": f.get("section"),
                "document": f.get("document"),
                "claim_key": f.get("claim_key") or None,
                "label": c.get("label"),
                "role": f.get("role") or c.get("role"),
                "origin": f.get("claim_origin") or c.get("origin"),
                "text": f.get("claim_latex"),
                "cite_command": f.get("cite_command"),
                "issues": [],
            }
        return by_statement[k]

    for f in report.get("findings") or []:
        if _closed(f):
            continue
        kind = f.get("kind", "unit")
        if kind == "unit":
            statement(f)["issues"].append(_issue_from_unit(f, sources))
        elif kind == "claim":
            statement(f)["issues"].append(
                {
                    "finding": f.get("id"),
                    "type": f.get("flag"),
                    "keys": f.get("keys") or [],
                    "what_is_wrong": f.get("detail"),
                }
            )
        elif kind == "human":
            h = f.get("human") or {}
            statement(f)["issues"].append(
                {
                    "finding": f.get("id"),
                    "type": "your_verdict",
                    "verdict": f.get("verdict"),
                    "checks_said": f.get("own_verdict"),
                    "note": h.get("note"),
                    "what_is_wrong": "your verdict differs from the checks",
                }
            )
        elif kind == "cascade":
            statement(f)["issues"].append(
                {
                    "finding": f.get("id"),
                    "type": "cascade",
                    "code": f.get("code"),
                    "verdict": f.get("verdict"),
                    "rests_on": f.get("root") or f.get("about") or [],
                    "chain": f.get("chain_text") or [],
                    "what_is_wrong": {
                        "premise_failed": "a statement this one rests on failed its check",
                        "premise_weak": "a statement this one rests on is only partly supported",
                        "premise_conflict": "a premise disagrees with your verdict or a source",
                        "restatement_contradicted": "a copy of this statement failed its own check",
                    }.get(f.get("code") or "", f.get("code")),
                }
            )
        elif kind == "contradiction":
            extra.append(
                {
                    "kind": "contradiction",
                    "finding": f.get("id"),
                    "file": f.get("file"),
                    "line": f.get("line"),
                    "document": f.get("document"),
                    "claim_key": f.get("claim_key"),
                    "text": f.get("claim_latex") or f.get("text"),
                    "other": f.get("other"),
                    "values": f.get("values"),
                    "what_is_wrong": f.get("detail"),
                    "issues": [],
                }
            )

    corrections = {c["bib_key"]: c for c in report.get("bib_corrections") or []}
    bib: dict[str, dict] = {}
    doc_checks: list[dict] = []
    for i in report.get("integrity") or []:
        if i.get("suppressed") or i.get("severity") not in BIB_SEVERITIES:
            continue
        if i.get("group") == "document":
            doc_checks.append(
                {
                    "kind": "document_check",
                    "finding": i.get("id"),
                    "code": i.get("code"),
                    "file": i.get("file"),
                    "line": i.get("line"),
                    "text": None,
                    "what_is_wrong": i.get("detail"),
                    "severity_raw": i.get("severity"),
                    "issues": [],
                }
            )
            continue
        key = i.get("bib_key") or ""
        b = bib.setdefault(
            key,
            {
                "kind": "bibliography",
                "bib_key": key or None,
                "file": i.get("file"),
                "line": i.get("line"),
                "text": None,
                "issues": [],
                "correction": None,
            },
        )
        b["issues"].append(
            {
                "finding": i.get("id"),
                "type": "bibliography",
                "code": i.get("code"),
                "severity": i.get("severity"),
                "what_is_wrong": i.get("detail"),
            }
        )
        if key in corrections:
            c = corrections[key]
            b["correction"] = {
                "bib_file": c.get("bib_file"),
                "line": c.get("line"),
                "fields": c.get("fields"),
                "source": c.get("source"),
            }

    problems = list(by_statement.values()) + extra + doc_checks + list(bib.values())
    for p in problems:
        p["severity"] = _severity(p)
        p["question"] = _question(p)
        p["needs_decision"] = p["question"]["type"] == "decision"
        p["recheck"] = _recheck_hint(p)
    problems.sort(
        key=lambda p: (SEVERITY_ORDER[p["severity"]], p.get("file") or "", p.get("line") or 0)
    )
    for n, p in enumerate(problems, 1):
        p["id"] = f"P{n:02d}" if len(problems) < 100 else f"P{n:03d}"
    return [{"id": p.pop("id"), **p} for p in problems]


def _severity(p: dict) -> str:
    if p["kind"] == "contradiction":
        return "high"
    if p["kind"] in ("bibliography", "document_check"):
        if any(i.get("code") == "RETRACTED" for i in p["issues"]):
            return "high"
        return "medium" if any(i.get("severity") == "error" for i in p["issues"]) else "low"
    verdicts = {i.get("verdict") for i in p["issues"]}
    types = {i.get("type") for i in p["issues"]}
    if "CONTRADICTED" in verdicts or "premise_failed" in {i.get("code") for i in p["issues"]}:
        return "high"
    if verdicts & {"PARTIALLY_SUPPORTED", "NOT_FOUND"} or types & {
        "no_support",
        "your_verdict",
        "cascade",
    }:
        return "medium"
    return "low"


# ---- drafted questions ---------------------------------------------------------------------------
def _loc(p: dict) -> str:
    where = f"{p.get('file')}:{p.get('line')}" if p.get("file") else "(no location)"
    return where + (f" ({p['label']})" if p.get("label") else "")


def _opt(oid: str, label: str, text: str | None = None) -> dict:
    o = {"id": oid, "label": label}
    if text:
        o["text"] = text
    return o


def _question(p: dict) -> dict:
    kind = p["kind"]
    if kind == "bibliography":
        return _bib_question(p)
    if kind == "document_check":
        return {
            "type": "decision",
            "ask": f"{_loc(p)}: {p.get('what_is_wrong')}. How should this be fixed?",
            "options": [
                _opt("A", "Correct the text (tell me the right value or wording)"),
                _opt("B", "It is correct as written (say why)"),
                _opt("C", "Skip it for now"),
            ],
            "recommended": None,
        }
    if kind == "contradiction":
        other = p.get("other") or {}
        vals = p.get("values") or {}
        here = vals.get("here")
        there = vals.get("there")
        return {
            "type": "decision",
            "ask": (
                f"Two documents disagree. {_loc(p)} says {here!r}; "
                f"{other.get('file')}:{other.get('line')} says {there!r}. Which is right?"
            ),
            "options": [
                _opt("A", f"{here!r} is right: change the other document"),
                _opt("B", f"{there!r} is right: change this document"),
                _opt(
                    "C",
                    "Both are right (they measure different things): make the "
                    "wording say what each one counts",
                ),
                _opt("D", "Skip it for now"),
            ],
            "recommended": None,
        }
    return _statement_question(p)


def _bib_question(p: dict) -> dict:
    corr = p.get("correction")
    codes = ", ".join(sorted({i["code"] for i in p["issues"]}))
    if corr and corr.get("fields"):
        changes = "; ".join(f"{k}: {old!r} → {new!r}" for k, (old, new) in corr["fields"].items())
        return {
            "type": "confirm",
            "ask": (
                f"Bibliography entry [{p['bib_key']}] ({codes}). The reference record "
                f"suggests: {changes}. Apply these changes to {corr.get('bib_file')}?"
            ),
            "options": [
                _opt("A", "Apply all suggested changes"),
                _opt("B", "Apply only some (name them)"),
                _opt("C", "Keep the entry as it is (the record is wrong)"),
            ],
            "recommended": "A",
        }
    if any(i["code"] == "RETRACTED" for i in p["issues"]):
        return {
            "type": "decision",
            "ask": (
                f"[{p['bib_key']}] has been retracted. Every sentence citing it rests on a "
                "retracted work. What should happen to those citations?"
            ),
            "options": [
                _opt("A", "Replace it with another source (tell me which)"),
                _opt("B", "Remove the citation and soften or delete the sentences"),
                _opt("C", "Keep it and say in the text that it was retracted"),
            ],
            "recommended": None,
        }
    detail = "; ".join(i["what_is_wrong"] or i["code"] for i in p["issues"])
    return {
        "type": "decision",
        "ask": f"Bibliography entry [{p['bib_key']}]: {detail}. How should I fix it?",
        "options": [
            _opt("A", "Fix the entry (give me the correct values or a DOI)"),
            _opt("B", "Leave it as it is"),
            _opt("C", "Skip it for now"),
        ],
        "recommended": None,
    }


def _statement_question(p: dict) -> dict:
    issues = p["issues"]
    text = " ".join((p.get("text") or "").split())
    checks = [i for i in issues if i.get("type") == "check"]
    fixes = [i["suggested_fix"] for i in checks if i.get("suggested_fix")]
    lines = [f'{_loc(p)} says: "{_short(text, 400)}".']
    for i in issues:
        if i.get("type") == "check":
            said_word = VERDICT_WORDS.get(i["verdict"], i["verdict"])
            line = f"Checked against {i['against_name']}: {said_word}"
            if i.get("unsure"):
                line = f"Checked against {i['against_name']}: the check was unsure"
            if i.get("what_is_wrong"):
                line += f" — {i['what_is_wrong']}"
            said = i.get("source_says") or next((q["text"] for q in i.get("quotes") or []), None)
            if said:
                line += f' The source says: "{_short(said, 300)}"'
            if i.get("evidence_scope") in ("abstract", "none", None) and _is_outside(i["against"]):
                line += " (only the abstract or no text of the source was available)"
            lines.append(line)
        elif i.get("type") == "your_verdict":
            lines.append(
                f"You marked it {i['verdict']} but the checks said {i['checks_said']}"
                + (f" (your note: {i['note']})" if i.get("note") else "")
                + "."
            )
        elif i.get("type") == "cascade":
            chain = "; ".join(i.get("chain") or [])
            lines.append(
                f"It rests on another statement: {i['what_is_wrong']}"
                + (f" ({chain})" if chain else "")
                + "."
            )
        else:
            lines.append(f"{i.get('what_is_wrong')}.")

    types = {i.get("type") for i in issues}
    verdicts = {i.get("verdict") for i in checks}
    no_text = any(
        i.get("verdict") == "NOT_FOUND"
        and _is_outside(i["against"])
        and i.get("evidence_scope") in ("abstract", "none", None)
        for i in checks
    )
    if types == {"padding"}:
        keys = sorted({k for i in issues for k in i.get("keys") or []})
        return {
            "type": "confirm",
            "ask": " ".join(lines) + f" Remove {', '.join(keys)} from this citation?",
            "options": [
                _opt("A", "Remove the citation(s) that do not support the sentence"),
                _opt("B", "Keep them (they are background reading; say so)"),
            ],
            "recommended": "A",
        }
    if types == {"cascade"}:
        return {
            "type": "decision",
            "ask": " ".join(lines) + " Once that premise is fixed, does this sentence still hold?",
            "options": [
                _opt("A", "Rewrite this sentence too, to match the fixed premise"),
                _opt("B", "It does not really depend on that premise (the link is wrong)"),
                _opt("C", "Keep it unchanged"),
            ],
            "recommended": "A",
        }
    if types == {"your_verdict"}:
        return {
            "type": "decision",
            "ask": " ".join(lines) + " What is wrong with the sentence, and how should it read?",
            "options": [
                _opt("A", "Rewrite it (tell me what is wrong or the correct wording)"),
                _opt("B", "Keep it: my verdict was about the source, not the sentence"),
                _opt("C", "Skip it for now"),
            ],
            "recommended": "A",
        }
    if verdicts <= {"SUPPORTED"} and checks:  # the check was unsure only
        return {
            "type": "confirm",
            "ask": " ".join(lines) + " Please confirm the source says this.",
            "options": [
                _opt("A", "Yes, it is correct: keep it"),
                _opt("B", "No: rewrite it (I will show you a proposal first)"),
            ],
            "recommended": None,
        }
    options = [
        _opt(
            "A",
            "Rewrite the sentence so it says only what the evidence supports",
            fixes[0] if fixes else None,
        )
    ]
    if no_text:
        options.append(
            _opt(
                "E",
                "First get the full text of the source (put the PDF in the "
                "project's papers/ folder) and re-check; the check saw only "
                "the abstract",
            )
        )
    options += [
        _opt(
            "B",
            "Keep the sentence and add or replace a source that supports it (tell me "
            "which; I will not invent references)",
        ),
        _opt("C", "Keep it unchanged: the check is wrong (tell me why)"),
        _opt("D", "Delete the sentence"),
    ]
    recommended = "E" if no_text else ("A" if fixes else "B")
    return {
        "type": "decision",
        "ask": " ".join(lines) + " What should I do?",
        "options": options,
        "recommended": recommended,
    }


def _recheck_hint(p: dict) -> str:
    if p["kind"] == "bibliography":
        return "texclaim check {folder} (bibliography checks run without a model)"
    finding = next(
        (i.get("finding") for i in p["issues"] if i.get("finding", "").startswith("F-")), None
    )
    if finding:
        return f"texclaim show {{folder}} --finding {finding}"
    if p.get("file") and p.get("line"):
        return f"texclaim show {{folder}} --at {p['file']}:{p['line']}"
    return "texclaim check {folder}"


# ---- the model's work order and questions ------------------------------------------------------
DRAFT_SYSTEM = """You prepare the work of an AI agent that will fix problems a fact-checking tool
found in a manuscript. You write two things, in Markdown, for that agent:

1. A work order: the order in which to handle the problems. Premises before the statements that
   rest on them; problems that share a source, a number or an edit grouped so the author is
   asked once; high severity first. One line per step, naming the problem ids.
2. The exact questions the agent will ask the author, in rounds of at most 5, written in
   {language}. Every question:
   - starts with the problem id, file:line and severity, and quotes the sentence as written;
   - says what is wrong in one plain sentence (no tool jargon such as NOT_FOUND), then quotes
     what the source says, with its page when known;
   - asks for ONE decision;
   - gives lettered options; a rewrite option shows the exact new sentence, keeping the
     citation commands and the author's style, and claims nothing the quoted evidence does not
     support;
   - marks one option as recommended and says why in one sentence (or says there is no
     recommendation because only the author can know);
   - ends with "No answer = unchanged, the problem stays open." (in {language}).
   Problems with needs_decision false may be grouped into one yes/no list.

Never invent sources, quotes, page numbers or bibliography data; when a fix needs another source,
the option asks the author for it. Cover every problem id you are given. Reply with Markdown
only, starting with the line "{heading}" and using "###" for sub-headings."""


def resolve_fix_model(settings, override: str | None = None) -> str | None:
    """The model that drafts the questions: --model, else TEXCLAIM_FIX_MODEL / the project
    setting, else a strong default. "none" (or "off") means no model: questions drafted in code."""
    m = (override or getattr(settings, "fix_model", None) or DEFAULT_FIX_MODEL).strip()
    return None if m.lower() in ("none", "off", "") else m


def resolve_fix_effort(settings, override: str | None = None) -> str:
    e = (override or getattr(settings, "fix_effort", None) or DEFAULT_FIX_EFFORT).strip().lower()
    if e not in EFFORTS:
        raise ValueError(f"effort must be one of {', '.join(EFFORTS)}")
    return e


def _for_model(p: dict) -> dict:
    keep = {k: v for k, v in p.items() if k not in ("recheck",)}
    keep["issues"] = [
        {
            k: v
            for k, v in i.items()
            if k not in ("review", "evidence_scope") and v not in (None, [])
        }
        | (
            {
                "source": {
                    k: v
                    for k, v in (i.get("source") or {}).items()
                    if k in ("key", "title", "doi", "status")
                }
            }
            if i.get("source")
            else {}
        )
        for i in p["issues"]
    ]
    return {k: v for k, v in keep.items() if v not in (None, [], "")}


async def draft_questions(verifier, doc: dict) -> tuple[str | None, float, list[str]]:
    """(markdown or None on a provider error, cost, ids the model left out)."""
    probs = doc["problems"][:MAX_DRAFTED]
    if not probs:
        return None, 0.0, []
    lang = LANGUAGES.get(doc["language"], doc["language"])
    system = DRAFT_SYSTEM.format(language=lang, heading=DRAFT_HEADING)
    user = (
        f"Manuscript folder: {doc['folder']}\nProfile: {doc.get('profile') or 'academic'}\n"
        f"{len(probs)} problems (JSON):\n\n"
        + json.dumps([_for_model(p) for p in probs], ensure_ascii=False, indent=1)
    )
    text, cost = await verifier.ask(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=16000,
    )
    if not text or not text.strip():
        return None, cost, []
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("markdown").strip()
    if DRAFT_HEADING in text:
        text = text[text.index(DRAFT_HEADING) :]
    else:
        text = f"{DRAFT_HEADING}\n\n{text}"
    missing = [p["id"] for p in probs if p["id"] not in text]
    return text.rstrip() + "\n", cost, missing


def _set_effort(verifier, effort: str | None) -> None:
    """CLI agents take the level as their own flag; API models as reasoning_effort (dropped
    where unsupported). Both get a long timeout."""
    if hasattr(verifier, "effort"):
        verifier.effort = effort
    if isinstance(getattr(verifier, "timeout", None), (int, float)):
        verifier.timeout = max(verifier.timeout, FIX_TIMEOUT)
    if effort and isinstance(getattr(verifier, "extra", None), dict):
        verifier.extra["reasoning_effort"] = {"xhigh": "high", "max": "high"}.get(effort, effort)


def run_sync(coro):
    """Run a coroutine to the end, also when the calling thread already runs an event loop."""
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(1) as ex:
        return ex.submit(asyncio.run, coro).result()


def run_draft(
    model: str, settings, doc: dict, effort: str | None = None
) -> tuple[str | None, float, list[str], str | None]:
    """Call the fix model once at the given thinking effort; (markdown, cost, missing, error)."""
    from texclaim.check import make_verifier

    try:
        verifier = make_verifier(settings.model_copy(update={"model": model}))
    except Exception as e:  # noqa: BLE001 - the plan is still written, with code questions
        return None, 0.0, [], str(e)
    _set_effort(verifier, effort)
    if model == "demo":
        return None, 0.0, [], "the demo model does not write plans"
    try:
        text, cost, missing = run_sync(draft_questions(verifier, doc))
    except Exception as e:  # noqa: BLE001
        return None, 0.0, [], str(e)
    if text is None:
        return None, cost, [], f"{model} gave no answer"
    return text, cost, missing, None


# ---- the plan --------------------------------------------------------------------------------
def build(report: dict, folder: Path) -> tuple[str, dict]:
    """The prompt (markdown) and the problems document."""
    folder = folder.resolve()
    problems = build_problems(report, folder)
    for p in problems:
        p["recheck"] = p["recheck"].replace("{folder}", str(folder))
    run = report.get("run") or {}
    lang = run.get("report_language") or "en"
    models = run.get("models") or []
    files = sorted({p["file"] for p in problems if p.get("file") and p["kind"] != "bibliography"})
    bib_files = sorted(
        {
            (p.get("correction") or {}).get("bib_file") or p.get("file")
            for p in problems
            if p["kind"] == "bibliography"
        }
        - {None}
    )
    counts = {
        "problems": len(problems),
        "decisions": sum(p["needs_decision"] for p in problems),
        "confirmations": sum(not p["needs_decision"] for p in problems),
        "high": sum(p["severity"] == "high" for p in problems),
        "medium": sum(p["severity"] == "medium" for p in problems),
        "low": sum(p["severity"] == "low" for p in problems),
    }
    doc = {
        "schema": 1,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "folder": str(folder),
        "report_run": run.get("run_id"),
        "report_finished": run.get("finished_at"),
        "profile": report.get("profile"),
        "language": lang,
        "check_model": models[0] if models else None,
        "files": files,
        "bib_files": bib_files,
        "counts": counts,
        "problems": problems,
    }
    return render_plan(doc), doc


def write(
    report: dict,
    folder: Path,
    *,
    model: str | None = None,
    settings=None,
    on_drafting=None,
    effort: str | None = None,
) -> tuple[Path, Path, dict]:
    """Write both files. With `model`, that model drafts the work order and the questions (one
    call); without it, or when the call fails, the questions drafted in code are used."""
    plan, doc = build(report, folder)
    doc["drafted_by"] = None
    if model and doc["problems"]:
        if on_drafting:
            on_drafting(model)
        text, cost, missing, error = run_draft(model, settings, doc, effort)
        doc["draft"] = {
            "model": model,
            "effort": effort,
            "cost_usd": round(cost, 4),
            "error": error,
            "missing": missing,
            "covered": min(len(doc["problems"]), MAX_DRAFTED),
        }
        if text:
            doc["drafted_by"] = model
            plan = render_plan(doc, drafted=text)
    plan_path, problems_path = folder / PLAN_MD, folder / PROBLEMS_JSON
    archive_current(folder)  # a plan written before the history existed
    doc["plan_id"] = _new_id(folder, doc.get("generated_at"))
    problems_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    plan_path.write_text(plan, encoding="utf-8")
    _archive(folder, plan, doc)
    return plan_path, problems_path, doc


# ---- history ----------------------------------------------------------------------------------
HISTORY_DIR = "fixplans"


def history_dir(folder: Path) -> Path:
    return folder / ".texclaim" / HISTORY_DIR


def _plan_id(generated_at: str | None) -> str | None:
    """`2026-12-11T14:30:05+00:00` -> `20261211-143005`."""
    if not generated_at:
        return None
    digits = "".join(ch for ch in generated_at[:19] if ch.isdigit())
    return f"{digits[:8]}-{digits[8:14]}" if len(digits) >= 14 else None


def _new_id(folder: Path, generated_at: str | None) -> str | None:
    base = _plan_id(generated_at)
    if not base:
        return None
    pid, n = base, 1
    while (history_dir(folder) / pid).exists():
        n += 1
        pid = f"{base}-{n}"
    return pid


def _doc_id(doc: dict) -> str | None:
    return doc.get("plan_id") or _plan_id(doc.get("generated_at"))


def _archive(folder: Path, plan: str, doc: dict) -> str | None:
    pid = _doc_id(doc)
    if not pid:
        return None
    d = history_dir(folder) / pid
    d.mkdir(parents=True, exist_ok=True)
    (d / "problems.json").write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (d / "plan.md").write_text(plan, encoding="utf-8")
    return pid


def archive_current(folder: Path) -> str | None:
    """Copy the plan in the project folder into the history, if it is not there yet."""
    plan, probs = folder / PLAN_MD, folder / PROBLEMS_JSON
    if not plan.exists() or not probs.exists():
        return None
    try:
        doc = json.loads(probs.read_text(encoding="utf-8"))
    except ValueError:
        return None
    pid = _doc_id(doc)
    if not pid or (history_dir(folder) / pid / "problems.json").exists():
        return pid
    return _archive(folder, plan.read_text(encoding="utf-8"), doc)


def finding_ids(p: dict) -> set[str]:
    ids = {p.get("finding")} | {i.get("finding") for i in p.get("issues") or []}
    return {i for i in ids if i}


def open_finding_ids(report: dict) -> set[str]:
    """Ids of the findings and bibliography checks still open in `report` (reviews applied)."""
    ids = {f.get("id") for f in report.get("findings") or [] if not _closed(f)}
    ids |= {
        i.get("id")
        for i in report.get("integrity") or []
        if not i.get("suppressed") and i.get("severity") in BIB_SEVERITIES
    }
    return {i for i in ids if i}


def progress(doc: dict, report: dict | None) -> dict | None:
    """How many of a plan's problems are still open in the current report (by finding id)."""
    if report is None:
        return None
    open_ids = open_finding_ids(report)
    still = [p["id"] for p in doc.get("problems") or [] if finding_ids(p) & open_ids]
    total = len(doc.get("problems") or [])
    return {"total": total, "open": len(still), "resolved": total - len(still), "open_ids": still}


def _summary(pid: str, doc: dict, report: dict | None, current: str | None) -> dict:
    draft = doc.get("draft") or {}
    return {
        "id": pid,
        "generated_at": doc.get("generated_at"),
        "counts": doc.get("counts"),
        "drafted_by": doc.get("drafted_by"),
        "effort": draft.get("effort"),
        "draft_error": draft.get("error"),
        "report_run": doc.get("report_run"),
        "current": pid == current,
        "progress": progress(doc, report),
    }


def history(folder: Path, report: dict | None = None) -> list[dict]:
    """Every plan written for this project, newest first."""
    current = archive_current(folder)
    out = []
    d = history_dir(folder)
    for sub in sorted(d.iterdir(), reverse=True) if d.exists() else []:
        try:
            doc = json.loads((sub / "problems.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append(_summary(sub.name, doc, report, current))
    return out


def load(folder: Path, pid: str) -> tuple[str, dict] | None:
    """The plan and problems document of one past plan."""
    if not pid or "/" in pid or "\\" in pid or pid.startswith("."):
        return None
    d = history_dir(folder) / pid
    try:
        doc = json.loads((d / "problems.json").read_text(encoding="utf-8"))
        return (d / "plan.md").read_text(encoding="utf-8"), doc
    except (OSError, ValueError):
        return None


def delete(folder: Path, pid: str) -> bool:
    if load(folder, pid) is None:
        return False
    d = history_dir(folder) / pid
    for f in d.iterdir():
        f.unlink()
    d.rmdir()
    return True


def _index_what(p: dict) -> str:
    if p["kind"] == "contradiction":
        return "contradiction between documents"
    if p["kind"] == "bibliography":
        return "bibliography: " + ", ".join(sorted({i["code"] for i in p["issues"]}))
    if p["kind"] == "document_check":
        return "document check: " + (p.get("code") or "")
    return "; ".join(
        sorted(
            {
                (i.get("verdict") or i.get("type") or "").replace("_", " ").lower()
                + (f" vs {i['against']}" if i.get("against") else "")
                for i in p["issues"]
            }
        )
    )


def _index_line(p: dict) -> str:
    what = _index_what(p)
    where = f"[{p['bib_key']}]" if p["kind"] == "bibliography" else _loc(p)
    ask = "decide" if p["needs_decision"] else "confirm"
    return f"| {p['id']} | {p['severity']} | {where} | {what} | {ask} |"


def _drafted_section(doc: dict, drafted: str | None) -> str:
    if not drafted:
        return ""
    d = doc.get("draft") or {}
    notes = [
        f"*Drafted by {d.get('model')}. Check each question against `{PROBLEMS_JSON}` "
        "before asking: the problem file is the record; fix a drafted question that "
        "misquotes it.*"
    ]
    rest = [p["id"] for p in doc["problems"][MAX_DRAFTED:]] + (d.get("missing") or [])
    if rest:
        notes.append(
            f"*Not covered above (use `question` in `{PROBLEMS_JSON}`, rewritten by the "
            f"rules of Step 2): {', '.join(rest)}.*"
        )
    head, _, body = drafted.partition("\n")
    return f"{head}\n\n" + "\n\n".join(notes) + "\n" + body + "\n"


def render_plan(doc: dict, drafted: str | None = None) -> str:
    folder = doc["folder"]
    c = doc["counts"]
    lang = LANGUAGES.get(doc["language"], doc["language"])
    model = doc["check_model"]
    model_flag = f" --model {model}" if model else ""
    files = ", ".join(f"`{f}`" for f in doc["files"]) or "(none)"
    bibs = ", ".join(f"`{f}`" for f in doc["bib_files"])
    bib_line = f"\nBibliography files: {bibs}." if bibs else ""
    step2_lead = (
        "Use the questions drafted in *Work order and questions* below, in that order.\n"
        if drafted
        else ""
    )
    index = "\n".join(_index_line(p) for p in doc["problems"]) or "| - | - | - | nothing open | - |"
    return f"""# Fix plan: problems texclaim found in this manuscript

You are an AI agent helping the author fix the problems that texclaim (a tool that checks each
statement of a manuscript against its cited sources and its own text) found in the project at:

    {folder}

**Goal:** resolve all {c["problems"]} open problems listed in `{PROBLEMS_JSON}` (in that folder): \
{c["high"]} high, {c["medium"]} medium and {c["low"]} low severity. \
{c["decisions"]} need a decision from the author; {c["confirmations"]} only need the author's yes. \
Resolving a problem means: the text is fixed and passes a blind check and a texclaim re-check, \
or the author decided to keep it, with a reason.

Talk to the author in **{lang}**. Manuscript files with problems: {files}.{bib_line}

## Ground rules

1. **Ask before every change to the manuscript.** The author decides; you propose. Never edit
   a sentence, a citation or a `.bib` entry the author has not approved.
2. **Never invent sources, quotes, numbers or bibliography data.** If a sentence needs another
   source, ask the author for it. Use only what the sources and the author give you.
3. Change as little as possible: keep the author's style, the citation commands, labels,
   cross-references and formatting. The document must still compile or open after each edit.
4. Do not edit anything in `.texclaim/`, `texclaim_report.*`, `{PROBLEMS_JSON}` or this plan.
5. Never record verdicts, reviews or links for the author (`texclaim verdict`, `texclaim review`,
   `texclaim links ...`) unless the author tells you to, in so many words.
6. Never print, log or copy API keys. Read only whether a key is set (`texclaim config show`).
7. Ask before anything that costs money: a real `texclaim check` calls a model (run
   `--dry-run` first and tell the author the estimate).

## Step 1: Read

1. Read `{PROBLEMS_JSON}`. Each problem has:
   - `id`, `severity`, `kind` (statement, contradiction, bibliography, document_check);
   - `file`, `line`, `text` (the exact sentence as written; search for it, line numbers move
     as you edit);
   - `issues[]`: each check that failed, with `verdict`, `what_is_wrong`, `source_says`,
     `quotes` (with pages), `suggested_fix` (a proposed rewrite) and `source` (title, DOI and,
     when texclaim has it, the local `file` of the source);
   - `question`: a drafted question with `options` and a `recommended` option;
   - `needs_decision`: true when the author must choose; false when a yes/no batch is enough.
2. Open each manuscript file around the lines given and read the paragraph, not only the
   sentence, so your proposals fit the context.
3. Fix premises before what rests on them: a `cascade` issue names the statements a sentence
   rests on (`rests_on`, `chain`). Fix those first.
4. When the same source or the same wrong number shows up in several problems, say so and ask
   once for all of them.

## Step 2: Ask the author (clear questions)

{step2_lead}Ask in rounds of at most 5 questions, highest severity first. Every question must:

- **Stand on its own**: give the problem id, the file and line, and quote the sentence as written.
- **Say what is wrong in one sentence**, then quote what the source actually says (with page).
- **Ask for one decision only.** Never bundle two choices in one question.
- **Offer concrete, lettered options** (start from `question.options`). For a rewrite, show the
  exact new sentence, not a description of it. Mark the recommended option and say why in one
  sentence.
- **Say what happens if the author does not answer**: the sentence stays unchanged and the
  problem stays open.
- Avoid jargon: say "the source does not say this" rather than "NOT_FOUND".

Template:

```
P03 · main.tex:88 · high
The sentence: "Transformers outperform humans on every GLUE task \\cite{{devlin2019}}."
Problem: devlin2019 reports human-level results on some GLUE tasks, not all of them.
The source says (p. 6): "BERT ... obtains 80.5% on GLUE, ... below human performance on ..."
What should I do?
  A) (recommended: it keeps your citation and matches the source)
     Rewrite to: "Transformers approach human performance on several GLUE
     tasks \\cite{{devlin2019}}."
  B) Keep the sentence and cite another source that supports it (which one?)
  C) Keep it unchanged: the check is wrong (why?)
  D) Delete the sentence
No answer = unchanged, problem stays open.
```

Problems with `needs_decision: false` (bibliography corrections, removing a padding citation,
confirming an unsure check) may be asked as one numbered list the author can answer with
"all yes" or "yes except 3".

Write each answer into the fix log (Step 3) before you act on it.

## Step 3: Fix

For each problem the author decided:

1. Make the change exactly as approved (rewrite, new citation the author gave, deletion, `.bib`
   fields). If the author chose "keep it", change nothing.
2. Append a row to `{FIX_LOG}` in the project folder: problem id, file:line, the decision
   (option and the author's words), the old text, the new text, and later the blind check and
   re-check results. Create the file if it does not exist.
3. Keep a copy of the old sentence in the log so every change can be undone.

## Step 4: Test each rewrite with a blind agent

Your own judgement is anchored on the problem description. Before you call a rewrite done, have
a **separate agent with no context** judge it. Blind means the agent does NOT see: this plan,
`{PROBLEMS_JSON}`, `texclaim_report.*`, the old sentence, the author's answers or your opinion.

Give the blind agent only:
- the new sentence and its paragraph (so it knows the context);
- the source it cites: the local file from `issues[].source.file` (a PDF or text file), or the
  file the author gave you. For a statement checked against the document itself (`@self`), give
  the whole manuscript file; for a folder (`@corpus`), the folder;
- this task, word for word:

```
You are checking one statement against its source. You have not seen this text before and
nobody has told you what to expect.
Statement (with its paragraph for context): <paste>
Source: <path to the file>
Read the source. Answer in this format:
VERDICT: SUPPORTED | PARTLY SUPPORTED | CONTRADICTED | NOT IN THE SOURCE
QUOTE: the passage of the source that decides it, word for word, with its page
WHAT IS WRONG: if not SUPPORTED, the part of the statement the source does not back
OVERCLAIM: anything the statement says that is stronger than the source (or "none")
```

How to start a blind agent:
- **Claude Code**: the Agent tool with a new general-purpose agent (not a fork, which would
  inherit your context), with only the prompt above.
- **Codex**: `codex exec "<prompt above>"` in a new session.
- **Any CLI agent**: `claude -p "<prompt above>"` or `pi -p "<prompt above>"`, from a scratch
  folder that holds only the source file, so the agent cannot read the problems.

For a rewrite that changes a number or a name, also give a second blind agent the old and new
sentence (unlabelled, in random order as "Version 1" and "Version 2") with the source, and ask
which one the source supports and whether the other one changes the meaning.

If the blind verdict is not SUPPORTED, or it reports an overclaim: revise the sentence, show the
author the new proposal, and test again with a **new** blind agent (never reuse one that has
seen an earlier version). After two failed attempts, stop and ask the author how to proceed.
Record each blind verdict and quote in `{FIX_LOG}`.

## Step 5: Re-check with texclaim

texclaim reuses every unchanged result, so only the edited sentences are checked again.

```bash
cd {folder}
texclaim --version && texclaim doctor          # installed, model configured (keys never shown)
texclaim check . --dry-run{model_flag}         # what will be checked and the cost estimate
```

Tell the author the estimate and ask before the real run, then:

```bash
texclaim check .{model_flag}                   # writes texclaim_report.md and .json
```

Exit codes: 0 no failing findings, 1 findings remain, 2 configuration error, 3 incomplete
(provider error, budget or interruption: run it again).

Read the results:

```bash
texclaim show . --finding F-xxxxxxxx           # one check in full: verdict, quotes, suggested fix
texclaim show . --at main.tex:88               # the checks of the sentence at that line
texclaim show . --key smith2020                # every sentence that cites smith2020
texclaim claims . --json                       # every statement with its verdicts
texclaim status .                              # counts by verdict
texclaim fix-plan .                            # rewrite both files with what is still open
```

Or read `texclaim_report.json` directly: `findings[]` are the open problems (`verdict`,
`what_is_wrong`, `suggested_fix`, `quotes`, `file`, `line`), `units[]` every check,
`integrity[]` the bibliography checks, `changes` what was resolved since the last check.

After the re-check:
- A rewritten sentence is resolved when its new check is SUPPORTED and the blind check agreed.
- A sentence whose check still fails: show the author the new finding and go back to Step 2.
- A sentence the author decided to keep: ask whether to mark the finding as reviewed; only if
  they say yes, run `texclaim review F-xxxxxxxx dismissed --note "<the author's reason>"`.
- Run `texclaim fix-plan .` again; it lists only what is still open.

## Step 6: Report back

Finish with a table for the author: problem id, file:line, what was decided, old → new text,
blind check verdict, texclaim verdict after the re-check, and what is still open and why.
Point to `{FIX_LOG}` for the full record.

## The problems

| id | severity | where | what | ask |
| --- | --- | --- | --- | --- |
{index}

The full details are in `{PROBLEMS_JSON}`.

{_drafted_section(doc, drafted)}"""
