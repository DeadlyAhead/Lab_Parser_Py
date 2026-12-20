import re
from difflib import SequenceMatcher
from typing import Any

from models import Issue, LoadedDocument
from rules.document_zones import matches_header_prefixes

try:
    from nltk.stem.snowball import SnowballStemmer
    _STEMMER = SnowballStemmer("russian")
except ImportError:
    _STEMMER = None

WORD_RE = re.compile(r"[а-яА-ЯёЁa-zA-Z0-9]+")

STOP_WORDS = {
    "я", "мы", "вы", "он", "она", "оно", "они", "его", "ее", "их", "свой", "свои",
    "в", "во", "на", "с", "со", "к", "ко", "по", "из", "от", "до", "для", "при",
    "о", "об", "у", "за", "над", "под", "через", "без", "между", "про",
    "и", "а", "но", "или", "да", "не", "ни", "как", "так", "же", "ли", "бы",
    "то", "что", "чтобы", "где", "когда", "также", "это", "этот", "эта", "эти",
    "был", "была", "было", "были", "быть", "является", "ходе", "работы", "данной",
}


def _normalize_header(text: str) -> str:
    """Убирает лишние пробелы, нумерацию в начале и двоеточие в конце."""
    cleaned = re.sub(r"^\s*\d+[\.\)]\s*", "", text.strip())
    cleaned = cleaned.rstrip(":.：").strip().lower()
    return " ".join(cleaned.lower().split())


def _is_matching_header(
    text: str,
    exact_targets: set[str],
    prefixes: list[str],
    exclude_substrings: tuple[str, ...] = (),
) -> bool:
    norm = _normalize_header(text)
    if exclude_substrings and any(ex in norm for ex in exclude_substrings):
        return False
    if norm in exact_targets:
        return True
    return matches_header_prefixes(text, prefixes)


def _extract_section(
    doc: LoadedDocument,
    roles: dict[int, str],
    target_headers: list[str],
    prefixes: list[str],
    prefer_last: bool = False,
    combine_all: bool = False,
    exclude_substrings: tuple[str, ...] = (),
) -> tuple[str | None, int | None]:
    """Возвращает текст раздела, номер страницы заголовка или None, None."""
    targets = {_normalize_header(h) for h in target_headers}
    stop_roles = {"heading", "code_marker", "image", "table"}

    blocks = doc.blocks
    matched_indices: list[int] = []

    for i, block in enumerate(blocks):
        if block.kind != "paragraph" or roles.get(block.index) == "title":
            continue
        if _is_matching_header(block.text, targets, prefixes, exclude_substrings):
            matched_indices.append(i)
            if not prefer_last and not combine_all:
                break

    if not matched_indices:
        return None, None

    if combine_all:
        selected = matched_indices
    elif prefer_last:
        selected = [matched_indices[-1]]
    else:
        selected = [matched_indices[0]]

    parts: list[str] = []
    for idx in selected:
        j = idx + 1
        while j < len(blocks):
            nxt = blocks[j]
            role = roles.get(nxt.index)
            if role in stop_roles:
                break
            if nxt.kind == "paragraph" and not nxt.is_empty:
                parts.append(nxt.text.strip())
            j += 1

    return " ".join(parts).strip(), blocks[selected[0]].page


def _stem(word: str) -> str:
    w = word.lower().replace("ё", "е")
    if _STEMMER is not None:
        return _STEMMER.stem(w)
    return w


def _extract_stems(text: str) -> set[str]:
    words = WORD_RE.findall(text.lower().replace("ё", "е"))
    return {
        _stem(w)
        for w in words
        if len(w) >= 2 and w not in STOP_WORDS
    }


def _stems_match(a: str, b: str) -> bool:
    """Точное совпадение основ или близкие однокоренные слова."""
    if a == b:
        return True
    if len(a) >= 5 and len(b) >= 5:
        if SequenceMatcher(None, a, b).ratio() >= 0.8:
            return True
    return False


def check_goal_and_conclusion(
    doc: LoadedDocument,
    config: dict[str, Any],
    roles: dict[int, str],
) -> list[Issue]:
    cfg = config.get("goal_and_conclusion", {})
    if not cfg.get("enabled", False):
        return []

    issues: list[Issue] = []

    dicts = config.get("_dictionaries", {})
    dict_headers = dicts.get("headers", {})
    required_headers = dicts.get("required_headers", [])
    req_fatal_map = {item.get("key"): bool(item.get("fatal", False)) for item in required_headers}

    goal_headers = cfg.get("goal_headers", ["ЦЕЛЬ РАБОТЫ"])
    conclusion_headers = cfg.get("conclusion_headers", ["ВЫВОД", "ВЫВОД К РАБОТЕ", "ВЫВОДЫ"])
    min_overlap = float(cfg.get("min_overlap_percent", 75))
    max_exact = float(cfg.get("max_exact_similarity", 98))

    goal_prefixes = dict_headers.get("goal", [])
    concl_prefixes = dict_headers.get("conclusion", [])

    goal_text, goal_page = _extract_section(
        doc, roles, goal_headers, goal_prefixes, combine_all=True
    )
    concl_text, concl_page = _extract_section(
        doc,
        roles,
        conclusion_headers,
        concl_prefixes,
        combine_all=True,
        exclude_substrings=("программ", "консол", "экран", "тест"),
    )

    if goal_text is None:
        issues.append(
            Issue(
                page=None,
                severity="fatal" if req_fatal_map.get("goal", False) else "error",
                rule_id="goal.missing",
                message="В документе отсутствует раздел «Цель работы»",
            )
        )
    elif not goal_text:
        issues.append(
            Issue(
                page=goal_page,
                rule_id="goal.empty",
                message="Раздел «Цель работы» не содержит текста",
            )
        )

    if concl_text is None:
        issues.append(
            Issue(
                page=None,
                severity="fatal" if req_fatal_map.get("conclusion", False) else "error",
                rule_id="conclusion.missing",
                message="В документе отсутствует раздел «Вывод»",
            )
        )
    elif not concl_text:
        issues.append(
            Issue(
                page=concl_page,
                rule_id="conclusion.empty",
                message="Раздел «Вывод» не содержит текста",
            )
        )

    # Проверка остальных заголовков из словаря
    for req in required_headers:
        key = req.get("key")
        if key in ("goal", "conclusion") or not key:
            continue
        prefixes = dict_headers.get(key, [])
        if not prefixes:
            continue
        found = any(
            b.kind == "paragraph"
            and roles.get(b.index) != "title"
            and matches_header_prefixes(b.text, prefixes)
            for b in doc.blocks
        )
        if not found:
            name = req.get("name", key)
            issues.append(
                Issue(
                    page=None,
                    severity="fatal" if req.get("fatal", False) else "error",
                    rule_id=f"headers.missing_{key}",
                    message=f"В документе отсутствует заголовок раздела «{name}»",
                )
            )

    # Только если оба раздела найдены и не пустые
    if goal_text and concl_text:
        norm_goal = " ".join(WORD_RE.findall(goal_text.lower()))
        norm_concl = " ".join(WORD_RE.findall(concl_text.lower()))

        exact_sim = SequenceMatcher(None, norm_goal, norm_concl).ratio() * 100.0
        if exact_sim >= max_exact:
            issues.append(
                Issue(
                    page=concl_page,
                    rule_id="conclusion.copy_paste",
                    message=(
                        f"Вывод дословно скопирован из цели работы "
                        f"(совпадение текста: {exact_sim:.0f}%, максимум: {max_exact:.0f}%)"
                    ),
                )
            )
            return issues

        goal_stems = _extract_stems(goal_text)
        concl_stems = _extract_stems(concl_text)

        if goal_stems:
            matched = sum(
                1 for gs in goal_stems if any(_stems_match(gs, cs) for cs in concl_stems)
            )
            overlap_pct = (matched / len(goal_stems)) * 100.0

            if overlap_pct < min_overlap:
                issues.append(
                    Issue(
                        page=concl_page,
                        rule_id="conclusion.low_overlap",
                        message=(
                            f"Вывод слабо соответствует цели работы: "
                            f"совпадение ключевых терминов {overlap_pct:.0f}% "
                            f"(требуется не менее {min_overlap:.0f}%)"
                        ),
                    )
                )

    return issues