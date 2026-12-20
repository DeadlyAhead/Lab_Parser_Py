import re
from typing import Any

from models import Issue, LoadedDocument
from style_resolver import StyleResolver

ALIGN_RU = {
    "left": "по левому краю",
    "center": "по центру",
    "right": "по правому краю",
    "justify": "по ширине",
}


def check_images(
    doc: LoadedDocument,
    config: dict[str, Any],
    resolver: StyleResolver,
    roles: dict[int, str],
) -> list[Issue]:
    cfg = config.get("images", {})
    if not cfg.get("enabled", False):
        return []

    issues: list[Issue] = []
    blocks = doc.blocks
    n = len(blocks)

    align_center = bool(cfg.get("align_center", True))
    caption_align_center = bool(cfg.get("caption_align_center", True))
    no_gap_before_caption = bool(cfg.get("no_gap_before_caption", True))
    req_before = cfg.get("empty_lines_before")
    req_after = cfg.get("empty_lines_after")

    caption_patterns = [
        re.compile(p) for p in cfg.get("caption_patterns", [])
    ]
    required_captions = cfg.get("required_captions", [])
    dict_image_types = config.get("_dictionaries", {}).get("image_types", {})

    found_captions: list[str] = []
    i = 0

    while i < n:
        if roles.get(blocks[i].index) != "image":
            i += 1
            continue

        # 1. Склейка подряд идущих абзацев с картинками в одну группу
        group_start = i
        while (
            i + 1 < n
            and roles.get(blocks[i + 1].index) == "image"
            and not blocks[i].text.strip()
            and not blocks[i + 1].text.strip()
        ):
            i += 1
        group_end = i

        first_img = blocks[group_start]
        last_img = blocks[group_end]

        # 2. Выравнивание картинок по центру
        if align_center:
            misaligned_page = None
            bad_align = None
            for k in range(group_start, group_end + 1):
                p = blocks[k].paragraph
                if p is not None:
                    al = resolver.get_alignment(p)
                    if al != "center":
                        misaligned_page = blocks[k].page
                        bad_align = al
                        break
            if misaligned_page is not None:
                issues.append(
                    Issue(
                        page=misaligned_page,
                        rule_id="images.align",
                        message=(
                            f"Рисунок выровнен {ALIGN_RU.get(bad_align, bad_align)} "
                            f"(требуется по центру)"
                        ),
                    )
                )

        # 3. Пустые строки перед картинкой
        if req_before is not None and group_start > 0:
            empty_before = 0
            k = group_start - 1
            while k >= 0 and roles.get(blocks[k].index) == "empty":
                empty_before += 1
                k -= 1

            if k >= 0 and roles.get(blocks[k].index) != "title":
                if empty_before != req_before:
                    issues.append(
                        Issue(
                            page=first_img.page,
                            rule_id="images.empty_before",
                            message=(
                                f"Перед рисунком найдено пустых строк: {empty_before} "
                                f"(требуется: {req_before})"
                            ),
                        )
                    )
        inline_text = last_img.text.strip()
        if inline_text and re.search(r"(рис\.?|рисунок)\s*\d*", inline_text, re.IGNORECASE):
            found_captions.append(inline_text)
            issues.append(
                Issue(
                    page=last_img.page,
                    rule_id="images.inline_caption",
                    message=(
                        f'Подпись "{inline_text[:55]}" находится в одном абзаце с рисунком '
                        f'(перенесите её на новую строку через Enter, а не Shift+Enter)'
                    ),
                )
            )
            i = group_end + 1
            continue

        # 4. Поиск подписи после группы картинок
        gap_count = 0
        k = group_end + 1
        while k < n and roles.get(blocks[k].index) == "empty":
            gap_count += 1
            k += 1

        if k < n and roles.get(blocks[k].index) == "caption":
            cap_block = blocks[k]
            cap_text = cap_block.text.strip()
            found_captions.append(cap_text)

            # 4.1. Отсутствие пустой строки между картинкой и подписью
            if no_gap_before_caption and gap_count > 0:
                issues.append(
                    Issue(
                        page=cap_block.page,
                        rule_id="images.gap_before_caption",
                        message=(
                            f'Между рисунком и подписью "{cap_text}" есть пустая строка '
                            f'(найдено: {gap_count}, требуется: 0)'
                        ),
                    )
                )

            # 4.2. Выравнивание подписи по центру
            if caption_align_center and cap_block.paragraph is not None:
                cap_align = resolver.get_alignment(cap_block.paragraph)
                if cap_align != "center":
                    issues.append(
                        Issue(
                            page=cap_block.page,
                            rule_id="images.caption_align",
                            message=(
                                f'Подпись "{cap_text}" выровнена {ALIGN_RU.get(cap_align, cap_align)} '
                                f'(требуется по центру)'
                            ),
                        )
                    )

            # 4.3. Проверка формата подписи по списку регулярок из конфига
            if caption_patterns and not any(p.match(cap_text) for p in caption_patterns):
                hint = cfg.get("caption_format_hint")
                suffix = f" (допустимо: {hint})" if hint else " допустимым форматам из настроек"
                issues.append(
                    Issue(
                        page=cap_block.page,
                        rule_id="images.caption_format",
                        message=f'Подпись "{cap_text}" не соответствует формату{suffix}',
                    )
                )

            # 4.4. Пустые строки после подписи
            if req_after is not None:
                empty_after = 0
                m = k + 1
                while m < n and roles.get(blocks[m].index) == "empty":
                    empty_after += 1
                    m += 1
                if m < n and empty_after != req_after:
                    issues.append(
                        Issue(
                            page=cap_block.page,
                            rule_id="images.empty_after",
                            message=(
                                f'После подписи "{cap_text}" найдено пустых строк: {empty_after} '
                                f'(требуется: {req_after})'
                            ),
                        )
                    )

            i = k + 1
        else:
            # Подпись не найдена
            if k < n and roles.get(blocks[k].index) == "image":
                issues.append(
                    Issue(
                        page=last_img.page,
                        rule_id="images.missing_caption",
                        message=(
                            "У рисунка отсутствует подпись "
                            "(либо вставлена лишняя пустая строка между двумя скриншотами)"
                        ),
                    )
                )
            else:
                issues.append(
                    Issue(
                        page=last_img.page,
                        rule_id="images.missing_caption",
                        message="У рисунка отсутствует подпись",
                    )
                )
            i = group_end + 1

    # 5. Обязательные картинки по ключевым словам
    captions_lower = [c.lower() for c in found_captions]
    for req in required_captions:
        type_key = req.get("type")
        dict_entry = dict_image_types.get(type_key, {}) if type_key else {}

        name = req.get("name") or dict_entry.get("name", "Обязательный рисунок")
        raw_keywords = req.get("keywords") or dict_entry.get("keywords", [])
        keywords = [kw.lower() for kw in raw_keywords]
        min_count = int(req.get("min_count", 1))
        is_fatal = bool(req.get("fatal", False))

        matched = sum(
            1 for cap in captions_lower if any(kw in cap for kw in keywords)
        )
        if matched < min_count:
            issues.append(
                Issue(
                    page=None,
                    severity="fatal" if is_fatal else "error",
                    rule_id="images.required_missing",
                    message=(
                        f'Не найдено достаточного количества рисунков типа "{name}" '
                        f'(найдено: {matched}, требуется минимум: {min_count})'
                    ),
                )
            )

    return issues