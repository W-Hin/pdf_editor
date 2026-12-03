import base64
import math
import re
import zipfile
from pathlib import Path

import fitz
import pymupdf4llm

from app.core.errors import PDFError
from app.core.text_layout import (
    OFF_BOTTOM_ADVICE, OFF_RIGHT_ADVICE, describe_chars, font_code, layout_text, runs_past_right_edge,
    unsupported_chars,
)


def open_pdf(path: str) -> fitz.Document:
    p = Path(path)
    if not p.exists():
        raise PDFError(f"File not found: {path}")
    try:
        doc = fitz.open(path)
        # Reading is_encrypted inside the try on purpose: fitz.open() on an image
        # container is lazy, so the first real property access is where a corrupt
        # file's decode failure can actually surface.
        if doc.is_encrypted:
            doc.close()
            raise PDFError(f"'{p.name}' is password-protected. Unlock it before using this tool.")
    except PDFError:
        raise
    except Exception as exc:
        raise PDFError(f"Could not open '{p.name}' — it may not be a valid PDF or image.") from exc
    return doc


def get_page_count(path: str) -> int:
    doc = open_pdf(path)
    try:
        return doc.page_count
    finally:
        doc.close()


def get_page_rotation(path: str, page_number: int) -> int:
    doc = open_pdf(path)
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise PDFError(f"Page {page_number} does not exist in this document ({doc.page_count} pages).")
        return doc[page_number - 1].rotation
    finally:
        doc.close()


def get_page_size(path: str, page_number: int) -> tuple[float, float]:
    """The DISPLAYED (rotation-applied) size of a page in PDF points - the
    same rect extract_text_runs' fractions are relative to."""
    doc = open_pdf(path)
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise PDFError(f"Page {page_number} does not exist in this document ({doc.page_count} pages).")
        rect = doc[page_number - 1].rect
        return (float(rect.width), float(rect.height))
    finally:
        doc.close()


def merge_pdfs(input_paths: list[str], output_path: str) -> None:
    if len(input_paths) < 2:
        raise PDFError("Select at least two PDF files to merge.")
    result = fitz.open()
    try:
        for path in input_paths:
            doc = open_pdf(path)
            try:
                result.insert_pdf(doc)
            finally:
                doc.close()
        result.save(output_path)
    finally:
        result.close()


def extract_pages(input_path: str, page_numbers: list[int], output_path: str) -> None:
    """page_numbers are 1-indexed, in the desired output order. Duplicates allowed."""
    if not page_numbers:
        raise PDFError("No pages selected.")
    doc = open_pdf(input_path)
    try:
        for n in page_numbers:
            if n < 1 or n > doc.page_count:
                raise PDFError(f"Page {n} does not exist in this document ({doc.page_count} pages).")
        result = fitz.open()
        try:
            for n in page_numbers:
                result.insert_pdf(doc, from_page=n - 1, to_page=n - 1)
            result.save(output_path)
        finally:
            result.close()
    finally:
        doc.close()


def remove_pages(input_path: str, page_numbers: list[int], output_path: str) -> None:
    total = get_page_count(input_path)
    to_remove = set(page_numbers)
    keep = [n for n in range(1, total + 1) if n not in to_remove]
    if not keep:
        raise PDFError("Cannot remove all pages from the document.")
    extract_pages(input_path, keep, output_path)


def reorder_pages(input_path: str, new_order: list[int], output_path: str) -> None:
    total = get_page_count(input_path)
    if sorted(new_order) != list(range(1, total + 1)):
        raise PDFError("New order must include every page exactly once.")
    extract_pages(input_path, new_order, output_path)


def split_pdf(input_path: str, output_dir: str, ranges: list[tuple[int, int]]) -> list[str]:
    total = get_page_count(input_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(input_path).stem
    output_paths = []
    for i, (start, end) in enumerate(ranges, start=1):
        if start < 1 or end > total or start > end:
            raise PDFError(f"Invalid page range {start}-{end} for a {total}-page document.")
        pages = list(range(start, end + 1))
        out_path = out_dir / f"{stem}_part{i}.pdf"
        extract_pages(input_path, pages, str(out_path))
        output_paths.append(str(out_path))
    return output_paths


def rotate_pages(input_path: str, output_path: str, angle: int, page_numbers: list[int] | None = None) -> None:
    if angle % 90 != 0:
        raise PDFError("Rotation angle must be a multiple of 90 degrees.")
    doc = open_pdf(input_path)
    try:
        targets = page_numbers if page_numbers is not None else list(range(1, doc.page_count + 1))
        for n in targets:
            if n < 1 or n > doc.page_count:
                raise PDFError(f"Page {n} does not exist in this document ({doc.page_count} pages).")
            page = doc[n - 1]
            page.set_rotation((page.rotation + angle) % 360)
        doc.save(output_path)
    finally:
        doc.close()


def add_watermark(
    input_path: str,
    output_path: str,
    text: str,
    opacity: float = 0.3,
    font_size: float = 40,
    rotate: float = 0,
    color: str = "#808080",
) -> None:
    if not text.strip():
        raise PDFError("Watermark text cannot be empty.")
    rgb = _hex_to_rgb(color)  # raises PDFError up front on a malformed hex
    doc = open_pdf(input_path)
    try:
        for page in doc:
            # insert_textbox()'s own `rotate` parameter only accepts multiples of
            # 90 — verified empirically (raises "rotate must be multiple of 90").
            # insert_text() with a morph=(pivot, matrix) transform supports any
            # angle instead: the watermark is centered on the page via a computed
            # origin, then rotated around that same center point. This also means
            # the watermark no longer auto-wraps across multiple lines the way
            # insert_textbox() did — a deliberate, documented change (see this
            # plan's Global Constraints), matching the existing single-line text
            # field.
            width = fitz.get_text_length(text, fontname="helv", fontsize=font_size)
            center = fitz.Point(page.rect.width / 2, page.rect.height / 2)
            origin = fitz.Point(center.x - width / 2, center.y + font_size / 3)
            page.insert_text(
                origin,
                text,
                fontsize=font_size,
                fontname="helv",
                color=rgb,
                fill_opacity=opacity,
                morph=(center, fitz.Matrix(rotate)),
            )
        doc.save(output_path)
    finally:
        doc.close()


def crop_pdf(input_path: str, output_path: str, top: float, right: float, bottom: float, left: float) -> None:
    for name, value in (("top", top), ("right", right), ("bottom", bottom), ("left", left)):
        if not (0 <= value < 1):
            raise PDFError(f"Crop '{name}' must be between 0 and 1 (got {value}).")
    if left + right >= 1 or top + bottom >= 1:
        raise PDFError("The crop area must have a positive width and height.")
    doc = open_pdf(input_path)
    try:
        for page in doc:
            rect = page.rect
            new_rect = fitz.Rect(
                rect.x0 + left * rect.width,
                rect.y0 + top * rect.height,
                rect.x1 - right * rect.width,
                rect.y1 - bottom * rect.height,
            )
            # page.rect is the *displayed* (rotated) rectangle, but set_cropbox
            # validates against the unrotated mediabox — derotation_matrix maps
            # the former back into the latter (identity when rotation is 0).
            try:
                page.set_cropbox(new_rect * page.derotation_matrix)
            except ValueError as exc:
                raise PDFError(f"Could not apply this crop to '{Path(input_path).name}'.") from exc
        doc.save(output_path)
    finally:
        doc.close()


_PAGE_NUMBER_ALIGN = {
    "bottom-left": fitz.TEXT_ALIGN_LEFT,
    "bottom-center": fitz.TEXT_ALIGN_CENTER,
    "bottom-right": fitz.TEXT_ALIGN_RIGHT,
    "top-left": fitz.TEXT_ALIGN_LEFT,
    "top-center": fitz.TEXT_ALIGN_CENTER,
    "top-right": fitz.TEXT_ALIGN_RIGHT,
}

_PAGE_NUMBER_FORMATS = {"number", "number-of-total", "page-x-of-y"}

_PAGE_NUMBER_MARGIN = 36  # points; 0.5in, the conventional print margin
_PAGE_NUMBER_BAND_HEIGHT = 20  # points


def _format_page_number(fmt: str, page_num: int, total: int) -> str:
    if fmt == "number":
        return str(page_num)
    if fmt == "number-of-total":
        return f"{page_num} / {total}"
    return f"Page {page_num} of {total}"


def add_page_numbers(input_path: str, output_path: str, position: str, format: str) -> None:
    if position not in _PAGE_NUMBER_ALIGN:
        raise PDFError(f"Unknown page number position: {position}")
    if format not in _PAGE_NUMBER_FORMATS:
        raise PDFError(f"Unknown page number format: {format}")
    doc = open_pdf(input_path)
    try:
        total = doc.page_count
        for i, page in enumerate(doc, start=1):
            rect = page.rect
            if position.startswith("bottom"):
                band = fitz.Rect(
                    rect.x0 + _PAGE_NUMBER_MARGIN,
                    rect.y1 - _PAGE_NUMBER_MARGIN - _PAGE_NUMBER_BAND_HEIGHT,
                    rect.x1 - _PAGE_NUMBER_MARGIN,
                    rect.y1 - _PAGE_NUMBER_MARGIN,
                )
            else:
                band = fitz.Rect(
                    rect.x0 + _PAGE_NUMBER_MARGIN,
                    rect.y0 + _PAGE_NUMBER_MARGIN,
                    rect.x1 - _PAGE_NUMBER_MARGIN,
                    rect.y0 + _PAGE_NUMBER_MARGIN + _PAGE_NUMBER_BAND_HEIGHT,
                )
            try:
                page.insert_textbox(
                    band,
                    _format_page_number(format, i, total),
                    fontsize=10,
                    fontname="helv",
                    color=(0, 0, 0),
                    align=_PAGE_NUMBER_ALIGN[position],
                )
            except ValueError as exc:
                raise PDFError("This page is too small to add a page number to.") from exc
        doc.save(output_path)
    finally:
        doc.close()


def compress_pdf(input_path: str, output_path: str, image_quality: int = 60) -> None:
    if not 1 <= image_quality <= 100:
        raise PDFError("Image quality must be between 1 and 100.")
    doc = open_pdf(input_path)
    try:
        for page in doc:
            for img in page.get_images(full=True):
                xref = img[0]
                pix = None
                try:
                    pix = fitz.Pixmap(doc, xref)
                    if pix.colorspace and pix.colorspace.n >= 4:
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    if pix.alpha:
                        pix = fitz.Pixmap(pix, 0)
                    jpeg_bytes = pix.tobytes("jpeg", jpg_quality=image_quality)
                    page.replace_image(xref, stream=jpeg_bytes)
                except Exception:
                    continue  # skip images that can't be recompressed (e.g. stencil masks)
                finally:
                    pix = None
        doc.save(output_path, garbage=4, deflate=True)
    finally:
        doc.close()


def get_page_sizes(path: str) -> list[tuple[float, float]]:
    """The DISPLAYED (rotation-applied) size in PDF points of every page, in one
    pass over the file (calling get_page_size per page would reopen it each time)."""
    doc = open_pdf(path)
    try:
        return [(float(page.rect.width), float(page.rect.height)) for page in doc]
    finally:
        doc.close()


def render_page_thumbnail(input_path: str, page_number: int, max_size: int = 100) -> bytes:
    doc = open_pdf(input_path)
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise PDFError(f"Page {page_number} does not exist in this document ({doc.page_count} pages).")
        # Page access and rendering are where a lazily-opened image container
        # actually decodes its pixels — and so where a corrupt file blows up.
        try:
            page = doc[page_number - 1]
            rect = page.rect
            scale = max_size / max(rect.width, rect.height)
            matrix = fitz.Matrix(scale, scale)
            pix = page.get_pixmap(matrix=matrix)
        except Exception as exc:
            raise PDFError(f"Could not render a preview of '{Path(input_path).name}'.") from exc
        return pix.tobytes("png")
    finally:
        doc.close()


# A picture pymupdf4llm embedded in the Markdown: ![alt](data:image/png;base64,...)
_EMBEDDED_IMAGE = re.compile(r"!\[([^\]]*)\]\(data:image/([A-Za-z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)\)")


def pdf_to_markdown_zip(input_path: str, output_path: str) -> None:
    # Pictures are embedded in the Markdown by pymupdf4llm and unpacked into the
    # zip here, rather than letting pymupdf4llm write image files to a folder.
    # Its image writer rewrites spaces and ()[] in the WHOLE image path (folder
    # included) and then saves to the rewritten spelling, which does not exist -
    # so a temp folder like C:/Users/Jane Doe/AppData/Local/Temp made any PDF
    # with a picture fail. Doing the unpacking ourselves needs no folder at all.
    # KNOWN LIMITATION (investigated and confirmed unfixable this
    # session): a page auto-rotated by this app's own OCR feature
    # (app/core/ocr.py's ocr_pdf, which always passes rotate_pages=True)
    # can come through with empty/missing text here. pymupdf4llm runs
    # its own internal OCR-detection step before extraction (deciding,
    # per page, whether to trust existing OCR text or re-OCR it itself),
    # and that step counts "existing OCR spans" using a text-extraction
    # call that misses the invisible OCR text on such a page - the same
    # underlying MuPDF clipping issue fixed elsewhere in this codebase
    # (see Compare PDF / PDF-to-PowerPoint's get_textpage(clip=
    # fitz.INFINITE_RECT()) fix) - but here the detection lives in a
    # private nested closure inside pymupdf4llm's own call chain, not an
    # importable/patchable name. Confirmed NOT fixable via monkeypatching
    # fitz.TEXT_MEDIABOX_CLIP=0, widening to_markdown()'s own margins=
    # parameter, or passing use_ocr=OCRMode.NEVER - individually or all
    # combined, each still produced 0 chars of text on a rotated-and-
    # OCR'd fixture. Locked in by
    # test_pdf_to_markdown_zip_on_rotated_ocred_page_documents_known_limitation
    # in tests/test_pdf_ops.py; revisit if a future pymupdf4llm upgrade
    # ever makes that test start failing.
    markdown_text = pymupdf4llm.to_markdown(input_path, embed_images=True)
    with zipfile.ZipFile(output_path, "w") as zf:
        count = 0

        def unpack(match: re.Match) -> str:
            nonlocal count
            count += 1
            kind = match.group(2).split("+")[0].lower()
            name = f"image-{count:04d}.{'jpg' if kind == 'jpeg' else kind}"
            zf.writestr(name, base64.b64decode(match.group(3)))
            # Stored FLAT at the zip's root next to document.md, so the reference is
            # just the (link-safe) file name and stays valid once extracted anywhere.
            return f"![{match.group(1)}]({name})"

        markdown_text = _EMBEDDED_IMAGE.sub(unpack, markdown_text)
        zf.writestr("document.md", markdown_text)


def render_to_images(
    input_path: str, output_dir: str, dpi: int = 150, image_format: str = "png"
) -> list[str]:
    fmt = image_format.lower()
    if fmt not in ("png", "jpg", "jpeg"):
        raise PDFError("Image format must be png or jpg.")
    doc = open_pdf(input_path)
    try:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(input_path).stem
        zoom = dpi / 72
        matrix = fitz.Matrix(zoom, zoom)
        output_paths = []
        for i, page in enumerate(doc, start=1):
            pix = page.get_pixmap(matrix=matrix)
            out_path = out_dir / f"{stem}_page{i}.{fmt}"
            pix.save(str(out_path))
            output_paths.append(str(out_path))
        return output_paths
    finally:
        doc.close()


def images_to_pdf(image_paths: list[str], output_path: str, fit_mode: str) -> None:
    if fit_mode not in ("fit", "fill"):
        raise PDFError(f"Unknown fit mode: {fit_mode}")
    if not image_paths:
        raise PDFError("Select at least one image.")
    result = fitz.open()
    try:
        for path in image_paths:
            doc = open_pdf(path)
            try:
                # doc[0].rect is the first access that forces a real decode of a
                # lazily-opened image, so a corrupt file surfaces here.
                img_rect = doc[0].rect
            except Exception as exc:
                raise PDFError(f"Could not read image '{Path(path).name}'.") from exc
            finally:
                doc.close()
            img_w, img_h = img_rect.width, img_rect.height
            page_w, page_h = (842, 595) if img_w > img_h else (595, 842)
            page = result.new_page(width=page_w, height=page_h)
            img_aspect = img_w / img_h
            page_aspect = page_w / page_h
            if fit_mode == "fit":
                if img_aspect > page_aspect:
                    target_w, target_h = page_w, page_w / img_aspect
                else:
                    target_h, target_w = page_h, page_h * img_aspect
            else:
                # Fill: the overflowing part of the image is only *visually*
                # clipped at render time — the full-resolution image is still
                # embedded in the PDF, so Fill neither shrinks the file nor
                # removes the cropped-away pixel data.
                if img_aspect > page_aspect:
                    target_h, target_w = page_h, page_h * img_aspect
                else:
                    target_w, target_h = page_w, page_w / img_aspect
            x0 = (page_w - target_w) / 2
            y0 = (page_h - target_h) / 2
            try:
                page.insert_image(fitz.Rect(x0, y0, x0 + target_w, y0 + target_h), filename=path)
            except Exception as exc:
                raise PDFError(f"Could not insert image '{Path(path).name}' into the PDF.") from exc
        result.save(output_path)
    finally:
        result.close()


def redact_pdf(input_path: str, output_path: str, redactions: list[dict]) -> None:
    if not redactions:
        raise PDFError("Select at least one area to redact.")
    doc = open_pdf(input_path)
    try:
        for r in redactions:
            page_num = r["page"]
            if page_num < 1 or page_num > doc.page_count:
                raise PDFError(f"Page {page_num} does not exist in this document ({doc.page_count} pages).")
        for r in redactions:
            for name in ("top", "right", "bottom", "left"):
                value = r[name]
                if not (0 <= value < 1):
                    raise PDFError(f"Redaction '{name}' must be between 0 and 1 (got {value}).")
            if r["left"] + r["right"] >= 1 or r["top"] + r["bottom"] >= 1:
                raise PDFError("Each redaction area must have a positive width and height.")
        pages_with_annots = set()
        for r in redactions:
            page = doc[r["page"] - 1]
            rect = page.rect
            redact_rect = fitz.Rect(
                rect.x0 + r["left"] * rect.width,
                rect.y0 + r["top"] * rect.height,
                rect.x1 - r["right"] * rect.width,
                rect.y1 - r["bottom"] * rect.height,
            )
            # page.rect is the *displayed* (rotated) rectangle the user drew on,
            # but add_redact_annot interprets coordinates in the unrotated
            # mediabox — derotation_matrix maps the former back into the latter
            # (identity when rotation is 0). Same step as crop_pdf/set_cropbox:
            # without it a rotated page's marked text survives untouched while
            # an unrelated region gets destroyed.
            page.add_redact_annot(redact_rect * page.derotation_matrix, fill=(0, 0, 0))
            pages_with_annots.add(r["page"])
        for page_num in pages_with_annots:
            doc[page_num - 1].apply_redactions()
        doc.save(output_path)
    finally:
        doc.close()


def _page_text_spans(page: fitz.Page) -> list[dict]:
    """Raw PyMuPDF span dicts for a page, in document order, whitespace-only
    spans skipped. Coordinates in each span's "bbox"/"origin" are in unrotated
    mediabox space — the space add_redact_annot/insert_text/set_cropbox all
    expect. edit_pdf (Task 3) reuses this exact function so a run_index from
    extract_text_runs always refers to the same span here.

    clip=fitz.INFINITE_RECT() for the same reason compare_pdf.py's
    extract_page_texts and pdf_to_office.py's pdf_to_pptx need it: PyMuPDF's
    default text-extraction clip excludes a rotated OCR'd page's invisible
    text layer entirely (verified empirically — 0 spans with the default
    clip vs. the expected count with this wider one, on this app's own
    rotate_pages=True OCR output), which silently made every run on such a
    page undetectable and unclickable in Edit PDF's text-edit tool.
    """
    spans = []
    for block in page.get_textpage(clip=fitz.INFINITE_RECT()).extractDICT()["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if span["text"].strip():
                    spans.append(span)
    return spans


def _runs_for_page(page) -> list[dict]:
    rect = page.rect
    runs = []
    for index, span in enumerate(_page_text_spans(page)):
        # span["bbox"] is raw/unrotated; page.rotation_matrix maps it into
        # the *displayed* rect the frontend renders click targets over
        # (finding #2 — the inverse of crop_pdf/redact_pdf's derotation step).
        displayed = fitz.Rect(span["bbox"]) * page.rotation_matrix
        flags = span["flags"]
        runs.append(
            {
                "index": index,
                "text": span["text"],
                "font": span["font"],
                "size": span["size"],
                "bold": bool(flags & 16),
                "italic": bool(flags & 2),
                "bbox": {
                    "top": (displayed.y0 - rect.y0) / rect.height,
                    "left": (displayed.x0 - rect.x0) / rect.width,
                    "right": (rect.x1 - displayed.x1) / rect.width,
                    "bottom": (rect.y1 - displayed.y1) / rect.height,
                },
            }
        )
    return runs


def extract_text_runs(input_path: str, page_number: int) -> list[dict]:
    doc = open_pdf(input_path)
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise PDFError(f"Page {page_number} does not exist in this document ({doc.page_count} pages).")
        return _runs_for_page(doc[page_number - 1])
    finally:
        doc.close()


def extract_page_info(input_path: str) -> list[dict]:
    """Everything the Edit PDF tool needs to know about every page, in ONE pass
    over the file: [{"runs", "width_pt", "height_pt", "rotation"}, ...]. Asking
    extract_text_runs / get_page_size / get_page_rotation page by page reopens
    the document three times per page, which is ten times slower or worse on a
    long or large file. A page whose text cannot be read keeps its size and
    rotation and just has no editable runs."""
    doc = open_pdf(input_path)
    try:
        info = []
        for page in doc:
            try:
                runs = _runs_for_page(page)
            except Exception:
                runs = []
            info.append({
                "runs": runs,
                "width_pt": float(page.rect.width),
                "height_pt": float(page.rect.height),
                "rotation": page.rotation,
            })
        return info
    finally:
        doc.close()


_TEXT_EDIT_MIN_SIZE = 6
_TEXT_EDIT_SHRINK_FACTOR = 0.5

_SHAPE_TYPES = {"rectangle", "ellipse", "line", "arrow"}


def _base14_alias(family: str, bold: bool, italic: bool) -> str:
    return font_code(family, bold, italic)


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        raise PDFError(f"Invalid color: {hex_color}")
    try:
        return (int(value[0:2], 16) / 255, int(value[2:4], 16) / 255, int(value[4:6], 16) / 255)
    except ValueError as exc:
        raise PDFError(f"Invalid color: {hex_color}") from exc


def _validate_stroke(el: dict) -> None:
    if not el["points"]:
        raise PDFError("A hand-drawn stroke must have at least one point.")
    for pt in el["points"]:
        if not (0 <= pt["x"] <= 1) or not (0 <= pt["y"] <= 1):
            raise PDFError("Stroke points must be within the page.")
    _hex_to_rgb(el["color"])  # raises PDFError up front on a malformed hex
    opacity = el.get("opacity")
    if opacity is not None:
        if isinstance(opacity, bool) or not isinstance(opacity, (int, float)) or not (0 < opacity <= 1):
            raise PDFError("Stroke opacity must be greater than 0 and at most 1.")


def _validate_shape(el: dict) -> None:
    for name in ("x0", "y0", "x1", "y1"):
        value = el[name]
        if not (0 <= value <= 1):
            raise PDFError(f"Shape '{name}' must be between 0 and 1 (got {value}).")
    if el["shape"] in ("rectangle", "ellipse"):
        if el["x0"] == el["x1"] or el["y0"] == el["y1"]:
            raise PDFError("The shape must have a positive width and height.")
    elif el["x0"] == el["x1"] and el["y0"] == el["y1"]:
        raise PDFError("A line or arrow must have two distinct points.")
    _hex_to_rgb(el["color"])  # raises PDFError up front on a malformed hex


def _validate_highlight(el: dict) -> None:
    for name in ("top", "right", "bottom", "left"):
        value = el[name]
        if not (0 <= value < 1):
            raise PDFError(f"Highlight '{name}' must be between 0 and 1 (got {value}).")
    if el["left"] + el["right"] >= 1 or el["top"] + el["bottom"] >= 1:
        raise PDFError("The highlight area must have a positive width and height.")
    _hex_to_rgb(el["color"])  # raises PDFError up front on a malformed hex


def _validate_image_element(el: dict, image_paths: dict[str, str]) -> None:
    if el["file_id"] not in image_paths:
        raise PDFError(f"Image '{el['file_id']}' was not uploaded.")
    if not (0 <= el["x"] <= 1) or not (0 <= el["y"] <= 1):
        raise PDFError("Image position must be within the page.")
    if not (0 < el["width"] <= 1) or not (0 < el["height"] <= 1):
        raise PDFError("Image width and height must be positive fractions of the page.")
    if el["x"] + el["width"] > 1 or el["y"] + el["height"] > 1:
        raise PDFError("The image must fit within the page.")


def text_edit_final_sizes(segments: list[dict], original_width: float) -> list[float]:
    """The size each replacement segment is actually drawn at: when the whole
    replacement is wider than the original run (measured in each segment's
    own base-14 font at its own size), every segment is scaled by the same
    factor - never below _TEXT_EDIT_SHRINK_FACTOR - and no segment goes below
    _TEXT_EDIT_MIN_SIZE (that floor applies even when nothing shrinks, so a
    4pt run that fits is still drawn at 6pt). Single source of truth: _apply_text_edit draws with
    it and the desktop preview sizes its on-screen text with it, so the two
    can't drift apart."""
    resolved = [
        (seg["text"], _base14_alias(seg["family"], seg["bold"], seg["italic"]), seg["size"])
        for seg in segments
    ]
    total_measured = sum(fitz.get_text_length(text, fontname=fontname, fontsize=size) for text, fontname, size in resolved)
    scale = 1.0
    if total_measured > original_width > 0:
        scale = max(_TEXT_EDIT_SHRINK_FACTOR, original_width / total_measured)
    return [float(max(size * scale, _TEXT_EDIT_MIN_SIZE)) for _text, _fontname, size in resolved]


def _validate_text_edit_segments(el: dict) -> None:
    """Rejects malformed segments up front with a clean PDFError instead of a
    raw KeyError/TypeError deep inside the apply step. An unknown `family` is
    deliberately NOT rejected: _base14_alias falls back to helvetica, and the
    web app's own TextSegment schema leaves family an unconstrained string."""
    segments = el["segments"]
    if not isinstance(segments, list):
        raise PDFError("Text edit segments must be a list.")
    for seg in segments:
        if not isinstance(seg, dict):
            raise PDFError("Each text edit segment must be an object.")
        for key, kind in (("text", str), ("family", str), ("bold", bool), ("italic", bool)):
            if key not in seg or not isinstance(seg[key], kind):
                raise PDFError(f"Text edit segment '{key}' is missing or the wrong type.")
        size = seg.get("size")
        if isinstance(size, bool) or not isinstance(size, (int, float)) or not math.isfinite(size) or size <= 0:
            raise PDFError("Text edit segment 'size' must be a positive number.")


def _apply_text_edit(
    page: fitz.Page, span: dict, segments: list[dict], override_xy: tuple[float, float] | None = None
) -> list[tuple]:
    """Adds the redact annotation for this run's original text and returns one
    (origin, text, fontname, size, color, rotate) tuple per segment, in left-to-right
    order, needed to insert the replacement side-by-side on the same
    baseline.

    Verified empirically (unchanged from before this function supported
    multiple segments): inserting replacement text right away (before
    page.apply_redactions() has actually run) does NOT work in this PyMuPDF
    build — the new text overlaps the same rect as the pending redaction
    annotation, and apply_redactions() clips/removes it right along with the
    original, since redaction acts on whatever is in the content stream at
    the moment it runs, not just what was there when the annotation was
    added. The caller must call page.apply_redactions() first and only then
    insert the text this function returns.
    """
    raw_bbox = fitz.Rect(span["bbox"])
    page.add_redact_annot(raw_bbox, fill=(1, 1, 1))
    resolved = [
        (seg["text"], _base14_alias(seg["family"], seg["bold"], seg["italic"]), seg["size"])
        for seg in segments
    ]
    final_sizes = text_edit_final_sizes(segments, raw_bbox.width)
    color = fitz.sRGB_to_pdf(span.get("color", 0))
    inserts = []

    if override_xy is not None:
        # The replacement is being drawn at a NEW position the user dragged
        # it to (a page fraction, matching every other element type's
        # convention), not at the original run's own spot. Two things the
        # "redact in place" case gets for free break once position and
        # redaction diverge — both verified empirically against a real
        # rotated PDF before writing this (see the movable-text-edit plan):
        # insert_text's default rotate=0 only looks right when reusing the
        # original run's own raw origin, and the multi-segment x-advance
        # must happen in DISPLAYED space, not raw space, or later segments
        # drift off the wrong axis once the page is rotated.
        rect = page.rect
        dm = page.derotation_matrix
        rm = page.rotation_matrix
        displayed_bbox = raw_bbox * rm
        baseline_offset = (fitz.Point(*span["origin"]) * rm) - displayed_bbox.tl
        x_frac, y_frac = override_xy
        new_topleft_displayed = fitz.Point(rect.x0 + x_frac * rect.width, rect.y0 + y_frac * rect.height)
        cursor_displayed = new_topleft_displayed + baseline_offset
        rotate = page.rotation % 360
        for (text, fontname, _size), final_size in zip(resolved, final_sizes):
            origin = fitz.Point(cursor_displayed.x, cursor_displayed.y) * dm
            inserts.append((origin, text, fontname, final_size, color, rotate))
            advance = fitz.get_text_length(text, fontname=fontname, fontsize=final_size)
            cursor_displayed = fitz.Point(cursor_displayed.x + advance, cursor_displayed.y)
        return inserts

    x = raw_bbox.x0
    y = span["origin"][1]
    for (text, fontname, _size), final_size in zip(resolved, final_sizes):
        inserts.append((fitz.Point(x, y), text, fontname, final_size, color, 0))
        x += fitz.get_text_length(text, fontname=fontname, fontsize=final_size)
    return inserts


def _apply_stroke(page: fitz.Page, el: dict) -> None:
    rect = page.rect
    raw_points = [
        fitz.Point(rect.x0 + pt["x"] * rect.width, rect.y0 + pt["y"] * rect.height) * page.derotation_matrix
        for pt in el["points"]
    ]
    single_point = len(raw_points) == 1
    if single_point:
        p = raw_points[0]
        raw_points = [p, fitz.Point(p.x + 0.1, p.y + 0.1)]
    # Draw into the content stream (not add_ink_annot) so strokes participate
    # in the same paint order as shapes/highlights/images/text — PDF viewers
    # always render annotations above page content regardless of array
    # position, which silently defeated z-order (bring-to-front/send-to-back)
    # for strokes.
    shape = page.new_shape()
    shape.draw_polyline(raw_points)
    opacity = el.get("opacity")
    finish_args = {"color": _hex_to_rgb(el["color"]), "width": el["width"]}
    if opacity is not None and opacity < 1:
        # Freehand highlighter: translucent, round-capped so a dot or the
        # ends of a swipe look like a marker rather than a cut-off bar.
        finish_args.update(stroke_opacity=opacity, lineCap=1, lineJoin=1)
    elif single_point:
        # A click with no drag is a dot; a round cap gives it a body.
        finish_args.update(lineCap=1, lineJoin=1)
    shape.finish(**finish_args)
    shape.commit()


def _to_raw_point(page: fitz.Page, fx: float, fy: float) -> fitz.Point:
    rect = page.rect
    displayed = fitz.Point(rect.x0 + fx * rect.width, rect.y0 + fy * rect.height)
    return displayed * page.derotation_matrix


def _draw_arrow(shape, p0: fitz.Point, p1: fitz.Point, color: tuple, width: float) -> None:
    shape.draw_line(p0, p1)
    shape.finish(color=color, width=width)
    angle = math.atan2(p1.y - p0.y, p1.x - p0.x)
    head_len = max(8, width * 3)
    head_angle = math.radians(25)
    h1 = fitz.Point(p1.x - head_len * math.cos(angle - head_angle), p1.y - head_len * math.sin(angle - head_angle))
    h2 = fitz.Point(p1.x - head_len * math.cos(angle + head_angle), p1.y - head_len * math.sin(angle + head_angle))
    shape.draw_polyline([h1, p1, h2, h1])
    shape.finish(color=color, fill=color, width=width, closePath=True)


def _apply_shape(page: fitz.Page, el: dict) -> None:
    p0 = _to_raw_point(page, el["x0"], el["y0"])
    p1 = _to_raw_point(page, el["x1"], el["y1"])
    color = _hex_to_rgb(el["color"])
    width = el["width"]
    shape = page.new_shape()
    if el["shape"] in ("rectangle", "ellipse"):
        raw_rect = fitz.Rect(p0, p1)
        raw_rect.normalize()
        fill = color if el.get("filled") else None
        if el["shape"] == "rectangle":
            shape.draw_rect(raw_rect)
        else:
            shape.draw_oval(raw_rect)
        shape.finish(color=color, width=width, fill=fill)
    elif el["shape"] == "line":
        shape.draw_line(p0, p1)
        shape.finish(color=color, width=width)
    else:
        _draw_arrow(shape, p0, p1, color, width)
    shape.commit()


def _apply_highlight(page: fitz.Page, el: dict) -> None:
    rect = page.rect
    displayed = fitz.Rect(
        rect.x0 + el["left"] * rect.width,
        rect.y0 + el["top"] * rect.height,
        rect.x1 - el["right"] * rect.width,
        rect.y1 - el["bottom"] * rect.height,
    )
    raw = displayed * page.derotation_matrix
    shape = page.new_shape()
    shape.draw_rect(raw)
    shape.finish(fill=_hex_to_rgb(el["color"]), fill_opacity=0.4, color=None)
    shape.commit()


def _apply_image(page: fitz.Page, el: dict, image_path: str) -> None:
    rect = page.rect
    displayed = fitz.Rect(
        rect.x0 + el["x"] * rect.width,
        rect.y0 + el["y"] * rect.height,
        rect.x0 + (el["x"] + el["width"]) * rect.width,
        rect.y0 + (el["y"] + el["height"]) * rect.height,
    )
    raw = displayed * page.derotation_matrix
    try:
        # The rect is derotated back into mediabox space, but the image's own
        # pixels are not — without a compensating rotation the image draws
        # sideways (and letterboxed inside the aspect-swapped raw rect) at
        # 90/270 degrees, and upside-down at 180. Verified empirically across
        # every (page.rotation, rotate) pair: rotate=page.rotation is the one
        # that reproduces the source image upright in DISPLAYED space —
        # (-page.rotation) % 360 lands 180 degrees out.
        # keep_proportion defaults to True, which auto-fits the image's TRUE
        # proportions within whatever rect it's given (silently overriding a
        # non-proportional resize the user made deliberately via an edge
        # handle). False makes the export always match exactly what the
        # editor's box showed — the frontend is responsible for starting the
        # box correctly proportioned (Step 6/7 below) and the user opts into
        # distortion explicitly via the width-only/height-only handles.
        page.insert_image(raw, filename=image_path, rotate=page.rotation % 360, keep_proportion=False)
    except Exception as exc:
        raise PDFError(f"Could not insert image '{Path(image_path).name}' into the PDF.") from exc


_NEW_TEXT_FAMILIES = {"helvetica", "times", "courier"}
_NEW_TEXT_ALIGNS = {"left", "center", "right"}
_NEW_TEXT_LINE_SPACINGS = (1.0, 1.15, 1.5, 2.0)


def _validate_new_text(el: dict, page_rect: fitz.Rect, page_num: int) -> None:
    """Validate a new_text element against the displayed page rect.

    The box height is never taken from the element: it is derived from the
    shared layout rule, so the export, the desktop preview and the web preview
    agree on where the box ends.
    """
    if not el["text"].strip():
        raise PDFError("Add some text before running.")
    if not (0 <= el["x"] <= 1) or not (0 <= el["y"] <= 1):
        raise PDFError("Text box position must be within the page.")
    if not el["width"] > 0:
        raise PDFError("Text box width must be a positive fraction of the page.")
    if el["family"] not in _NEW_TEXT_FAMILIES:
        raise PDFError(f"Unknown font family: {el['family']}")
    if el["align"] not in _NEW_TEXT_ALIGNS:
        raise PDFError(f"Unknown text alignment: {el['align']}")
    line_spacing = el.get("line_spacing", 1.0)
    if line_spacing not in _NEW_TEXT_LINE_SPACINGS:
        raise PDFError(f"Unknown line spacing: {line_spacing}")
    if not (0.5 <= el.get("border_width", 1.0) <= 4):
        raise PDFError("Border width must be between 0.5 and 4 points.")
    _hex_to_rgb(el["color"])  # raises PDFError up front on a malformed hex
    for key in ("border_color", "background_color"):
        if el.get(key) is not None:
            _hex_to_rgb(el[key])
    bad = unsupported_chars(el["text"], el["family"], el["bold"], el["italic"])
    if bad:
        raise PDFError(f"A text box on page {page_num} contains characters the fonts can't show: {describe_chars(bad)}")
    # The same rule the desktop and web apps flag a box with, so they agree.
    if runs_past_right_edge(el, page_rect.width):
        raise PDFError(f"A text box on page {page_num} runs off the page \u2014 {OFF_RIGHT_ADVICE}.")
    layout = _new_text_layout(el, page_rect.width)
    if el["y"] * page_rect.height + layout["height"] > page_rect.height + 1e-6:
        raise PDFError(f"A text box on page {page_num} runs off the page \u2014 {OFF_BOTTOM_ADVICE}.")


def _new_text_layout(el: dict, page_width: float) -> dict:
    return layout_text(
        el["text"], el["family"], el["bold"], el["italic"], el["size"],
        el.get("line_spacing", 1.0), el["width"] * page_width, el["align"],
    )


def _has_form_fonts(doc: fitz.Document) -> bool:
    """Whether the document has form fields, or an /AcroForm that keeps
    default resources (/DR) whose fonts a later form fill would use."""
    if doc.is_form_pdf:
        return True
    try:
        kind, _ = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/DR")
    except Exception:
        return False
    return kind != "null"


def _apply_new_text(page: fitz.Page, el: dict) -> None:
    rect = page.rect
    layout = _new_text_layout(el, rect.width)
    x0 = rect.x0 + el["x"] * rect.width
    y0 = rect.y0 + el["y"] * rect.height
    box = fitz.Rect(x0, y0, x0 + el["width"] * rect.width, y0 + layout["height"])
    dm = page.derotation_matrix

    code = font_code(el["family"], el["bold"], el["italic"])
    fontname = f"NT{code}"
    size = el["size"]
    color = _hex_to_rgb(el["color"])
    background = el.get("background_color")
    border = el.get("border_color")

    # Layout happens in DISPLAYED space (what the user drew); each point is
    # mapped to raw space only when drawn, via `* dm`, with `rotate=` telling
    # insert_text how to orient the glyphs.
    raw_box = fitz.Rect(box) * dm
    raw_box.normalize()
    if background or border:
        shape = page.new_shape()
        if background:
            shape.draw_rect(raw_box)
            shape.finish(color=None, fill=_hex_to_rgb(background), width=0)
        if border:
            shape.draw_rect(raw_box)
            shape.finish(color=_hex_to_rgb(border), fill=None, width=el.get("border_width", 1.0))
        shape.commit()

    if not any(f[4] == fontname for f in page.get_fonts()):
        page.insert_font(fontname=fontname, fontbuffer=fitz.Font(code).buffer)
    underline = layout["underline"]
    for line in layout["lines"]:
        if not line["text"]:
            continue
        x = box.x0 + line["x"]
        y = box.y0 + line["baseline"]
        page.insert_text(
            fitz.Point(x, y) * dm, line["text"], fontsize=size, fontname=fontname,
            color=color, rotate=page.rotation % 360,
        )
        if el["underline"]:
            underline_y = y + underline["offset"]
            page.draw_line(
                fitz.Point(x, underline_y) * dm, fitz.Point(x + line["width"], underline_y) * dm,
                color=color, width=underline["thickness"],
            )


def edit_pdf(input_path: str, output_path: str, elements: list[dict], image_paths: dict[str, str]) -> None:
    if not elements:
        raise PDFError("Add at least one edit before running.")
    doc = open_pdf(input_path)
    try:
        run_cache: dict[int, list[dict]] = {}
        for el in elements:
            page_num = el["page"]
            if page_num < 1 or page_num > doc.page_count:
                raise PDFError(f"Page {page_num} does not exist in this document ({doc.page_count} pages).")
            el_type = el["type"]
            if el_type == "text_edit":
                _validate_text_edit_segments(el)
                if page_num not in run_cache:
                    run_cache[page_num] = _page_text_spans(doc[page_num - 1])
                spans = run_cache[page_num]
                if el["run_index"] < 0 or el["run_index"] >= len(spans):
                    raise PDFError(f"Text run {el['run_index']} not found on page {page_num}.")
                has_x, has_y = el.get("x") is not None, el.get("y") is not None
                if has_x != has_y:
                    raise PDFError("Text position requires both x and y.")
                if has_x and (not (0 <= el["x"] <= 1) or not (0 <= el["y"] <= 1)):
                    raise PDFError("Text position must be within the page.")
            elif el_type == "stroke":
                _validate_stroke(el)
            elif el_type == "shape":
                if el["shape"] not in _SHAPE_TYPES:
                    raise PDFError(f"Unknown shape: {el['shape']}")
                _validate_shape(el)
            elif el_type == "highlight":
                _validate_highlight(el)
            elif el_type == "image":
                _validate_image_element(el, image_paths)
            elif el_type == "new_text":
                _validate_new_text(el, doc[page_num - 1].rect, page_num)
            else:
                raise PDFError(f"Unknown element type: {el_type}")

        text_edits_by_page: dict[int, list[dict]] = {}
        other_elements = []
        for el in elements:
            if el["type"] == "text_edit":
                text_edits_by_page.setdefault(el["page"], []).append(el)
            else:
                other_elements.append(el)

        # Text edits apply first, settling each page's content stream before
        # anything else is layered on top. Replacement text is inserted only
        # after apply_redactions() has run for the page — see _apply_text_edit.
        for page_num, page_edits in text_edits_by_page.items():
            page = doc[page_num - 1]
            spans = run_cache[page_num]
            pending_inserts = []
            for el in page_edits:
                span = spans[el["run_index"]]
                override_xy = (el["x"], el["y"]) if el.get("x") is not None else None
                pending_inserts.extend(_apply_text_edit(page, span, el["segments"], override_xy))
            page.apply_redactions()
            for origin, text, fontname, size, color, rotate in pending_inserts:
                page.insert_text(origin, text, fontsize=size, fontname=fontname, color=color, rotate=rotate)

        # Then strokes/shapes/highlights/images, in the order the user created them.
        for el in other_elements:
            page = doc[el["page"] - 1]
            if el["type"] == "stroke":
                _apply_stroke(page, el)
            elif el["type"] == "shape":
                _apply_shape(page, el)
            elif el["type"] == "highlight":
                _apply_highlight(page, el)
            elif el["type"] == "image":
                _apply_image(page, el, image_paths[el["file_id"]])
            elif el["type"] == "new_text":
                _apply_new_text(page, el)

        # Subsetting only shrinks the file. It is skipped for a PDF with form
        # fields, or with an AcroForm that keeps default resources (/DR) and
        # no fields (common after flattening): subset_fonts() works on every
        # font in the document, and a font /DR shares with page content would
        # be cut down to the characters drawn now, so filling a field later
        # with other characters could show missing glyphs.
        if any(el["type"] == "new_text" for el in elements) and not _has_form_fonts(doc):
            # If MuPDF's subsetter fails on some font in this PDF, keep the
            # full fonts: same output, larger file.
            try:
                doc.subset_fonts()
            except Exception:
                pass
        doc.save(output_path)
    finally:
        doc.close()


_FORM_FIELD_TYPE_NAMES = {"Text": "text", "CheckBox": "checkbox", "ComboBox": "combobox"}


def _page_form_widgets(page: fitz.Page) -> list:
    """Kept-type widgets for a page, in document order — RadioButton, ListBox,
    Signature, and any other type are skipped. fill_form (Task 3) reuses this
    exact function so an index from extract_form_fields always refers to the
    same widget here.
    """
    return [w for w in page.widgets() if w.field_type_string in _FORM_FIELD_TYPE_NAMES]


def extract_form_fields(input_path: str) -> list[dict]:
    doc = open_pdf(input_path)
    try:
        fields = []
        for page_num in range(1, doc.page_count + 1):
            page = doc[page_num - 1]
            rect = page.rect
            for index, w in enumerate(_page_form_widgets(page)):
                # widget.rect is raw/unrotated; page.rotation_matrix maps it into
                # the *displayed* rect the frontend positions form controls over
                # (same convention and same mapping extract_text_runs uses for
                # span["bbox"] — verified empirically for widgets this session).
                displayed = fitz.Rect(w.rect) * page.rotation_matrix
                field_type = _FORM_FIELD_TYPE_NAMES[w.field_type_string]
                if field_type == "checkbox":
                    value = w.field_value not in (None, "", "Off")
                else:
                    value = w.field_value or ""
                fields.append(
                    {
                        "page": page_num,
                        "index": index,
                        "label": w.field_label or w.field_name,
                        "type": field_type,
                        "rect": {
                            "top": (displayed.y0 - rect.y0) / rect.height,
                            "left": (displayed.x0 - rect.x0) / rect.width,
                            "right": (rect.x1 - displayed.x1) / rect.width,
                            "bottom": (rect.y1 - displayed.y1) / rect.height,
                        },
                        "value": value,
                        "choices": list(w.choice_values) if field_type == "combobox" and w.choice_values else None,
                    }
                )
        return fields
    finally:
        doc.close()


def fill_form(input_path: str, output_path: str, values: list[dict]) -> None:
    if not values:
        raise PDFError("Fill in at least one field before running.")
    doc = open_pdf(input_path)
    try:
        for v in values:
            page_num = v["page"]
            if page_num < 1 or page_num > doc.page_count:
                raise PDFError(f"Page {page_num} does not exist in this document ({doc.page_count} pages).")
            widgets = _page_form_widgets(doc[page_num - 1])
            if v["index"] < 0 or v["index"] >= len(widgets):
                raise PDFError(f"Field {v['index']} not found on page {page_num}.")

        for v in values:
            page = doc[v["page"] - 1]
            widget = _page_form_widgets(page)[v["index"]]
            widget.field_value = v["value"]
            if v["value"] == "" and widget.field_type_string in ("Text", "ComboBox"):
                # PyMuPDF's widget writer skips falsy values, leaving /V (and the
                # appearance stream bake() uses) at the old value - clear /V
                # explicitly so update() regenerates an empty appearance.
                doc.xref_set_key(widget.xref, "V", "()")
            widget.update()

        doc.bake(annots=False, widgets=True)
        doc.save(output_path)
    finally:
        doc.close()
