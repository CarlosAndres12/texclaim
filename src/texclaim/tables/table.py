"""A table read as a table: its grid of cells as written, where each cell is (`Sheet!C12`), and
the layout found in it: title rows, header rows, label columns, value columns, group rows and
notes. Each number of a value column becomes a record labelled by its row's label cells, its
column's headers and its group, so wide tables (regions × years) and long ones (one row per
region, sex and period, as INE exports them) are looked up the same way."""

from __future__ import annotations

from dataclasses import dataclass, field

from texclaim.tables import labels, numbers

_CODE_NAMES = {"codigo", "code", "cod", "id", "codigo ine", "ine code", "nuts", "nuts code"}


def col_name(n: int) -> str:
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


@dataclass
class Record:
    table: Table
    row: int  # 0-based in the grid
    col: int
    num: numbers.Num
    row_labels: list[tuple[str, str]]  # (column header, label) of the row's label cells
    col_labels: list[str]  # the column's header cells, top to bottom
    group: str = ""  # a group row above ("Hombres") that applies to this row

    @property
    def ref(self) -> str:
        return self.table.ref(self.row, self.col)

    def label_texts(self) -> list[str]:
        out = [v for _h, v in self.row_labels if v] + [c for c in self.col_labels if c]
        return out + ([self.group] if self.group else [])

    def describe(self) -> str:
        return " · ".join(self.label_texts())

    def row_text(self) -> str:
        """The row as the rows-as-text reader writes it ("Sheet!A7: Andalucía | Sheet!D7: 16,2")."""
        t = self.table
        cells = [f"{t.ref(self.row, j)}: {v.strip()}" for j, v in enumerate(t.grid[self.row])
                 if v.strip()]  # fmt: skip
        return " | ".join(cells)


@dataclass
class Table:
    source: str  # file name, or the manuscript table's name ("Tabla 2")
    sheet: str  # sheet name; a CSV's or PC-Axis file's stem
    grid: list[list[str]]
    kind: str = "csv"  # csv | tsv | xlsx | ods | px | latex
    title: str = ""
    notes: str = ""  # units and footnotes the file gives (PC-Axis UNITS, CONTENTS, NOTE)
    decimal: str | None = None  # the decimal separator of text cells, when known
    machine: list[list[int]] = field(default_factory=list)  # cells stored as numbers (dot)
    _layout: dict | None = field(default=None, repr=False, compare=False)
    _mset: set | None = field(default=None, repr=False, compare=False)

    def ref(self, r: int, c: int) -> str:
        return f"{self.sheet}!{col_name(c)}{r + 1}"

    # ---- storage --------------------------------------------------------------------------
    def to_json(self) -> dict:
        return {"source": self.source, "sheet": self.sheet, "grid": self.grid, "kind": self.kind,
                "title": self.title, "notes": self.notes, "decimal": self.decimal,
                "machine": self.machine}  # fmt: skip

    @classmethod
    def from_json(cls, d: dict) -> Table:
        return cls(d["source"], d["sheet"], d["grid"], d.get("kind", "csv"), d.get("title", ""),
                   d.get("notes", ""), d.get("decimal"), d.get("machine") or [])  # fmt: skip

    # ---- cells ----------------------------------------------------------------------------
    def text(self, r: int, c: int) -> str:
        row = self.grid[r] if 0 <= r < len(self.grid) else []
        return (row[c] if 0 <= c < len(row) else "").strip()

    def _dec(self) -> str | None:
        if self.decimal is None:
            machine = {(r, c) for r, c in self.machine}
            cells = [v for r, row in enumerate(self.grid) for c, v in enumerate(row)
                     if (r, c) not in machine]  # fmt: skip
            self.decimal = numbers.votes(cells) or ""
        return self.decimal or None

    def num(self, r: int, c: int) -> numbers.Num | None:
        t = self.text(r, c)
        if not t:
            return None
        if self._mset is None:
            self._mset = {(a, b) for a, b in self.machine}
        if (r, c) in self._mset:
            return numbers.parse(t, ".")
        return numbers.parse(t, self._dec(), "es" if self._dec() == "," else "en")

    def is_value(self, r: int, c: int) -> bool:
        t = self.text(r, c)
        return bool(t) and not numbers.is_year(t) and labels.period(t) is None and (
            self.num(r, c) is not None)  # fmt: skip

    # ---- layout ---------------------------------------------------------------------------
    def layout(self) -> dict:
        if self._layout is not None:
            return self._layout
        g = self.grid
        n_rows = len(g)
        n_cols = max((len(r) for r in g), default=0)

        def filled(r: int) -> list[int]:
            return [c for c in range(n_cols) if self.text(r, c)]

        values = [[c for c in range(n_cols) if self.is_value(r, c)] for r in range(n_rows)]
        data = [r for r in range(n_rows) if values[r] and len(filled(r)) >= 2]
        title: list[int] = []
        header: list[int] = []
        if data:
            first = data[0]
            for r in range(first):
                f = filled(r)
                if not f:
                    continue
                if len(f) <= 1 and not header:
                    title.append(r)
                else:
                    header.append(r)
            header = header[-4:]
        data_set = set(data)
        last = data[-1] if data else -1
        groups: dict[int, str] = {}
        notes: list[int] = []
        current = ""
        for r in range(data[0] if data else 0, n_rows):
            f = filled(r)
            if r in data_set:
                if current:
                    groups[r] = current
                continue
            if len(f) == 1 and r < last:
                current = self.text(r, f[0])  # a group row ("Hombres") over the rows below
            elif f and r > last:
                notes.append(r)
        label_cols: list[int] = []
        value_cols: list[int] = []
        for c in range(n_cols):
            nonempty = sum(1 for r in data if self.text(r, c))
            vals = sum(1 for r in data if c in values[r])
            if not nonempty:
                continue
            name = labels.canon(" ".join(self.text(h, c) for h in header))
            if vals >= max(1, 0.5 * nonempty) and name not in _CODE_NAMES:
                value_cols.append(c)
            else:
                label_cols.append(c)
        heads: dict[int, list[str]] = {}
        for h in header:  # spanning headers ("Hombres" over two years) fill to the right
            cur = ""
            for c in range(n_cols):
                t = self.text(h, c)
                if c in label_cols:
                    cur = ""
                    continue
                cur = t or cur
                heads.setdefault(c, []).append(cur)
        names = {
            c: " ".join(self.text(h, c) for h in header if self.text(h, c)) for c in label_cols
        }
        self._layout = {
            "title": [self.text(r, c) for r in title for c in filled(r)],
            "header": header, "data": data, "label_cols": label_cols, "value_cols": value_cols,
            "heads": heads, "names": names, "groups": groups,
            "notes": [" ".join(self.text(r, c) for c in filled(r)) for r in notes],
        }  # fmt: skip
        return self._layout

    def context(self) -> str:
        """The table's own words: file, sheet, title rows, notes (units, source)."""
        lay = self.layout()
        parts = [self.source, self.sheet, self.title, *lay["title"], self.notes, *lay["notes"]]
        return " · ".join(dict.fromkeys(p for p in parts if p))

    def scale(self) -> float | None:
        lay = self.layout()
        heads = " ".join(" ".join(v) for v in lay["heads"].values())
        return numbers.table_scale(" ".join([self.context(), heads]))

    def percent(self) -> bool:
        """The table's values are percentages (a % in its cells, headers, title or units)."""
        lay = self.layout()
        words = self.context() + " " + " ".join(" ".join(v) for v in lay["heads"].values())
        if "%" in words or labels.canon(words).find("tasa") >= 0 or "rate" in words.lower():
            return True
        return any(
            self.text(r, c).endswith("%") for r in lay["data"][:5] for c in lay["value_cols"]
        )

    def records(self) -> list[Record]:
        lay = self.layout()
        out = []
        for r in lay["data"]:
            row_labels = [(lay["names"].get(c, ""), self.text(r, c)) for c in lay["label_cols"]
                          if self.text(r, c)]  # fmt: skip
            for c in lay["value_cols"]:
                n = self.num(r, c) if self.is_value(r, c) else None
                if n is None:
                    continue
                out.append(Record(self, r, c, n, row_labels, lay["heads"].get(c, []),
                                  lay["groups"].get(r, "")))  # fmt: skip
        return out

    def header_line(self) -> str:
        lay = self.layout()
        if not lay["header"]:
            return ""
        h = lay["header"][-1]
        cells = [f"{self.ref(h, c)}: {self.text(h, c)}" for c in range(len(self.grid[h]))
                 if self.text(h, c)]  # fmt: skip
        return " | ".join(cells)


def rows_text(tables: list[Table]) -> str:
    """Rows as text, one page per table (the fallback evidence)."""
    pages = []
    for t in tables:
        out = [f"Sheet {t.sheet}"] + ([t.title] if t.title else [])
        for i, row in enumerate(t.grid):
            cells = [f"{t.ref(i, j)}: {v.strip()}" for j, v in enumerate(row) if v.strip()]
            if cells:
                out.append(" | ".join(cells))
        pages.append("\n".join(out))
    return "\n\n".join(pages)
