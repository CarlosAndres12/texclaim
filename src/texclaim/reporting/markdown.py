"""Markdown rendering of the report dict (PLAN §13), in English or Spanish."""

from __future__ import annotations

import re
from collections import defaultdict

from texclaim.reporting.json_report import FIXES

LABELS: dict[str, dict] = {
    "en": {
        "title": "texclaim report", "findings": "Findings", "none": "No findings.",
        "concl": "Abstract and conclusions consistency",
        "internal": "Internal consistency (uncited statements)",
        "uncheckable": "Uncheckable checks", "integrity": "Bibliography integrity",
        "doc_checks": "Document checks (no model)",
        "against": "Statements checked against the reference document ({name})",
        "since": "Since the last check", "resolved": "resolved", "new": "new",
        "still_open": "still open", "review": "Review",
        "review_status": {"open": "open", "accepted": "accepted", "dismissed": "dismissed",
                          "fixed": "fixed"},
        "corrections": "Suggested corrections for {keys} are in `{file}`; "
        "your .bib file was not changed.",
        "manifest": "Sources", "suppressed": "Suppressed findings", "nothing": "None.",
        "what_is_wrong": "What is wrong", "what_source_says": "What the source says",
        "analysis": "Analysis", "evidence": "Evidence", "fix": "Suggested fix",
        "confidence": "Confidence", "scope": "evidence", "model": "model", "note": "Note",
        "page": "PDF page", "printed": "printed", "match": "match", "open": "open",
        "needs_review": "needs review", "uncited": "uncited statement",
        "manuscript": "manuscript", "claim": "CLAIM", "run": "run", "models": "model(s)",
        "time": "Run time", "to": "to", "cost": "Cost", "calls": "calls", "claims": "Claims",
        "units": "checks", "verified": "verified this run", "reused": "reused",
        "sources": "Sources", "full": "full text", "abstract_only": "abstract only",
        "nosrc": "none", "n_suppressed": "suppressed",
        "cols": "| key | OpenAlex | provider | version | status | file |",
        "roles": {"abstract": "abstract", "conclusion": "conclusion"},
        "scopes": {"full_text": "full text", "passages": "passages", "abstract": "abstract",
                   "none": "none"},
        "verdicts": {"SUPPORTED": "Supported", "PARTIALLY_SUPPORTED": "Partially supported",
                     "CONTRADICTED": "Contradicted", "NOT_FOUND": "Not found",
                     "UNCHECKABLE": "Uncheckable"},
        "conf": {"low": "low", "medium": "medium", "high": "high"},
        "yours": "your verdict", "model_said": "model", "your_verdicts": "Your verdicts",
        "human_title": "Your verdict", "checks": "the checks say",
        "unchecked": "not checked", "by": "by",
        "reanchor": "Verdicts on rewritten text",
        "reanchor_status": {"carried": "carried over, confirm it",
                            "suggested": "suggested", "orphaned": "no matching claim"},
        "labels": {"true": "True", "partly": "Partly true", "false": "False",
                   "not-supported": "Not supported", "cant-tell": "Can't tell",
                   "not-applicable": "Not applicable"},
        "deps": "Dependencies",
        "deps_intro": "{a} active and {s} suggested links between statements ({r} rejected). "
        "Active links pass a failed statement on to the statements that rest on it; suggested "
        "links are not used until you confirm them (`texclaim links confirm`). Automatic links "
        "are active only when independent blind checks by a model agree.",
        "link_checks": {"verified": "checked by {n} independent checks",
                        "tiebreak": "2 of 3 independent checks agree",
                        "split": "the {n} independent checks disagree",
                        "reversed": "the {n} independent checks say it runs the other way",
                        "incomplete": "not checked yet"},
        "rejected_by_checks": "Rejected by the checks ({n}); `texclaim links confirm` keeps "
        "one anyway:",
        "relies_on": "relies on",
        "kinds": {"repeats": "repeats", "restates": "restates", "derives": "derives from",
                  "basis": "is checked against"},
        "link_status": {"active": "active", "suggested": "suggested"},
        "methods": {"duplicate": "duplicate", "evidence": "internal check", "cue": "cue",
                    "model": "model", "human": "you"},
        "premise_removed": "a premise you linked was removed",
        "overstates": "claims more than this statement shows (a note only)",
        "cascade": "Inherited verdicts",
        "cascade_intro": "These statements rest on others that were found false, unsupported "
        "or only partly true. Their verdict is inherited, not a new check: re-check them with "
        "`texclaim check --recheck cascaded`, or explain one with `texclaim cascade explain`.",
        "codes": {"premise_failed": "rests on a statement that failed",
                  "premise_weak": "rests on a statement that is only partly true",
                  "premise_conflict": "your verdict or a cited source disagrees with a premise",
                  "restatement_contradicted": "a statement that repeats this one failed its "
                  "own check"},
        "chain": "Why", "you": "set by you", "own_check": "its own check",
        "offered": "a re-check is offered",
        "stale": "{n} claims changed since this report; run `texclaim check` to re-check them.",
        "stale_files": "Files changed since this report ({files}); run `texclaim check`.",
        "figures": "Figures", "figure": "Figure", "no_model": "none (decided in code)",
        "table_lookup": "Table lookup", "tl_ok": "matches", "tl_wrong": "does not match",
        "tl_open": "not decided in code", "tl_stated": "stated",
        "tl_kind": {"level": "value", "abs_change": "difference", "pct_change": "percent change",
                    "ratio": "ratio"},
        "fig_intro": "Statements about the manuscript's figures, checked against each figure's "
        "image and data by a model that reads images.",
        "fig_list": "{n} figure(s) referred to: {ok} rendered, {bad} not rendered.",
        "fig_status": {"FULL_TEXT": "rendered", "FIGURE_NOT_RENDERED": "not rendered",
                       "UNUSED": "not referred to"},
        "folders": "Folders", "folder_line": "{path} ({privacy}): {docs} documents, index at "
        "`{index}` (it stores the documents' extracted text)",
        "coverage_warning": "{bad} of {total} documents in the folders could not be read; "
        "statements were checked without them (see Unreadable documents).",
        "corpus_findings": "Statements checked against the folders",
        "pages_findings": "Statements checked against the other documents",
        "md_documents": "Documents",
        "md_documents_intro": "Each document was checked as a manuscript: against its own text "
        "and against the best passages of the other documents.",
        "md_doc_cols": "| document | statements | checks | findings | contradictions |",
        "md_summary": "Documents: {n} · contradictions across documents: {c} · links across "
        "documents: {l}",
        "contradictions": "Contradictions across documents",
        "contradictions_intro": "Two documents state different values for the same thing. Found "
        "by comparing the texts, without a model; no verdict was changed.",
        "says": "says", "other_doc": "In the other document",
        "contradiction": "Contradiction across documents",
        "consulted": "Documents consulted",
        "consulted_intro": "Folder documents the checks quoted, and what their checks found.",
        "consulted_cols": "| document | date | used | checks | supports | partly | contradicts "
        "| not found |",
        "unreadable": "Unreadable documents",
        "unreadable_none": "Every document in the folders was read.",
        "ties": "Cited sources that match several folder documents",
        "ties_intro": "Choose one with `texclaim corpus match KEY DOCUMENT`; your choice is "
        "remembered.",
        "privacy": {"confidential": "confidential", "public": "public"},
        "yes": "yes", "no": "no", "superseded": "superseded by {ref}", "excluded": "excluded",
        "changed": "evidence changed: {why}", "dated": "dated", "indexed": "indexed",
        "slide": "slide", "status_words": {"scanned": "a scan, no text (OCR is not supported)",
                                           "unsupported": "cannot be read",
                                           "too_large": "larger than 50 MB", "empty": "no text",
                                           "error": "could not be read"},
    },
    "es": {
        "title": "Informe de texclaim", "findings": "Hallazgos", "none": "Sin hallazgos.",
        "concl": "Coherencia del resumen y las conclusiones",
        "internal": "Coherencia interna (afirmaciones sin cita)",
        "uncheckable": "Verificaciones no concluyentes",
        "integrity": "Integridad de la bibliografía", "manifest": "Fuentes",
        "doc_checks": "Comprobaciones del documento (sin modelo)",
        "against": "Afirmaciones comparadas con el documento de referencia ({name})",
        "since": "Desde la verificación anterior", "resolved": "resueltos", "new": "nuevos",
        "still_open": "siguen abiertos", "review": "Revisión",
        "review_status": {"open": "abierto", "accepted": "aceptado", "dismissed": "descartado",
                          "fixed": "corregido"},
        "corrections": "Las correcciones sugeridas para {keys} están en "
        "`{file}`; su archivo .bib no se modificó.",
        "suppressed": "Hallazgos suprimidos", "nothing": "Ninguna.",
        "what_is_wrong": "Qué está mal", "what_source_says": "Qué dice la fuente",
        "analysis": "Análisis", "evidence": "Evidencia", "fix": "Corrección sugerida",
        "confidence": "Confianza", "scope": "evidencia", "model": "modelo", "note": "Nota",
        "page": "página del PDF", "printed": "impresa", "match": "coincidencia",
        "open": "abrir", "needs_review": "requiere revisión", "uncited": "afirmación sin cita",
        "manuscript": "manuscrito", "claim": "AFIRMACIÓN", "run": "ejecución",
        "models": "modelo(s)", "time": "Ejecución", "to": "a", "cost": "Costo",
        "calls": "llamadas", "claims": "Afirmaciones", "units": "verificaciones",
        "verified": "verificadas en esta ejecución", "reused": "reutilizadas",
        "sources": "Fuentes", "full": "texto completo", "abstract_only": "solo resumen",
        "nosrc": "ninguna", "n_suppressed": "suprimidos",
        "cols": "| clave | OpenAlex | proveedor | versión | estado | archivo |",
        "roles": {"abstract": "resumen", "conclusion": "conclusión"},
        "scopes": {"full_text": "texto completo", "passages": "pasajes", "abstract": "resumen",
                   "none": "ninguna"},
        "verdicts": {"SUPPORTED": "Respaldada", "PARTIALLY_SUPPORTED": "Parcialmente respaldada",
                     "CONTRADICTED": "Contradicha", "NOT_FOUND": "No encontrada",
                     "UNCHECKABLE": "No verificable"},
        "conf": {"low": "baja", "medium": "media", "high": "alta"},
        "yours": "su veredicto", "model_said": "modelo", "your_verdicts": "Sus veredictos",
        "human_title": "Su veredicto", "checks": "las verificaciones dicen",
        "unchecked": "sin verificar", "by": "por",
        "reanchor": "Veredictos sobre texto reescrito",
        "reanchor_status": {"carried": "trasladado, confírmelo", "suggested": "sugerido",
                            "orphaned": "sin afirmación correspondiente"},
        "labels": {"true": "Verdadera", "partly": "Parcialmente verdadera", "false": "Falsa",
                   "not-supported": "Sin respaldo", "cant-tell": "No se puede saber",
                   "not-applicable": "No aplica"},
        "deps": "Dependencias",
        "deps_intro": "{a} vínculos activos y {s} sugeridos entre afirmaciones ({r} rechazados). "
        "Los activos transmiten una afirmación fallida a las que se apoyan en ella; los "
        "sugeridos no se usan hasta que usted los confirme (`texclaim links confirm`). Un "
        "vínculo automático solo es activo cuando lo confirman comprobaciones ciegas e "
        "independientes de un modelo.",
        "link_checks": {"verified": "comprobado por {n} comprobaciones independientes",
                        "tiebreak": "2 de 3 comprobaciones independientes coinciden",
                        "split": "las {n} comprobaciones independientes no coinciden",
                        "reversed": "las {n} comprobaciones independientes lo ven al revés",
                        "incomplete": "aún sin comprobar"},
        "rejected_by_checks": "Rechazados por las comprobaciones ({n}); `texclaim links confirm` "
        "conserva uno de todos modos:",
        "relies_on": "se apoya en",
        "kinds": {"repeats": "repite", "restates": "reformula", "derives": "se deduce de",
                  "basis": "se contrasta con"},
        "link_status": {"active": "activo", "suggested": "sugerido"},
        "methods": {"duplicate": "duplicado", "evidence": "verificación interna", "cue": "indicio",
                    "model": "modelo", "human": "usted"},
        "premise_removed": "se eliminó una premisa que usted vinculó",
        "overstates": "afirma más de lo que muestra esta afirmación (solo una nota)",
        "cascade": "Veredictos heredados",
        "cascade_intro": "Estas afirmaciones se apoyan en otras que resultaron falsas, sin "
        "respaldo o solo parcialmente verdaderas. Su veredicto es heredado, no una nueva "
        "verificación: vuelva a verificarlas con `texclaim check --recheck cascaded`, o "
        "explique una con `texclaim cascade explain`.",
        "codes": {"premise_failed": "se apoya en una afirmación que falló",
                  "premise_weak": "se apoya en una afirmación solo parcialmente verdadera",
                  "premise_conflict": "su veredicto o una fuente citada contradice una premisa",
                  "restatement_contradicted": "una afirmación que repite esta falló en su propia "
                  "verificación"},
        "chain": "Por qué", "you": "puesto por usted", "own_check": "su propia verificación",
        "offered": "se ofrece volver a verificarla",
        "stale": "{n} afirmaciones cambiaron desde este informe; ejecute `texclaim check` para "
        "volver a verificarlas.",
        "stale_files": "Hay archivos que cambiaron desde este informe ({files}); ejecute "
        "`texclaim check`.",
        "figures": "Figuras", "figure": "Figura", "no_model": "ninguno (decidido en código)",
        "table_lookup": "Búsqueda en tabla", "tl_ok": "coincide", "tl_wrong": "no coincide",
        "tl_open": "sin decidir en código", "tl_stated": "dice",
        "tl_kind": {"level": "valor", "abs_change": "diferencia",
                    "pct_change": "variación relativa",
                    "ratio": "cociente"},
        "fig_intro": "Afirmaciones sobre las figuras del manuscrito, contrastadas con la imagen y "
        "los datos de cada figura por un modelo que lee imágenes.",
        "fig_list": "{n} figura(s) citadas en el texto: {ok} generadas, {bad} sin generar.",
        "fig_status": {"FULL_TEXT": "generada", "FIGURE_NOT_RENDERED": "sin generar",
                       "UNUSED": "no citada en el texto"},
        "folders": "Carpetas", "folder_line": "{path} ({privacy}): {docs} documentos, índice en "
        "`{index}` (guarda el texto extraído de los documentos)",
        "coverage_warning": "{bad} de {total} documentos de las carpetas no se pudieron leer; "
        "las afirmaciones se verificaron sin ellos (vea Documentos ilegibles).",
        "corpus_findings": "Afirmaciones verificadas con las carpetas",
        "pages_findings": "Afirmaciones verificadas con los otros documentos",
        "md_documents": "Documentos",
        "md_documents_intro": "Cada documento se verificó como un manuscrito: con su propio "
        "texto y con los mejores pasajes de los otros documentos.",
        "md_doc_cols": "| documento | afirmaciones | verificaciones | hallazgos | "
        "contradicciones |",
        "md_summary": "Documentos: {n} · contradicciones entre documentos: {c} · enlaces entre "
        "documentos: {l}",
        "contradictions": "Contradicciones entre documentos",
        "contradictions_intro": "Dos documentos dan valores distintos para lo mismo. Encontradas "
        "comparando los textos, sin modelo; ningún veredicto cambió.",
        "says": "dice", "other_doc": "En el otro documento",
        "contradiction": "Contradicción entre documentos",
        "consulted": "Documentos consultados",
        "consulted_intro": "Documentos de las carpetas citados por las verificaciones y lo que "
        "estas encontraron.",
        "consulted_cols": "| documento | fecha | se usa | verificaciones | respalda | en parte | "
        "contradice | no encontrado |",
        "unreadable": "Documentos ilegibles",
        "unreadable_none": "Se leyeron todos los documentos de las carpetas.",
        "ties": "Fuentes citadas que coinciden con varios documentos de las carpetas",
        "ties_intro": "Elija uno con `texclaim corpus match CLAVE DOCUMENTO`; su elección se "
        "recuerda.",
        "privacy": {"confidential": "confidencial", "public": "pública"},
        "yes": "sí", "no": "no", "superseded": "sustituido por {ref}", "excluded": "excluido",
        "changed": "la evidencia cambió: {why}", "dated": "fecha", "indexed": "indexado",
        "slide": "diapositiva",
        "status_words": {"scanned": "un escaneo sin texto (no hay OCR)",
                         "unsupported": "no se puede leer", "too_large": "mayor de 50 MB",
                         "empty": "sin texto", "error": "no se pudo leer"},
    },
}  # fmt: skip


STATUS_ES = {
    "completed": "completada", "interrupted": "interrumpida",
    "budget_exhausted": "presupuesto agotado",
    "FULL_TEXT": "texto completo", "ABSTRACT_ONLY": "solo resumen", "NO_SOURCE": "no encontrada",
    "MISSING_BIB_ENTRY": "falta la entrada .bib", "MALFORMED_BIB_ENTRY": "entrada mal formada",
    "SOURCE_IDENTITY_MISMATCH": "documento equivocado", "SCANNED_PDF": "PDF escaneado",
    "EXTRACTION_FAILED": "PDF ilegible",
}  # fmt: skip
STATUS_EN = {
    "FULL_TEXT": "full text", "ABSTRACT_ONLY": "abstract only", "NO_SOURCE": "not found",
    "MISSING_BIB_ENTRY": "missing .bib entry", "MALFORMED_BIB_ENTRY": "malformed entry",
    "SOURCE_IDENTITY_MISMATCH": "wrong document", "SCANNED_PDF": "scanned PDF",
    "EXTRACTION_FAILED": "unreadable PDF", "budget_exhausted": "budget exhausted",
}  # fmt: skip
PROVIDERS = {
    "local": ("your PDF", "su PDF"), "cache": ("cached copy", "copia en caché"),
    "openalex_content": ("OpenAlex", "OpenAlex"), "oa_locations": ("open-access copy",
    "copia de acceso abierto"), "arxiv": ("arXiv", "arXiv"), "asta": ("Asta", "Asta"),
    "abstract": ("abstract", "resumen"),
}  # fmt: skip
VERSIONS = {
    "publishedVersion": ("published", "publicada"), "acceptedVersion": ("accepted", "aceptada"),
    "submittedVersion": ("preprint", "preprint"),
}  # fmt: skip


SEVERITY_ES = {"error": "error", "warning": "advertencia", "info": "info"}
CORRECTIONS_BIB = "texclaim_corrections.bib"

INTEGRITY_ES = {
    "PREPRINT_EVIDENCE": "la evidencia proviene de una versión preprint",
    "MISSING_BIB_ENTRY": "no hay una entrada .bib para esta clave",
    "MALFORMED_BIB_ENTRY": "la entrada .bib no se puede leer",
    "DUPLICATE_BIB_KEY": "la clave aparece varias veces en la bibliografía",
    "MISSING_FIELDS": "a la entrada le faltan campos (título, autores o año)",
    "DOI_MISMATCH": "el DOI declarado corresponde a otra obra",
    "METADATA_MISMATCH": "los metadatos no coinciden con la referencia (OpenAlex o Crossref)",
    "DOI_AVAILABLE": "hay un DOI para esta obra; agréguelo a la entrada",
    "TITLE_MISMATCH": "el título no coincide con la referencia",
    "AUTHORS_MISMATCH": "los autores no coinciden con la referencia",
    "VENUE_MISMATCH": "la revista no coincide con la referencia",
    "BIBLIO_MISMATCH": "el volumen, número o páginas no coinciden con la referencia",
    "YEAR_OFF_BY_ONE": "el año difiere en uno del de la referencia (en línea vs. impreso)",
    "METADATA_UNVERIFIED": "no está en OpenAlex ni en Crossref; los metadatos no se verificaron",
    "PUBLISHED_VERSION": "se cita un preprint que ya fue publicado",
    "DUPLICATE_ENTRY": "la misma obra aparece con dos claves",
    "UNPROTECTED_CAPS": "palabras del título que la mayoría de estilos BibTeX pasan a minúsculas",
    "RETRACTED": "la obra fue retractada",
    "SUSPICIOUS_SOURCE_TEXT": "la fuente contiene instrucciones dirigidas a lectores de IA",
    "SOURCE_IDENTITY_MISMATCH": "el PDF encontrado no parece ser la obra citada",
    "UNCITED_ENTRIES": "entradas de la bibliografía que no se citan",
}  # fmt: skip


KEEP_DETAIL = {
    "PUBLISHED_VERSION",
    "DUPLICATE_ENTRY",
    "UNPROTECTED_CAPS",
    "DOI_MISMATCH",
    "METADATA_MISMATCH",
    "TITLE_MISMATCH",
    "AUTHORS_MISMATCH",
    "VENUE_MISMATCH",
    "BIBLIO_MISMATCH",
    "YEAR_OFF_BY_ONE",
    "DOI_AVAILABLE",
}


_ESC_BACKSLASH = re.compile(r"\\(?=[!-/:-@\[-`{-~])")
_ESC_TAG = re.compile(r"<(?=[A-Za-z/!?])")
_ESC_LINK = re.compile(r"\](?=[(\[:])")


def esc(text: str | None) -> str:
    """Untrusted text (manuscript, sources, model output, notes) for the Markdown report: no raw
    HTML tags, autolinks, link destinations or link definitions can come through, so the HTML
    export cannot carry script (pandoc's gfm reader passes raw HTML through)."""
    if not text:
        return ""
    t = _ESC_BACKSLASH.sub(r"\\\\", str(text))
    t = _ESC_TAG.sub(r"\\<", t)
    return _ESC_LINK.sub(r"\\]", t)


def show_key(key: str | None) -> str:
    """Numbered references read as [N] (the author never typed 'ref3'); `@doc` is the reference
    document."""
    import re

    if key == "@doc":
        return "reference document"
    if key == "@quote":
        return "transcripts"
    m = re.fullmatch(r"ref(\d+)", key or "")
    return f"[{m[1]}]" if m else (key or "")


def _status(code: str | None, es: bool) -> str:
    if not code:
        return ""
    return (STATUS_ES if es else STATUS_EN).get(code, code)


def _note(text: str, es: bool) -> str:
    import re

    if not es:
        return text
    m = re.match(r"internal checks: (\d+) of (\d+) uncited statements selected", text)
    if m:
        return f"verificaciones internas: se seleccionaron {m[1]} de {m[2]} afirmaciones sin cita"
    m = re.match(r"(\d+) unit\(s\) were verified with another model", text)
    if m:
        return f"{m[1]} resultado(s) se verificaron con otro modelo y se conservaron"
    return text


def labels(lang: str | None, profile: str | None = None) -> dict:
    """The report's words; compliance and contract profiles have their own verdict labels and
    every non-academic profile says "summary" for the abstract role (texclaim.profiles)."""
    base = LABELS.get((lang or "en")[:2], LABELS["en"])
    if not profile or profile == "academic":
        return base
    from texclaim import profiles

    es = base is LABELS["es"]
    out = {**base, "_es": es, "profile": profile}
    out["roles"] = {"abstract": "resumen" if es else "summary",
                    "conclusion": "conclusiones" if es else "conclusions"}  # fmt: skip
    out["concl"] = ("Coherencia del resumen y las conclusiones" if es
                    else "Summary and conclusions consistency")  # fmt: skip
    if words := profiles.verdict_words(profile, "es" if es else "en"):
        out["verdicts"] = {k: v for k, v in words.items() if k != "NOT_APPLICABLE"}
        out["labels"] = profiles.human_words(profile, "es" if es else "en")
    return out


PROFILE_NAMES = {
    "en": {"_title": "Document profile", "academic": "academic", "report": "report",
           "compliance": "compliance", "contract": "contract", "news": "news",
           "statistics": "statistics"},
    "es": {"_title": "Perfil del documento", "academic": "académico", "report": "informe",
           "compliance": "cumplimiento", "contract": "contrato", "news": "noticia",
           "statistics": "estadística"},
}  # fmt: skip


def _is_es(L: dict) -> bool:
    return L.get("_es", L is LABELS["es"])


def _when(iso: str | None) -> str:
    return (iso.replace("T", " ")[:16] + " UTC") if iso else "-"


def table_lookup_lines(tl: dict | None, L: dict) -> list[str]:
    """The figures looked up in tables: each one's cells (file, sheet, cell) and the result."""
    if not tl or not tl.get("figures"):
        return []
    out = ["", f"**{L.get('table_lookup', 'Table lookup')}:**"]
    for fig in tl["figures"]:
        cells = [c for c in fig.get("cells") or [] if c.get("cell")]
        if not cells:
            continue
        kind = L.get("tl_kind", {}).get(fig.get("measure"), fig.get("measure") or "")
        mark = {"ok": L.get("tl_ok", "matches"), "wrong": L.get("tl_wrong", "does not match")}
        where = "; ".join(
            f"`{esc(c['cell'])}` = {esc(c.get('value') or '')}"
            + (f" ({esc(c['doc']['ref'])})" if (c.get("doc") or {}).get("ref") else "")
            for c in cells
        )
        res = mark.get(fig.get("status"), L.get("tl_open", "not decided in code"))
        out.append(f"- {esc(fig.get('text') or fig.get('value') or '')} ({kind}): {where} → {res}")
    return out if len(out) > 2 else []


def doc_where(q: dict, L: dict) -> str:
    """A folder quote's provenance: document, page / slide / sheet cell / timestamp, date, file
    SHA-256, index time."""
    d = q["doc"]
    parts = [f"`{esc(d.get('ref') or d.get('path'))}`"]
    lab = q.get("page_label")
    if q.get("timestamp"):
        parts.append(q["timestamp"])
    elif q.get("cell"):
        parts.append(esc(q["cell"]))
    elif lab and str(lab).startswith("slide"):
        parts.append(f"{L.get('slide', 'slide')} {str(lab).split()[-1]}")
    else:
        parts.append(f"p. {lab or q.get('page')}")
    if d.get("date"):
        parts.append(f"{L.get('dated', 'dated')} {d['date']}")
    if d.get("file_sha256"):
        parts.append(f"sha256 {d['file_sha256'][:12]}")
    if d.get("indexed_at"):
        parts.append(f"{L.get('indexed', 'indexed')} {d['indexed_at'][:10]}")
    return " · ".join(parts)


def _quote(q: dict, key: str, version: str | None, L: dict) -> str:
    text = esc(q["text"].replace("\n", " "))
    if q.get("doc"):  # a folder document (phase 27)
        return f'**{L["evidence"]}:** "{text}"  \n{doc_where(q, L)}'
    if key == L["manuscript"]:  # internal evidence: pages are the manuscript's sections
        where = f"{key}" + (f" · {q['page_label']}" if q.get("page_label") else "")
        return f'**{L["evidence"]}:** "{text}"  \n{where}'
    where = f"{key} · {L['page']} {q['page']}"
    if q.get("page_label") and str(q["page_label"]) != str(q["page"]):
        where += f" ({L['printed']} {q['page_label']})"
    if q.get("section"):
        where += f" · {esc(q['section'])}"
    where += f" · {L['match']} {q['score']:g}"
    if version:
        es = _is_es(L)
        where += f" · {VERSIONS.get(version, (version, version))[1 if es else 0]}"
    if q.get("link"):
        where += f" · [{L['open']}]({q['link']})"
    return f'**{L["evidence"]}:** "{text}"  \n{where}'


def _human_text(h: dict, L: dict) -> str:
    out = L["labels"].get(h.get("label") or "", h.get("label") or h["verdict"])
    if h.get("scope") == "source" and h.get("source"):
        out += f" ({show_key(h['source'])})"
    if h.get("note"):
        out += f" — {esc(h['note'])}"
    ev = h.get("evidence") or {}
    if ev.get("doc"):
        out += " · " + esc(ev["doc"]) + (f" p. {esc(ev['page'])}" if ev.get("page") else "")
    if h.get("by"):
        out += f" · {L['by']} {esc(h['by'])}"
    return out


def chain_line(f: dict, rep: dict, L: dict) -> str:
    """'L90 ← L88 ← L52 (False, set by you)' in the report's language."""
    claims = {c["key"]: c for c in rep.get("claims", [])}
    out = []
    for path in f.get("chain") or []:
        names = [(claims[k].get("label") or k) if k in claims else k for k in path]
        end = claims.get(path[-1]) or {}
        tail = ""
        if end.get("effective_verdict"):
            v = L["verdicts"].get(end["effective_verdict"], end["effective_verdict"])
            h = end.get("human")
            if h and h.get("label"):
                v = L["labels"].get(h["label"], v)
            who = L["you"] if end.get("verdict_source") == "human" else L["own_check"]
            tail = f" ({v}, {who})"
        out.append(" ← ".join(names) + tail)
    return "; ".join(out)


def _cascade_finding(f: dict, rep: dict, L: dict) -> str:
    v = L["verdicts"].get(f["verdict"] or "", f["verdict"] or "-")
    code = L["codes"].get(f["code"], f["code"])
    out = [f"### {f['id']} · {v} · {code} · {f['file']}:{f['line']}", "",
           f"> {esc(f['claim_latex'])}"]  # fmt: skip
    why = chain_line(f, rep, L)
    if not why and f.get("about"):
        claims = {c["key"]: c for c in rep.get("claims", [])}
        why = ", ".join((claims[k].get("label") or k) if k in claims else k for k in f["about"])
    if why:
        out += ["", f"**{L['chain']}:** {esc(why)}"]
    if f.get("recheck"):
        out += ["", f"*{L['offered']}*"]
    return "\n".join(out) + "\n"


def _contradiction(f: dict, L: dict) -> str:
    o = f["other"]
    return (
        f"### {f['id']} · {L['contradiction']} · {f['file']}:{f['line']} ↔ "
        f"{o['file']}:{o['line']}\n\n> {esc(f['claim_latex'] or f['claim_text'])}\n\n"
        f"> {esc(o['claim_latex'] or o['claim_text'])}\n\n**{L['note']}:** {esc(f['detail'])}\n"
    )


def _by_document(fs: list[dict], rep: dict, L: dict, render) -> list[str]:
    """Findings, grouped under their document in a multi-document report."""
    if not fs:
        return [L["none"] + "\n"]
    if not rep.get("documents"):
        return [render(f, L) for f in fs]
    order = {d["document"]: i for i, d in enumerate(rep["documents"]["documents"])}
    out: list[str] = []
    current = None
    for f in sorted(fs, key=lambda f: order.get(f.get("document") or "", 1 << 20)):
        d = f.get("document") or ""
        if d != current:
            out.append(f"**{esc(d) or '-'}**\n")
            current = d
        out.append(render(f, L))
    return out


def _documents_table(rep: dict, L: dict) -> list[str]:
    ds = rep.get("documents")
    if not ds:
        return []
    out = ["", f"## {L['md_documents']}", "", L["md_documents_intro"], "", L["md_doc_cols"],
           "| --- | --- | --- | --- | --- |"]  # fmt: skip
    for d in ds["documents"]:
        out.append(f"| {esc(d['document'])} | {d['statements']} | {d['checks']} | "
                   f"{d['findings']} | {d['contradictions']} |")  # fmt: skip
    return out


def _finding(f: dict, L: dict) -> str:
    if f["kind"] == "contradiction":
        return _contradiction(f, L)
    if f["kind"] == "claim":
        return (
            f"### {f['id']} · {L['claim']} · {f['file']}:{f['line']}\n\n"
            f"> {esc(f['claim_latex'])}\n\n**{L['note']}:** {f['detail']}\n"
        )
    if f["kind"] == "human":
        own = L["verdicts"].get(f["own_verdict"] or "", L["unchecked"])
        return (
            f"### {f['id']} · {L['human_title']}: {_human_text(f['human'], L)} · "
            f"{f['file']}:{f['line']}\n\n> {esc(f['claim_latex'])}\n\n"
            f"**{L['note']}:** {L['checks']}: {own}\n"
        )
    shown = f.get("effective_verdict") or f["verdict"]
    title = L["verdicts"].get(shown, shown)
    if f.get("verdict_source") == "human":
        model = L["verdicts"].get(f["verdict"], f["verdict"])
        title += f" · {L['yours']} ({L['model_said']}: {model})"
    elif f["needs_review"]:
        title += f" · {L['needs_review']}"
    if f.get("claim_origin") == "internal":
        title += " · " + (L["roles"].get(f["role"], f["role"]) if f["role"] else L["uncited"])
    fig = f.get("figure")
    if fig:
        title += f" · {fig_name(fig, L)}"
    out = [f"### {f['id']} · {title} · {f['file']}:{f['line']}", "", f"> {esc(f['claim_latex'])}"]
    if fig and fig.get("image"):
        out += ["", f"![{fig_name(fig, L)}]({fig['image']})"]
    if f.get("human_verdict"):
        out += ["", f"**{L['human_title']}:** {_human_text(f['human_verdict'], L)}"]
    for label, k in (
        (L["what_is_wrong"], "what_is_wrong"),
        (L["what_source_says"], "what_source_says"),
    ):
        if f[k]:
            out += ["", f"**{label}:** {esc(f[k])}"]
    if f["analysis"] and not (f["what_is_wrong"] or f["what_source_says"]):
        out += ["", f"**{L['analysis']}:** {esc(f['analysis'])}"]
    for q in f["quotes"]:
        key = L["manuscript"] if f["bib_key"] == "@self" else show_key(f["bib_key"])
        if (f.get("attribution") or {}).get("label") and f["bib_key"].startswith("@att-"):
            key = esc(f["attribution"]["label"])
        if fig:  # a quote from the figure's data: no pages or versions
            text = esc(q["text"].replace("\n", " "))
            out += ["", f'**{L["evidence"]}:** "{text}"  \n{fig_name(fig, L)}']
            continue
        out += ["", _quote(q, key, None if f["bib_key"] == "@self" else f["source_version"], L)]
    other = f.get("other_location")
    if other and other.get("line"):  # another document of the project (phase 30)
        out += ["", f"**{L['other_doc']}:** `{other['file']}:{other['line']}`"]
    out += table_lookup_lines(f.get("table_lookup"), L)
    from texclaim.reporting.quotes_md import finding_lines

    out += finding_lines(f, _is_es(L))
    if f["suggested_fix"]:
        out += ["", f"**{L['fix']}:** {esc(f['suggested_fix'])}"]
    rv = f.get("review")
    if rv:
        st = L["review_status"].get(rv["status"], rv["status"])
        note = f" — {esc(rv['note'])}" if rv.get("note") else ""
        out += ["", f"**{L['review']}:** {st}{note}"]
    scope = L["scopes"].get(f["evidence_scope"], f["evidence_scope"])
    conf = L["conf"].get(f["confidence"] or "", f["confidence"] or "-")
    if f.get("evidence_changed"):
        ch = f["evidence_changed"]
        said = L.get("changed", "evidence changed: {why}").format(why=esc(ch["why"]))
        out += ["", f"**{said}** (`{esc(ch['ref'])}`)"]
    model = f["model"] or L.get("no_model", "-")
    out += ["", f"*{L['confidence']}: {conf} · {L['scope']}: {scope} · {L['model']}: {model}*"]
    return "\n".join(out) + "\n"


def _folder_summary(rep: dict, L: dict) -> list[str]:
    c = rep.get("corpus")
    if not c:
        return []
    out = []
    for f in c.get("folders", []):
        if not f.get("indexed"):
            out.append(f"- {L['folders']}: {esc(f['path'])}: " + esc(f.get("error") or "-"))
            continue
        out.append("- " + L["folders"] + ": " + L["folder_line"].format(
            path=esc(f["path"]), privacy=L["privacy"].get(f.get("privacy"), f.get("privacy")),
            docs=f.get("documents", 0), index=esc(f.get("index", ""))))  # fmt: skip
    cov = c.get("coverage") or {}
    if cov.get("unreadable_documents"):
        out.append(
            "- **"
            + L["coverage_warning"].format(bad=cov["unreadable_documents"], total=cov["documents"])
            + "**"
        )
    return out


def _folder_sections(rep: dict, L: dict) -> list[str]:
    c = rep.get("corpus")
    if not c:
        return []
    out = ["", f"## {L['consulted']}", "", L["consulted_intro"], ""]
    if c.get("documents"):
        out += [L["consulted_cols"], "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for d in c["documents"]:
            used = L["yes"]
            if d.get("superseded_by"):
                used = L["superseded"].format(ref=esc(d["superseded_by"]))
            elif d.get("exclude"):
                used = L["excluded"]
            out.append(f"| `{esc(d['ref'])}` | {d.get('date') or ''} | {used} | {d['checks']} | "
                       f"{d['supports']} | {d['partial']} | {d['contradicts']} | "
                       f"{d['not_found']} |")  # fmt: skip
    else:
        out.append(L["nothing"])
    out += ["", f"## {L['unreadable']}", ""]
    if c.get("unreadable"):
        for x in c["unreadable"]:
            why = L["status_words"].get(x["status"], x["status"])
            detail = (
                f" ({esc(x['reason'])})"
                if x.get("reason") and x["status"] in ("error", "empty", "unsupported")
                else ""
            )
            out.append(f"- `{esc(x['ref'])}`: {why}{detail}")
    else:
        out.append(L["unreadable_none"])
    if c.get("ties"):
        out += ["", f"## {L['ties']}", "", L["ties_intro"], ""]
        for t in c["ties"]:
            cands = ", ".join(f"`{esc(x)}`" for x in t["candidates"])
            out.append(f"- `{esc(t['key'])}`: {cands}")
    return out


def fig_name(fig: dict, L: dict) -> str:
    return f"{L['figure']} {fig['number']}".strip() if fig.get("number") else L["figure"]


def _figure_section(rep: dict, found: list[dict], L: dict) -> list[str]:
    figs = [x for x in rep.get("figures") or [] if x.get("used")]
    if not figs and not found:
        return []
    ok = sum(1 for x in figs if x["status"] == "FULL_TEXT")
    out = [f"## {L['figures']}", "", L["fig_intro"], "",
           L["fig_list"].format(n=len(figs), ok=ok, bad=len(figs) - ok), ""]  # fmt: skip
    for x in figs:
        st = L["fig_status"].get(x["status"], x["status"])
        why = f": {esc(x['reason'])}" if x.get("reason") else ""
        cap = f" — {esc(x['caption'][:120])}" if x.get("caption") else ""
        out.append(f"- **{fig_name(x, L)}** `{x['file']}:{x['line']}` ({st}{why}){cap}")
    out.append("")
    out += [_finding(f, L) for f in found] or [L["none"] + "\n"]
    return out


def _human_sections(rep: dict, L: dict) -> list[str]:
    """Every verdict a person set, and verdicts whose text was rewritten (only when there are)."""
    lines: list[str] = []
    mine = [c for c in rep.get("claims", []) if c.get("human") or c.get("source_verdicts")]
    if mine:
        lines += [f"## {L['your_verdicts']}", ""]
        for c in mine:
            for h in ([c["human"]] if c.get("human") else []) + list(c["source_verdicts"].values()):
                lines.append(
                    f"- `{c['key']}` `{c['file']}:{c['line']}` {_human_text(h, L)}: "
                    f"{esc(c['text'][:160])}"
                )
        lines.append("")
    moved = rep.get("reanchor") or []
    if moved:
        lines += [f"## {L['reanchor']}", ""]
        for p in moved:
            st = L["reanchor_status"].get(p["status"], p["status"])
            label = L["labels"].get(p.get("label") or "", p.get("label") or "")
            new = f" → `{p['candidate']}`: {esc(p['new_text'][:160])}" if p["candidate"] else ""
            lines.append(f"- `{p['target']}` {label} ({st}): {esc(p['old_text'][:160])}{new}")
        lines.append("")
    return lines


def _dependency_section(rep: dict, L: dict) -> list[str]:
    """Links per dependent claim (only when there are links)."""
    links = [x for x in rep.get("links") or [] if x["status"] != "rejected"]
    removed = [c for c in rep.get("claims", []) if "premise_removed" in (c.get("link_notes") or [])]
    if not links and not removed:
        return []
    n = {st: sum(1 for x in rep.get("links") or [] if x["status"] == st)
         for st in ("active", "suggested", "rejected")}  # fmt: skip
    lines = [
        f"## {L['deps']}",
        "",
        L["deps_intro"].format(a=n["active"], s=n["suggested"], r=n["rejected"]),
        "",
    ]
    by_dep: dict[str, list[dict]] = {}
    for x in links:
        by_dep.setdefault(x["dependent"], []).append(x)
    for key, items in by_dep.items():
        d = items[0]["dependent_at"]
        lines.append(f"- `{d.get('file')}:{d.get('line')}` `{key}`: {esc(d.get('text', '')[:140])}")
        for x in items:
            p = x["premise_at"]
            method = "human" if x["origin"] == "human" else x["method"]
            parts = [L["kinds"].get(x["kind"], x["kind"]),
                     L["link_status"].get(x["status"], x["status"]),
                     L["methods"].get(method, method)]  # fmt: skip
            ch = x.get("checks") or {}
            if ch.get("outcome") == "verified" and ch.get("tiebreak"):
                parts.append(L["link_checks"]["tiebreak"])
            elif ch.get("outcome") in L["link_checks"]:
                parts.append(L["link_checks"][ch["outcome"]].format(n=len(ch.get("items") or [])))
            if ch.get("outcome") == "verified" and ch.get("overstates_premise"):
                parts.append(L["overstates"])
            lines.append(f"  - {L['relies_on']} `{p.get('file')}:{p.get('line')}` "
                         f"({' · '.join(parts)}): {esc(p.get('text', '')[:140])}")  # fmt: skip
    for c in removed:
        lines.append(f"- `{c['file']}:{c['line']}` `{c['key']}`: {L['premise_removed']}")
    by_checks = [x for x in rep.get("links") or []
                 if x["status"] == "rejected" and x["origin"] != "human"]  # fmt: skip
    if by_checks:
        lines += ["", L["rejected_by_checks"].format(n=len(by_checks))]
        for x in by_checks:
            d, p = x["dependent_at"], x["premise_at"]
            lines.append(f"- `{d.get('file')}:{d.get('line')}` {L['relies_on']} "
                         f"`{p.get('file')}:{p.get('line')}`?")  # fmt: skip
    lines.append("")
    return lines


def render_markdown(rep: dict, lang: str | None = None) -> str:
    run, c = rep["run"], rep["run"]["counts"]
    L = labels(lang or run.get("report_language"), rep.get("profile"))
    es = _is_es(L)
    cov = run["source_coverage"]
    lines = [
        f"# {L['title']}",
        "",
        f"- texclaim {run['tool_version']} · prompt {run['prompt_version']} · "
        f"{L['models']}: {', '.join(run['models']) or '-'} · {L['run']} {run['run_id']} "
        f"({_status(run['status'], es)})",
        f"- {L['time']}: {_when(run['started_at'])} {L['to']} {_when(run['finished_at'])}",
        f"- {L['cost']}: LLM ${run['llm_cost_usd']:.4f} ({run['llm_calls']} {L['calls']}) · "
        f"OpenAlex ${run['openalex_cost_usd']:.2f}",
        f"- {L['claims']}: {c['claims']} · {L['units']}: {c['units']} · {L['verified']}: "
        f"{c['verified_this_run']} · {L['reused']}: {c['reused']}",
        f"- {L['sources']}: {cov['full_text']} {L['full']} · {cov['abstract_only']} "
        f"{L['abstract_only']} · {cov['none']} {L['nosrc']}",
    ]
    if L.get("profile"):
        names = PROFILE_NAMES["es" if es else "en"]
        lines.append(f"- {names['_title']}: {names.get(L['profile'], L['profile'])}")
    lines += _folder_summary(rep, L)
    if rep.get("documents"):
        ds = rep["documents"]
        lines.append(
            "- "
            + L["md_summary"].format(
                n=len(ds["documents"]), c=ds["contradictions"], l=ds["cross_document_links"]
            )
        )
    lines += [f"- {L['note']}: {esc(_note(n, es))}" for n in run["notes"]]
    ch = rep.get("changes")
    if ch:
        lines.append(
            f"- {L['since']}: {len(ch['resolved'])} {L['resolved']} · {len(ch['new'])} {L['new']}"
            f" · {len(ch['persisting'])} {L['still_open']}"
        )
    stale = rep.get("stale") or {}
    if stale.get("claims_changed"):
        lines.append(f"- **{L['stale'].format(n=stale['claims_changed'])}**")
    elif stale.get("files_changed"):
        files = ", ".join(esc(f) for f in stale["files_changed"][:5])
        lines.append(f"- **{L['stale_files'].format(files=files)}**")
    shown = [f for f in rep["findings"] if not f["suppressed"]]
    contra = [f for f in shown if f["kind"] == "contradiction"]
    shown = [f for f in shown if f["kind"] != "contradiction"]
    inherited = [f for f in shown if f["kind"] == "cascade"]
    shown = [f for f in shown if f["kind"] != "cascade"]
    on_figures = [f for f in shown if f.get("figure")]
    shown = [f for f in shown if not f.get("figure")]
    against = [f for f in shown if f.get("bib_key") == "@doc"]
    shown = [f for f in shown if f.get("bib_key") != "@doc"]
    on_folders = [f for f in shown if f.get("bib_key") == "@corpus"]
    shown = [f for f in shown if f.get("bib_key") != "@corpus"]
    cited = [f for f in shown if f.get("claim_origin") == "cited" or f["kind"] == "claim"]
    concl = [f for f in shown if f.get("claim_origin") != "cited" and f["kind"] != "claim"
             and f.get("role")]  # fmt: skip
    other = [f for f in shown if f.get("claim_origin") != "cited" and f["kind"] != "claim"
             and not f.get("role")]  # fmt: skip
    lines += _documents_table(rep, L)
    if rep.get("documents"):
        lines += ["", f"## {L['contradictions']}", "", L["contradictions_intro"], ""]
        lines += _by_document(contra, rep, L, _finding)
    ref = rep.get("reference_document")
    if ref:
        lines += ["", f"## {L['against'].format(name=esc(ref['name']))}", ""]
        lines += _by_document(against, rep, L, _finding)
    if rep.get("corpus") or rep.get("documents"):
        title = L["corpus_findings"] if rep.get("corpus") else L["pages_findings"]
        lines += ["", f"## {title}", ""]
        lines += _by_document(on_folders, rep, L, _finding)
    lines += ["", f"## {L['findings']}", ""]
    lines += _by_document(cited, rep, L, _finding)
    if concl or other or any(u.get("claim_origin") == "internal"
                             and u["bib_key"] not in ("@doc", "@corpus")
                             for u in rep["units"]):  # fmt: skip
        lines += [f"## {L['concl']}", ""]
        lines += _by_document(concl, rep, L, _finding)
        lines += [f"## {L['internal']}", ""]
        lines += _by_document(other, rep, L, _finding)

    lines += _figure_section(rep, on_figures, L)
    from texclaim.reporting.quotes_md import section_lines

    lines += section_lines(rep, L, _is_es(L))
    if inherited:
        lines += [f"## {L['cascade']}", "", L["cascade_intro"], ""]
        lines += [_cascade_finding(f, rep, L) for f in inherited]
    lines += _human_sections(rep, L)
    lines += _dependency_section(rep, L)
    lines += [f"## {L['uncheckable']}", ""]
    groups: dict[str, list[dict]] = defaultdict(list)
    for u in rep["units"]:
        if (
            (u.get("effective_verdict") or u["verdict"]) == "UNCHECKABLE"
            and not u["suppressed"]
            # internal statements only when they matter: abstract, conclusions, or a problem
            and (u.get("claim_origin") != "internal" or u.get("role") or u.get("what_is_wrong"))
        ):
            groups[u["reason_code"]].append(u)
    for reason in sorted(groups):
        fix = FIXES.get(reason, "")
        lines.append(f"### {reason} ({len(groups[reason])})")
        for u in groups[reason]:
            hint = fix.format(key=u["bib_key"], pdf_dir=rep["pdf_dir"])
            if (
                u.get("figure")
                and u.get("analysis")
                and reason in ("FIGURE_NOT_RENDERED", "NO_VISION_MODEL")
            ):
                hint = f"{esc(u['analysis'])}; {hint}"
            lines.append(
                f"- `{u['file']}:{u['line']}` `{show_key(u['bib_key'])}`"
                + (f": {hint}" if hint else "")
            )
        lines.append("")
    if not groups:
        lines += [L["nothing"], ""]

    doc = [i for i in rep["integrity"] if not i["suppressed"] and i.get("group") == "document"]
    if doc:
        lines += [f"## {L['doc_checks']}", ""]
        for i in doc:
            loc = f"`{i['file']}:{i['line']}` " if i["file"] and i["line"] else ""
            sev = SEVERITY_ES.get(i["severity"], i["severity"]) if es else i["severity"]
            lines.append(f"- **{sev}** {i['code']} {loc}{esc(i['detail'])} ({i['id']})")
        lines.append("")
    lines += [f"## {L['integrity']}", ""]
    active = [i for i in rep["integrity"] if not i["suppressed"] and i.get("group") != "document"]
    for i in active:
        loc = (
            f"`{i['file']}:{i['line']}` "
            if i["file"] and i["line"]
            else (f"`{i['file']}` " if i["file"] else "")
        )
        key = f"`{show_key(i['bib_key'])}` " if i["bib_key"] else ""
        sev = SEVERITY_ES.get(i["severity"], i["severity"]) if es else i["severity"]
        detail = INTEGRITY_ES.get(i["code"], esc(i["detail"])) if es else esc(i["detail"])
        if es and i["code"] in KEEP_DETAIL:  # the values themselves are the point
            detail += f" ({esc(i['detail'])})"
        lines.append(f"- **{sev}** {i['code']} {loc}{key}{detail} ({i['id']})")
    if not active:
        lines.append(L["nothing"])
    fixes = rep.get("bib_corrections") or []
    if fixes:
        keys = ", ".join(f"`{show_key(c['bib_key'])}`" for c in fixes)
        lines += ["", L["corrections"].format(n=len(fixes), keys=keys, file=CORRECTIONS_BIB)]
    lines += _folder_sections(rep, L)
    lines += ["", f"## {L['manifest']}", "", L["cols"], "| --- | --- | --- | --- | --- | --- |"]
    for s in rep["sources"]:
        link = f"[{L['open']}]({s['link']})" if s["link"] else ""
        prov = PROVIDERS.get(s["provider"] or "", (s["provider"] or "",) * 2)[1 if es else 0]
        ver = VERSIONS.get(s["version"] or "", (s["version"] or "",) * 2)[1 if es else 0]
        lines.append(
            f"| {esc(show_key(s['bib_key']))} | {s['openalex_id'] or ''} | {prov} | "
            f"{ver} | {_status(s['status'], es)} | {link} |"
        )
    hidden = [f for f in rep["findings"] if f["suppressed"]] + [
        i for i in rep["integrity"] if i["suppressed"]
    ]
    lines += ["", f"## {L['suppressed']}", "", f"{len(hidden)} {L['n_suppressed']}."]
    for h in hidden:
        why = esc(h.get("suppression_reason")) or L["n_suppressed"]
        lines.append(f"- {h['id']}: {why}")
    return "\n".join(lines) + "\n"
