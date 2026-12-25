"""Optional PDF text import and independent, paginated A4 output."""

import html
import io
import re
import threading
import unicodedata

from errors import ReaderError

# PyMuPDF's native context cannot be used by concurrent requests.
_pdf_lock = threading.Lock()


def _library():
    try:
        import pymupdf
    except ImportError as exc:
        raise ReaderError(
            "PDF 需要 PyMuPDF。请用运行工作台的 Python 安装 requirements-pdf.txt。"
        ) from exc
    return pymupdf


def extract_pages(data):
    with _pdf_lock:
        pdf = _library()
        try:
            with pdf.open(stream=data, filetype="pdf") as doc:
                if doc.needs_pass:
                    raise ReaderError("请先在本机解锁 PDF，再打开副本。")
                pages = [page.get_text("text", sort=True).rstrip() for page in doc]
        except ReaderError:
            raise
        except Exception as exc:
            raise ReaderError("无法读取 PDF，请检查文件是否完整。") from exc
    if not pages:
        raise ReaderError("PDF 中没有页面。")
    return pages


def extract_pdf(data):
    return "\n\n".join(extract_pages(data))


def page_spans(text, pages):
    """Anchor pages to the canonical text even when reflow adds line breaks.

    Fail closed on reordered text or substituted glyphs. PDF.js independently
    verifies the rendered text against each range before enabling revisions.
    """
    spans = []
    source = re.finditer(r"[^\s\u200b]", text)
    end = 0
    for page in pages:
        start = None
        for char in re.sub(r"[\s\u200b]", "", page):
            match = next(source, None)
            if not match or match.group() != char:
                return []
            if start is None:
                start = match.start()
            end = match.end()
        spans.append([start if start is not None else end, end])
    return spans if next(source, None) is None else []


def _line_offsets(text, lines):
    """Map raw PDF lines to non-space indices, never borrowing another page.

    The canonical text is sorted by reading order, which can interleave columns,
    footnotes or math differently from the PDF's drawing order. In that case
    only accept a complete line that is unambiguous in both representations.
    This fallback is solely for painting, never for editing or selection.
    """
    drawn = "".join(lines)
    if drawn == text:
        at = 0
        for line in lines:
            yield at
            at += len(line)
        return
    # Two distinct lines can each match once but claim the same character.
    # Discard both in that case, regardless of which was encountered first.
    offsets = []
    claims = bytearray(len(text))
    for line in lines:
        at = text.find(line)
        if at < 0 or text.rfind(line) != at or drawn.find(line) != drawn.rfind(line):
            offsets.append(None)
            continue
        offsets.append(at)
        for i in range(at, at + len(line)):
            claims[i] = 2 if claims[i] else 1
    for at, line in zip(offsets, lines):
        if at is not None and 2 in claims[at : at + len(line)]:
            at = None
        yield at


def _glyph_rows(page, pdf):
    # PyMuPDF reports unrotated coordinates. Apply its native transforms
    # inside the same lock as text extraction, skipping images entirely.
    raw = page.get_text("rawdict", flags=pdf.TEXTFLAGS_TEXT, sort=True)
    rotation = page.rotation_matrix if page.rotation else None
    for block in raw["blocks"]:
        for line in block.get("lines", []):
            row = []
            for span in line["spans"]:
                for char in span["chars"]:
                    bbox = char["bbox"]
                    if rotation is not None:
                        bbox = pdf.Rect(bbox) * rotation
                    for ch in char["c"]:
                        if not ch.isspace() and ch != "\u200b":
                            row.append((ch, bbox))
            if row:
                yield row


def page_geometry(data, number, text, start):
    """Return source offsets and rotated, page-relative character boxes by line."""
    with _pdf_lock:
        pdf = _library()
        try:
            with pdf.open(stream=data, filetype="pdf") as doc:
                page = doc[number - 1]
                width, height = page.rect.width, page.rect.height
                rows = list(_glyph_rows(page, pdf))
        except Exception as exc:
            raise ReaderError("无法读取 PDF 字符位置。") from exc

    positions = [m.start() for m in re.finditer(r"[^\s\u200b]", text)]
    canonical = "".join(text[i] for i in positions)
    lines = ["".join(ch for ch, _ in row) for row in rows]
    result = []
    for row, offset in zip(rows, _line_offsets(canonical, lines)):
        if offset is None:
            continue
        boxes = []
        for index, (_, bbox) in enumerate(row, offset):
            x0, y0, x1, y1 = bbox
            if not (x0 < x1 and y0 < y1):
                continue
            boxes.append(
                [
                    start + positions[index],
                    round(x0 / width, 7),
                    round(y0 / height, 7),
                    round(x1 / width, 7),
                    round(y1 / height, 7),
                ]
            )
        if boxes:
            result.append(boxes)
    return result


def _characters(text):
    # MuPDF can insert line breaks and combine Latin ligatures during layout.
    return "".join(unicodedata.normalize("NFKC", text).split()).replace("\u200b", "")


def reflow_pdf(text, *, spans=None):
    """Treat even HTML-like passages as inert text. Never reuse the source PDF."""
    if not text.strip():
        raise ReaderError("请保留一些 PDF 正文。")
    # Story may clip long unbroken identifiers instead of wrapping them.
    wrapped = re.sub(r"(\S{28})(?=\S)", r"\1" + "\u200b", text)
    body = html.escape(wrapped).replace("\n", "<br/>")
    css = """body { margin: 0; color: #143039; font: 12pt sans-serif;
                white-space: pre-wrap; line-height: 1.65; }"""
    with _pdf_lock:
        pdf = _library()
        try:
            output = io.BytesIO()
            paper = pdf.paper_rect("a4")
            frame = paper + (58, 58, -58, -58)
            story = pdf.Story(
                html=f'<html lang="zh"><body>{body}</body></html>', user_css=css
            )
            writer = pdf.DocumentWriter(output)
            try:
                more = True
                while more:
                    device = writer.begin_page(paper)
                    more, filled = story.place(frame)
                    if more and filled[3] <= frame.y0:
                        raise ReaderError("部分内容无法正常分页，请缩短过长的行。")
                    story.draw(device)
                    writer.end_page()
            finally:
                writer.close()
            result = output.getvalue()
            with pdf.open(stream=result, filetype="pdf") as check:
                pages = [page.get_text() for page in check]
                rendered = "".join(pages)
            if _characters(rendered) != _characters(text):
                raise ReaderError(
                    "PDF 重排后有字符未能正确呈现，未保存。请检查特殊字符。"
                )
            if spans is not None:
                spans.extend(page_spans(text, pages))
            return result
        except ReaderError:
            raise
        except Exception as exc:
            raise ReaderError("PDF 重排失败，原件保持不变。") from exc
