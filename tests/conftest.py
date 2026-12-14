import pymupdf
import pytest


@pytest.fixture(autouse=True)
def synchronous_page_rendering(monkeypatch):
    """Page tools draw their pages on a background thread; tests draw them
    straight away so they need not wait (the threaded path has its own tests)."""
    from app.ui.page_zoom import PageZoomMixin

    monkeypatch.setattr(PageZoomMixin, "_SYNC_RENDER", True)


@pytest.fixture(autouse=True)
def isolated_history_db(tmp_path, monkeypatch):
    """Tests must never write to the real Recent Files database."""
    monkeypatch.setenv("PDF_EDITOR_DATA_DIR", str(tmp_path / "appdata"))


@pytest.fixture
def make_pdf(tmp_path):
    counter = 0
    def _make(num_pages=3, text_prefix="Page"):
        nonlocal counter
        counter += 1
        path = tmp_path / f"sample_{counter}.pdf"
        doc = pymupdf.open()
        for i in range(num_pages):
            page = doc.new_page()
            page.insert_text((72, 72), f"{text_prefix} {i + 1}")
        doc.save(str(path))
        doc.close()
        return str(path)

    return _make
