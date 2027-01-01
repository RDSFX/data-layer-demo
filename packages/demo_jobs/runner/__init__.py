import json
from datetime import datetime, timezone
from pathlib import Path

from .clean import clean
from .collect import collect, now
from .quality import inspect


def write_lines(path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def run(package, context, output):
    package = Path(package)
    target = json.loads((package / "target.json").read_text(encoding="utf-8"))
    plan = json.loads((package / "plan.json").read_text(encoding="utf-8"))
    mapping = json.loads((package / "mapping.json").read_text(encoding="utf-8"))
    start = datetime.now(timezone.utc)
    run_id = start.strftime("%Y%m%dT%H%M%S%fZ")
    folder = Path(output) / target["source_id"] / run_id
    (folder / "raw").mkdir(parents=True)

    base_url = context["base_url"].rstrip("/")
    tasks, attempts, records, facts = collect(plan, base_url, folder)
    write_lines(folder / "tasks.jsonl", tasks)
    write_lines(folder / "attempts.jsonl", attempts)
    write_lines(folder / "records.jsonl", records)

    rows = clean(records, target, mapping)
    write_lines(folder / "clean.jsonl", rows)
    quality = inspect(target, plan, facts, tasks, attempts, records, rows)
    write_lines(folder / "changes.jsonl", [{"baseline": None, "record_count": len(rows)}])
    result = {
        "source_id": target["source_id"], "run_id": run_id,
        "flow_version": plan["flow_version"], "mode": "run",
        "started_at": start.isoformat(), "finished_at": now(), "baseline": None,
        "site_requests": len(attempts), "exit_code": quality["exit_code"],
        "stop_reason": ", ".join(quality["errors"]) or None,
    }
    for name, data in [("quality.json", quality), ("run.json", result)]:
        (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
