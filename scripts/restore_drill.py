"""Restore drill (Day 5): back up a seeded deployment, destroy it, restore into a clean one, verify.

Uses Docker only. Steps, each timed:
  1. build the image; start a source container with a fresh volume
  2. seed it through the public API: analyses of the first N frozen-split complaints, plus aspect
     corrections (the CFPB issue-field label) for the first M analyses the model got wrong
  3. back up: SQLite online backup of the live DB, the served model files, the INSIGHTPULSE_* config;
     write a manifest with sha256 for each file
  4. destroy the source container and its volume
  5. restore into a new container + new volume from the backup only (models mounted from the backup)
  6. verify: same analysis IDs, predictions and model version; same correction IDs (continuous_eval
     digest) and agreement; same review-queue size; re-analysis of the same texts reproduces the
     stored predictions
Writes reports/restore-drill.json. Exit 1 on any mismatch.
"""
from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = "insightpulse:restore-drill"
RUN = uuid.uuid4().hex[:8]
CONFIG = {"INSIGHTPULSE_DB": "/app/artifacts/insightpulse.db", "INSIGHTPULSE_RATE_LIMIT_PER_MINUTE": "0",
          "INSIGHTPULSE_REVIEW_THRESHOLD": "0.40"}
SEED_ANALYSES, SEED_CORRECTIONS = 80, 15


def sh(*args: str, capture: bool = True) -> str:
    return subprocess.run(args, check=True, text=True, capture_output=capture).stdout.strip() if capture else \
        subprocess.run(args, check=True) and ""


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def http(base: str, path: str, body: object | None = None) -> object:
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def start(name: str, volume: str, extra: list[str], env: dict[str, str]) -> str:
    args = ["docker", "run", "-d", "--name", name, "-p", "127.0.0.1::8000", "-v", f"{volume}:/app/artifacts", *extra]
    for k, v in env.items():
        args += ["-e", f"{k}={v}"]
    sh(*args, TAG)
    base = "http://" + sh("docker", "port", name, "8000").splitlines()[0]
    for _ in range(120):
        try:
            http(base, "/ready")
            return base
        except Exception:
            time.sleep(0.5)
    raise TimeoutError(f"{name} not ready")


def in_container(name: str, code: str) -> str:
    return sh("docker", "exec", name, "python", "-c", code)


def db_state(name: str) -> dict:
    code = """
import json, sqlite3
from insightpulse_monitoring.continuous_eval import evaluate_feedback
c = sqlite3.connect('/app/artifacts/insightpulse.db')
a = c.execute('select id, model_version, predictions from analyses order by id').fetchall()
f = c.execute('select id, analysis_id, task, corrected_label from feedback order by id').fetchall()
r = evaluate_feedback('/app/artifacts/insightpulse.db')
print(json.dumps({'analyses': a, 'feedback': f, 'eval': {k: r[k] for k in ('examples','feedback_ids_sha256','tasks')},
                  'integrity': c.execute('pragma integrity_check').fetchone()[0]}))
"""
    return json.loads(in_container(name, code))


def main() -> None:
    timings: dict[str, float] = {}
    src, dst = f"ipdrill-src-{RUN}", f"ipdrill-dst-{RUN}"
    src_vol, dst_vol = f"{src}-data", f"{dst}-data"
    backup = ROOT / "artifacts" / "restore-drill" / RUN
    report: dict = {"run": RUN, "started_at": datetime.now(UTC).isoformat(), "host": platform.platform()}
    try:
        t = time.monotonic(); sh("docker", "build", "-q", "-t", TAG, str(ROOT)); timings["build_s"] = time.monotonic() - t

        base = start(src, src_vol, [], CONFIG)
        rows = [json.loads(l) for l in (ROOT / "gate/data/cfpb-2019-01-test.jsonl").read_text().splitlines()]
        rows = [r for r in rows if 3 <= len(r["text"].strip()) <= 10_000][:SEED_ANALYSES]
        analyses = []
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            out = http(base, "/api/v1/analyze/batch", {"records": [{"text": r["text"], "source": "support_ticket",
                                                                    "product": r["product"][:200]} for r in chunk]})
            analyses += list(zip(chunk, out["analyses"]))
        wrong = [(r, a) for r, a in analyses if a["predictions"]["aspect"]["label"] != r["aspect"]][:SEED_CORRECTIONS]
        feedback_ids = [http(base, "/api/v1/feedback", {"analysis_id": a["id"], "task": "aspect", "corrected_label": r["aspect"],
                                                        "note": "restore drill: CFPB issue-field label"})["id"] for r, a in wrong]
        before = {"health": http(base, "/health"), "analytics": http(base, "/api/v1/analytics/summary"), "db": db_state(src)}

        t = time.monotonic()
        backup.mkdir(parents=True, exist_ok=True)
        in_container(src, "import sqlite3; s=sqlite3.connect('/app/artifacts/insightpulse.db'); d=sqlite3.connect('/app/artifacts/backup.db'); s.backup(d); d.close()")
        sh("docker", "cp", f"{src}:/app/artifacts/backup.db", str(backup / "insightpulse.db"))
        sh("docker", "cp", f"{src}:/app/models", str(backup / "models"))
        env = json.loads(sh("docker", "inspect", "--format", "{{json .Config.Env}}", src))
        config = dict(e.split("=", 1) for e in env if e.startswith("INSIGHTPULSE_"))
        (backup / "config.json").write_text(json.dumps(config, indent=2, sort_keys=True) + "\n")
        files = sorted(p for p in backup.rglob("*") if p.is_file() and p.name != "manifest.json")
        manifest = {str(p.relative_to(backup)): sha(p) for p in files}
        (backup / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        timings["backup_s"] = time.monotonic() - t

        sh("docker", "rm", "-f", src); sh("docker", "volume", "rm", src_vol)

        t = time.monotonic()
        restored_manifest = {str(p.relative_to(backup)): sha(p) for p in files}
        assert restored_manifest == manifest, "backup files changed before restore"
        sh("docker", "volume", "create", dst_vol)
        sh("docker", "run", "--rm", "-v", f"{dst_vol}:/data", "-v", f"{backup}:/backup:ro", "--user", "root",
           "--entrypoint", "sh", TAG, "-c", "cp /backup/insightpulse.db /data/insightpulse.db && chown -R insightpulse:insightpulse /data")
        base2 = start(dst, dst_vol, ["-v", f"{backup / 'models'}:/app/models:ro"], config)
        timings["restore_to_ready_s"] = time.monotonic() - t

        after_db = db_state(dst)
        after = {"health": http(base2, "/health"), "analytics": http(base2, "/api/v1/analytics/summary"), "db": after_db}
        repredict = http(base2, "/api/v1/analyze/batch", {"records": [{"text": r["text"], "source": "support_ticket",
                                                                       "product": r["product"][:200]} for r, _ in analyses]})
        same_predictions = all(new["predictions"] == old["predictions"] for (_, old), new in zip(analyses, repredict["analyses"]))

        checks = {
            "integrity_ok": after_db["integrity"] == "ok",
            "analysis_ids_and_predictions": after_db["analyses"] == before["db"]["analyses"],
            "correction_rows": after_db["feedback"] == before["db"]["feedback"],
            "correction_ids_digest": after_db["eval"]["feedback_ids_sha256"] == before["db"]["eval"]["feedback_ids_sha256"],
            "continuous_eval_agreement": after_db["eval"]["tasks"] == before["db"]["eval"]["tasks"],
            "review_queue_size": after["analytics"]["low_confidence"] == before["analytics"]["low_confidence"],
            "model_version": after["health"]["model_version"] == before["health"]["model_version"],
            "reanalysis_matches_stored": same_predictions,
        }
        report.update({
            "seeded": {"analyses": len(analyses), "corrections": len(feedback_ids),
                       "review_queue": before["analytics"]["low_confidence"]},
            "model_version": before["health"]["model_version"],
            "correction_ids_sha256": before["db"]["eval"]["feedback_ids_sha256"],
            "continuous_eval": before["db"]["eval"]["tasks"],
            "backup_manifest": manifest,
            "config": config,
            "timings_s": {k: round(v, 2) for k, v in timings.items()},
            "checks": checks,
            "passed": all(checks.values()),
        })
    finally:
        for name in (src, dst):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        for vol in (src_vol, dst_vol):
            subprocess.run(["docker", "volume", "rm", vol], capture_output=True)
    out = ROOT / "reports" / "restore-drill.json"
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: report.get(k) for k in ("passed", "seeded", "timings_s", "checks")}, indent=2))
    sys.exit(0 if report.get("passed") else 1)


if __name__ == "__main__":
    main()
