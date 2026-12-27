import argparse
import re
import sys
import traceback
from pathlib import Path
from typing import Any

import yaml

from doc_loader import load_document
from models import Issue, LoadedDocument
from reporter import write_report
from rules.code_blocks import check_code_blocks
from rules.document_zones import classify_blocks
from rules.goal_conclusion import check_goal_and_conclusion
from rules.images import check_images
from rules.page_numbering import check_page_numbering
from rules.page_setup import check_page_setup
from rules.text_format import check_text_format
from style_resolver import StyleResolver

LAB_NUM_RE = re.compile(
    r"(?:лабораторн(?:ая|ые)\s+работ[аы]|практическ(?:ое|ие)\s+заняти[ея])\s*(?:№|N|#)?\s*([\d]+(?:[.,-]\d+)?)",
    re.IGNORECASE,
)
PERFORMED_RE = re.compile(r"выполнил[аи]?\s*:?", re.IGNORECASE)
TITLE_STOP_RE = re.compile(
    r"принял|проверил|преподавател|руководител|владимир|\b20\d{2}\b",
    re.IGNORECASE,
)
GROUP_PREFIX_RE = re.compile(
    r"(?:(?:студент(?:ка)?|ст\.?)\s*)?(?:групп[аы]|гр\.?)\s*[:№]?\s*[а-яА-ЯёЁa-zA-Z0-9_-]+",
    re.IGNORECASE,
)


def get_app_dir() -> Path:
    """Возвращает папку, где лежит main.py илии .exe ."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(f"Файл настроек не найден: {config_path}")
    with config_path.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    dict_rel = cfg.get("dictionaries_file")
    if dict_rel:
        dict_path = (config_path.parent / dict_rel).resolve()
        if dict_path.exists():
            with dict_path.open("r", encoding="utf-8") as df:
                cfg["_dictionaries"] = yaml.safe_load(df) or {}
        else:
            print(f"[Предупреждение] Файл словарей не найден: {dict_path}")
            cfg["_dictionaries"] = {}
    else:
        cfg["_dictionaries"] = {}

    return cfg


def _sanitize_part(text: str, max_len: int = 40) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "", text).strip()
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = cleaned.strip("._")
    return cleaned[:max_len]


def extract_title_meta(doc: LoadedDocument, roles: dict[int, str]) -> tuple[str | None, str | None]:
    """Извлечение с титульной страницы."""
    title_lines: list[str] = []
    for b in doc.blocks:
        if not (roles.get(b.index) == "title" or b.page == 1):
            continue
        if b.kind == "paragraph" and b.text.strip():
            title_lines.append(b.text.strip())
        elif b.kind == "table" and b.table is not None:
            seen_cells: set[int] = set()
            for row in b.table.rows:
                for cell in row.cells:
                    tc_id = id(cell._tc)
                    if tc_id in seen_cells:
                        continue
                    seen_cells.add(tc_id)
                    for p in cell.paragraphs:
                        if p.text.strip():
                            title_lines.append(p.text.strip())

    lab_num: str | None = None
    for line in title_lines:
        m = LAB_NUM_RE.search(line)
        if m:
            lab_num = f"ЛР{m.group(1)}"
            break

    fio: str | None = None
    for idx, line in enumerate(title_lines):
        if PERFORMED_RE.search(line):
            candidates: list[str] = []
            for sub in title_lines[idx : idx + 6]:
                if sub != line and TITLE_STOP_RE.search(sub):
                    break
                part = PERFORMED_RE.sub("", sub)
                part = GROUP_PREFIX_RE.sub("", part)
                part = re.sub(r"\b(?:студент(?:ка)?|ст\.)\b", "", part, flags=re.IGNORECASE)
                part = part.strip(" :;,—-")
                if part:
                    candidates.append(part)
            if candidates:
                fio = " ".join(candidates)
            break

    return fio, lab_num


def build_report_filename(docx_path: Path, fio: str | None, lab_num: str | None) -> str:
    """Формат: <имя_входного_файла>_<ФИО>_<ЛР№>_Отчет.txt"""
    parts = [docx_path.stem]
    if fio:
        safe_fio = _sanitize_part(fio)
        if safe_fio:
            parts.append(safe_fio)
    if lab_num:
        safe_lab = _sanitize_part(lab_num)
        if safe_lab:
            parts.append(safe_lab)
    parts.append("Отчет")
    return "_".join(parts) + ".txt"


def run_checks(doc: LoadedDocument, config: dict[str, Any]) -> tuple[list[Issue], dict[int, str]]:
    resolver = StyleResolver(doc.docx)
    roles = classify_blocks(doc, config, resolver)
    fio, _ = extract_title_meta(doc, roles)

    issues: list[Issue] = []
    issues.extend(check_page_setup(doc, config))
    issues.extend(check_page_numbering(doc, config))
    issues.extend(check_text_format(doc, config, resolver, roles))
    issues.extend(check_code_blocks(doc, config, resolver, roles, title_fio=fio))
    issues.extend(check_images(doc, config, resolver, roles))
    issues.extend(check_goal_and_conclusion(doc, config, roles))
    return issues, roles


def print_debug_map(doc: LoadedDocument, roles: dict[int, str]) -> None:
    print(f"Файл: {doc.path}")
    print(f"Страниц: {doc.total_pages} (источник: {doc.pagination_source})")
    print("-" * 75)
    for b in doc.blocks:
        role = roles.get(b.index, "?")
        snippet = b.text.replace("\n", " ").strip()[:55]
        print(f"Стр. {b.page:>2} | #{b.index:>3} | [{role:<12}] | {snippet}")


def collect_docx_files(raw_args: list[str], default_input_dir: Path) -> tuple[list[Path], Path | None]:
    docx_files: list[Path] = []
    config_from_args: Path | None = None

    for raw in raw_args:
        p = Path(raw)
        if p.suffix.lower() in (".yaml", ".yml"):
            config_from_args = p
        elif p.is_dir():
            docx_files.extend(
                sorted(f for f in p.glob("*.docx") if not f.name.startswith("~$"))
            )
        else:
            docx_files.append(p)

    # Если нет файлов, то .docx из input
    if not docx_files:
        default_input_dir.mkdir(parents=True, exist_ok=True)
        docx_files = sorted(
            f for f in default_input_dir.glob("*.docx") if not f.name.startswith("~$")
        )

    return docx_files, config_from_args


def main() -> None:
    parser = argparse.ArgumentParser(description="Проверка оформления .docx по файлу настроек")
    parser.add_argument("files", nargs="*", help="Файлы .docx, папка с файлами и/или .yaml конфиг")
    parser.add_argument("-c", "--config", help="Путь к файлу настроек (.yaml)")
    parser.add_argument("-o", "--output", help="Путь к выходному файлу отчета (или папке)")
    parser.add_argument("--no-word", action="store_true", help="Не запускать MS Word (только XML)")
    parser.add_argument("--debug", action="store_true", help="Вывести карту ролей блоков в консоль")
    args = parser.parse_args()

    app_dir = get_app_dir()

    # Опеределение конфига сначало
    prelim_config = Path(args.config) if args.config else None
    for raw in args.files:
        p = Path(raw)
        if p.suffix.lower() in (".yaml", ".yml"):
            prelim_config = p
    config_path = prelim_config or (app_dir / "config_lab.yaml")
    config = load_config(config_path)

    report_cfg = config.get("report", {})
    input_dir = app_dir / report_cfg.get("input_dir", "input")
    output_dir = app_dir / report_cfg.get("output_dir", "output")

    docx_files, _ = collect_docx_files(args.files, input_dir)

    if not docx_files:
        print(f"Файлы .docx не найдены. Положите работы в папку:\n  {input_dir}")
        return

    output_dir.mkdir(parents=True, exist_ok=True)
    print(f"Настройки: {config_path.name}")
    print(f"Найдено файлов для проверки: {len(docx_files)}\n")

    for docx_path in docx_files:
        if not docx_path.exists():
            print(f"[Ошибка] Файл не найден: {docx_path}")
            continue

        print(f"Проверка: {docx_path.name} ...")
        doc = load_document(str(docx_path), use_word=not args.no_word)
        issues, roles = run_checks(doc, config)

        if args.debug:
            print_debug_map(doc, roles)

        fio, lab_num = extract_title_meta(doc, roles)
        report_name = build_report_filename(docx_path, fio, lab_num)

        if args.output and len(docx_files) == 1 and not Path(args.output).is_dir():
            out_path = args.output
        elif args.output and Path(args.output).is_dir():
            out_path = str(Path(args.output) / report_name)
        else:
            out_path = str(output_dir / report_name)

        saved = write_report(issues, doc.total_pages, config, output_path=out_path)
        print(f"  Готово ({len(issues)} замечаний) -> {saved}\n")


if __name__ == "__main__":
    is_exe = getattr(sys, "frozen", False)
    try:
        main()
    except Exception as exc:
        print(f"\n[Критическая ошибка] {exc}")
        if not is_exe:
            raise
        traceback.print_exc()
    finally:
        if is_exe:
            input("\nНажмите Enter для выхода...")