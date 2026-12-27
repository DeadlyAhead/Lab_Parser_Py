import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from doc_loader import load_document
from main import (
    build_report_filename,
    extract_title_meta,
    get_app_dir,
    load_config,
    run_checks,
)
from reporter import write_report

CONFIG_LABELS = {
    "config_lab.yaml": "Лабораторная работа (config_lab.yaml)",
    "config_thesis.yaml": "Тезисы (config_thesis.yaml)",
}


def find_configs(app_dir: Path) -> list[Path]:
    """Ищет все .yaml конфиги рядом с программой, исключая словари."""
    configs: list[Path] = []
    for p in sorted(app_dir.glob("*.yaml")) + sorted(app_dir.glob("*.yml")):
        if p.name.lower() in ("dictionaries.yaml", "dictionaries.yml"):
            continue
        configs.append(p)
    # config_lab.yaml по умолчания
    configs.sort(key=lambda p: (0 if p.name == "config_lab.yaml" else 1, p.name.lower()))
    return configs


class CheckerApp:
    def __init__(self, root: tk.Tk, startup_args: list[str]) -> None:
        self.root = root
        self.app_dir = get_app_dir()
        self.configs = find_configs(self.app_dir)
        self.last_report_path: Path | None = None
        self.is_running = False

        self.root.title("Проверка оформления работ (.docx)")
        self.root.geometry("680x460")
        self.root.minsize(580, 380)

        self._build_ui()

        # Проверка при перетаскивание в окно програамы
        if startup_args:
            files = self._collect_from_args(startup_args)
            if files:
                self.root.after(200, lambda: self._start_check(files))

    def _build_ui(self) -> None:
        pad = {"padx": 12, "pady": 6}

        # Настройки
        top_frame = ttk.LabelFrame(self.root, text="Настройки проверки", padding=10)
        top_frame.pack(fill="x", **pad)

        row1 = ttk.Frame(top_frame)
        row1.pack(fill="x")

        ttk.Label(row1, text="Тип работы (конфиг):").pack(side="left")

        self.config_var = tk.StringVar()
        self.config_map: dict[str, Path] = {}
        display_names: list[str] = []
        for cfg_path in self.configs:
            label = CONFIG_LABELS.get(cfg_path.name, cfg_path.name)
            self.config_map[label] = cfg_path
            display_names.append(label)

        self.config_combo = ttk.Combobox(
            row1,
            textvariable=self.config_var,
            values=display_names,
            state="readonly",
            width=42,
        )
        self.config_combo.pack(side="left", padx=(8, 0), fill="x", expand=True)
        if display_names:
            self.config_combo.current(0)

        self.use_word_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            top_frame,
            text="Определять номера страниц через MS Word (снимите галочку, если Word не установлен)",
            variable=self.use_word_var,
        ).pack(anchor="w", pady=(8, 0))

        # Кнопка запуска
        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(fill="x", padx=12, pady=(4, 6))

        self.btn_pick = ttk.Button(
            btn_frame,
            text="Выбрать файл(ы) .docx...",
            command=self._on_pick_files,
        )
        self.btn_pick.pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=6)

        self.btn_input = ttk.Button(
            btn_frame,
            text="Проверить папку input",
            command=self._on_check_input_folder,
        )
        self.btn_input.pack(side="left", fill="x", expand=True, padx=(6, 0), ipady=6)

        # Прогресс
        prog_frame = ttk.Frame(self.root)
        prog_frame.pack(fill="x", padx=12, pady=(2, 4))

        self.status_var = tk.StringVar(value="Готово к работе. Выберите файл .docx или папку input.")
        ttk.Label(prog_frame, textvariable=self.status_var).pack(anchor="w")

        self.progress = ttk.Progressbar(prog_frame, mode="determinate")
        self.progress.pack(fill="x", pady=(4, 0))

        # Журнал
        log_frame = ttk.LabelFrame(self.root, text="Ход проверки", padding=6)
        log_frame.pack(fill="both", expand=True, **pad)

        self.log_box = ScrolledText(
            log_frame,
            height=10,
            state="disabled",
            font=("Consolas", 9),
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True)

        # Кнопки результата
        bottom_frame = ttk.Frame(self.root)
        bottom_frame.pack(fill="x", padx=12, pady=(0, 12))

        self.btn_open_report = ttk.Button(
            bottom_frame,
            text="Открыть последний отчёт",
            command=self._on_open_last_report,
            state="disabled",
        )
        self.btn_open_report.pack(side="left", padx=(0, 8), ipady=3)

        self.btn_open_output = ttk.Button(
            bottom_frame,
            text="Открыть папку с отчётами (output)",
            command=self._on_open_output_dir,
        )
        self.btn_open_output.pack(side="left", ipady=3)

        ttk.Button(
            bottom_frame,
            text="Очистить журнал",
            command=self._clear_log,
        ).pack(side="right", ipady=3)

        if not self.configs:
            self._log(
                f"[Ошибка] Рядом с программой ({self.app_dir}) не найдены файлы config_*.yaml.\n"
                "Убедитесь, что вы распаковали архив целиком, а не запустили .exe изнутри ZIP."
            )

    def _log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _get_selected_config_path(self) -> Path | None:
        label = self.config_var.get()
        return self.config_map.get(label)

    def _get_io_dirs(self) -> tuple[Path, Path]:
        cfg_path = self._get_selected_config_path()
        if cfg_path and cfg_path.exists():
            try:
                cfg = load_config(cfg_path)
                rep = cfg.get("report", {})
                return (
                    self.app_dir / rep.get("input_dir", "input"),
                    self.app_dir / rep.get("output_dir", "output"),
                )
            except Exception:
                pass
        return self.app_dir / "input", self.app_dir / "output"

    def _collect_from_args(self, raw_args: list[str]) -> list[Path]:
        result: list[Path] = []
        for raw in raw_args:
            p = Path(raw)
            if p.is_dir():
                result.extend(
                    sorted(f for f in p.glob("*.docx") if not f.name.startswith("~$"))
                )
            elif p.is_file() and p.suffix.lower() == ".docx" and not p.name.startswith("~$"):
                result.append(p)
        return result

    def _on_pick_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Выберите файл(ы) лабораторной работы",
            filetypes=[("Документы Word", "*.docx")],
        )
        if not paths:
            return
        files = [Path(p) for p in paths if not Path(p).name.startswith("~$")]
        if files:
            self._start_check(files)

    def _on_check_input_folder(self) -> None:
        input_dir, _ = self._get_io_dirs()
        input_dir.mkdir(parents=True, exist_ok=True)
        files = sorted(f for f in input_dir.glob("*.docx") if not f.name.startswith("~$"))
        if not files:
            messagebox.showinfo(
                "Папка пуста",
                f"В папке input нет файлов .docx.\n\nПоложите работы сюда:\n{input_dir}",
            )
            return
        self._start_check(files)

    def _on_open_output_dir(self) -> None:
        _, output_dir = self._get_io_dirs()
        output_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(output_dir))
        except Exception as exc:
            messagebox.showerror("Ошибка", f"Не удалось открыть папку:\n{exc}")

    def _on_open_last_report(self) -> None:
        if self.last_report_path and self.last_report_path.exists():
            try:
                os.startfile(str(self.last_report_path))
            except Exception as exc:
                messagebox.showerror("Ошибка", f"Не удалось открыть отчёт:\n{exc}")

    def _set_busy(self, busy: bool) -> None:
        self.is_running = busy
        state = "disabled" if busy else "normal"
        self.btn_pick.configure(state=state)
        self.btn_input.configure(state=state)
        self.config_combo.configure(state="disabled" if busy else "readonly")

    def _start_check(self, files: list[Path]) -> None:
        if self.is_running:
            return

        cfg_path = self._get_selected_config_path()
        if not cfg_path or not cfg_path.exists():
            messagebox.showerror(
                "Нет файла настроек",
                "Не найден файл настроек (.yaml) рядом с программой.\n"
                "Распакуйте архив целиком в отдельную папку.",
            )
            return

        use_word = self.use_word_var.get()
        self._set_busy(True)
        self.progress.configure(maximum=len(files), value=0)
        self.status_var.set(f"Запуск проверки ({len(files)} файл.)...")
        self._log(f"=== Настройки: {cfg_path.name} | Файлов: {len(files)} ===")

        worker = threading.Thread(
            target=self._run_worker,
            args=(files, cfg_path, use_word),
            daemon=True,
        )
        worker.start()

    def _run_worker(self, files: list[Path], cfg_path: Path, use_word: bool) -> None:
        try:
            config = load_config(cfg_path)
            report_cfg = config.get("report", {})
            output_dir = self.app_dir / report_cfg.get("output_dir", "output")
            output_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self.root.after(0, lambda e=exc: self._log(f"[Ошибка конфига] {e}"))
            self.root.after(0, lambda: self._finish_check(0, 0, None))
            return

        ok_count = 0
        err_count = 0
        last_saved: Path | None = None

        for idx, docx_path in enumerate(files, start=1):
            self.root.after(
                0,
                lambda i=idx, name=docx_path.name: (
                    self.status_var.set(f"[{i}/{len(files)}] Проверка: {name} ..."),
                    self._log(f"[{i}/{len(files)}] Проверка: {docx_path.name}"),
                ),
            )
            try:
                doc = load_document(str(docx_path), use_word=use_word)
                issues, roles = run_checks(doc, config)
                fio, lab_num = extract_title_meta(doc, roles)
                report_name = build_report_filename(docx_path, fio, lab_num)
                out_path = str(output_dir / report_name)
                saved = write_report(issues, doc.total_pages, config, output_path=out_path)

                fatal_cnt = sum(1 for it in issues if it.severity == "fatal")
                total_cnt = len(issues)
                last_saved = saved
                ok_count += 1

                if total_cnt == 0:
                    summary = f"  -> Ошибок не найдено! Отчёт: {saved.name}"
                elif fatal_cnt > 0:
                    summary = (
                        f"  -> Критических: {fatal_cnt}, всего замечаний: {total_cnt} "
                        f"| Отчёт: {saved.name}"
                    )
                else:
                    summary = f"  -> Замечаний: {total_cnt} | Отчёт: {saved.name}"

                self.root.after(0, lambda s=summary: self._log(s))
            except Exception as exc:
                err_count += 1
                self.root.after(0, lambda e=exc: self._log(f"  -> [Ошибка обработки] {e}"))

            self.root.after(0, lambda v=idx: self.progress.configure(value=v))

        self.root.after(0, lambda: self._finish_check(ok_count, err_count, last_saved))

    def _finish_check(self, ok_count: int, err_count: int, last_saved: Path | None) -> None:
        self._set_busy(False)
        if last_saved is not None:
            self.last_report_path = last_saved
            self.btn_open_report.configure(state="normal")

        msg = f"Готово! Проверено: {ok_count}"
        if err_count:
            msg += f", ошибок чтения: {err_count}"
        self.status_var.set(msg)
        self._log(f"=== {msg} ===\n")


def main() -> None:
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except Exception:
        pass
    CheckerApp(root, sys.argv[1:])
    root.mainloop()


if __name__ == "__main__":
    main()