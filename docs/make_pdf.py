"""Rend `docs/rapport.md` en `docs/rapport.pdf` (fpdf2 + police Unicode).

Convertisseur Markdown → PDF volontairement simple (titres, paragraphes, listes,
citations, règles, blocs de code, tableaux GFM). Usage :

    python docs/make_pdf.py
"""
from __future__ import annotations

import pathlib
import re

from fpdf import FPDF
from fpdf.fonts import FontFace

_HEAD_STYLE = FontFace(emphasis="BOLD", color=255, fill_color=(30, 41, 59))

_HERE = pathlib.Path(__file__).resolve().parent
_MD = _HERE / "rapport.md"
_PDF = _HERE / "rapport.pdf"

# Polices Unicode Windows (accents, tirets longs, guillemets, …).
_FONTS = {
    "": "C:/Windows/Fonts/arial.ttf",
    "B": "C:/Windows/Fonts/arialbd.ttf",
    "I": "C:/Windows/Fonts/ariali.ttf",
    "BI": "C:/Windows/Fonts/arialbi.ttf",
}
_MONO = "C:/Windows/Fonts/consola.ttf"  # Consolas : couvre flèches et semi-graphiques


def _clean_inline(text: str) -> str:
    """Nettoie le markdown inline non géré (backticks, balises sup)."""
    text = text.replace("`", "")
    text = re.sub(r"</?sup>", "", text)
    text = text.replace("\u200b", "").replace("\u00ad", "")  # zero-width / soft hyphen
    return text


def _plain(text: str) -> str:
    """Comme _clean_inline mais retire aussi les marqueurs d'emphase (cellules de tableau)."""
    text = _clean_inline(text)
    return text.replace("**", "").replace("__", "")


class Report(FPDF):
    def header(self):
        pass

    def footer(self):
        self.set_y(-12)
        self.set_font("Arial", "I", 8)
        self.set_text_color(130)
        self.cell(0, 8, f"BioMed-ID — rapport — page {self.page_no()}", align="C")
        self.set_text_color(0)


def _render(pdf: Report, lines: list[str]) -> None:
    i, n = 0, len(lines)
    while i < n:
        line = lines[i].rstrip("\n")
        stripped = line.strip()

        # Bloc de code.
        if stripped.startswith("```"):
            i += 1
            code = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i].rstrip("\n"))
                i += 1
            i += 1
            pdf.ln(1)
            pdf.set_font("Mono", "", 8)
            pdf.set_fill_color(244, 244, 248)
            for c in code:
                pdf.multi_cell(0, 4.2, _clean_inline(c) or " ", fill=True, new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Arial", "", 10)
            pdf.ln(1)
            continue

        # Tableau GFM.
        if stripped.startswith("|") and i + 1 < n and set(lines[i + 1].strip()) <= set("|-: "):
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append([_plain(c.strip()) for c in lines[i].strip().strip("|").split("|")])
                i += 1
            header, body = rows[0], rows[2:]  # rows[1] = séparateur
            pdf.set_font("Arial", "", 8.5)
            with pdf.table(headings_style=_HEAD_STYLE, line_height=4.6, width=pdf.epw) as table:
                hr = table.row()
                for cell in header:
                    hr.cell(cell)
                for r in body:
                    row = table.row()
                    for cell in r:
                        row.cell(cell)
            pdf.set_font("Arial", "", 10)
            pdf.ln(2)
            continue

        # Titres.
        if stripped.startswith("# "):
            pdf.set_font("Arial", "B", 17)
            pdf.multi_cell(0, 8, _clean_inline(stripped[2:]), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
        elif stripped.startswith("## "):
            pdf.ln(2)
            pdf.set_font("Arial", "B", 13)
            pdf.multi_cell(0, 6.5, _clean_inline(stripped[3:]), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
        elif stripped.startswith("### "):
            pdf.set_font("Arial", "B", 11)
            pdf.multi_cell(0, 6, _clean_inline(stripped[4:]), new_x="LMARGIN", new_y="NEXT")
        elif stripped in {"---", "***", "___"}:
            pdf.ln(1)
            pdf.set_draw_color(200)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
            pdf.ln(3)
        elif stripped.startswith(("- ", "* ")):
            pdf.set_font("Arial", "", 10)
            pdf.multi_cell(0, 5.2, "  •  " + _clean_inline(stripped[2:]), markdown=True,
                           new_x="LMARGIN", new_y="NEXT")
        elif re.match(r"^\d+\.\s", stripped):
            pdf.set_font("Arial", "", 10)
            pdf.multi_cell(0, 5.2, "  " + _clean_inline(stripped), markdown=True,
                           new_x="LMARGIN", new_y="NEXT")
        elif stripped.startswith(">"):
            pdf.set_font("Arial", "I", 9.5)
            pdf.set_text_color(90)
            pdf.multi_cell(0, 5, _clean_inline(stripped.lstrip("> ")), markdown=True,
                           new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0)
        elif stripped == "":
            pdf.ln(2.5)
        else:
            pdf.set_font("Arial", "", 10)
            pdf.multi_cell(0, 5.2, _clean_inline(stripped), markdown=True, new_x="LMARGIN", new_y="NEXT")
        i += 1


def main() -> int:
    pdf = Report(orientation="P", unit="mm", format="A4")
    for style, path in _FONTS.items():
        pdf.add_font("Arial", style, path)
    pdf.add_font("Mono", "", _MONO)
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.set_margins(18, 16, 18)
    pdf.add_page()
    pdf.set_font("Arial", "", 10)
    _render(pdf, _MD.read_text(encoding="utf-8").splitlines())
    pdf.output(str(_PDF))
    print(f"PDF écrit : {_PDF}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
