import os, re
from typing import Tuple

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from models import DocBlock, LoadedDocument

_CODE_TABLE_STRONG_RE = re.compile(
    r'("""|\'\'\'|\b(?:def|import|from|elif|print|input)\s*[\(\w]|for\s+\w+\s+in\s+|while\s+.+:)'
)


def _iter_body_elements(container):
    """Проходит по элементам документа, разворачивая контейнеры Word (w:sdt)."""
    for child in container.iterchildren():
        if child.tag.endswith("}sdt"):
            for content in child.xpath('./*[local-name()="sdtContent"]'):
                yield from _iter_body_elements(content)
        else:
            yield child

# Const MS Word COM API
WD_COLLAPSE_START = 1
WD_ACTIVE_END_PAGE_NUMBER = 3
WD_WITH_IN_TABLE = 12
WD_ALERTS_NONE = 0


def _get_pages_via_word(docx_path: str) -> Tuple[list[int], list[int], int]:
    """
    Открывает документ в фоновом MS Word и возвращает:
    - список номеров страниц для каждого верхнеуровневого абзаца,
    - список номеров страниц для каждой верхнеуровневой таблицы,
    - общее число страниц.
    """
    import pythoncom
    import win32com.client

    abs_path = os.path.abspath(docx_path)
    pythoncom.CoInitialize()
    word = None
    word_doc = None

    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = WD_ALERTS_NONE

        word_doc = word.Documents.Open(
            abs_path,
            ReadOnly=True,
            AddToRecentFiles=False,
        )
        word_doc.Repaginate()

        para_pages: list[int] = []
        for p in word_doc.Paragraphs:
            rng = p.Range
            if rng.Information(WD_WITH_IN_TABLE):
                continue
            rng.Collapse(WD_COLLAPSE_START)
            para_pages.append(int(rng.Information(WD_ACTIVE_END_PAGE_NUMBER)))

        table_pages: list[int] = []
        for tbl in word_doc.Tables:
            if tbl.NestingLevel > 1:
                continue
            rng = tbl.Range
            rng.Collapse(WD_COLLAPSE_START)
            table_pages.append(int(rng.Information(WD_ACTIVE_END_PAGE_NUMBER)))

        total_pages = int(word_doc.ComputeStatistics(2))  # 2 = wdStatisticPages
        return para_pages, table_pages, total_pages
    finally:
        if word_doc is not None:
            word_doc.Close(SaveChanges=False)
        if word is not None:
            word.Quit(SaveChanges=False)
        pythoncom.CoUninitialize()


def _has_image(p_element) -> bool:
    """Проверяет наличие именно растровых/векторных картинок, не путая с текстовой рамкой (TextBox)."""
    if p_element.xpath('.//*[local-name()="blip" or local-name()="imagedata"]'):
        return True
    # Для drawing/pict с txbxContent будет текстовым полем
    if p_element.xpath('.//*[local-name()="txbxContent"]'):
        return False
    return bool(p_element.xpath('.//*[local-name()="drawing" or local-name()="pict"]'))


def _has_formula(p_element) -> bool:
    """Проверяет наличие встроенных или вынесенных формул Word."""
    return bool(p_element.xpath('.//*[local-name()="oMath" or local-name()="oMathPara"]'))


def _has_xml_page_break(p_element) -> bool:
    """Запасной детектор разрыва страницы в XML (если MS Word недоступен)."""
    return bool(
        p_element.xpath(
            './/*[local-name()="lastRenderedPageBreak"] '
            '| .//*[local-name()="br" and @*[local-name()="type"]="page"]'
        )
    )


def load_document(docx_path: str, use_word: bool = True) -> LoadedDocument:
    """Загружает .docx, строит линейный список блоков и привязывает номера страниц."""
    doc = Document(docx_path)

    para_pages: list[int] = []
    table_pages: list[int] = []
    total_pages = 1
    pagination_source = "xml_fallback"

    if use_word:
        try:
            para_pages, table_pages, total_pages = _get_pages_via_word(docx_path)
            pagination_source = "word"
        except Exception as exc:
            print(f"[Предупреждение] Не удалось получить страницы через MS Word ({exc}). "
                  f"Используется запасной подсчет по XML.")

    blocks: list[DocBlock] = []
    p_idx = 0
    t_idx = 0
    xml_page = 1

    block_idx = 0

    for child in _iter_body_elements(doc.element.body):
        if isinstance(child, CT_P):
            para = Paragraph(child, doc._body)
            text = para.text
            txbx = child.xpath('.//*[local-name()="txbxContent"]')
            if txbx:
                txbx_lines = [
                    "".join(p.xpath('.//*[local-name()="t"]/text()'))
                    for p in txbx[0].xpath('./*[local-name()="p"]')
                ]
                txbx_text = "\n".join(line for line in txbx_lines if line.strip())
                if txbx_text:
                    text = f"{text}\n{txbx_text}".strip() if text.strip() else txbx_text

            has_img = _has_image(child)
            has_math = _has_formula(child)
            is_empty = (not text.strip()) and (not has_img) and (not has_math)

            if pagination_source == "word" and p_idx < len(para_pages):
                page = para_pages[p_idx]
            else:
                if _has_xml_page_break(child):
                    xml_page += 1
                page = xml_page

            blocks.append(
                DocBlock(
                    index=block_idx,
                    kind="paragraph",
                    page=page,
                    text=text,
                    paragraph=para,
                    has_image=has_img,
                    has_formula=has_math,
                    is_empty=is_empty,
                )
            )
            block_idx += 1
            p_idx += 1

        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc._body)
            if pagination_source == "word" and t_idx < len(table_pages):
                page = table_pages[t_idx]
            else:
                page = xml_page

            # Таблица-рамка с кодом на распаковку
            is_code_box = False
            if len(tbl.columns) <= 2:
                unique_cells = []
                seen_tc: set[int] = set()
                for row in tbl.rows:
                    for cell in row.cells:
                        tc_id = id(cell._tc)
                        if tc_id not in seen_tc:
                            seen_tc.add(tc_id)
                            unique_cells.append(cell)

                full_text = "\n".join(
                    p.text for c in unique_cells for p in c.paragraphs
                ).strip()
                if full_text and len(_CODE_TABLE_STRONG_RE.findall(full_text)) >= 2:
                    is_code_box = True
                    for cell in unique_cells:
                        for para in cell.paragraphs:
                            p_text = para.text
                            has_img = _has_image(para._element)
                            has_math = _has_formula(para._element)
                            is_empty = (not p_text.strip()) and (not has_img) and (not has_math)
                            blocks.append(
                                DocBlock(
                                    index=block_idx,
                                    kind="paragraph",
                                    page=page,
                                    text=p_text,
                                    paragraph=para,
                                    has_image=has_img,
                                    has_formula=has_math,
                                    is_empty=is_empty,
                                    in_code_box=True,
                                )
                            )
                            block_idx += 1

            if not is_code_box:
                blocks.append(
                    DocBlock(
                        index=block_idx,
                        kind="table",
                        page=page,
                        table=tbl,
                    )
                )
                block_idx += 1
            t_idx += 1

    if pagination_source != "word":
        total_pages = xml_page

    return LoadedDocument(
        path=docx_path,
        docx=doc,
        blocks=blocks,
        total_pages=total_pages,
        pagination_source=pagination_source,
    )

