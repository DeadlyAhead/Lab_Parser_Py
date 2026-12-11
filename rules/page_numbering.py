import re
from typing import Any

from models import Issue, LoadedDocument

PAGE_FIELD_RE = re.compile(r"\bPAGE\b", re.IGNORECASE)


def _part_has_page_number(header_or_footer) -> bool:
    """Проверка наличия XML-поля PAGE в конкретном колонтитуле."""
    if header_or_footer is None or header_or_footer.is_linked_to_previous:
        return False

    el = header_or_footer._element
    if el is None:
        return False

    # Вариант 1: <w:instrText> PAGE </w:instrText>
    for node in el.xpath('.//*[local-name()="instrText"]'):
        if node.text and PAGE_FIELD_RE.search(node.text):
            return True

    # Вариант 2: <w:fldSimple w:instr="PAGE ..."/>
    for node in el.xpath('.//*[local-name()="fldSimple"]'):
        for attr_name, attr_val in node.attrib.items():
            if attr_name.endswith("instr") and PAGE_FIELD_RE.search(attr_val):
                return True

    return False


def check_page_numbering(doc: LoadedDocument, config: dict[str, Any]) -> list[Issue]:
    cfg = config.get("page_numbering", {})
    if not cfg.get("enabled", False):
        return []

    mode = cfg.get("mode", "required_except_first")
    issues: list[Issue] = []

    sections = doc.docx.sections
    if not sections:
        return []

    # Отслеживаем наследование колонтитулов между разделами
    has_any_main_number = False
    first_page_has_number = False
    prev_main = False
    prev_first = False

    for idx, section in enumerate(sections):
        main_here = (
            _part_has_page_number(section.header)
            or _part_has_page_number(section.footer)
        )
        if idx > 0 and section.header.is_linked_to_previous and section.footer.is_linked_to_previous:
            main_here = prev_main

        if section.different_first_page_header_footer:
            first_here = (
                _part_has_page_number(section.first_page_header)
                or _part_has_page_number(section.first_page_footer)
            )
            if idx > 0 and section.first_page_header.is_linked_to_previous and section.first_page_footer.is_linked_to_previous:
                first_here = prev_first
        else:
            # Если особый колонтитул для 1-й страницы не включен, на ней отображается основной
            first_here = main_here

        if idx == 0:
            first_page_has_number = first_here
        if main_here:
            has_any_main_number = True

        prev_main = main_here
        prev_first = first_here

    if mode == "forbidden":
        if has_any_main_number or first_page_has_number:
            issues.append(
                Issue(
                    page=None,
                    rule_id="page_numbering.forbidden",
                    message="В документе проставлена нумерация страниц (по требованиям нумерация запрещена)",
                )
            )

    elif mode == "required":
        if not has_any_main_number and not first_page_has_number:
            issues.append(
                Issue(
                    page=None,
                    rule_id="page_numbering.missing",
                    message="Отсутствует автоматическая нумерация страниц в колонтитулах",
                )
            )

    elif mode == "required_except_first":
        if not has_any_main_number:
            issues.append(
                Issue(
                    page=None,
                    rule_id="page_numbering.missing",
                    message="Отсутствует автоматическая нумерация страниц на основных страницах документа",
                )
            )
        if first_page_has_number:
            issues.append(
                Issue(
                    page=1,
                    rule_id="page_numbering.on_title",
                    message="На титульной странице отображается номер страницы (включите «Особый колонтитул для первой страницы» и уберите номер)",
                )
            )

    return issues