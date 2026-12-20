from dataclasses import dataclass, field
from typing import Any, Literal

from docx.document import Document as DocxDocument
from docx.table import Table
from docx.text.paragraph import Paragraph


@dataclass
class DocBlock:
    """Единый элемент потока документа: либо абзац, либо таблица."""
    index: int
    kind: Literal["paragraph", "table"]
    page: int
    text: str = ""
    paragraph: Paragraph | None = None
    table: Table | None = None
    has_image: bool = False
    has_formula: bool = False
    is_empty: bool = False
    in_code_box: bool = False


@dataclass
class Issue:
    """Найденное нарушение требований."""
    message: str
    # None к общим требованиям
    page: int | None = None
    rule_id: str = ""
    severity: Literal["error", "fatal"] = "error"


@dataclass
class LoadedDocument:
    """Распарсенный документ, готовый для передачи в модули проверки."""
    path: str
    docx: DocxDocument
    blocks: list[DocBlock] = field(default_factory=list)
    total_pages: int = 1
    # "word" or "xml_fallback"
    pagination_source: str = "word"