import re
from typing import Any

from docx.document import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from lxml import etree

ALIGNMENT_MAP: dict[Any, str] = {
    WD_ALIGN_PARAGRAPH.LEFT: "left",
    WD_ALIGN_PARAGRAPH.CENTER: "center",
    WD_ALIGN_PARAGRAPH.RIGHT: "right",
    WD_ALIGN_PARAGRAPH.JUSTIFY: "justify",
    WD_ALIGN_PARAGRAPH.DISTRIBUTE: "justify",
}

XML_ALIGN_MAP: dict[str, str] = {
    "left": "left",
    "start": "left",
    "center": "center",
    "right": "right",
    "end": "right",
    "both": "justify",
    "distribute": "justify",
}

TWIPS_PER_CM = 566.9291338583


def _local_attr(el, name: str) -> str | None:
    if el is None:
        return None
    for k, v in el.attrib.items():
        if k == name or k.endswith(f"}}{name}"):
            return v
    return None


def _first_xpath(el, expr: str):
    if el is None:
        return None
    res = el.xpath(expr)
    return res[0] if res else None


class StyleResolver:
    """Вычисление итоговых шрифтов, кегля, цвета, интервала, отступа и выравнивания."""

    def __init__(self, doc: DocxDocument) -> None:
        self.doc = doc
        self._theme_fonts = self._load_theme_fonts()
        self._default_rpr, self._default_ppr = self._load_doc_defaults()

    def _load_theme_fonts(self) -> dict[str, str]:
        result: dict[str, str] = {}
        try:
            for part in self.doc.part.package.parts:
                if "theme/theme1.xml" in str(part.partname):
                    root = etree.fromstring(part.blob)
                    major = _first_xpath(
                        root, './/*[local-name()="majorFont"]/*[local-name()="latin"]'
                    )
                    minor = _first_xpath(
                        root, './/*[local-name()="minorFont"]/*[local-name()="latin"]'
                    )
                    if major is not None and major.get("typeface"):
                        result["major"] = major.get("typeface")
                    if minor is not None and minor.get("typeface"):
                        result["minor"] = minor.get("typeface")
                    break
        except Exception:
            pass
        return result

    def _load_doc_defaults(self):
        styles_el = self.doc.styles.element
        rpr = _first_xpath(
            styles_el,
            './*[local-name()="docDefaults"]/*[local-name()="rPrDefault"]/*[local-name()="rPr"]',
        )
        ppr = _first_xpath(
            styles_el,
            './*[local-name()="docDefaults"]/*[local-name()="pPrDefault"]/*[local-name()="pPr"]',
        )
        return rpr, ppr

    def _resolve_theme_font(self, theme_attr: str | None) -> str | None:
        if not theme_attr:
            return None
        low = theme_attr.lower()
        if "major" in low:
            return self._theme_fonts.get("major")
        if "minor" in low:
            return self._theme_fonts.get("minor")
        return None

    def _font_from_rpr(self, rpr) -> str | None:
        if rpr is None:
            return None
        rfonts = _first_xpath(rpr, './*[local-name()="rFonts"]')
        if rfonts is None:
            return None
        for attr in ("ascii", "hAnsi", "cs"):
            val = _local_attr(rfonts, attr)
            if val:
                return val
        for attr in ("asciiTheme", "hAnsiTheme", "cstheme"):
            val = _local_attr(rfonts, attr)
            resolved = self._resolve_theme_font(val)
            if resolved:
                return resolved
        return None

    def _size_from_rpr(self, rpr) -> float | None:
        if rpr is None:
            return None
        sz = _first_xpath(rpr, './*[local-name()="sz"]')
        val = _local_attr(sz, "val")
        if val and val.isdigit():
            return round(int(val) / 2.0, 1)
        return None

    def _color_from_rpr(self, rpr) -> str | None:
        if rpr is None:
            return None
        color = _first_xpath(rpr, './*[local-name()="color"]')
        val = _local_attr(color, "val")
        if val:
            return val.upper()
        return None

    def _iter_style_chain(self, style):
        seen: set[int] = set()
        curr = style
        while curr is not None and id(curr) not in seen:
            seen.add(id(curr))
            yield curr
            curr = getattr(curr, "base_style", None)

    def get_run_font_name(self, run: Run, paragraph: Paragraph) -> str | None:
        # 1. Форматирование run
        name = self._font_from_rpr(run._element.rPr)
        if name:
            return name
        # 2. Стиль символа run.style
        for st in self._iter_style_chain(run.style):
            rpr = _first_xpath(st._element, './*[local-name()="rPr"]')
            name = self._font_from_rpr(rpr)
            if name:
                return name
        # 3. Стиль абзаца paragraph.style
        for st in self._iter_style_chain(paragraph.style):
            rpr = _first_xpath(st._element, './*[local-name()="rPr"]')
            name = self._font_from_rpr(rpr)
            if name:
                return name
        # 4. Настройки документа по умолчанию
        return self._font_from_rpr(self._default_rpr)

    def get_run_font_size(self, run: Run, paragraph: Paragraph) -> float | None:
        if run.font.size is not None:
            return round(run.font.size.pt, 1)
        for st in self._iter_style_chain(run.style):
            if st.font.size is not None:
                return round(st.font.size.pt, 1)
        for st in self._iter_style_chain(paragraph.style):
            if st.font.size is not None:
                return round(st.font.size.pt, 1)
        return self._size_from_rpr(self._default_rpr) or 11.0

    def get_run_color_hex(self, run: Run, paragraph: Paragraph) -> str:
        """Возвращает HEX цвета или 'AUTO'."""
        val = self._color_from_rpr(run._element.rPr)
        if val:
            return val
        for st in self._iter_style_chain(run.style):
            rpr = _first_xpath(st._element, './*[local-name()="rPr"]')
            val = self._color_from_rpr(rpr)
            if val:
                return val
        for st in self._iter_style_chain(paragraph.style):
            rpr = _first_xpath(st._element, './*[local-name()="rPr"]')
            val = self._color_from_rpr(rpr)
            if val:
                return val
        return self._color_from_rpr(self._default_rpr) or "AUTO"

    def get_line_spacing(self, paragraph: Paragraph) -> float | None:
        """Возвращает множитель межстрочного интервала, либо None если точно в pt."""
        pf = paragraph.paragraph_format
        if pf.line_spacing is not None:
            if pf.line_spacing_rule in (
                None,
                WD_LINE_SPACING.SINGLE,
                WD_LINE_SPACING.ONE_POINT_FIVE,
                WD_LINE_SPACING.DOUBLE,
                WD_LINE_SPACING.MULTIPLE,
            ):
                if isinstance(pf.line_spacing, (int, float)):
                    return round(float(pf.line_spacing), 2)
            return None

        for st in self._iter_style_chain(paragraph.style):
            spf = st.paragraph_format
            if spf.line_spacing is not None:
                if spf.line_spacing_rule in (
                    None,
                    WD_LINE_SPACING.SINGLE,
                    WD_LINE_SPACING.ONE_POINT_FIVE,
                    WD_LINE_SPACING.DOUBLE,
                    WD_LINE_SPACING.MULTIPLE,
                ) and isinstance(spf.line_spacing, float):
                    return round(spf.line_spacing, 2)
                return None

        # Проверка docDefaults
        spacing = _first_xpath(self._default_ppr, './*[local-name()="spacing"]')
        line_val = _local_attr(spacing, "line")
        line_rule = _local_attr(spacing, "lineRule") or "auto"
        if line_val and line_val.isdigit() and line_rule == "auto":
            return round(int(line_val) / 240.0, 2)

        return 1.0

    def get_first_line_indent_cm(self, paragraph: Paragraph) -> float:
        pf = paragraph.paragraph_format
        if pf.first_line_indent is not None:
            return round(pf.first_line_indent.cm, 2) + 0.0

        for st in self._iter_style_chain(paragraph.style):
            if st.paragraph_format.first_line_indent is not None:
                return round(st.paragraph_format.first_line_indent.cm, 2) + 0.0

        ind = _first_xpath(self._default_ppr, './*[local-name()="ind"]')
        first_line = _local_attr(ind, "firstLine")
        if first_line and first_line.lstrip("-").isdigit():
            return round(int(first_line) / TWIPS_PER_CM, 2) + 0.0
        hanging = _local_attr(ind, "hanging")
        if hanging and hanging.isdigit():
            return round(-int(hanging) / TWIPS_PER_CM, 2) + 0.0

        return 0.0

    def get_alignment(self, paragraph: Paragraph) -> str:
        if paragraph.alignment is not None:
            return ALIGNMENT_MAP.get(paragraph.alignment, "left")

        for st in self._iter_style_chain(paragraph.style):
            if st.paragraph_format.alignment is not None:
                return ALIGNMENT_MAP.get(st.paragraph_format.alignment, "left")

        jc = _first_xpath(self._default_ppr, './*[local-name()="jc"]')
        val = _local_attr(jc, "val")
        if val:
            return XML_ALIGN_MAP.get(val.lower(), "left")

        return "left"

    def _get_paragraph_spacing_pt(self, paragraph: Paragraph, side: str) -> float:
        """Возвращает 'before' или 'after' в пунктах с наследования."""
        attr_name = f"space_{side}"
        pf = paragraph.paragraph_format
        val = getattr(pf, attr_name, None)
        if val is not None:
            return round(val.pt, 1)

        for st in self._iter_style_chain(paragraph.style):
            st_val = getattr(st.paragraph_format, attr_name, None)
            if st_val is not None:
                return round(st_val.pt, 1)

        spacing = _first_xpath(self._default_ppr, './*[local-name()="spacing"]')
        raw = _local_attr(spacing, side)
        if raw and raw.isdigit():
            return round(int(raw) / 20.0, 1)  # 1 пт = 20 twips

        return 0.0

    def get_space_before_pt(self, paragraph: Paragraph) -> float:
        return self._get_paragraph_spacing_pt(paragraph, "before")

    def get_space_after_pt(self, paragraph: Paragraph) -> float:
        return self._get_paragraph_spacing_pt(paragraph, "after")


_WORD_RE = re.compile(r"[а-яА-ЯёЁa-zA-Z]{2,}")

# !! Не работает нужно будет исправить (работает)
def is_math_symbol_run(text: str, font_name: str | None) -> bool:
    """Пропуск Cambria Math/Symbol, если во фрагменте только мат. знаки (≤, 𝑥, ∞), а не слова."""
    if not font_name:
        return False
    if font_name.lower() in ("cambria math", "symbol"):
        return _WORD_RE.search(text) is None
    return False