"""Structured tables (phase 27b): readers, numbers, labels, lookups, and the check pipeline."""

import asyncio
import io
import json
import shutil
import sqlite3
import zipfile
from pathlib import Path

import pytest

from texclaim.check import CheckOptions, run_check
from texclaim.config import load_settings
from texclaim.reporting.write import write_reports
from texclaim.tables import labels, lookup, numbers
from texclaim.tables import manuscript as mt
from texclaim.tables.extract import Extraction, heuristic, parse
from texclaim.tables.lookup import FigureSpec, Spec
from texclaim.tables.read import latex_grid, read_tables
from texclaim.verifier.fake import FakeVerifier

EXAMPLE = Path(__file__).parent.parent / "examples" / "statistics_es"

INE_CSV = (
    "Tasa de paro por comunidad autónoma, sexo y periodo\n"
    "Comunidades y Ciudades Autónomas;Sexo;Periodo;Total\n"
    "Total Nacional;Ambos sexos;2024T4;10,61\n"
    "Total Nacional;Ambos sexos;2023T4;11,76\n"
    "01 Andalucía;Ambos sexos;2024T4;15,75\n"
    "01 Andalucía;Ambos sexos;2023T4;17,60\n"
    "01 Andalucía;Mujeres;2024T4;18,90\n"
    "01 Andalucía;Hombres;2024T4;13,10\n"
    "13 Madrid, Comunidad de;Ambos sexos;2024T4;8,94\n"
    "13 Madrid, Comunidad de;Ambos sexos;2023T4;9,60\n"
)


@pytest.fixture
def ine():
    return read_tables(INE_CSV.encode(), "paro.csv", ".csv")


def fig(**kw) -> Extraction:
    return Extraction(figures=[FigureSpec(indicator="tasa de paro", **kw)])


# ---- numbers ----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "decimal", "lang", "value", "decimals"),
    [
        ("11,2", None, "es", 11.2, 1),
        ("11.2", None, "en", 11.2, 1),
        ("1.234.567", None, "es", 1234567, 0),
        ("1,234,567", None, "en", 1234567, 0),
        ("1.234,5", None, "es", 1234.5, 1),
        ("15,75 %", ",", "es", 15.75, 2),
        ("(12,5)", ",", "es", -12.5, 1),
        ("−3,1", ",", "es", -3.1, 1),
        ("2.500 €", None, "es", 2500, 0),
    ],
)
def test_parse_numbers(text, decimal, lang, value, decimals):
    n = numbers.parse(text, decimal, lang)
    assert n is not None and n.value == pytest.approx(value) and n.decimals == decimals


def test_number_markers_and_scale():
    assert numbers.parse("..") is None and numbers.parse("") is None
    assert numbers.parse("12,5%", ",").percent
    assert numbers.votes(["10,61", "11,76", "1.234,5"]) == ","
    assert numbers.table_scale("Ocupados. Miles de personas") == 1000
    assert numbers.fmt(1234.5, "es", 1) == "1234,5" and numbers.fmt(1234567, "es", 0) == "1.234.567"
    assert numbers.fmt(1234.5, "en", 1) == "1,234.5"


# ---- labels -------------------------------------------------------------------------------------
def test_labels_normalise_regions_and_periods():
    assert labels.match("Comunidad de Madrid", "13 Madrid, Comunidad de") >= 0.9
    assert labels.match("España", "Total Nacional") == 1.0
    assert labels.match("Andalucia", "01 Andalucía") >= 0.9
    assert labels.canon("tasa de desempleo") == labels.canon("tasa de paro")
    assert labels.period("2024T4") == "2024Q4" == labels.period("4T 2024")
    assert labels.period("2024M03") == "2024M03" and labels.period("2024") == "2024"
    assert labels.find_period("en el cuarto trimestre de 2024") == "2024Q4"
    assert labels.shift("2024Q4") == "2023Q4"


# ---- readers ------------------------------------------------------------------------------------
def test_csv_reader_sniffs_semicolons_and_decimal_comma(ine):
    (t,) = ine
    assert t.decimal == "," and "Tasa de paro" in t.context()
    recs = t.records()
    and_24 = next(r for r in recs if "Andalucía" in r.describe() and "2024T4" in r.describe()
                  and "Ambos" in r.describe())  # fmt: skip
    assert and_24.num.value == 15.75 and and_24.ref == "paro!D5"


def _xlsx(rows: list[list]) -> bytes:
    def cell(ref, v):
        if isinstance(v, (int, float)):
            return f'<c r="{ref}"><v>{v}</v></c>'
        return f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>'

    body = "".join(
        f'<row r="{i}">' + "".join(cell(f"{'ABCD'[j]}{i}", v) for j, v in enumerate(r)) + "</row>"
        for i, r in enumerate(rows, start=1)
    )
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="{rel}"><sheets><sheet name="Datos" '
                   'sheetId="1" r:id="rId1"/></sheets></workbook>')  # fmt: skip
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.'
                   'openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" '
                   f'Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>'
                   "</Relationships>")  # fmt: skip
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{body}</sheetData>"
                   "</worksheet>")  # fmt: skip
    return buf.getvalue()


def test_xlsx_reader_wide_layout_and_provenance():
    data = _xlsx([["Ocupados. Miles de personas"], [], ["Comunidad", "2023T4", "2024T4"],
                  ["Andalucía", 3318.0, 3401.2], ["Cataluña", 3651.4, 3720.5]])  # fmt: skip
    (t,) = read_tables(data, "ocupados.xlsx", ".xlsx")
    assert t.sheet == "Datos" and t.scale() == 1000
    rec = next(r for r in t.records() if "Cataluña" in r.describe() and "2024T4" in r.describe())
    assert rec.ref == "Datos!C5" and rec.num.value == 3720.5


def test_ods_reader():
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"')  # fmt: skip

    def c(v):
        if isinstance(v, float):
            return (f'<table:table-cell office:value-type="float" office:value="{v}">'
                    f"<text:p>{v}</text:p></table:table-cell>")  # fmt: skip
        return f"<table:table-cell><text:p>{v}</text:p></table:table-cell>"

    rows = [["Región", "2024"], ["Canarias", 14.13], ["Cataluña", 8.02]]
    body = "".join("<table:table-row>" + "".join(map(c, r)) + "</table:table-row>" for r in rows)
    xml = (f"<office:document-content {ns}><office:body><office:spreadsheet>"
           f'<table:table table:name="Hoja1">{body}</table:table>'
           "</office:spreadsheet></office:body></office:document-content>")  # fmt: skip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("content.xml", xml)
    (t,) = read_tables(buf.getvalue(), "paro.ods", ".ods")
    rec = next(r for r in t.records() if "Canarias" in r.describe())
    assert rec.ref == "Hoja1!B2" and rec.num.value == 14.13


def test_px_reader():
    data = (EXAMPLE / "datos" / "poblacion_ccaa.px").read_bytes()
    (t,) = read_tables(data, "poblacion_ccaa.px", ".px")
    assert "Población residente" in t.title
    rec = next(r for r in t.records() if "Cataluña" in r.describe() and "2024" in r.describe())
    assert rec.num.value == 8012231 and rec.ref.startswith("poblacion_ccaa!")


def test_latex_grid_and_manuscript_inventory():
    body = r"""\toprule
Comunidad & 2023T4 & 2024T4 \\
\midrule
Andalucía & 17,60 & 15,75 \\
\multicolumn{1}{l}{España} & 11,76 & 10,61 \\
\bottomrule"""
    want = [
        ["Comunidad", "2023T4", "2024T4"],
        ["Andalucía", "17,60", "15,75"],
        ["España", "11,76", "10,61"],
    ]
    assert latex_grid(body) == want

    class F:
        kind, path = "tex", "main.tex"
        text = ("Como muestra la Tabla~\\ref{tab:paro}, el paro de Andalucía fue del 15,75 \\%.\n"
                "\\begin{table}\\caption{Tasa de paro}\\label{tab:paro}\n"
                f"\\begin{{tabular}}{{lrr}}\n{body}\n\\end{{tabular}}\\end{{table}}\n")  # fmt: skip

    class P:
        files = [F()]

    (tab,) = mt.inventory(P(), latex=True)
    assert tab.number == "1" and tab.label == "tab:paro" and tab.key == "@tab:1"
    assert tab.table().records()[0].ref.startswith("Table1!")


# ---- lookup -------------------------------------------------------------------------------------
def test_level_supported_within_rounding(ine):
    for v in ("15,75", "15,8"):
        out = lookup.check(fig(geography="Andalucía", period="2024T4", value=v, unit="%"), ine)
        assert out.verdict == "SUPPORTED", v
        assert out.figures[0].cells[0].ref == "paro!D5"


def test_misread_value_contradicted(ine):
    out = lookup.check(fig(geography="Andalucía", period="2024T4", value="16,75", unit="%"), ine)
    assert out.status == "resolved" and out.verdict == "CONTRADICTED"


def test_wrong_period_contradicted(ine):
    out = lookup.check(fig(geography="Andalucía", period="2023T4", value="15,75", unit="%"), ine)
    assert out.verdict == "CONTRADICTED" and out.figures[0].cells[0].ref == "paro!D6"


def test_year_on_year_change_in_points(ine):
    ok = fig(geography="Andalucía", period="2024T4", value="1,85", unit="pp", measure="change",
             direction="down", base=Spec(period="2023T4"))  # fmt: skip
    assert lookup.check(ok, ine).verdict == "SUPPORTED"
    up = ok.model_copy(deep=True)
    up.figures[0].direction = "up"
    res = lookup.check(up, ine)
    assert res.verdict == "CONTRADICTED" and res.figures[0].why == "direction"


def test_percent_vs_percentage_points(ine):
    ex = fig(geography="Andalucía", period="2024T4", value="1,85", unit="%", measure="change",
             direction="down", base=Spec(period="2023T4"))  # fmt: skip
    out = lookup.check(ex, ine, "es")
    f = out.figures[0]
    assert out.verdict == "CONTRADICTED" and f.why == "percent_vs_pp"
    assert f.computed == pytest.approx(-10.51, abs=0.01)


def test_difference_between_regions_and_groups(ine):
    gap = fig(geography="Comunidad de Madrid", period="2024T4", value="1,67", unit="pp",
              measure="change", direction="down", base=Spec(geography="España"))  # fmt: skip
    assert lookup.check(gap, ine).verdict == "SUPPORTED"
    sex = fig(geography="Andalucía", period="2024T4", breakdown=["mujeres"], value="5,8",
              unit="pp", measure="change", base=Spec(breakdown=["hombres"]))  # fmt: skip
    assert lookup.check(sex, ine).verdict == "SUPPORTED"


def test_ambiguous_and_missing(ine):
    amb = lookup.check(fig(geography="Andalucía", value="20,1", unit="%"), ine)
    assert amb.status == "ambiguous" and amb.candidates
    none = lookup.check(fig(geography="Galicia", period="2024T4", value="9,1", unit="%"), ine)
    assert none.status == "none"


def test_bounds_and_scale():
    data = (EXAMPLE / "datos" / "poblacion_ccaa.px").read_bytes()
    tabs = read_tables(data, "poblacion_ccaa.px", ".px")
    spec = FigureSpec(
        indicator="población",
        geography="Cataluña",
        period="2023",
        value="8",
        scale="millones",
        qualifier="more_than",
    )
    ex = Extraction(figures=[spec])
    assert lookup.check(ex, tabs).verdict == "CONTRADICTED"
    ex.figures[0].period = "2024"
    assert lookup.check(ex, tabs).verdict == "SUPPORTED"


# ---- extraction ---------------------------------------------------------------------------------
def test_extraction_parse_is_robust():
    raw = ('```json\n{"figures": [{"text": "15,75 %", "indicator": "tasa de paro", '
           '"geography": "Andalucía", "period": "2024T4", "value": "15,75", "unit": "%", '
           '"measure": "level", "breakdown": null}]}\n```')  # fmt: skip
    ex = parse(raw)
    assert ex is not None and ex.figures[0].value == "15,75" and ex.figures[0].breakdown == []
    assert parse("not json") is None


def test_heuristic_extraction():
    ex = heuristic("La brecha de género en el paro andaluz fue de 5,8 puntos en el cuarto "
                   "trimestre de 2024.")  # fmt: skip
    (f,) = ex.figures
    assert f.unit == "pp" and f.breakdown == ["mujeres"] and f.base.breakdown == ["hombres"]
    ex = heuristic("Extremadura bajó su tasa de paro del 17,95 % al 16,64 %, 1,13 puntos menos.")
    assert [f.measure for f in ex.figures] == ["level", "level", "change"]


# ---- the check pipeline -------------------------------------------------------------------------
class Fake(FakeVerifier):
    model = "fake/model"


def _project(tmp_path) -> Path:
    p = tmp_path / "statistics_es"
    shutil.copytree(EXAMPLE, p, ignore=shutil.ignore_patterns(".texclaim", "texclaim_report.*"))
    (p / ".texclaim").mkdir()
    (p / ".texclaim/config.toml").write_text(
        'profile = "statistics"\nclaim_scope = "sentence"\n\n[corpus]\nfolders = ["datos"]\n\n'
        '[internal]\nscreening = "none"\n\n[dependencies]\nverify = "off"\n'
    )
    return p


def _run(p: Path, verifier):
    settings = load_settings(p, cli={"model": "fake/model", "offline": True})
    out = run_check(p, settings, verifier, CheckOptions(cache_dir=p.parent / "gc", concurrency=2))
    write_reports(p, settings, out, cache_dir=p.parent / "gc")
    return out, json.loads((p / "texclaim_report.json").read_text())


def test_statistics_example_end_to_end(tmp_path):
    p = _project(tmp_path)
    out, rep = _run(p, Fake())
    assert out.status == "completed"
    table = [u for u in rep["units"] if u["origin"] == "table"]
    wrong = {u["claim_text"][:40] for u in table if u["verdict"] == "CONTRADICTED"}
    assert any("16,75" in u["claim_text"] for u in table if u["verdict"] == "CONTRADICTED")
    assert any(t.startswith("La tasa de paro nacional bajó un 1,15") for t in wrong)
    assert any("8 millones" in u["claim_text"] for u in table if u["verdict"] == "CONTRADICTED")
    good = [u for u in table if u["verdict"] == "SUPPORTED"]
    assert len(good) >= 5
    u = next(u for u in table if "16,75" in u["claim_text"])
    cell = u["table_lookup"]["figures"][0]["cells"][0]
    assert cell["cell"] == "epa_tasa_paro_ccaa!D8" and cell["doc"]["ref"].endswith(".csv")
    assert u["quotes"][0]["cell"] == "epa_tasa_paro_ccaa!D8"
    assert "15,75" in u["what_is_wrong"]
    # the manuscript's own Table 1 is a source for statements that refer to it
    tab = [u for u in rep["units"] if u["bib_key"] == "@tab:1"]
    assert tab and any(u["verdict"] == "CONTRADICTED" and "1,13" in u["claim_text"] for u in tab)
    md = (p / "texclaim_report.md").read_text()
    assert "Búsqueda en tabla" in md or "Table lookup" in md
    # nothing changed: nothing is checked again
    v2 = Fake()
    out2, _rep = _run(p, v2)
    assert out2.queue == [] and v2.calls == 0


def test_tables_disabled_keeps_rows_as_text(tmp_path):
    p = _project(tmp_path)
    cfg = p / ".texclaim/config.toml"
    cfg.write_text(cfg.read_text() + "\n[tables]\nenabled = false\n")
    _out, rep = _run(p, Fake())
    assert not [u for u in rep["units"] if u["origin"] == "table" or u["bib_key"] == "@tab:1"]


def test_schema_has_table_storage(tmp_path):
    from texclaim.db.state_store import open_db
    from texclaim.versions import SCHEMA_VERSION

    conn = open_db(tmp_path / "s.db")
    assert SCHEMA_VERSION >= 10
    cols = {r[1] for r in conn.execute("PRAGMA table_info(verification_results)")}
    assert "table_json" in cols
    conn.execute("SELECT text_sha256, tables_json FROM source_tables").fetchall()
    assert isinstance(conn, sqlite3.Connection)


def test_extraction_is_cached_by_statement(tmp_path):
    from texclaim.sources.global_cache import GlobalCache
    from texclaim.tables.extract import extract

    class Asker:
        model = "x/y"
        calls = 0

        async def ask(self, messages, max_tokens=800):
            Asker.calls += 1
            return ('{"figures": [{"text": "15,75 %", "value": "15,75", "unit": "%", '
                    '"geography": "Andalucía", "period": "2024T4"}]}', 0.001)  # fmt: skip

    cache = GlobalCache(tmp_path / "gc")
    a = asyncio.run(extract("El paro andaluz fue del 15,75 %.", "", "es", Asker(), cache))
    b = asyncio.run(extract("El paro andaluz fue del 15,75 %.", "", "es", Asker(), cache))
    assert a[0] is not None and b[0] is not None and Asker.calls == 1 and b[2] == 0


def test_model_shaped_specs_from_the_eval(ine):
    """Shapes seen from a real model: the base period copied as the figure's, a gap given as
    two groups in the base, a year against a quarter."""
    same = fig(geography="Andalucía", period="2023T4", value="1,85", unit="pp", measure="change",
               direction="down", base=Spec(period="2023T4"))  # fmt: skip
    out = lookup.check(same, ine)
    cells = {c.ref for c in out.figures[0].cells}
    assert out.verdict == "SUPPORTED" and cells == {"paro!D5", "paro!D6"}
    gap = fig(geography="andaluz", period="cuarto trimestre de 2024", value="5,8", unit="pp",
              measure="change", base=Spec(breakdown=["mujeres", "hombres"]))  # fmt: skip
    assert lookup.check(gap, ine).verdict == "SUPPORTED"
    grain = fig(geography="Andalucía", period="cuarto trimestre de 2024", value="1,85",
                unit="pp", measure="change", direction="down",
                base=Spec(period="2023"))  # fmt: skip
    assert lookup.check(grain, ine).verdict == "SUPPORTED"


def test_source_note_is_not_an_indicator():
    data = _xlsx([["Ocupados. Miles de personas"], ["Comunidad", "2024T4"], ["Canarias", 1004.6],
                  [], ["Fuente: INE, Encuesta de Población Activa"]])  # fmt: skip
    tabs = read_tables(data, "ocupados.xlsx", ".xlsx")
    assert lookup.match_spec(Spec(indicator="población", geography="Canarias"), tabs) == []


def test_end_of_a_move_is_a_level(ine):
    """ "bajó del 9,60 % al 8,94 %" extracted as a change of 8,94: the end level (phase 29)."""
    moved = fig(geography="Comunidad de Madrid", period="2024T4", value="8,94", unit="%",
                measure="change", direction="down", base=Spec(period="2023T4"),
                text="bajó del 9,60 % al 8,94 % entre 2023T4 y 2024T4")  # fmt: skip
    assert lookup.check(moved, ine).verdict == "SUPPORTED"
    wrong = fig(geography="Comunidad de Madrid", period="2024T4", value="8,49", unit="%",
                measure="change", direction="down", base=Spec(period="2023T4"),
                text="bajó del 9,60 % al 8,49 %")  # fmt: skip
    assert lookup.check(wrong, ine).verdict == "CONTRADICTED"
    # a real change ("bajó 0,66 puntos") is still a change
    change = fig(geography="Comunidad de Madrid", period="2024T4", value="0,66", unit="pp",
                 measure="change", direction="down", base=Spec(period="2023T4"),
                 text="bajó 0,66 puntos")  # fmt: skip
    assert lookup.check(change, ine).verdict == "SUPPORTED"
