"""Build the Word companion from the canonical infrastructure specification.

Run with the document runtime's Python and python-docx plus Pillow installed.
Render and visually review the resulting DOCX before distributing it.
"""

from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs/specs/recommendation-infra.md"
OUTPUT = SOURCE.with_suffix(".docx")
INLINE = re.compile(r"(\[[^\]]+\]\([^)]+\)|\*\*[^*]+\*\*|`[^`]+`)")


def inline(paragraph, text: str) -> None:
    for part in INLINE.split(text):
        match = re.fullmatch(r"\[([^\]]+)\]\(([^)]+)\)", part)
        if match:
            label, url = match.groups()
            link = OxmlElement("w:hyperlink")
            link.set(qn("r:id"), paragraph.part.relate_to(
                url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
                is_external=True,
            ))
            run = OxmlElement("w:r")
            props = OxmlElement("w:rPr")
            color = OxmlElement("w:color")
            color.set(qn("w:val"), "165A88")
            props.append(color)
            run.append(props)
            value = OxmlElement("w:t")
            value.text = label
            run.append(value)
            link.append(run)
            paragraph._p.append(link)
        elif part.startswith("**"):
            paragraph.add_run(part[2:-2]).bold = True
        elif part.startswith("`"):
            run = paragraph.add_run(part[1:-1])
            run.font.name = "Courier New"
            run.font.size = Pt(10)
        else:
            paragraph.add_run(part)


def architecture(path: Path) -> None:
    image = Image.new("RGB", (1800, 1040), "white")
    draw = ImageDraw.Draw(image)
    font_path = "/System/Library/Fonts/Supplemental/Arial.ttf"
    font = ImageFont.truetype(font_path, 31)
    small = ImageFont.truetype(font_path, 27)

    def box(bounds, text, fill="#F0F5F9"):
        draw.rounded_rectangle(bounds, radius=12, fill=fill, outline="#667784", width=3)
        x0, y0, x1, y1 = bounds
        draw.multiline_text(((x0 + x1) / 2, (y0 + y1) / 2), text, font=font,
                            fill="#111111", anchor="mm", align="center", spacing=7)

    def arrow(points, color="#506677"):
        draw.line(points, fill=color, width=4)
        x, y = points[-1]
        px, py = points[-2]
        if x == px:
            direction = 1 if y > py else -1
            draw.polygon([(x, y), (x - 10, y - 18 * direction),
                          (x + 10, y - 18 * direction)], fill=color)
        else:
            direction = 1 if x > px else -1
            draw.polygon([(x, y), (x - 18 * direction, y - 10),
                          (x - 18 * direction, y + 10)], fill=color)

    box((460, 20, 1340, 125), "Central identity policy registry and dashboard", "#E1EBF2")
    draw.text((900, 158), "Assign work and receive masked findings", font=small,
              fill="#333333", anchor="mm")
    box((25, 225, 380, 345), "Laptops\nLocal endpoint agents")
    box((460, 225, 855, 345), "Databases and SAP\nNearby collectors")
    box((900, 225, 1295, 345), "SaaS platforms\nShared API budgets")
    box((1340, 225, 1775, 345), "Historical and live logs\nDurable offsets")
    draw.rounded_rectangle((430, 385, 1780, 865), radius=12, outline="#8A969F", width=3)
    draw.text((450, 574), "Permitted processing boundary",
              font=small, fill="#333333", anchor="lm")
    box((750, 465, 1445, 550), "Cell ledger and per stage queues")
    box((750, 605, 1445, 690), "Extract normalize and rules")
    box((475, 745, 930, 830), "OCR when needed")
    box((1050, 745, 1720, 830), "Warm local GPU inference")
    box((460, 925, 1550, 1015), "Resolve publish and build authorized read models", "#E1EBF2")
    for x in (657, 1097, 1557):
        arrow([(x, 345), (x, 448), (1097, 448), (1097, 465)])
    arrow([(1097, 550), (1097, 605)])
    arrow([(1000, 690), (1000, 718), (700, 718), (700, 745)])
    arrow([(1385, 690), (1385, 745)])
    arrow([(475, 788), (445, 788), (445, 648), (750, 648)])
    arrow([(1385, 830), (1385, 925)])
    arrow([(202, 345), (202, 970), (460, 970)])
    image.save(path)


def table(document, lines: list[str]) -> None:
    records = [[c.strip() for c in line.strip().strip("|").split("|")]
               for line in lines]
    records = [row for row in records if not all(re.fullmatch(r":?-+:?", c) for c in row)]
    count = len(records[0])
    widths = ([1.4, 5.1] if count == 2 else [1.65, 2.7, 2.15])
    if count == 4:
        widths = [1.3, 1.65, 1.75, 1.8]
    if records[0][0] == "ID":
        widths = [0.55, 2.15, 3.8]
    elif records[0][0] == "Risk":
        widths = [2.1, 4.4]
    item = document.add_table(rows=0, cols=count)
    item.autofit = False
    for column, width in zip(item.columns, widths):
        column.width = Inches(width)
    for row_index, values in enumerate(records):
        row = item.add_row()
        props = row._tr.get_or_add_trPr()
        props.append(OxmlElement("w:cantSplit"))
        if row_index == 0:
            props.append(OxmlElement("w:tblHeader"))
        for index, (cell, value) in enumerate(zip(row.cells, values)):
            cell.width = Inches(widths[index])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            tc = cell._tc.get_or_add_tcPr()
            borders = OxmlElement("w:tcBorders")
            for edge in ("top", "left", "bottom", "right"):
                border = OxmlElement(f"w:{edge}")
                for key, val in (("val", "single"), ("sz", "4"), ("color", "D9D9D9")):
                    border.set(qn(f"w:{key}"), val)
                borders.append(border)
            tc.append(borders)
            margins = OxmlElement("w:tcMar")
            for edge, size in (("top", "100"), ("bottom", "100"), ("left", "115"), ("right", "115")):
                margin = OxmlElement(f"w:{edge}")
                margin.set(qn("w:w"), size)
                margin.set(qn("w:type"), "dxa")
                margins.append(margin)
            tc.append(margins)
            shade = OxmlElement("w:shd")
            shade.set(qn("w:fill"), "E1EBF2" if row_index == 0 else
                      ("F7F9FB" if row_index % 2 == 0 else "FFFFFF"))
            tc.append(shade)
            p = cell.paragraphs[0]
            if records[0][0] == "ID" and index == 0:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.05
            if row_index == 0:
                p.paragraph_format.keep_with_next = True
            inline(p, value)
            for run in p.runs:
                run.font.size = Pt(10)
                run.font.color.rgb = RGBColor(0, 0, 0)
                if row_index == 0:
                    run.bold = True
    document.add_paragraph().paragraph_format.space_after = Pt(0)


def build() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    version = re.search(r"^\| Specification version \| ([^|]+) \|$", source, re.MULTILINE)
    if version is None:
        raise ValueError("Missing specification version")
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.8)
    section.left_margin = section.right_margin = Inches(1)
    section.header_distance = section.footer_distance = Inches(0.35)
    for name in ("Normal", "Title", "Subtitle", "Heading 1", "Heading 2", "Heading 3",
                 "List Bullet", "List Number", "Caption"):
        style = document.styles[name]
        style.font.name = "Arial"
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.paragraph_format.widow_control = True
    # The bundled Word template carries a blue paragraph rule in its title style.
    # Remove inherited borders so the title stays plain and black in all readers.
    for border in list(document.styles.element.iter(qn("w:pBdr"))):
        border.getparent().remove(border)
    normal = document.styles["Normal"]
    normal.font.size = Pt(11)
    normal.paragraph_format.line_spacing = 1.12
    normal.paragraph_format.space_after = Pt(7)
    document.styles["Title"].font.size = Pt(26)
    for name, size in (("Heading 1", 16), ("Heading 2", 12.5), ("Heading 3", 11.5)):
        style = document.styles[name]
        style.font.size = Pt(size)
        style.font.bold = True
        style.paragraph_format.keep_with_next = True
        style.paragraph_format.space_before = Pt(15 if name == "Heading 1" else 11)
        style.paragraph_format.space_after = Pt(6)
    header = section.header.paragraphs[0]
    header.add_run("PRIVACY CLASSIFIER  |  RECOMMENDATION INFRA").font.size = Pt(8)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run(f"Version {version.group(1).strip()}  |  Page ").font.size = Pt(8)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    document.core_properties.title = "Recommendation Infra"
    document.core_properties.subject = "PII discovery infrastructure for 500 TB through 2000 TB and beyond"
    document.core_properties.author = "Privacy Classifier"
    document.core_properties.comments = "Canonical Markdown SHA256 " + hashlib.sha256(source.encode()).hexdigest()

    lines = source.splitlines()
    index = 0
    in_sources = False
    with tempfile.TemporaryDirectory(prefix="infra-doc-") as temporary:
        diagram = Path(temporary) / "architecture.png"
        architecture(diagram)
        while index < len(lines):
            line = lines[index]
            if not line.strip():
                index += 1
                continue
            if line.startswith("```mermaid"):
                while index < len(lines) and lines[index] != "```":
                    index += 1
                p = document.add_paragraph()
                picture = p.add_run().add_picture(str(diagram), width=Inches(6.5))
                picture._inline.docPr.set("descr", "Local agents and regional cells process sources. A durable cell ledger and stage queues coordinate extraction. OCR text returns for normalization and rules before local GPU inference. Resolution and fenced publication feed authorized read models and central management.")
                p.paragraph_format.keep_with_next = True
                caption = document.add_paragraph("Figure 1 Distributed processing within permitted boundaries", "Caption")
                caption.paragraph_format.space_after = Pt(10)
            elif line.startswith("|"):
                rows = []
                while index < len(lines) and lines[index].startswith("|"):
                    rows.append(lines[index])
                    index += 1
                table(document, rows)
                continue
            elif line.startswith("# "):
                document.add_paragraph(line[2:], "Title")
            elif line.startswith("## "):
                in_sources = line.startswith("## 13 ")
                document.add_paragraph(line[3:], "Heading 1")
            elif line.startswith("### "):
                document.add_paragraph(line[4:], "Heading 2")
            elif line.startswith("- "):
                p = document.add_paragraph(style="List Bullet")
                inline(p, line[2:].replace("[ ] ", "Open  "))
                if in_sources:
                    p.paragraph_format.space_after = Pt(4)
                    p.paragraph_format.line_spacing = 1.05
                    for run in p._p.iter(qn("w:r")):
                        properties = run.find(qn("w:rPr"))
                        if properties is None:
                            properties = OxmlElement("w:rPr")
                            run.insert(0, properties)
                        size = OxmlElement("w:sz")
                        size.set(qn("w:val"), "20")
                        properties.append(size)
            else:
                p = document.add_paragraph()
                inline(p, line)
                next_line = next((value for value in lines[index + 1:] if value.strip()), "")
                if next_line.startswith("Acceptance:"):
                    p.paragraph_format.keep_with_next = True
            index += 1
        document.save(OUTPUT)
    print(f"Built {OUTPUT}")


if __name__ == "__main__":
    build()
