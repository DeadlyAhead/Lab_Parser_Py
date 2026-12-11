import argparse
from pathlib import Path
from typing import Any

import yaml

from doc_loader import load_document
from models import Issue, LoadedDocument
from reporter import write_report
from rules.page_numbering import check_page_numbering
from rules.page_setup import check_page_setup
from rules.code_blocks import check_code_blocks
from rules.document_zones import classify_blocks
from rules.page_numbering import check_page_numbering
from rules.page_setup import check_page_setup
from rules.text_format import check_text_format
from style_resolver import StyleResolver
from rules.images import check_images
from rules.goal_conclusion import check_goal_and_conclusion


def load_config(config_path: str) -> dict[str, Any]:
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Файл настроек не найден: {path}")
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def run_checks(doc: LoadedDocument, config: dict[str, Any]) -> list[Issue]:
    resolver = StyleResolver(doc.docx)
    roles = classify_blocks(doc, config)

    issues: list[Issue] = []
    issues.extend(check_page_setup(doc, config))
    issues.extend(check_page_numbering(doc, config))
    issues.extend(check_text_format(doc, config, resolver, roles))
    issues.extend(check_code_blocks(doc, config, resolver, roles))
    issues.extend(check_goal_and_conclusion(doc, config, roles))
    issues.extend(check_images(doc, config, resolver, roles))
    return issues


def print_debug_map(doc: LoadedDocument) -> None:
    print(f"Файл: {doc.path}")
    print(f"Страниц: {doc.total_pages} (источник: {doc.pagination_source})")
    print("-" * 70)
    for b in doc.blocks:
        flags = []
        if b.kind == "table":
            flags.append("TABLE")
        if b.has_image:
            flags.append("IMG")
        if b.has_formula:
            flags.append("FORMULA")
        if b.is_empty:
            flags.append("EMPTY")
        tag = f"[{', '.join(flags)}]" if flags else "[TEXT]"
        snippet = b.text.replace("\n", " ").strip()[:55]
        print(f"Стр. {b.page:>2} | #{b.index:>3} | {tag:<16} | {snippet}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Проверка оформления .docx по файлу настроек")
    parser.add_argument("docx", help="Путь к проверяемому .docx файлу")
    parser.add_argument("config", help="Путь к файлу настроек (.yaml)")
    parser.add_argument("-o", "--output", help="Путь к выходному файлу отчета")
    parser.add_argument("--no-word", action="store_true", help="Не запускать MS Word (только XML)")
    parser.add_argument("--debug", action="store_true", help="Вывести карту блоков в консоль")
    args = parser.parse_args()

    config = load_config(args.config)
    doc = load_document(args.docx, use_word=not args.no_word)

    if args.debug:
        print_debug_map(doc)

    issues = run_checks(doc, config)
    report_path = write_report(issues, doc.total_pages, config, output_path=args.output)
    print(f"\nГотово. Отчет сохранен в: {report_path.resolve()}")


if __name__ == "__main__":
    main()