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

    code_lines_count = 0
    bad_fonts_by_page: dict[int, set[str]] = defaultdict(set)
    bad_sizes_by_page: dict[int, set[float]] = defaultdict(set)

    for block in doc.blocks:
        if roles.get(block.index) != "code" or block.paragraph is None:
            continue

        code_lines_count += 1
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

    if require_one and code_lines_count == 0:
        issues.append(
            Issue(
                page=None,
                rule_id="code.missing",
                message="В документе не найден листинг кода программы",
            )
        )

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

    return issues