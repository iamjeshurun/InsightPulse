"""Evaluate predictions against corrections accumulated through the API."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def load_feedback(database: Path) -> list[dict[str, Any]]:
    """Every human correction joined to the analysis it corrects (shared with the release gate)."""
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            "SELECT f.id, f.task, f.corrected_label, f.note, f.created_at, a.text, a.predictions "
            "FROM feedback f JOIN analyses a ON a.id = f.analysis_id ORDER BY f.created_at, f.id"
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def evaluate_feedback(database: Path) -> dict[str, Any]:
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute("SELECT f.task, f.corrected_label, a.predictions FROM feedback f JOIN analyses a ON a.id = f.analysis_id").fetchall()
    finally:
        connection.close()
    by_task: dict[str, list[bool]] = defaultdict(list)
    for row in rows:
        predicted = json.loads(row["predictions"])[row["task"]]["label"]
        by_task[row["task"]].append(predicted == row["corrected_label"])
    connection = sqlite3.connect(database)
    try:
        has_ids = any(col[1] == "id" for col in connection.execute("PRAGMA table_info(feedback)"))
        feedback_ids = sorted(str(row[0]) for row in connection.execute("SELECT id FROM feedback")) if has_ids else None
    finally:
        connection.close()
    return {"created_at": datetime.now(UTC).isoformat(), "examples": len(rows),
            # Identity of the correction set, so a restored database can be checked against its source.
            "feedback_ids_sha256": hashlib.sha256("\n".join(feedback_ids).encode()).hexdigest() if feedback_ids is not None else None,
            "tasks": {task: {"examples": len(values), "agreement": sum(values) / len(values)} for task, values in sorted(by_task.items())}}


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate predictions against human corrections")
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--minimum-agreement", type=float, default=0.7)
    parser.add_argument("--minimum-examples", type=int, default=30)
    args = parser.parse_args()
    report = evaluate_feedback(args.database)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    failing = [task for task, value in report["tasks"].items() if value["examples"] >= args.minimum_examples and value["agreement"] < args.minimum_agreement]
    print(json.dumps({"examples": report["examples"], "failing_tasks": failing, "output": str(args.output)}))
    if failing:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
