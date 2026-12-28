"""Local document listing and paged reads with PDF timeout protection."""

from __future__ import annotations

import json
import multiprocessing
from pathlib import Path
from queue import Empty
from typing import cast

from pypdf import PdfReader

from host_api.paths import (
    DOC_SUFFIXES,
    PathDenied,
    cap_text,
    ensure_dir,
    list_controlled,
    read_text_file,
    resolve_controlled,
)

PDF_TIMEOUT_S = 5.0


def _pdf_worker(path: str, start: int, end: int, queue: multiprocessing.Queue[object]) -> None:
    try:
        reader = PdfReader(path)
        if getattr(reader, "is_encrypted", False):
            queue.put(("err", "encrypted pdf"))
            return
        total = len(reader.pages)
        if start < 1 or end < start or start > total:
            queue.put(("err", "bad page range"))
            return
        last = min(end, total)
        chunks: list[str] = []
        for index in range(start - 1, last):
            extracted = reader.pages[index].extract_text() or ""
            chunks.append(f"--- page {index + 1} ---\n{extracted}")
        queue.put(("ok", cap_text("\n".join(chunks)), total))
    except Exception as exc:
        queue.put(("err", f"pdf error: {exc}"))


class DocsLibrary:
    def __init__(self, data_dir: Path, *, pdf_timeout_s: float = PDF_TIMEOUT_S) -> None:
        self._docs_root = data_dir / "docs"
        self._pdf_timeout_s = pdf_timeout_s
        ensure_dir(self._docs_root)

    def list_docs(self) -> str:
        names = list_controlled(self._docs_root, suffixes=DOC_SUFFIXES)
        return cap_text(json.dumps({"docs": list(names)}, ensure_ascii=False))

    def read_pages(self, relative: str, start: int, end: int) -> str:
        path = resolve_controlled(self._docs_root, relative, suffixes=DOC_SUFFIXES, must_exist=True)
        if start < 1 or end < start:
            raise PathDenied("bad page range")
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            text = self._read_pdf(path, start, end)
        else:
            text = self._read_text_pages(path, start, end)
        return cap_text(text)

    def _read_text_pages(self, path: Path, start: int, end: int) -> str:
        raw = read_text_file(path)
        pages = raw.split("\f") if "\f" in raw else [raw]
        if start > len(pages):
            raise PathDenied("bad page range")
        last = min(end, len(pages))
        chunks = [f"--- page {index} ---\n{pages[index - 1]}" for index in range(start, last + 1)]
        return "\n".join(chunks)

    def _read_pdf(self, path: Path, start: int, end: int) -> str:
        context = multiprocessing.get_context("spawn")
        queue: multiprocessing.Queue[object] = context.Queue()
        worker = context.Process(
            target=_pdf_worker,
            args=(str(path), start, end, queue),
        )
        worker.start()
        try:
            payload = queue.get(timeout=self._pdf_timeout_s)
        except Empty:
            if worker.is_alive():
                worker.terminate()
            worker.join(1)
            return "pdf timeout"
        worker.join(1)
        if worker.is_alive():
            worker.terminate()
            worker.join(1)
        if not isinstance(payload, tuple) or not payload:
            return "pdf error: bad result"
        items = cast(tuple[object, ...], payload)
        kind = items[0]
        if kind == "err":
            detail = items[1] if len(items) > 1 else "pdf error"
            return str(detail)
        text = items[1] if len(items) > 1 else ""
        return str(text)
