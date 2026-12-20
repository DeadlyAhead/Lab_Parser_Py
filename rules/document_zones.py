import re
from typing import Any

from models import LoadedDocument
from style_resolver import StyleResolver

URL_RE = re.compile(r"^\s*https?://\S+\s*$", re.IGNORECASE)
CAPTION_HINT_RE = re.compile(r"^\s*(рис\.?|рисунок|таблица)\s*\d*", re.IGNORECASE)

PYTHON_START_RE = re.compile(
    r"^\s*(import\s+|from\s+\w+\s+import|def\s+\w+|class\s+\w+|"
    r"if\s+.+:|elif\s+.+:|else\s*:|for\s+.+\s+in\s+|while\s+.+:|"
    r"try\s*:|except\b|finally\s*:|with\s+.+:|return\b|break\b|continue\b|"
    r"print\s*\(|#\s*)"
)
PYTHON_ASSIGN_RE = re.compile(
    r"^\s*[a-zA-Z_]\w*\s*(?::\s*\w+\s*)?(?:=|\+=|-=|\*=|/=)\s*.+"
)
PYTHON_CALL_RE = re.compile(
    r"\b(?:input|int|float|str|len|range|list|dict|set|abs|round|math\.\w+|re\.\w+)\s*\("
)
PYTHON_GENERIC_CALL_RE = re.compile(r"^\s*[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*\s*\([^)]*\)\s*$")

def _is_code_font_paragraph(block, resolver: StyleResolver | None, code_fonts: set[str]) -> bool:
    """Проверяет, оформлен ли абзац моноширинным шрифтом из списка допустимых для кода."""
    if resolver is None or block.paragraph is None or not code_fonts:
        return False
    checked = 0
    for run in block.paragraph.runs:
        if not run.text or not run.text.strip():
            continue
        font = resolver.get_run_font_name(run, block.paragraph)
        if not font or font.lower() not in code_fonts:
            return False
        checked += 1
    return checked > 0


def is_likely_python_line(
    block,
    resolver: StyleResolver | None,
    code_fonts: set[str],
) -> bool:
    text = block.text.strip()
    if not text:
        return False

    # 1. Многострочный блок
    if "\n" in text:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        code_hits = sum(
            1
            for ln in lines
            if PYTHON_START_RE.match(ln)
            or (PYTHON_ASSIGN_RE.match(ln) and not ln.endswith("."))
            or PYTHON_CALL_RE.search(ln)
            or PYTHON_GENERIC_CALL_RE.match(ln)
        )
        return code_hits >= 2

    if len(text) > 200:
        return False

    if text.startswith('"""') or text.startswith("'''"):
        return True
    if PYTHON_START_RE.match(text):
        return True
    if PYTHON_ASSIGN_RE.match(text) and not text.endswith("."):
        return True
    if PYTHON_CALL_RE.search(text):
        return True
    if PYTHON_GENERIC_CALL_RE.match(text):
        return True

    # 2. Признаки кода

    # 2. Признаки кода
    score = 0
    if _is_code_font_paragraph(block, resolver, code_fonts):
        score += 2
    if block.text.startswith(("    ", "\t", "\u00a0\u00a0")):
        score += 1
    if any(ch in text for ch in ("(", ")", "[", "]", "==", "!=", "**", "_")):
        score += 1

    return score >= 2


def matches_header_prefixes(text: str, prefixes: list[str], allow_substring: bool = False) -> bool:
    """Проверяет, является ли короткая строка заголовком по основам слов из словаря."""
    if not prefixes:
        return False
    cleaned = re.sub(r"^\s*\d+[\.\)]\s*", "", text.strip())
    cleaned = cleaned.rstrip(":.：").strip().lower()
    if not cleaned or len(cleaned) > 65 or len(cleaned.split()) > 6:
        return False
    if allow_substring:
        return any(p.lower() in cleaned for p in prefixes)
    return any(cleaned.startswith(p.lower()) for p in prefixes)


def classify_blocks(
    doc: LoadedDocument,
    config: dict[str, Any],
    resolver: StyleResolver | None = None,
) -> dict[int, str]:
    """
    Возвращает словарь {block.index: role}, где role одно из:
    'title', 'empty', 'table', 'image', 'formula_only', 'heading',
    'code_marker', 'link', 'code', 'caption', 'text'.
    """
    report_cfg = config.get("report", {})
    has_title = bool(report_cfg.get("has_title_page", True))
    title_marker_raw = report_cfg.get("title_page_marker")
    title_marker_re = re.compile(title_marker_raw, re.IGNORECASE) if title_marker_raw else None

    dicts = config.get("_dictionaries", {})
    dict_headers = dicts.get("headers", {})

    heading_patterns = [
        re.compile(p, re.IGNORECASE)
        for p in config.get("headings", {}).get("patterns", [])
    ]
    all_header_prefixes: list[str] = []
    for key, pref_list in dict_headers.items():
        if key != "listing":
            all_header_prefixes.extend(pref_list)

    code_cfg = config.get("code_blocks", {})
    code_enabled = bool(code_cfg.get("enabled", False))
    code_markers = [
        m.lower()
        for m in (dict_headers.get("listing") or code_cfg.get("start_markers", ["листинг", "исходный код"]))
    ]
    code_fonts = {f.lower() for f in code_cfg.get("allowed_fonts", [])}

    caption_patterns = [
        re.compile(p, re.IGNORECASE)
        for p in config.get("images", {}).get("caption_patterns", [])
    ]

    # Граница тутульного по "ЦЕЛЬ РАБОТЫ", либо по 1 странице
    body_start_idx = 0
    if has_title:
        marker_idx = None
        goal_prefixes = dict_headers.get("goal", [])
        # 1. Маркер
        if title_marker_re:
            for i, b in enumerate(doc.blocks):
                if b.kind == "paragraph" and title_marker_re.match(b.text.strip()):
                    marker_idx = i
                    break
        # 2. Если нет, то словарь
        if marker_idx is None:
            for i, b in enumerate(doc.blocks):
                if b.kind == "paragraph" and b.page > 1 and matches_header_prefixes(b.text.strip(), goal_prefixes):
                    marker_idx = i
                    break
        # 3. По началу второй страницы
        if marker_idx is not None:
            body_start_idx = marker_idx
        else:
            for i, b in enumerate(doc.blocks):
                if b.page > 1:
                    body_start_idx = i
                    break

    roles: dict[int, str] = {}
    auto_code_indices: set[int] = set()
    in_code = False
    code_mode = ""  # "explicit" маркер или docstring "auto" только шрифт
    in_docstring = False
    was_in_code_box = False

    for i, b in enumerate(doc.blocks):
        if has_title and i < body_start_idx:
            roles[b.index] = "title"
            continue

        if was_in_code_box and not b.in_code_box:
         in_code = False
         in_docstring = False
         was_in_code_box = False

        if b.in_code_box:
            was_in_code_box = True
            if b.is_empty:
                roles[b.index] = "empty"
            else:
                in_code = True
                code_mode = "explicit"
                roles[b.index] = "code"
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

        # маркер для многострочки """ ... """ или ''' ... '''
        if in_code and in_docstring:
            if (text.count('"""') % 2 == 1) or (text.count("'''") % 2 == 1):
                in_docstring = False
            roles[b.index] = "code"
            continue

        is_code_marker = matches_header_prefixes(text, code_markers, allow_substring=True)
        is_heading = (
            any(p.match(text) for p in heading_patterns)
            or matches_header_prefixes(text, all_header_prefixes)
            or (
                b.paragraph is not None
                and b.paragraph.style is not None
                and b.paragraph.style.name.startswith("Heading")
            )
        )

        if is_code_marker:
            in_code = True
            code_mode = "explicit"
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

        # Начало блок документирования без Листинг
        if code_enabled and (text.startswith('"""') or text.startswith("'''")):
            in_code = True
            code_mode = "explicit"
            if (text.count('"""') % 2 == 1) or (text.count("'''") % 2 == 1):
                in_docstring = True
            roles[b.index] = "code"
            continue

        # определение по синтаксису Python или моноширинному шрифту если нет ни Листинга, ни docstring
        if code_enabled and not in_code and is_likely_python_line(b, resolver, code_fonts):
            in_code = True
            code_mode = "auto"
            roles[b.index] = "code"
            auto_code_indices.add(b.index)
            continue

        if in_code:
            # Выход из кода если дальше щрифт
            if code_mode == "auto" and not is_likely_python_line(b, resolver, code_fonts):
                in_code = False
                roles[b.index] = "text"
            else:
                roles[b.index] = "code"
                if code_mode == "auto":
                    auto_code_indices.add(b.index)
        else:
            roles[b.index] = "text"

    # Редфлаг по случайным одиночным авто-строкам
    group: list[Any] = []
    for b in doc.blocks:
        r = roles.get(b.index)
        if r == "code" and b.index in auto_code_indices:
            group.append(b)
        elif r == "empty" and group:
            continue
        else:
            if len(group) == 1 and "\n" not in group[0].text:
                roles[group[0].index] = "text"
            group = []
    if len(group) == 1 and "\n" not in group[0].text:
        roles[group[0].index] = "text"

    return roles