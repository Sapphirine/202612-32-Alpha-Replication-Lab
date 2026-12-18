"""Bounded text-only PDF extraction. Executed in a disposable subprocess."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def extract(path: Path) -> dict:
    from pypdf import PdfReader

    reader = PdfReader(path)
    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs are not supported.")
    if not 1 <= len(reader.pages) <= 50:
        raise ValueError("PDF must contain 1–50 pages.")
    pages = []
    total = 0
    for index, page in enumerate(reader.pages, start=1):
        stream = page.get_contents()
        if stream is not None and len(stream.get_data()) > 4_000_000:
            raise ValueError("A PDF page exceeds the decoded-content limit.")
        text = page.extract_text() or ""
        total += len(text)
        if total > 180_000:
            raise ValueError("Extracted text exceeds 180,000 characters.")
        pages.append({"pdf_page": index, "text": text})
    if total < 100:
        raise ValueError("No usable text layer. Scan/OCR input is not supported.")
    return {"page_count": len(pages), "pages": pages}


def main() -> None:
    try:
        # Unix resource limits are additional safeguards, not a hardened sandbox.
        try:
            import resource
            resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
            resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
        except (ImportError, ValueError, OSError):
            pass
        result = extract(Path(sys.argv[1]))
        print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "message": str(exc)[:500]}))
        sys.exit(1)


if __name__ == "__main__":
    main()
