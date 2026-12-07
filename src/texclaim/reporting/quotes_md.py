"""Markdown for quotations and attributions (phase 28): the quotation check of a finding and the
report section listing every attribution and quotation."""

from __future__ import annotations

TEXT = {
    "en": {
        "quote": "Quotation",
        "said_by": "said by",
        "attributed": "attributed to",
        "at": "at",
        "diff": "Word diff (said → quoted)",
        "sentence": "Full sentence",
        "excerpt": "Transcript",
        "section": "Attributions and quotations",
        "intro": "Who the article quotes and the sources it names, matched to the transcripts, "
        "linked documents and folder documents.",
        "atts": "Attributions",
        "quotes": "Quotations",
        "speakers": "Speakers in the transcripts",
        "none": "none",
        "status": {
            "verbatim": "word for word",
            "wrong_speaker": "said by someone else",
            "unmapped": "speaker label not mapped",
            "context": "exact, but out of context?",
            "near": "close, not exact",
            "translated": "translated",
            "none": "not in the transcripts (speaker not in them)",
            "not_in_transcript": "not in the speaker's transcripts",
            "no_speaker": "no speaker named",
            "resolved": "resolved",
            "cited_here": "cited in the sentence",
            "tie": "tie: choose",
            "unresolved": "not resolved",
            "yours": "your choice",
            "none_by_you": "no source (your choice)",
        },
        "map_hint": 'Settle a tie or change a source with `texclaim attribution map "PHRASE" '
        "TARGET`; map a speaker label with `texclaim attribution speaker TRANSCRIPT LABEL NAME`.",
        "unmapped": "not mapped",
        "you": "set by you",
        "cols_a": "| line | attribution | source | status | check |",
        "cols_q": "| line | quotation | speaker | found | where | check |",
        "cols_s": "| transcript | label | person | turns | first |",
    },
    "es": {
        "quote": "Cita",
        "said_by": "dicha por",
        "attributed": "atribuida a",
        "at": "en",
        "diff": "Diferencias (dicho → citado)",
        "sentence": "Frase completa",
        "excerpt": "Transcripción",
        "section": "Atribuciones y citas",
        "intro": "A quién cita el artículo y qué fuentes nombra, comparado con las "
        "transcripciones, los documentos enlazados y los de las carpetas.",
        "atts": "Atribuciones",
        "quotes": "Citas",
        "speakers": "Hablantes de las transcripciones",
        "none": "ninguna",
        "status": {
            "verbatim": "palabra por palabra",
            "wrong_speaker": "lo dijo otra persona",
            "unmapped": "etiqueta sin nombre",
            "context": "exacta, ¿fuera de contexto?",
            "near": "parecida, no exacta",
            "translated": "traducida",
            "none": "no está en las transcripciones (el hablante no aparece)",
            "not_in_transcript": "no está en las transcripciones del hablante",
            "no_speaker": "sin hablante",
            "resolved": "resuelta",
            "cited_here": "citada en la oración",
            "tie": "empate: elija",
            "unresolved": "sin resolver",
            "yours": "elegida por usted",
            "none_by_you": "sin fuente (elegido por usted)",
        },
        "map_hint": "Resuelva un empate o cambie una fuente con `texclaim attribution map "
        '"FRASE" DESTINO`; asigne una etiqueta de hablante con `texclaim attribution speaker '
        "TRANSCRIPCIÓN ETIQUETA NOMBRE`.",
        "unmapped": "sin asignar",
        "you": "asignado por usted",
        "cols_a": "| línea | atribución | fuente | estado | comprobación |",
        "cols_q": "| línea | cita | hablante | encontrada | dónde | comprobación |",
        "cols_s": "| transcripción | etiqueta | persona | turnos | primero |",
    },
}


def _t(es: bool) -> dict:
    return TEXT["es" if es else "en"]


def _cell(s) -> str:
    from texclaim.reporting.markdown import esc

    return esc(str(s or "")).replace("|", "\\|").replace("\n", " ")


def finding_lines(f: dict, es: bool) -> list[str]:
    """A quotation finding: the quote, who said it where, the diff or full sentence, and the
    transcript excerpt with timestamps."""
    from texclaim.reporting.markdown import esc

    T = _t(es)
    out: list[str] = []
    for q in f.get("quote_check") or []:
        st = T["status"].get(q.get("status"), q.get("status"))
        head = f"**{T['quote']}:** “{esc(q.get('quote'))}” — {T['attributed']} " \
               f"{esc(q.get('speaker') or '?')} · {st}"  # fmt: skip
        if q.get("name"):
            who = q.get("person") or q.get("label")
            head += f" · `{esc(q['name'])}` {T['at']} {q.get('timestamp') or '?'}"
            if who:
                head += f" ({T['said_by']} {esc(who)})"
        out += ["", head]
        if q.get("diff_text"):
            out += ["", f"**{T['diff']}:** {esc(q['diff_text'])}"]
        if q.get("context"):
            out += ["", f"**{T['sentence']}:** “{esc(q['context'])}”"]
        ex = q.get("excerpt") or [
            {"timestamp": c.get("timestamp"), "label": c.get("label"), "text": c.get("text"),
             "match": False} for c in q.get("candidates") or []
        ]  # fmt: skip
        if ex:
            out += ["", f"**{T['excerpt']}:**", ""]
            for x in ex:
                mark = "**" if x.get("match") else ""
                out.append(f"> [{x.get('timestamp') or '--:--:--'}] {esc(x.get('label') or '')}: "
                           f"{mark}{esc(x.get('text'))}{mark}  ")  # fmt: skip
    att = f.get("attribution")
    if att and att.get("phrase"):
        label = "Atribución" if es else "Attribution"
        out += ["", f"**{label}:** “{esc(att['phrase'])}” → {esc(att.get('label') or '')}"]
    return out


def section_lines(rep: dict, L: dict, es: bool) -> list[str]:
    sec = rep.get("attributions")
    if not sec:
        return []
    T = _t(es)
    verdicts = L.get("verdicts", {})
    out = ["", f"## {T['section']}", "", T["intro"], ""]
    items = sec.get("items") or []
    out += [f"### {T['atts']}", ""]
    if items:
        out += [T["cols_a"], "|---|---|---|---|---|"]
        for a in items:
            src = a.get("label") or ""
            if a.get("status") == "tie":
                src = " / ".join(c.get("label") or c.get("target") for c in a.get("candidates")
                                 or [])[:200]  # fmt: skip
            check = verdicts.get(a.get("verdict") or "", a.get("verdict") or "")
            if a.get("reason_code") and a.get("reason_code") != "NONE":
                check += f" ({a['reason_code']})"
            out.append(
                f"| {a['line']} | {_cell(a.get('phrase'))} | {_cell(src)} | "
                f"{T['status'].get(a.get('status'), a.get('status'))} | {_cell(check)} |"
            )
    else:
        out.append(T["none"])
    quotes = sec.get("quotes") or []
    out += ["", f"### {T['quotes']}", ""]
    if quotes:
        out += [T["cols_q"], "|---|---|---|---|---|---|"]
        for q in quotes:
            where = ""
            if q.get("name"):
                where = f"{q['name']} {q.get('timestamp') or ''}".strip()
                who = q.get("person") or q.get("label")
                if who:
                    where += f" ({who})"
            check = verdicts.get(q.get("verdict") or "", q.get("verdict") or "")
            if q.get("reason_code") and q.get("reason_code") != "NONE":
                check += f" ({q['reason_code']})"
            out.append(f"| {q['line']} | “{_cell((q.get('quote') or '')[:120])}” | "
                       f"{_cell(q.get('speaker'))} | "
                       f"{T['status'].get(q.get('status'), q.get('status'))} | {_cell(where)} | "
                       f"{_cell(check)} |")  # fmt: skip
    else:
        out.append(T["none"])
    speakers = sec.get("speakers") or []
    if speakers:
        out += ["", f"### {T['speakers']}", "", T["cols_s"], "|---|---|---|---|---|"]
        for s in speakers:
            person = s.get("person") or f"*{T['unmapped']}*"
            if s.get("set_by_you"):
                person += f" ({T['you']})"
            out.append(
                f"| {_cell(s.get('name'))} | {_cell(s.get('label'))} | {person} | "
                f"{s.get('turns')} | {s.get('first') or ''} |"
            )
    out += ["", T["map_hint"], ""]
    return out
