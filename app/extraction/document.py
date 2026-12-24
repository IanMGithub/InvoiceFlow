"""PDF access. The only module that imports PyMuPDF, so it can be replaced."""

from dataclasses import dataclass
from statistics import median

import pymupdf

pymupdf.TOOLS.mupdf_display_errors(False)


class DocumentError(Exception):
    """The file cannot be processed. Safe to show to a user."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Cell:
    """Words that sit close together on one line of the page."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def bbox(self):
        return (self.x0, self.y0, self.x1, self.y1)

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def middle(self) -> float:
        return (self.y0 + self.y1) / 2

    def overlaps_x(self, other: "Cell", margin: float = 0) -> bool:
        return self.x0 - margin < other.x1 and other.x0 - margin < self.x1


@dataclass(frozen=True)
class Page:
    number: int
    width: float
    height: float
    rows: list[list[Cell]]


@dataclass(frozen=True)
class DocumentText:
    pages: list[Page]

    def is_empty(self) -> bool:
        return not any(page.rows for page in self.pages)

    def layout_text(self) -> str:
        """Text with rows kept together and columns separated by ' | '."""
        return "\n\n".join(
            "\n".join(" | ".join(cell.text for cell in row) for row in page.rows)
            for page in self.pages
        )


def looks_like_pdf(data: bytes) -> bool:
    return b"%PDF-" in data[:1024]


def _open(data: bytes):
    if not looks_like_pdf(data):
        raise DocumentError("PDF_UNREADABLE", "This file is not a valid PDF.")
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise DocumentError(
            "PDF_UNREADABLE", "The PDF is damaged and could not be opened."
        ) from exc
    if document.needs_pass:
        document.close()
        raise DocumentError(
            "PDF_ENCRYPTED", "The PDF is password-protected and cannot be read."
        )
    if document.page_count == 0:
        document.close()
        raise DocumentError("PDF_UNREADABLE", "The PDF has no pages.")
    return document


def read_document(data: bytes, max_pages: int) -> DocumentText:
    with _open(data) as document:
        if document.page_count > max_pages:
            raise DocumentError(
                "PDF_TOO_LONG",
                f"The PDF has {document.page_count} pages. The limit is {max_pages}.",
            )
        try:
            pages = [
                Page(
                    number=index + 1,
                    width=page.rect.width,
                    height=page.rect.height,
                    rows=_rows(page.get_text("words")),
                )
                for index, page in enumerate(document)
            ]
            # MuPDF can "repair" a destroyed file into blank pages. That is a
            # damaged file, not a scan, unless there is something to look at.
            blank = not any(page.rows for page in pages) and not any(
                page.get_images() or page.get_drawings() for page in document
            )
        except Exception as exc:
            raise DocumentError(
                "PDF_UNREADABLE", "The PDF's text could not be read."
            ) from exc
        if blank:
            raise DocumentError(
                "PDF_UNREADABLE", "The PDF is damaged or blank. No content could be read."
            )
    return DocumentText(pages)


def page_sizes(data: bytes) -> list[dict]:
    with _open(data) as document:
        return [
            {"number": i + 1, "width": p.rect.width, "height": p.rect.height}
            for i, p in enumerate(document)
        ]


def render_page(data: bytes, number: int, width: int = 1200) -> bytes:
    with _open(data) as document:
        if not 1 <= number <= document.page_count:
            raise DocumentError("PAGE_NOT_FOUND", "That page does not exist.")
        page = document[number - 1]
        zoom = width / max(page.rect.width, 1)
        zoom = min(zoom, 3000 / max(page.rect.height, 1))
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")


def _rows(words) -> list[list[Cell]]:
    """Group words by position. A PDF's own text order often scrambles tables."""
    boxes = [
        Cell(word[4], *word[:4]) for word in words if word[4].strip()
    ]
    boxes.sort(key=lambda box: (box.middle, box.x0))
    grouped: list[list[Cell]] = []
    for box in boxes:
        if grouped:
            anchor = grouped[-1][0]
            if abs(box.middle - anchor.middle) <= 0.35 * min(box.height, anchor.height):
                grouped[-1].append(box)
                continue
        grouped.append([box])
    return [_cells(sorted(row, key=lambda box: box.x0)) for row in grouped]


def _cells(words: list[Cell]) -> list[Cell]:
    groups: list[list[Cell]] = []
    for word in words:
        if groups:
            last = groups[-1][-1]
            if word.x0 - last.x1 <= 0.8 * max(word.height, last.height):
                groups[-1].append(word)
                continue
        groups.append([word])
    return [
        Cell(
            _join(group),
            group[0].x0,
            min(word.y0 for word in group),
            max(word.x1 for word in group),
            max(word.y1 for word in group),
        )
        for group in groups
    ]


def _join(words: list[Cell]) -> str:
    """Join words, undoing decorative letter spacing such as "T O T A L"."""
    if len(words) < 3 or any(len(word.text) > 1 for word in words):
        return " ".join(word.text for word in words)
    gaps = [b.x0 - a.x1 for a, b in zip(words, words[1:])]
    usual = median(gaps)
    text = words[0].text
    for word, gap in zip(words[1:], gaps):
        text += (" " if gap > usual + 0.15 * word.height else "") + word.text
    return text
