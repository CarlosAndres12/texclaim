"""Folders in reports (PLAN_V4 §6.5, §6.9): documents consulted, unreadable documents and the
coverage warning, the per-document view ("what does IA-2023-final.pdf support or contradict?"),
stale evidence (`evidence_changed`) and the evidence matrix (XLSX/CSV)."""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from texclaim.config import Settings

SUPPORTS = {"SUPPORTED"}
PARTIAL = {"PARTIALLY_SUPPORTED"}
CONTRADICTS = {"CONTRADICTED"}


def unit_docs(u: dict) -> list[str]:
    """The folder documents a unit's verdict rests on (quoted, or the cited work read from a
    folder)."""
    refs = []
    for q in u.get("quotes") or []:
        d = q.get("doc") or {}
        if d.get("ref"):
            refs.append(d["ref"])
    if (u.get("source_provider") == "folder" and u.get("source_version")
            and u.get("bib_key") != "@corpus"):  # fmt: skip
        refs.append(u["source_version"])
    return list(dict.fromkeys(refs))


def build(paper: Path, settings: Settings, units: list[dict], claims: list[dict],
          cache_dir: Path | None = None) -> dict | None:  # fmt: skip
    """The report's `corpus` section; None when no folder is attached."""
    from texclaim.corpus import service as cs
    from texclaim.corpus.match import load_state

    settings = cs.with_recorded_folders(paper, settings)  # a rebuild: the last check's folders
    if not settings.corpus.folders:
        return None

    try:
        lib = cs.open_library(paper, settings, cache_dir)
    except Exception as e:  # noqa: BLE001 - a folder moved away: the report still builds
        return {"folders": [{"path": f.path, "privacy": f.privacy, "indexed": False,
                             "error": str(e)} for f in settings.corpus.folders],
                "documents": [], "unreadable": [], "coverage": {}, "ties": [],
                "matched": {}}  # fmt: skip
    try:
        docs = {d["ref"]: d for d in cs.documents_json(lib)}
        counts: dict[str, dict] = {}
        for u in units:
            v = u.get("effective_verdict") or u["verdict"]
            for ref in unit_docs(u):
                c = counts.setdefault(
                    ref,
                    {
                        "checks": 0,
                        "supports": 0,
                        "partial": 0,
                        "contradicts": 0,
                        "not_found": 0,
                        "other": 0,
                    },
                )
                c["checks"] += 1
                key = ("supports" if v in SUPPORTS else "partial" if v in PARTIAL else
                       "contradicts" if v in CONTRADICTS else "not_found" if v == "NOT_FOUND"
                       else "other")  # fmt: skip
                c[key] += 1
            _stale(u, lib)
        for c in claims:
            _stale_human(c, lib)
        consulted = []
        for ref, c in sorted(counts.items()):
            d = docs.get(ref) or {"ref": ref, "missing": True}
            consulted.append({**d, **c})
        unreadable = []
        for f in lib.folders:
            for x in f.corpus.unreadable():
                unreadable.append({**x, "ref": cs.ref_of(f.path, x["path"]), "folder": f.path})
        state = load_state(paper)
        return {
            "folders": cs.folders_json(lib, settings) + [
                {"path": p, "indexed": False} for p in lib.missing],
            "documents": consulted,
            "all_documents": len(docs),
            "unreadable": unreadable,
            "coverage": cs.coverage(lib),
            "ties": state.get("ties", []),
            "matched": state.get("matched", {}),
        }  # fmt: skip
    finally:
        lib.close()


def _stale(u: dict, lib) -> None:
    """A model verdict whose document changed since the check, or is now superseded or
    excluded: `evidence_changed` (re-checked on the next run, since its passages change)."""
    for q in u.get("quotes") or []:
        d = q.get("doc") or {}
        ref = d.get("ref")
        if not ref:
            continue
        why = _why_changed(lib, ref, d.get("file_sha256"))
        if why:
            u["evidence_changed"] = {"ref": ref, "why": why}
            return


def _why_changed(lib, ref: str, sha: str | None) -> str | None:
    got = lib.rows.get(ref)
    if got is None:
        return "removed from the folder"
    m = lib.metas.get(ref)
    if m is not None and m.superseded_by:
        return f"superseded by {m.superseded_by}"
    if m is not None and m.exclude:
        return "excluded"
    if sha and got[1]["file_sha256"] != sha:
        return "the file changed"
    return None


def _stale_human(c: dict, lib) -> None:
    """A person's verdict whose attached evidence document changed (PLAN_V4 §3.1)."""
    for h in [c.get("human"), *(c.get("source_verdicts") or {}).values()]:
        ev = (h or {}).get("evidence") or {}
        ref = ev.get("doc")
        if not ref or ref not in lib.rows and "/" not in ref:
            continue
        if ref in lib.rows or ev.get("sha"):
            why = _why_changed(lib, ref, ev.get("sha"))
            if why:
                c["evidence_changed"] = {"ref": ref, "why": why}
                return


# ---- per-document view ----------------------------------------------------------------------
def document_view(rep: dict, ref: str) -> dict:
    """What one document supports, partly supports or contradicts, with the quotes from it."""
    groups: dict[str, list] = {"supports": [], "partial": [], "contradicts": [], "not_found": [],
                               "other": []}  # fmt: skip
    for u in rep.get("units", []):
        if ref not in unit_docs(u):
            continue
        v = u.get("effective_verdict") or u["verdict"]
        key = ("supports" if v in SUPPORTS else "partial" if v in PARTIAL else
               "contradicts" if v in CONTRADICTS else "not_found" if v == "NOT_FOUND"
               else "other")  # fmt: skip
        quotes = [q for q in u.get("quotes") or [] if (q.get("doc") or {}).get("ref") == ref]
        groups[key].append({
            "id": u["id"], "claim_key": u.get("claim_key"), "file": u["file"], "line": u["line"],
            "claim_text": u["claim_text"], "verdict": v, "model_verdict": u["verdict"],
            "verdict_source": u.get("verdict_source"), "bib_key": u["bib_key"],
            "reason_code": u.get("reason_code"), "analysis": u.get("analysis"),
            "quotes": quotes, "evidence_changed": u.get("evidence_changed"),
        })  # fmt: skip
    info = next((d for d in (rep.get("corpus") or {}).get("documents", []) if d["ref"] == ref),
                {"ref": ref})  # fmt: skip
    return {"document": info, **groups}


# ---- evidence matrix ------------------------------------------------------------------------
MATRIX_COLUMNS = ["Claim", "Location", "Statement", "Verdict", "Set by", "Document", "Where",
                  "Quote", "Reviewer", "Date", "Note"]  # fmt: skip
MATRIX_COLUMNS_ES = ["Afirmación", "Ubicación", "Texto", "Veredicto", "Puesto por", "Documento",
                     "Dónde", "Cita", "Revisor", "Fecha", "Nota"]  # fmt: skip


def _where(q: dict) -> str:
    parts = []
    if q.get("timestamp"):
        parts.append(q["timestamp"])
    elif q.get("cell"):
        parts.append(q["cell"])
    elif q.get("page_label") and not str(q["page_label"]).isdigit():
        parts.append(str(q["page_label"]))
    elif q.get("page"):
        parts.append(f"p. {q['page']}")
    return " · ".join(parts)


def matrix_rows(rep: dict, lang: str = "en") -> list[list[str]]:
    """claim → verdict → document → location → quote → reviewer → date, one row per quote (a
    check without quotes gets one row), plus the evidence a person attached to a verdict."""
    from texclaim import profiles

    profile = rep.get("profile") or "academic"
    words = profiles.verdict_words(profile, lang) or {}
    run_date = ((rep.get("run") or {}).get("finished_at") or "")[:10]
    claims = {c["key"]: c for c in rep.get("claims", [])}
    rows: list[list[str]] = []
    for u in rep.get("units", []):
        v = u.get("effective_verdict") or u["verdict"]
        label = words.get(v, v)
        c = claims.get(u.get("claim_key") or "", {})
        human = c.get("human") if u.get("verdict_source") == "human" else None
        human = human or ((c.get("source_verdicts") or {}).get(u["bib_key"])
                          if u.get("verdict_source") == "human" else None)  # fmt: skip
        who = "person" if u.get("verdict_source") == "human" else (u.get("model") or "model")
        reviewer = (human or {}).get("by") or ""
        date = ((human or {}).get("at") or "")[:10] or run_date
        note = (human or {}).get("note") or u.get("what_is_wrong") or ""
        base = [u.get("claim_key") or "", f"{u['file']}:{u['line']}", u["claim_text"], label, who]
        quotes = u.get("quotes") or []
        if not quotes:
            doc = (u.get("source_version") if u.get("source_provider") == "folder"
                   else "" if u["bib_key"].startswith("@") else u["bib_key"])  # fmt: skip
            rows.append(base + [doc or "", "", "", reviewer, date, note])
        for q in quotes:
            d = q.get("doc") or {}
            doc = d.get("ref") or (u.get("source_version") if u.get("source_provider") == "folder"
                                   else u["bib_key"])  # fmt: skip
            rows.append(base + [doc or "", _where(q), q.get("text", "").replace("\n", " "),
                                reviewer, date, note])  # fmt: skip
        ev = (human or {}).get("evidence") or {}
        if ev.get("doc"):
            rows.append(
                base
                + [
                    ev["doc"],
                    f"p. {ev['page']}" if ev.get("page") else "",
                    ev.get("quote") or "",
                    reviewer,
                    date,
                    (f"{ev.get('type')} " if ev.get("type") else "") + note,
                ]
            )
    return rows


def matrix_csv(rep: dict, lang: str = "en") -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(MATRIX_COLUMNS_ES if lang == "es" else MATRIX_COLUMNS)
    w.writerows(matrix_rows(rep, lang))
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM: Excel reads UTF-8 correctly


def _cell(col: int, row: int) -> str:
    s, n = "", col + 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return f"{s}{row}"


def _clean_xml(text: str) -> str:
    return "".join(ch for ch in text if ch in "\t\n\r" or ord(ch) >= 0x20)[:32000]


def matrix_xlsx(rep: dict, lang: str = "en") -> bytes:
    """A one-sheet workbook (stdlib zip XML, no dependency): header row bold and frozen, filters,
    wrapped text."""
    head = MATRIX_COLUMNS_ES if lang == "es" else MATRIX_COLUMNS
    rows = [head] + matrix_rows(rep, lang)
    widths = [16, 18, 60, 18, 14, 36, 14, 70, 16, 12, 40]
    xml_rows = []
    for i, row in enumerate(rows, start=1):
        cells = []
        for j, v in enumerate(row):
            style = ' s="1"' if i == 1 else ' s="2"'
            cells.append(f'<c r="{_cell(j, i)}" t="inlineStr"{style}><is><t xml:space="preserve">'
                         f"{escape(_clean_xml(str(v)))}</t></is></c>")  # fmt: skip
        xml_rows.append(f'<row r="{i}">{"".join(cells)}</row>')
    cols = "".join(f'<col min="{j + 1}" max="{j + 1}" width="{w}" customWidth="1"/>'
                   for j, w in enumerate(widths))  # fmt: skip
    last = _cell(len(head) - 1, len(rows))
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
        'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        f"<cols>{cols}</cols><sheetData>{''.join(xml_rows)}</sheetData>"
        f'<autoFilter ref="A1:{last}"/></worksheet>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
        "</cellStyleXfs>"
        '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
        '<alignment wrapText="1" vertical="top"/></xf></cellXfs></styleSheet>'
    )
    name = "Matriz de evidencia" if lang == "es" else "Evidence matrix"
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.styles+xml"/></Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{name}" sheetId="1" r:id="rId1"/></sheets>'
            '<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" '
            f"hidden=\"1\">'{name}'!$A$1:${_cell(len(head) - 1, len(rows)).rstrip('0123456789')}"
            f"${len(rows)}</definedName></definedNames></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/styles" Target="styles.xml"/></Relationships>'
        ),
        "xl/worksheets/sheet1.xml": sheet,
        "xl/styles.xml": styles,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, body in files.items():
            z.writestr(n, body)
    return buf.getvalue()
