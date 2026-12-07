"""Regenerate the built example files from examples/src/ (needs pandoc; the contract PDF also
needs pdflatex):

- examples/word/paper.docx from src/word_source.md;
- examples/contract_en/memo.docx from src/memo_source.md and examples/contract_en/contract.pdf
  from src/contract_source.md.
"""

import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).parent


def main() -> None:
    if not shutil.which("pandoc"):
        raise SystemExit("pandoc is required")
    for src, out in (
        ("word_source.md", HERE / "word" / "paper.docx"),
        ("memo_source.md", HERE / "contract_en" / "memo.docx"),
    ):
        subprocess.run(["pandoc", str(HERE / "src" / src), "-o", str(out)], check=True)
        print(f"wrote {out}")
    if shutil.which("pdflatex"):
        out = HERE / "contract_en" / "contract.pdf"
        subprocess.run(["pandoc", str(HERE / "src" / "contract_source.md"), "-o", str(out),
                        "--pdf-engine=pdflatex"], check=True)  # fmt: skip
        print(f"wrote {out}")
    else:
        print("pdflatex not found: contract.pdf was not rebuilt")


if __name__ == "__main__":
    main()
