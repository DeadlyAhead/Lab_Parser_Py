from collections import defaultdict
from pathlib import Path
from typing import Any

from models import Issue


def _format_page_header(page: int, has_title_page: bool, zero_based_after_title: bool) -> str:
    if has_title_page and page == 1:
        return "Титульная страница:"
    display_num = (page - 1) if (has_title_page and zero_based_after_title) else page
    return f"{display_num} страница:"


def write_report(
    issues: list[Issue],
    total_pages: int,
    config: dict[str, Any],
    output_path: str | None = None,
) -> Path:
    report_cfg = config.get("report", {})
    out_file = Path(output_path or report_cfg.get("output_file", "Отчет.txt"))
    has_title = bool(report_cfg.get("has_title_page", True))
    # True -> "Титульная страница", затем "1 страница"; False -> "Титульная страница", затем "2 страница"
    zero_based = bool(report_cfg.get("number_from_one_after_title", False))

    fatal_issues: list[Issue] = []
    general_issues: list[Issue] = []
    by_page: dict[int, list[Issue]] = defaultdict(list)

    for issue in issues:
        if issue.severity == "fatal":
            fatal_issues.append(issue)
        elif issue.page is None:
            general_issues.append(issue)
        else:
            by_page[issue.page].append(issue)

    lines: list[str] = []

    if fatal_issues:
        lines.append("КРИТИЧЕСКИЕ ОШИБКИ (требуется доработка):")
        for err in fatal_issues:
            page_hint = f" (стр. {err.page})" if err.page is not None else ""
            lines.append(f"- {err.message}{page_hint}")
        lines.append("")

    if general_issues:
        lines.append("Общие требования к документу:")
        for err in general_issues:
            lines.append(f"- {err.message}")
        lines.append("")

    for page in range(1, total_pages + 1):
        lines.append(_format_page_header(page, has_title, zero_based))
        page_errors = by_page.get(page, [])
        if not page_errors:
            lines.append("- Ошибок не обнаружено")
        else:
            for err in page_errors:
                lines.append(f"- {err.message}")
        lines.append("")

    out_file.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return out_file