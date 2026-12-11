"""Corrupt-backup drill (Cloud résumé slot 3): the newest backup is damaged; recovery must detect
that, fall back to the newest backup that verifies, and report exactly what was lost.

  1. seed batch A through the API, take verified backup b1 (SQLite online backup + models + config,
     sha256 manifest); seed batch B, take b2
  2. corrupt b2's database in place (bytes overwritten mid-file, same size), as bit rot or a torn
     copy would; its manifest still holds the original hashes
  3. destroy the source container and volume
  4. recover: check backups newest first against their manifests, refuse b2, restore b1 into a clean
     container and volume, then verify integrity, analysis IDs/predictions, correction IDs and the
     review-queue size against the state captured when b1 was taken
  5. also show what a naive restore of b2 (no manifest check) would have served
Writes reports/corrupt-backup-drill.json. Exit 1 on any mismatch.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restore_drill as rd  # noqa: E402

ROOT = rd.ROOT
BATCH = 40


def seed(base: str, rows: list[dict], corrections: int) -> tuple[list, list]:
    out = rd.http(base, "/api/v1/analyze/batch", {"records": [{"text": r["text"], "source": "support_ticket",
                                                               "product": r["product"][:200]} for r in rows]})["analyses"]
    wrong = [(r, a) for r, a in zip(rows, out) if a["predictions"]["aspect"]["label"] != r["aspect"]][:corrections]
    ids = [rd.http(base, "/api/v1/feedback", {"analysis_id": a["id"], "task": "aspect", "corrected_label": r["aspect"],
                                              "note": "corrupt-backup drill"})["id"] for r, a in wrong]
    return out, ids


def backup(src: str, dest: Path) -> dict:
    dest.mkdir(parents=True, exist_ok=True)
    rd.in_container(src, "import sqlite3; s=sqlite3.connect('/app/artifacts/insightpulse.db'); d=sqlite3.connect('/app/artifacts/b.db'); s.backup(d); d.close()")
    rd.sh("docker", "cp", f"{src}:/app/artifacts/b.db", str(dest / "insightpulse.db"))
    rd.sh("docker", "cp", f"{src}:/app/models", str(dest / "models"))
    env = json.loads(rd.sh("docker", "inspect", "--format", "{{json .Config.Env}}", src))
    (dest / "config.json").write_text(json.dumps(dict(e.split("=", 1) for e in env if e.startswith("INSIGHTPULSE_")), indent=2, sort_keys=True))
    files = sorted(p for p in dest.rglob("*") if p.is_file() and p.name != "manifest.json")
    manifest = {str(p.relative_to(dest)): rd.sha(p) for p in files}
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    return manifest


def verify(dest: Path) -> list[str]:
    manifest = json.loads((dest / "manifest.json").read_text())
    return [f for f, h in manifest.items() if not (dest / f).exists() or rd.sha(dest / f) != h]


def restore(dest: Path, name: str, volume: str) -> str:
    rd.sh("docker", "volume", "create", volume)
    rd.sh("docker", "run", "--rm", "-v", f"{volume}:/data", "-v", f"{dest}:/backup:ro", "--user", "root", "--entrypoint", "sh",
          rd.TAG, "-c", "cp /backup/insightpulse.db /data/insightpulse.db && chown -R insightpulse:insightpulse /data")
    config = json.loads((dest / "config.json").read_text())
    return rd.start(name, volume, ["-v", f"{dest / 'models'}:/app/models:ro"], config)


def main() -> None:
    run = rd.RUN
    src, dst, naive = f"ipcb-src-{run}", f"ipcb-dst-{run}", f"ipcb-naive-{run}"
    vols = [f"{n}-data" for n in (src, dst, naive)]
    root = ROOT / "artifacts" / "corrupt-backup-drill" / run
    report: dict = {"run": run, "started_at": datetime.now(UTC).isoformat()}
    timings: dict[str, float] = {}
    try:
        t = time.monotonic(); rd.sh("docker", "build", "-q", "-t", rd.TAG, str(ROOT)); timings["build_s"] = time.monotonic() - t
        base = rd.start(src, vols[0], [], rd.CONFIG)
        rows = [json.loads(l) for l in (ROOT / "gate/data/cfpb-2019-01-test.jsonl").read_text().splitlines()]
        rows = [r for r in rows if 3 <= len(r["text"].strip()) <= 10_000]
        seed(base, rows[:BATCH], 8)
        at_b1 = {"db": rd.db_state(src), "analytics": rd.http(base, "/api/v1/analytics/summary"), "health": rd.http(base, "/health")}
        b1 = root / "b1"; backup(src, b1)
        _, lost_feedback = seed(base, rows[BATCH:2 * BATCH], 7)
        b2 = root / "b2"; backup(src, b2)
        at_b2 = rd.db_state(src)

        db2 = b2 / "insightpulse.db"
        data = bytearray(db2.read_bytes())
        mid = len(data) // 2
        data[mid:mid + 4096] = bytes(4096)  # one page of zeros mid-file; size unchanged
        db2.write_bytes(bytes(data))
        rd.sh("docker", "rm", "-f", src); rd.sh("docker", "volume", "rm", vols[0])

        t = time.monotonic()
        tried = []
        chosen = None
        for name, dest in (("b2", b2), ("b1", b1)):
            bad = verify(dest)
            tried.append({"backup": name, "verified": not bad, "mismatched_files": bad})
            if not bad:
                chosen = (name, dest)
                break
        base2 = restore(chosen[1], dst, vols[1])
        timings["detect_and_restore_s"] = time.monotonic() - t
        after = {"db": rd.db_state(dst), "analytics": rd.http(base2, "/api/v1/analytics/summary"), "health": rd.http(base2, "/health")}

        naive_state: dict = {}
        try:  # what an unchecked restore of the corrupt newest backup would have served
            nbase = restore(b2, naive, vols[2])
            naive_state["api_ready"] = True
            try:
                rd.http(nbase, "/api/v1/analytics/summary")
                naive_state["analytics_endpoint"] = "answered"
            except Exception as exc:
                naive_state["analytics_endpoint"] = f"failed: {str(exc)[:120]}"
            check = subprocess.run(["docker", "exec", naive, "python", "-c",
                                    "import sqlite3; print(sqlite3.connect('/app/artifacts/insightpulse.db').execute('pragma integrity_check').fetchone()[0])"],
                                   capture_output=True, text=True)
            naive_state["integrity_check"] = (check.stdout.strip() or check.stderr.strip().splitlines()[-1])[:200]
        except Exception as exc:
            naive_state.setdefault("api_ready", False)
            naive_state["error"] = str(exc)[:200]

        checks = {
            "corrupt_backup_refused": tried[0] == {"backup": "b2", "verified": False, "mismatched_files": ["insightpulse.db"]},
            "fell_back_to_b1": chosen[0] == "b1",
            "integrity_ok": after["db"]["integrity"] == "ok",
            "analyses_match_b1": after["db"]["analyses"] == at_b1["db"]["analyses"],
            "corrections_match_b1": after["db"]["feedback"] == at_b1["db"]["feedback"]
                                    and after["db"]["eval"]["feedback_ids_sha256"] == at_b1["db"]["eval"]["feedback_ids_sha256"],
            "review_queue_matches_b1": after["analytics"]["low_confidence"] == at_b1["analytics"]["low_confidence"],
            "model_version_matches": after["health"]["model_version"] == at_b1["health"]["model_version"],
            "naive_restore_is_unsafe": not naive_state.get("api_ready") or naive_state.get("integrity_check") != "ok",
        }
        report.update({
            "backups_tried": tried, "restored_from": chosen[0],
            "lost_vs_newest": {"analyses": len(at_b2["analyses"]) - len(at_b1["db"]["analyses"]),
                               "corrections": len(at_b2["feedback"]) - len(at_b1["db"]["feedback"]),
                               "correction_ids": lost_feedback},
            "naive_restore_of_corrupt_backup": naive_state,
            "timings_s": {k: round(v, 2) for k, v in timings.items()},
            "checks": checks, "passed": all(checks.values()),
        })
    finally:
        for name in (src, dst, naive):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        for vol in vols:
            subprocess.run(["docker", "volume", "rm", vol], capture_output=True)
    out = ROOT / "reports" / "corrupt-backup-drill.json"
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: report.get(k) for k in ("passed", "backups_tried", "restored_from", "lost_vs_newest",
                                                  "naive_restore_of_corrupt_backup", "timings_s", "checks")}, indent=2))
    sys.exit(0 if report.get("passed") else 1)


if __name__ == "__main__":
    main()
