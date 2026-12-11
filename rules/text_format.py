from typing import Any

from models import Issue, LoadedDocument
from style_resolver import StyleResolver, is_math_symbol_run

ALIGN_RU = {
    "left": "по левому краю",
    "center": "по центру",
    "right": "по правому краю",
    "justify": "по ширине",
}


def _snippet(text: str, max_len: int = 40) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= max_len else clean[:max_len] + "..."


def check_text_format(
    doc: LoadedDocument,
    config: dict[str, Any],
    resolver: StyleResolver,
    roles: dict[int, str],
) -> list[Issue]:
    cfg = config.get("text_formatting", {})
    if not cfg.get("enabled", False):
        return []

    issues: list[Issue] = []

    para_spacing_cfg = cfg.get("paragraph_spacing_pt") or {}
    before_cfg = para_spacing_cfg.get("before") or {}
    after_cfg = para_spacing_cfg.get("after") or {}

    allowed_fonts = [f.lower() for f in cfg.get("allowed_fonts", [])]
    allowed_fonts_display = ", ".join(cfg.get("allowed_fonts", []))

    size_cfg = cfg.get("font_size_pt") or {}
    min_size = size_cfg.get("min")
    max_size = size_cfg.get("max")

    spacing_cfg = cfg.get("line_spacing") or {}
    min_spacing = spacing_cfg.get("min")
    max_spacing = spacing_cfg.get("max")

    indent_cfg = cfg.get("first_line_indent_cm") or {}
    indent_required = indent_cfg.get("required")  # True / False / None
    min_indent = indent_cfg.get("min")
    max_indent = indent_cfg.get("max")

    expected_align = cfg.get("alignment")
    require_black = bool(cfg.get("require_black_color", False))

    for block in doc.blocks:
        if roles.get(block.index) != "text" or block.paragraph is None:
            continue

        para = block.paragraph
        label = f'Абзац "{_snippet(block.text)}"'

        # 1. Шрифт, размер и цвет (Без дублей)
        bad_fonts: set[str] = set()
        bad_sizes: set[float] = set()
        bad_colors: set[str] = set()

        for run in para.runs:
            if not run.text or not run.text.strip():
                continue

            if allowed_fonts:
                font_name = resolver.get_run_font_name(run, para)
                if not is_math_symbol_run(run.text, font_name):
                    if font_name is None or font_name.lower() not in allowed_fonts:
                        bad_fonts.add(font_name or "не определен")

            if min_size is not None or max_size is not None:
                size_pt = resolver.get_run_font_size(run, para)
                if size_pt is not None:
                    too_small = min_size is not None and size_pt < (min_size - 0.1)
                    too_large = max_size is not None and size_pt > (max_size + 0.1)
                    if too_small or too_large:
                        bad_sizes.add(size_pt)

            if require_black:
                color = resolver.get_run_color_hex(run, para)
                if color not in ("AUTO", "000000"):
                    bad_colors.add(f"#{color}")

        if bad_fonts:
            found = ", ".join(sorted(bad_fonts))
            issues.append(
                Issue(
                    page=block.page,
                    rule_id="text.font",
                    message=f"{label}: шрифт {found} (допустимо: {allowed_fonts_display})",
                )
            )

        if bad_sizes:
            found = ", ".join(f"{s:g} пт" for s in sorted(bad_sizes))
            req = f"{min_size} пт" if min_size == max_size else f"от {min_size} до {max_size} пт"
            issues.append(
                Issue(
                    page=block.page,
                    rule_id="text.font_size",
                    message=f"{label}: размер шрифта {found} (требуется {req})",
                )
            )

        if bad_colors:
            issues.append(
                Issue(
                    page=block.page,
                    rule_id="text.color",
                    message=f"{label}: цвет текста {', '.join(sorted(bad_colors))} (требуется черный)",
                )
            )

        # 2. Межстрочный интервал
        if min_spacing is not None or max_spacing is not None:
            spacing = resolver.get_line_spacing(para)
            if spacing is None:
                issues.append(
                    Issue(
                        page=block.page,
                        rule_id="text.line_spacing",
                        message=f"{label}: задан фиксированный межстрочный интервал вместо множителя",
                    )
                )
            else:
                too_small = min_spacing is not None and spacing < (min_spacing - 0.02)
                too_large = max_spacing is not None and spacing > (max_spacing + 0.02)
                if too_small or too_large:
                    issues.append(
                        Issue(
                            page=block.page,
                            rule_id="text.line_spacing",
                            message=(
                                f"{label}: межстрочный интервал {spacing} "
                                f"(допустимо от {min_spacing} до {max_spacing})"
                            ),
                        )
                    )

        # 3. Красная строка включен / запрещена / диапазон
        if indent_required is not None:
            indent_cm = resolver.get_first_line_indent_cm(para)
            if indent_required:
                too_small = min_indent is not None and indent_cm < (min_indent - 0.05)
                too_large = max_indent is not None and indent_cm > (max_indent + 0.05)
                if too_small or too_large:
                    issues.append(
                        Issue(
                            page=block.page,
                            rule_id="text.first_line_indent",
                            message=(
                                f"{label}: красная строка {indent_cm} см "
                                f"(требуется от {min_indent} до {max_indent} см)"
                            ),
                        )
                    )
            else:
                if abs(indent_cm) > 0.05:
                    issues.append(
                        Issue(
                            page=block.page,
                            rule_id="text.first_line_indent",
                            message=f"{label}: есть красная строка {indent_cm} см (по требованиям быть не должно)",
                        )
                    )

        # 4. Выравнивание
        if expected_align:
            actual_align = resolver.get_alignment(para)
            if actual_align != str(expected_align).lower():
                issues.append(
                    Issue(
                        page=block.page,
                        rule_id="text.alignment",
                        message=(
                            f"{label}: выравнивание {ALIGN_RU.get(actual_align, actual_align)} "
                            f"(требуется {ALIGN_RU.get(expected_align, expected_align)})"
                        ),
                    )
                )

        # 5. Интервалы перед и после абзаца
        for side_label, bounds, actual_pt, rule_key in (
            ("перед абзацем", before_cfg, resolver.get_space_before_pt(para), "text.space_before"),
            ("после абзаца", after_cfg, resolver.get_space_after_pt(para), "text.space_after"),
        ):
            if not bounds:
                continue
            min_pt = bounds.get("min")
            max_pt = bounds.get("max")
            too_small = min_pt is not None and actual_pt < (min_pt - 0.2)
            too_large = max_pt is not None and actual_pt > (max_pt + 0.2)
            if too_small or too_large:
                req = f"{min_pt} пт" if min_pt == max_pt else f"от {min_pt} до {max_pt} пт"
                issues.append(
                    Issue(
                        page=block.page,
                        rule_id=rule_key,
                        message=f"{label}: интервал {side_label} {actual_pt:g} пт (требуется {req})",
                    )
                )

    return issues