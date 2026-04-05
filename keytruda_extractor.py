from __future__ import annotations

import json
from pathlib import Path

from backend.core import DEFAULT_YEAR, ingest_pdf


PDFS = [
    ("aetna", Path("data/aetna_keytruda.pdf")),
    ("uhc", Path("data/united_keytruda.pdf")),
    ("cigna", Path("data/cigna_keytruda.pdf")),
    ("bcbs", Path("data/bcbs_keytruda.pdf")),
]


def main() -> int:
    results = []
    for payer, pdf_path in PDFS:
        result = ingest_pdf(str(pdf_path), payer_slug=payer, policy_year=DEFAULT_YEAR)
        results.append(
            {
                "payer": result["payer"],
                "rule_id": result.get("rule_id"),
                "history_entries": len(result.get("history_entries", [])),
                "overall_score": (result.get("leaderboard_entry") or {}).get("overall_score"),
            }
        )
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
