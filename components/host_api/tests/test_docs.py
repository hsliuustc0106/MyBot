"""Document listing, paged reads, truncation, and PDF timeout protection."""

from __future__ import annotations

from pathlib import Path

import pytest

from host_api.api import HostApi
from todo_store.api import TodoStore


def _api(tmp_path: Path, *, pdf_timeout_s: float | None = None) -> HostApi:
    store = TodoStore(tmp_path / "todos.sqlite")
    if pdf_timeout_s is None:
        return HostApi(store, tmp_path)
    return HostApi(store, tmp_path, pdf_timeout_s=pdf_timeout_s)


def _write_pdf(path: Path, text: str) -> None:
    content = f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET\n"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
            "/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        f"<< /Length {len(content)} >>\nstream\n{content}endstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pieces = ["%PDF-1.1\n"]
    offsets = [0]
    position = len(pieces[0])
    for index, body in enumerate(objects, start=1):
        offsets.append(position)
        chunk = f"{index} 0 obj\n{body}\nendobj\n"
        pieces.append(chunk)
        position += len(chunk)
    xref_at = position
    xref = ["xref\n", f"0 {len(objects) + 1}\n", "0000000000 65535 f \n"]
    for offset in offsets[1:]:
        xref.append(f"{offset:010d} 00000 n \n")
    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    path.write_bytes("".join(pieces + xref + [trailer]).encode("latin-1"))


def test_doc_read_pages_text_and_pdf(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "notes.txt").write_text("page-one\fpage-two", encoding="utf-8")
    _write_pdf(docs / "sample.pdf", "HelloPDF")
    api = _api(tmp_path)
    listed = api.execute("doc_list", {}, test_tools=False)
    assert "notes.txt" in listed
    assert "sample.pdf" in listed
    text = api.execute(
        "doc_read_pages",
        {"path": "notes.txt", "start": 2, "end": 2},
        test_tools=False,
    )
    assert "page-two" in text
    assert "page-one" not in text
    pdf = api.execute(
        "doc_read_pages",
        {"path": "sample.pdf", "start": 1, "end": 1},
        test_tools=False,
    )
    assert "HelloPDF" in pdf


def test_doc_read_rejects_escape_and_truncates(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "long.txt").write_text("x" * 25000, encoding="utf-8")
    api = _api(tmp_path)
    with pytest.raises(ValueError):
        api.execute(
            "doc_read_pages",
            {"path": "../notes/profile.md", "start": 1, "end": 1},
            test_tools=False,
        )
    text = api.execute(
        "doc_read_pages",
        {"path": "long.txt", "start": 1, "end": 1},
        test_tools=False,
    )
    assert text.endswith("[truncated]")
    assert len(text) <= 20000


def test_malformed_pdf_returns_error_text(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "bad.pdf").write_bytes(b"%PDF-1.4\nthis is not a pdf")
    api = _api(tmp_path)
    text = api.execute(
        "doc_read_pages",
        {"path": "bad.pdf", "start": 1, "end": 1},
        test_tools=False,
    )
    assert "pdf" in text.lower()


def test_pdf_timeout_returns_stable_text(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    _write_pdf(docs / "sample.pdf", "HelloPDF")
    api = _api(tmp_path, pdf_timeout_s=0.0001)
    text = api.execute(
        "doc_read_pages",
        {"path": "sample.pdf", "start": 1, "end": 1},
        test_tools=False,
    )
    assert text == "pdf timeout"


def test_large_pdf_output_is_truncated_not_timeout(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    _write_pdf(docs / "large.pdf", "A" * 80000)
    api = _api(tmp_path)
    text = api.execute(
        "doc_read_pages",
        {"path": "large.pdf", "start": 1, "end": 1},
        test_tools=False,
    )
    assert text != "pdf timeout"
    assert text.endswith("[truncated]")
    assert len(text) <= 20000
    assert "A" in text
