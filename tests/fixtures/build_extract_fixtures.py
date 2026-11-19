"""Build the extraction golden fixtures (ui eng D11) into tests/fixtures/extract/.

Run once: `python tests/fixtures/build_extract_fixtures.py`. The files are
committed so the golden contract doesn't depend on the versions of the
libraries that wrote them. Invented values only.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
TESTS = HERE.parent
sys.path.insert(0, str(TESTS))

from test_redact import EML_DOC, JSON_DOC, LOG, XML_DOC, _docx_bytes, _workbook, _xlsx  # noqa: E402
from test_scan_document import two_page_pdf  # noqa: E402

OUT = HERE / "extract"


def main() -> None:
    OUT.mkdir(exist_ok=True)
    fixtures = {
        "letter.docx": _docx_bytes(),
        "payroll.xlsx": _xlsx(_workbook),
        "two-page.pdf": two_page_pdf(),
        "thread.eml": EML_DOC,
        "people.xml": XML_DOC,
        "crm.json": JSON_DOC,
        "app.log": LOG,
        "events.jsonl": b"".join(json.dumps({"id": i, "email": f"user{i}@example.com"}).encode()
                                 + b"\n" for i in range(20)),
        "config.yaml": b"owner:\n  name: Sam Lee\n  email: sam.lee@example.org\n",
        # Just over one chunk (MAX_CHARS = 300,000) so today's chunking is pinned.
        "long.txt": b"".join(f"Line {i}: contact user{i}@example.com about claim {i}.\n".encode()
                             for i in range(6000)),
    }
    for name, data in fixtures.items():
        (OUT / name).write_bytes(data)
        print(f"{name}: {len(data)} bytes")


if __name__ == "__main__":
    main()
