import os
import shutil
from pathlib import Path

import pymupdf
import pikepdf
import pytest

from app.core.errors import PDFError
from app.core.ocr import ocr_pdf


def _make_image_only_pdf(path, text="This is a scanned-looking test page for OCR verification."):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 100), text, fontsize=14)
    zoom = 300 / 72
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
    scanned = pymupdf.open()
    scanned_page = scanned.new_page(width=612, height=792)
    scanned_page.insert_image(scanned_page.rect, pixmap=pix)
    scanned.save(str(path))
    scanned.close()
    doc.close()


def _normalized(text: str) -> str:
    """Collapses all whitespace into single spaces before a substring check.

    Tesseract's own page-segmentation occasionally inserts a line break
    mid-sentence in its recognized text (non-deterministic, depending on
    subtle rendering variance between runs/machines) even though the actual
    OCR was correct - observed intermittently on this exact fixture's longer
    sentence. Comparing on the recognized WORDS rather than the incidental
    line-wrap position keeps these assertions from flaking on a real,
    already-correct result."""
    return " ".join(text.split())


def test_ocr_pdf_adds_searchable_text_to_image_only_page(tmp_path):
    input_path = tmp_path / "input.pdf"
    _make_image_only_pdf(input_path)

    before = pymupdf.open(str(input_path))
    assert before[0].get_text().strip() == ""
    before.close()

    output_path = tmp_path / "output.pdf"
    result = ocr_pdf(str(input_path), str(output_path), languages=["eng"], convert_to_pdfa=False)

    assert result == {"pages_ocred": 1, "pages_skipped": 0}
    after = pymupdf.open(str(output_path))
    assert "This is a scanned-looking test page for OCR verification." in _normalized(after[0].get_text())
    after.close()


def test_ocr_pdf_skips_pages_that_already_have_text(tmp_path):
    image_page_pdf = tmp_path / "image_page.pdf"
    _make_image_only_pdf(image_page_pdf, text="Image page content.")

    doc = pymupdf.open()
    text_page = doc.new_page(width=612, height=792)
    text_page.insert_text((72, 100), "Already has real text.", fontsize=14)
    image_src = pymupdf.open(str(image_page_pdf))
    doc.insert_pdf(image_src)
    image_src.close()
    input_path = tmp_path / "input.pdf"
    doc.save(str(input_path))
    doc.close()

    output_path = tmp_path / "output.pdf"
    result = ocr_pdf(str(input_path), str(output_path), languages=["eng"], convert_to_pdfa=False)

    assert result == {"pages_ocred": 1, "pages_skipped": 1}
    after = pymupdf.open(str(output_path))
    assert "Already has real text." in _normalized(after[0].get_text())
    assert "Image page content." in _normalized(after[1].get_text())
    after.close()


def _has_pdfa_identifier(path: str) -> bool:
    # Verified this session: EVERY ocrmypdf output carries some XMP metadata,
    # even with output_type="pdf" — the presence of a /Metadata key alone
    # does NOT distinguish PDF/A from plain output. The genuine PDF/A marker
    # is the pdfaid:part/pdfaid:conformance fields inside that XMP stream,
    # confirmed present only in output_type="pdfa" output and absent from
    # output_type="pdf" output on the same input.
    doc = pymupdf.open(path)
    try:
        xml_metadata = doc.xref_get_key(doc.pdf_catalog(), "Metadata")
        if xml_metadata[0] == "null":
            return False
        meta_xref = int(xml_metadata[1].split()[0])
        content = doc.xref_stream(meta_xref)
        return b"pdfaid:part" in content
    finally:
        doc.close()


def test_ocr_pdf_with_pdfa_checkbox_produces_pdfa_metadata(tmp_path):
    input_path = tmp_path / "input.pdf"
    _make_image_only_pdf(input_path)

    output_path = tmp_path / "output.pdf"
    ocr_pdf(str(input_path), str(output_path), languages=["eng"], convert_to_pdfa=True)

    assert _has_pdfa_identifier(str(output_path))


def test_ocr_pdf_without_pdfa_checkbox_produces_plain_pdf(tmp_path):
    input_path = tmp_path / "input.pdf"
    _make_image_only_pdf(input_path)

    output_path = tmp_path / "output.pdf"
    ocr_pdf(str(input_path), str(output_path), languages=["eng"], convert_to_pdfa=False)

    assert not _has_pdfa_identifier(str(output_path))


def test_ocr_pdf_rejects_empty_language_list(tmp_path):
    input_path = tmp_path / "input.pdf"
    _make_image_only_pdf(input_path)

    with pytest.raises(PDFError):
        ocr_pdf(str(input_path), str(tmp_path / "output.pdf"), languages=[], convert_to_pdfa=False)


def test_ocr_pdf_raises_pdferror_for_encrypted_file(tmp_path):
    input_path = tmp_path / "encrypted.pdf"
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    pdf.save(str(input_path), encryption=pikepdf.Encryption(user="secret123", owner="secret123", R=6))
    pdf.close()

    with pytest.raises(PDFError):
        ocr_pdf(str(input_path), str(tmp_path / "output.pdf"), languages=["eng"], convert_to_pdfa=False)


def test_ocr_pdf_uses_only_vendored_binaries(tmp_path, monkeypatch):
    # Prove the app's own PATH-prepending is what makes ocrmypdf use the
    # vendored binaries, not a lucky fallback to whatever's on this dev
    # machine's system-wide PATH/Registry/Program Files.
    import app.core.ocr as ocr_module

    ocr_module._binaries_ensured = False  # reset the memoization for this test
    monkeypatch.setenv("PATH", r"C:\Windows\system32;C:\Windows")

    input_path = tmp_path / "input.pdf"
    _make_image_only_pdf(input_path)
    output_path = tmp_path / "output.pdf"

    ocr_pdf(str(input_path), str(output_path), languages=["eng"], convert_to_pdfa=False)

    after = pymupdf.open(str(output_path))
    assert "This is a scanned-looking test page for OCR verification." in _normalized(after[0].get_text())
    after.close()

    # Prove the actual resolution outcome, not just that the vendored path is
    # present somewhere in the PATH string. shutil.which is the same
    # resolution mechanism ocrmypdf's Windows fallback code uses internally
    # (see ocrmypdf/subprocess/_windows.py), so this directly demonstrates
    # that the app's PATH-prepending wins the ordering race against any
    # competing system install (PATH, Registry, or otherwise) rather than
    # merely coexisting with the vendored path in the environment variable.
    ocr_binaries_dir = str(Path(__file__).resolve().parent.parent / "ocr_binaries")
    tesseract_resolved = shutil.which("tesseract")
    gswin64c_resolved = shutil.which("gswin64c")
    assert tesseract_resolved is not None and ocr_binaries_dir in tesseract_resolved
    assert gswin64c_resolved is not None and ocr_binaries_dir in gswin64c_resolved


def test_ensure_ocr_binaries_on_path_wins_priority_over_competing_binaries(tmp_path, monkeypatch):
    # The test above proves OCR works correctly on a PATH that has been reset
    # to contain no competing Tesseract/Ghostscript at all - but that alone
    # can't distinguish "vendored dirs were prepended" from "vendored dirs
    # were merely appended somewhere" or even "not added at all, and
    # something else (e.g. the Windows Registry) supplied the binaries",
    # since there's nothing on PATH for the vendored copies to lose an
    # ordering fight against.
    #
    # This test closes that gap directly: it places FAKE competing
    # "tesseract.exe"/"gswin64c.exe" files earlier on PATH than anything
    # else, simulating a real end-user machine with its own separate
    # Tesseract/Ghostscript install, then proves _ensure_ocr_binaries_on_path
    # makes shutil.which - the exact resolution mechanism ocrmypdf's Windows
    # fallback code uses internally (see ocrmypdf/subprocess/_windows.py) -
    # resolve to the VENDORED binaries specifically, not the competing ones.
    # An append-instead-of-prepend implementation would fail this test,
    # because the fake competing binaries would win the resolution race.
    import app.core.ocr as ocr_module

    fake_bin_dir = tmp_path / "competing_system_install"
    fake_bin_dir.mkdir()
    (fake_bin_dir / "tesseract.exe").write_bytes(b"not the real tesseract")
    (fake_bin_dir / "gswin64c.exe").write_bytes(b"not the real ghostscript")
    monkeypatch.setenv(
        "PATH", os.pathsep.join([str(fake_bin_dir), r"C:\Windows\system32", r"C:\Windows"])
    )
    ocr_module._binaries_ensured = False  # reset the memoization for this test

    ocr_module._ensure_ocr_binaries_on_path()

    ocr_binaries_dir = str(Path(__file__).resolve().parent.parent / "ocr_binaries")
    tesseract_resolved = shutil.which("tesseract")
    gswin64c_resolved = shutil.which("gswin64c")
    assert tesseract_resolved is not None and ocr_binaries_dir in tesseract_resolved
    assert gswin64c_resolved is not None and ocr_binaries_dir in gswin64c_resolved
    assert str(fake_bin_dir) not in tesseract_resolved
    assert str(fake_bin_dir) not in gswin64c_resolved


from app.core.ocr import pdf_to_pdfa


def test_pdf_to_pdfa_converts_text_only_document_without_ocr(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 100), "This document already has real text.", fontsize=14)
    input_path = tmp_path / "input.pdf"
    doc.save(str(input_path))
    doc.close()

    output_path = tmp_path / "output.pdf"
    pdf_to_pdfa(str(input_path), str(output_path))

    assert output_path.exists()
    after = pymupdf.open(str(output_path))
    assert "This document already has real text." in _normalized(after[0].get_text())
    after.close()
    assert _has_pdfa_identifier(str(output_path))


def test_pdf_to_pdfa_on_image_only_document_does_not_ocr(tmp_path):
    # pdf_to_pdfa is a pure format conversion - it must NOT add a text layer,
    # even to a page that has none (that's ocr_pdf's job, not this one's).
    input_path = tmp_path / "input.pdf"
    _make_image_only_pdf(input_path, text="Should not be OCR'd by pdf_to_pdfa.")

    output_path = tmp_path / "output.pdf"
    pdf_to_pdfa(str(input_path), str(output_path))

    after = pymupdf.open(str(output_path))
    assert after[0].get_text().strip() == ""
    after.close()
