import re
from typing import Any

from models import DocBlock, LoadedDocument

URL_RE = re.compile(r"^\s*https?://\S+\s*$", re.IGNORECASE)
CAPTION_HINT_RE = re.compile(r"^\s*(рис\.?|рисунок|таблица)\s*\d*", re.IGNORECASE)


def classify_blocks(doc: LoadedDocument, config: dict[str, Any]) -> dict[int, str]:
    """
    Возвращает словарь {block.index: role}, где role одно из:
    'title', 'empty', 'table', 'image', 'formula_only', 'heading',
    'code_marker', 'link', 'code', 'caption', 'text'.
    """
    report_cfg = config.get("report", {})
    has_title = bool(report_cfg.get("has_title_page", True))
    title_marker_raw = report_cfg.get("title_page_marker")
    title_marker_re = re.compile(title_marker_raw, re.IGNORECASE) if title_marker_raw else None

    heading_patterns = [
        re.compile(p, re.IGNORECASE)
        for p in config.get("headings", {}).get("patterns", [])
    ]

    code_cfg = config.get("code_blocks", {})
    code_markers = [m.lower() for m in code_cfg.get("start_markers", ["листинг", "исходный код"])]

    caption_patterns = [
        re.compile(p, re.IGNORECASE)
        for p in config.get("images", {}).get("caption_patterns", [])
    ]

    # Поиск границы титульного листа: либо по маркеру, либо по 1 странице
    body_start_idx = 0
    if has_title:
        marker_idx = None
        if title_marker_re:
            for i, b in enumerate(doc.blocks):
                if b.kind == "paragraph" and title_marker_re.match(b.text.strip()):
                    marker_idx = i
                    break
        if marker_idx is not None:
            body_start_idx = marker_idx
        else:
            for i, b in enumerate(doc.blocks):
                if b.page > 1:
                    body_start_idx = i
                    break

    roles: dict[int, str] = {}
    in_code = False
    in_docstring = False

    for i, b in enumerate(doc.blocks):
        if has_title and i < body_start_idx:
            roles[b.index] = "title"
            continue

        if b.kind == "table":
            in_code = False
            in_docstring = False
            roles[b.index] = "table"
            continue

        if b.has_image:
            in_code = False
            in_docstring = False
            roles[b.index] = "image"
            continue

        text = b.text.strip()

        if b.is_empty:
            roles[b.index] = "empty"
            continue

        if b.has_formula and not text:
            in_code = False
            in_docstring = False
            roles[b.index] = "formula_only"
            continue

        # Если внутри многострочного комментария кода не выходит из зоны кода
        if in_code and in_docstring:
            if (text.count('"""') % 2 == 1) or (text.count("'''") % 2 == 1):
                in_docstring = False
            roles[b.index] = "code"
            continue

        is_code_marker = any(m in text.lower() for m in code_markers) and len(text) < 60
        is_heading = (
            any(p.match(text) for p in heading_patterns)
            or (b.paragraph is not None and b.paragraph.style.name.startswith("Heading"))
        )

        if is_code_marker:
            in_code = True
            in_docstring = False
            roles[b.index] = "code_marker"
            continue

        if is_heading:
            in_code = False
            in_docstring = False
            roles[b.index] = "heading"
            continue

        if URL_RE.match(text):
            roles[b.index] = "link"
            continue

        is_caption = (
            any(p.match(text) for p in caption_patterns)
            or (CAPTION_HINT_RE.match(text) is not None and len(text) < 120)
        )
        if is_caption:
            in_code = False
            in_docstring = False
            roles[b.index] = "caption"
            continue

        if in_code:
            if (text.count('"""') % 2 == 1) or (text.count("'''") % 2 == 1):
                in_docstring = True
            roles[b.index] = "code"
        else:
            roles[b.index] = "text"

    return roles