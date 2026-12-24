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
