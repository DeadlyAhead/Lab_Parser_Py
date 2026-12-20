from collections import defaultdict
from typing import Any

from models import Issue, LoadedDocument
from style_resolver import StyleResolver, is_math_symbol_run


def check_code_blocks(
    doc: LoadedDocument,
    config: dict[str, Any],
    resolver: StyleResolver,
    roles: dict[int, str],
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

    listings: list[list[int]] = []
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

    # Проверка блока кода по ключевым моментам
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

    for num, block_indices in enumerate(listings, start=1):
        first_idx = block_indices[0]
        start_page = doc.blocks[first_idx].page

        # Проверка заголовка "Листинг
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

        # Проверка блока документирования (""" или ''') в начале листинга
        if require_docblock:
            head_texts = [doc.blocks[i].text.strip() for i in block_indices[:5]]
            has_doc = any('"""' in t or "'''" in t for t in head_texts)
            if not has_doc:
                issues.append(
                    Issue(
                        page=start_page,
                        rule_id="code.missing_docstring",
                        message=f"Листинг №{num}: отсутствует блок документирования (\"\"\" ... \"\"\")",
                    )
                )

    return issues