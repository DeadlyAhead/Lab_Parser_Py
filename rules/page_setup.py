from typing import Any

from docx.enum.section import WD_ORIENT

from models import Issue, LoadedDocument

PAPER_SIZES_MM: dict[str, tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "LETTER": (215.9, 279.4),
}

MARGIN_LABELS: dict[str, tuple[str, str]] = {
    "left": ("left_margin", "Левое поле"),
    "right": ("right_margin", "Правое поле"),
    "top": ("top_margin", "Верхнее поле"),
    "bottom": ("bottom_margin", "Нижнее поле"),
}


def check_page_setup(doc: LoadedDocument, config: dict[str, Any]) -> list[Issue]:
    cfg = config.get("page_setup", {})
    if not cfg.get("enabled", False):
        return []

    issues: list[Issue] = []
    sections = doc.docx.sections
    multi_section = len(sections) > 1

    expected_paper = cfg.get("paper_size")
    expected_orient = cfg.get("orientation")
    margins_cfg = cfg.get("margins_mm", {})

    for idx, section in enumerate(sections, start=1):
        prefix = f"[Раздел {idx}] " if multi_section else ""

        w_mm = round(section.page_width.mm, 1) if section.page_width else None
        h_mm = round(section.page_height.mm, 1) if section.page_height else None

        # 1. Размер бумаги (A4 и т.д.)
        if expected_paper and w_mm and h_mm:
            target = PAPER_SIZES_MM.get(str(expected_paper).upper())
            if target:
                short_side, long_side = sorted((w_mm, h_mm))
                if abs(short_side - target[0]) > 1.5 or abs(long_side - target[1]) > 1.5:
                    issues.append(
                        Issue(
                            page=None,
                            rule_id="page_setup.paper_size",
                            message=(
                                f"{prefix}Размер бумаги {w_mm}x{h_mm} мм "
                                f"(требуется {expected_paper}: {target[0]}x{target[1]} мм)"
                            ),
                        )
                    )

        # 2. Ориентация страницы
        if expected_orient:
            is_landscape = (
                section.orientation == WD_ORIENT.LANDSCAPE
                or (w_mm is not None and h_mm is not None and w_mm > h_mm)
            )
            actual_orient = "landscape" if is_landscape else "portrait"
            if actual_orient != str(expected_orient).lower():
                orient_ru = {"portrait": "книжная", "landscape": "альбомная"}
                issues.append(
                    Issue(
                        page=None,
                        rule_id="page_setup.orientation",
                        message=(
                            f"{prefix}Ориентация страницы: {orient_ru.get(actual_orient, actual_orient)} "
                            f"(требуется {orient_ru.get(expected_orient, expected_orient)})"
                        ),
                    )
                )

        # 3. Поля от и до по каждому краю
        for key, (attr_name, label) in MARGIN_LABELS.items():
            bounds = margins_cfg.get(key)
            if not bounds:
                continue

            length = getattr(section, attr_name, None)
            if length is None:
                continue

            actual_mm = round(length.mm, 1)
            min_mm = bounds.get("min")
            max_mm = bounds.get("max")
            eps = 0.2

            too_small = min_mm is not None and actual_mm < (min_mm - eps)
            too_large = max_mm is not None and actual_mm > (max_mm + eps)

            if too_small or too_large:
                if min_mm == max_mm:
                    req_text = f"требуется {min_mm} мм"
                else:
                    req_text = f"допустимо от {min_mm} до {max_mm} мм"

                issues.append(
                    Issue(
                        page=None,
                        rule_id=f"page_setup.margin_{key}",
                        message=f"{prefix}{label}: {actual_mm} мм ({req_text})",
                    )
                )

    return issues