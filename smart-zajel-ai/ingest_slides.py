"""Rebuild the bundled PDF text index. Requires Poppler's pdftotext."""
import json
import re
import subprocess
from pathlib import Path

from course_config import DOCUMENTS

ROOT = Path(__file__).resolve().parent
FOOTER = re.compile(r"^\s*© .*", re.MULTILINE)


def build_index():
    documents = []
    passages = []
    for key, metadata in DOCUMENTS.items():
        content = subprocess.run(
            ["pdftotext", "-layout", str(ROOT / "slides" / metadata["filename"]), "-"],
            check=True,
            capture_output=True,
        ).stdout.decode("utf-8")
        pages = content.removesuffix("\f").split("\f")
        searchable = set()
        for page_number, page in enumerate(pages, 1):
            # Several Introduction PDF pages contain two distinct lecture slides.
            for position, part in enumerate(FOOTER.split(page), 1):
                lines = [line.rstrip() for line in part.splitlines() if line.strip()]
                if len(lines) < 2:
                    continue
                heading = lines[0].strip()
                text = "\n".join(line.strip() for line in lines)
                if len(text) < 55:
                    continue
                searchable.add(page_number)
                passages.append({
                    "id": f"{key}-{page_number}-{position}",
                    "document_id": key,
                    "page": page_number,
                    "heading": heading,
                    "title": f"{metadata['title']} · PDF p. {page_number}",
                    "url": f"/api/slides/{key}#page={page_number}",
                    "text": text,
                })
        documents.append({
            "id": key, **metadata, "pages": len(pages),
            "searchable_pages": len(searchable), "url": f"/api/slides/{key}",
        })
    (ROOT / "course.json").write_text(
        json.dumps({"documents": documents, "passages": passages}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    for document in documents:
        print(f"{document['filename']}: {document['searchable_pages']}/{document['pages']} searchable PDF pages")


if __name__ == "__main__":
    build_index()
