"""Regenerate the tables of examples/statistics_es/datos/ (standard library only):

- epa_tasa_paro_ccaa.csv: INE-style long CSV (`;`, decimal comma), unemployment rate by region,
  sex and quarter;
- epa_ocupados_ccaa.xlsx: employed persons (thousands) by region and quarter, a title row, a
  wide layout and a source note;
- poblacion_ccaa.px: PC-Axis, resident population by region and year (ISO-8859-15).

The figures are made up for the example (INE-like, not INE data).
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).parent / "statistics_es" / "datos"

REGIONS = ["Total Nacional", "01 Andalucía", "05 Canarias", "09 Cataluña", "11 Extremadura",
           "13 Madrid, Comunidad de"]  # fmt: skip
PARO = {  # (2024T4, 2023T4) for Ambos sexos, Hombres, Mujeres
    "Total Nacional": [(10.61, 11.76), (9.48, 10.53), (11.93, 13.20)],
    "01 Andalucía": [(15.75, 17.60), (13.10, 14.83), (18.90, 20.95)],
    "05 Canarias": [(14.13, 16.22), (12.97, 14.90), (15.44, 17.70)],
    "09 Cataluña": [(8.02, 8.93), (7.41, 8.10), (8.70, 9.85)],
    "11 Extremadura": [(16.64, 17.95), (13.93, 14.82), (19.97, 21.77)],
    "13 Madrid, Comunidad de": [(8.94, 9.60), (8.15, 8.92), (9.77, 10.33)],
}
OCUPADOS = {  # thousands: (2023T4, 2024T4)
    "Total Nacional": (21246.9, 21705.6),
    "Andalucía": (3318.0, 3401.2),
    "Canarias": (975.3, 1004.6),
    "Cataluña": (3651.4, 3720.5),
    "Extremadura": (404.2, 409.8),
    "Comunidad de Madrid": (3537.8, 3650.1),
}
POBLACION = {  # (2023, 2024)
    "Total Nacional": (48085361, 48619695),
    "01 Andalucía": (8584147, 8631862),
    "05 Canarias": (2213016, 2238754),
    "09 Cataluña": (7901963, 8012231),
    "11 Extremadura": (1054306, 1053423),
    "13 Madrid, Comunidad de": (6871903, 7009268),
}


def es(v: float) -> str:
    return f"{v:.2f}".replace(".", ",")


def csv_file() -> str:
    lines = ["Comunidades y Ciudades Autónomas;Sexo;Periodo;Total"]
    for reg in REGIONS:
        for sex, (v24, v23) in zip(("Ambos sexos", "Hombres", "Mujeres"), PARO[reg], strict=True):
            lines.append(f"{reg};{sex};2024T4;{es(v24)}")
            lines.append(f"{reg};{sex};2023T4;{es(v23)}")
    return "\n".join(lines) + "\n"


def _cell(ref: str, v) -> str:
    if isinstance(v, (int, float)):
        return f'<c r="{ref}"><v>{v}</v></c>'
    return f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>'


def xlsx_file() -> bytes:
    rows = [["Ocupados por comunidad autónoma. Miles de personas"], [],
            ["Comunidad autónoma", "2023T4", "2024T4"]]  # fmt: skip
    rows += [[k, a, b] for k, (a, b) in OCUPADOS.items()]
    rows += [[], ["Fuente: INE, Encuesta de Población Activa (datos del ejemplo)"]]
    xml_rows = []
    for i, row in enumerate(rows, start=1):
        cells = "".join(_cell(f"{'ABC'[j]}{i}", v) for j, v in enumerate(row))
        xml_rows.append(f'<row r="{i}">{cells}</row>')
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             f'<sheetData>{"".join(xml_rows)}</sheetData></worksheet>')  # fmt: skip
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.'
            'openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType'
            '="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml"'
            ' ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="'
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override'
            ' PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.worksheet+xml"/></Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://'
            'schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="'
            'http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas'
            '.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.'
            'org/officeDocument/2006/relationships"><sheets><sheet name="Ocupados" sheetId="1" '
            'r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://'
            'schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="'
            'http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target'
            '="worksheets/sheet1.xml"/></Relationships>'
        ),
        "xl/worksheets/sheet1.xml": sheet,
    }
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, date_time=(2024, 12, 10, 10, 0, 0))
            z.writestr(info, data)
    return buf.getvalue()


def px_file() -> bytes:
    vals = ",".join(f'"{r}"' for r in POBLACION)
    data = "\n".join(f"{a} {b}" for a, b in POBLACION.values())
    text = (
        'CHARSET="ANSI";\nAXIS-VERSION="2000";\nCODEPAGE="iso-8859-15";\nLANGUAGE="es";\n'
        'CREATION-DATE="20241210 10:00";\nDECIMALS=0;\nSHOWDECIMALS=0;\nMATRIX="pob_ccaa";\n'
        'SUBJECT-AREA="Demografía y población";\nSUBJECT-CODE="pob";\n'
        'TITLE="Población residente por comunidad autónoma y periodo";\n'
        'CONTENTS="Población residente";\nSTUB="Comunidades y Ciudades Autónomas";\n'
        'HEADING="Periodo";\n'
        f'VALUES("Comunidades y Ciudades Autónomas")={vals};\n'
        'VALUES("Periodo")="2023","2024";\nUNITS="personas";\n'
        'SOURCE="Instituto Nacional de Estadística (datos del ejemplo)";\n'
        f"DATA=\n{data};\n"
    )
    return text.encode("iso-8859-15")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "epa_tasa_paro_ccaa.csv").write_text(csv_file(), encoding="utf-8")
    (OUT / "epa_ocupados_ccaa.xlsx").write_bytes(xlsx_file())
    (OUT / "poblacion_ccaa.px").write_bytes(px_file())
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
