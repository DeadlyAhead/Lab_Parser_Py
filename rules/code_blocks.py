import re
from collections import defaultdict
from typing import Any

from models import Issue, LoadedDocument
from style_resolver import StyleResolver, is_math_symbol_run

PATRONYMIC_RE = re.compile(r"(?:ович|евич|ич|овна|евна|ична|инична)$", re.IGNORECASE)


def _get_listing_lines(
    doc: LoadedDocument,
    roles: dict[int, str],
    first_idx: int,
    last_idx: int,
) -> list[tuple[str, int]]:
    """Собирает все строки листинга (включая пустые абзацы и переносы Shift+Enter) с номером страницы."""
    raw_lines: list[tuple[str, int]] = []
    for idx in range(first_idx, last_idx + 1):
        block = doc.blocks[idx]
        role = roles.get(block.index)
        if role == "empty":
            raw_lines.append(("", block.page))
        elif role == "code":
            normalized = block.text.replace("\r\n", "\n").replace("\r", "\n")
            for ln in normalized.split("\n"):
                raw_lines.append((ln, block.page))
    return raw_lines


def _find_docstring(
    raw_lines: list[tuple[str, int]],
) -> tuple[int, int, str, int] | None:
    """
    Ищет блок документирования (\"\"\" ... \"\"\" или ''' ... ''') в начале листинга.
    Возвращает (start_idx, end_idx, doc_text, empty_lines_count) или None.
    """
    start_idx = None
    delim = None
    non_empty_seen = 0

    for idx, (text, _) in enumerate(raw_lines):
        stripped = text.strip()
        if not stripped:
            continue
        non_empty_seen += 1
        if stripped.startswith('"""'):
            start_idx = idx
            delim = '"""'
            break
        if stripped.startswith("'''"):
            start_idx = idx
            delim = "'''"
            break
        if non_empty_seen >= 5:
            break

    if start_idx is None or delim is None:
        return None

    first_line = raw_lines[start_idx][0]
    first_pos = first_line.find(delim)
    after_open = first_line[first_pos + 3 :]

    # открывающие и закрывающие кавычки на одной строке
    if delim in after_open:
        end_pos = after_open.find(delim)
        return start_idx, start_idx, after_open[:end_pos], 0

    end_idx = None
    inner_lines: list[str] = []
    if after_open.strip():
        inner_lines.append(after_open)

    for idx in range(start_idx + 1, len(raw_lines)):
        line_text = raw_lines[idx][0]
        if delim in line_text:
            end_idx = idx
            before_close = line_text[: line_text.find(delim)]
            if before_close.strip():
                inner_lines.append(before_close)
            break
        inner_lines.append(line_text)

    if end_idx is None:
        end_idx = len(raw_lines) - 1

    # Подсчет внутренних разделителейи убрать пробелы до
    trimmed = list(inner_lines)
    while trimmed and not trimmed[0].strip():
        trimmed.pop(0)
    while trimmed and not trimmed[-1].strip():
        trimmed.pop()

    empty_lines_count = sum(1 for ln in trimmed if not ln.strip())
    return start_idx, end_idx, "\n".join(inner_lines), empty_lines_count


def _extract_surname_candidates(title_fio: str | None) -> tuple[list[str], str]:
    """Выделяет фамилию с титульного листа (без инициалов и отчества)."""
    if not title_fio:
        return [], ""

    raw = title_fio.strip()
    norm = raw.lower().replace("ё", "е")
    no_initials = re.sub(r"\b[а-яa-z]\.", " ", norm)
    words = [w for w in re.findall(r"[а-яa-z]+", no_initials) if len(w) >= 2]
    if not words:
        words = re.findall(r"[а-яa-z]+", no_initials)
    if not words:
        return [], raw

    if len(words) == 1:
        return [words[0]], words[0].capitalize()

    if len(words) == 3:
        if PATRONYMIC_RE.search(words[2]):
            return [words[0]], words[0].capitalize()
        if PATRONYMIC_RE.search(words[1]):
            return [words[2]], words[2].capitalize()

    return [words[0], words[-1]], raw


def check_code_blocks(
    doc: LoadedDocument,
    config: dict[str, Any],
    resolver: StyleResolver,
    roles: dict[int, str],
    title_fio: str | None = None,
) -> list[Issue]:
    cfg = config.get("code_blocks", {})
    if not cfg.get("enabled", False):
        return []

    issues: list[Issue] = []
    allowed_fonts = [f.lower() for f in cfg.get("allowed_fonts", [])]
    allowed_fonts_display = ", ".join(cfg.get("allowed_fonts", []))

    size_cfg = cfg.get("font_size_pt") or {}
    min_size = size_cfg.get("min")
    max_size = size_cfg.get("max")
    require_one = bool(cfg.get("require_at_least_one", False))
    fatal_missing = bool(cfg.get("fatal_if_missing", True))

    bad_fonts_by_page: dict[int, set[str]] = defaultdict(set)
    bad_sizes_by_page: dict[int, set[float]] = defaultdict(set)

    for block in doc.blocks:
        if roles.get(block.index) != "code" or block.paragraph is None:
            continue

        para = block.paragraph

        for run in para.runs:
            if not run.text or not run.text.strip():
                continue

            if allowed_fonts:
                font_name = resolver.get_run_font_name(run, para)
                if not is_math_symbol_run(run.text, font_name):
                    if font_name is None or font_name.lower() not in allowed_fonts:
                        bad_fonts_by_page[block.page].add(font_name or "не определен")

            if min_size is not None or max_size is not None:
                size_pt = resolver.get_run_font_size(run, para)
                if size_pt is not None:
                    too_small = min_size is not None and size_pt < (min_size - 0.1)
                    too_large = max_size is not None and size_pt > (max_size + 0.1)
                    if too_small or too_large:
                        bad_sizes_by_page[block.page].add(size_pt)

    for page, fonts in sorted(bad_fonts_by_page.items()):
        issues.append(
            Issue(
                page=page,
                rule_id="code.font",
                message=(
                    f"Листинг кода: обнаружен недопустимый шрифт ({', '.join(sorted(fonts))}); "
                    f"допустимы: {allowed_fonts_display}"
                ),
            )
        )

    for page, sizes in sorted(bad_sizes_by_page.items()):
        found = ", ".join(f"{s:g} пт" for s in sorted(sizes))
        issues.append(
            Issue(
                page=page,
                rule_id="code.font_size",
                message=(
                    f"Листинг кода: недопустимый размер шрифта ({found}); "
                    f"допустимо от {min_size} до {max_size} пт"
                ),
            )
        )

    listings: list[list[int]] = []  # индексы элементов в doc.blocks
    current: list[int] = []

    for idx, b in enumerate(doc.blocks):
        role = roles.get(b.index)
        if role == "code":
            current.append(idx)
        elif role == "empty" and current:
            # пустая строка внутри кода не разрывает листинг
            continue
        else:
            if current:
                listings.append(current)
                current = []
    if current:
        listings.append(current)

    # Проверяем наличие листингов, Листинга и блок док
    if require_one and not listings:
        issues.append(
            Issue(
                page=None,
                severity="fatal" if fatal_missing else "error",
                rule_id="code.missing",
                message="В документе отсутствует листинг кода программы",
            )
        )

    require_header = bool(cfg.get("require_listing_header", True))
    require_docblock = bool(cfg.get("require_docstring", True))
    min_doc_empty = int(cfg.get("min_docstring_empty_lines", 0) or 0)
    check_surname = bool(cfg.get("check_docstring_surname", False))
    require_empty_before_comment = bool(cfg.get("require_empty_line_before_comment", False))

    surname_candidates, surname_display = _extract_surname_candidates(title_fio)

    for num, block_indices in enumerate(listings, start=1):
        first_idx = block_indices[0]
        last_idx = block_indices[-1]
        start_page = doc.blocks[first_idx].page

        # Проверка листинга без empty и link
        if require_header:
            has_header = False
            k = first_idx - 1
            while k >= 0 and roles.get(doc.blocks[k].index) in ("empty", "link"):
                k -= 1
            if k >= 0 and roles.get(doc.blocks[k].index) == "code_marker":
                has_header = True

            if not has_header:
                issues.append(
                    Issue(
                        page=start_page,
                        rule_id="code.missing_header",
                        message=f"Листинг №{num}: отсутствует заголовок «Листинг» перед кодом программы",
                    )
                )

        raw_lines = _get_listing_lines(doc, roles, first_idx, last_idx)
        doc_info = _find_docstring(raw_lines)

        # Проверка блока документирования (""" или ''') в начале листинга
        if require_docblock and doc_info is None:
            issues.append(
                Issue(
                    page=start_page,
                    rule_id="code.missing_docstring",
                    message=f"Листинг №{num}: отсутствует блок документирования (\"\"\" ... \"\"\")",
                )
            )

        if doc_info is not None:
            doc_start, doc_end, doc_text, doc_empty_count = doc_info

            # Минимум пустых строк внутри блока док
            if min_doc_empty > 0 and doc_empty_count < min_doc_empty:
                issues.append(
                    Issue(
                        page=start_page,
                        rule_id="code.docstring_empty_lines",
                        message=(
                            f"Листинг №{num}: в блоке документирования найдено пустых строк: "
                            f"{doc_empty_count} (требуется минимум {min_doc_empty})"
                        ),
                    )
                )

            # Совпадение фамилии с титульным
            if check_surname and surname_candidates:
                doc_words = set(re.findall(r"[а-яa-z]+", doc_text.lower().replace("ё", "е")))
                if not any(cand in doc_words for cand in surname_candidates):
                    issues.append(
                        Issue(
                            page=start_page,
                            rule_id="code.docstring_surname",
                            message=(
                                f"Листинг №{num}: в блоке документирования не найдена фамилия "
                                f"с титульного листа ({surname_display})"
                            ),
                        )
                    )

        # Пустая строка перед комментарием в коде
        if require_empty_before_comment:
            for k, (line_text, line_page) in enumerate(raw_lines):
                if doc_info is not None and doc_start <= k <= doc_end:
                    continue
                stripped = line_text.lstrip()
                if not stripped.startswith("#"):
                    continue
                if k == 0:
                    continue
                prev_stripped = raw_lines[k - 1][0].strip()
                if prev_stripped and not prev_stripped.startswith("#"):
                    snippet = stripped[:45] + ("..." if len(stripped) > 45 else "")
                    issues.append(
                        Issue(
                            page=line_page,
                            rule_id="code.comment_empty_before",
                            message=(
                                f'Листинг №{num}: перед комментарием "{snippet}" '
                                f"отсутствует пустая строка"
                            ),
                        )
                    )

    return issues