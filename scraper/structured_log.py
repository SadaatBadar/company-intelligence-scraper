"""
structured_log.py
Writes one JSON line per company processed (for auditing/debugging), and
builds a plain-text summary report at the end of a run.
"""

import json
import time
from datetime import datetime


class StructuredLogger:
    def __init__(self, path: str):
        self.path = path
        self._file = open(path, "a", encoding="utf-8")
        self._start_time = time.time()
        self.stats = {
            "processed": 0,
            "found": 0,
            "failed": 0,
            "retries": 0,
            "duplicates_skipped": 0,
            "confidence_sum": 0,
            "confidence_count": 0,
        }

    def log_row(self, *, company, website, search_method, candidates,
                selected_account, confidence, status, runtime_seconds,
                errors=None, retries=0):
        entry = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "company": company,
            "website": website,
            "search_method": search_method,
            "candidates": candidates,
            "selected_account": selected_account,
            "confidence": confidence,
            "status": status,
            "runtime_seconds": round(runtime_seconds, 2),
            "errors": errors or [],
            "retries": retries,
        }
        self._file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._file.flush()

        self.stats["processed"] += 1
        self.stats["retries"] += retries
        if selected_account:
            self.stats["found"] += 1
        else:
            self.stats["failed"] += 1
        if confidence is not None:
            self.stats["confidence_sum"] += confidence
            self.stats["confidence_count"] += 1

    def note_duplicate_skipped(self):
        self.stats["duplicates_skipped"] += 1

    def build_report(self) -> str:
        s = self.stats
        total = s["processed"]
        success_rate = (s["found"] / total * 100) if total else 0.0
        avg_conf = (s["confidence_sum"] / s["confidence_count"]) if s["confidence_count"] else 0.0
        runtime = time.time() - self._start_time
        lines = [
            "=== Scrape Run Report ===",
            f"Companies processed:     {total}",
            f"Instagram accounts found: {s['found']}",
            f"Failed lookups:          {s['failed']}",
            f"Success rate:            {success_rate:.1f}%",
            f"Average confidence:      {avg_conf:.1f}/100",
            f"Retries performed:       {s['retries']}",
            f"Duplicate rows skipped:  {s['duplicates_skipped']}",
            f"Total runtime:           {runtime/60:.1f} minutes",
        ]
        return "\n".join(lines)

    def close(self):
        try:
            self._file.close()
        except Exception:
            pass
