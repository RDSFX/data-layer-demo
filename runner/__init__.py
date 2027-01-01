import json
from datetime import datetime, timezone
from pathlib import Path

from .aggregate import aggregate
from .beisen import collect_beisen
from .catalog import load_catalog, publish, read_json, save_catalog, source_entry
from .clean import clean
from .collect import collect, now
from .news import collect_window
from .quality import inspect


def read_lines(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def write_lines(path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def by_key(rows, target):
    return {tuple(row[k] for k in target["key"]): row for row in rows}


def business_diff(old, new, keys, target):
    for key in sorted(keys):
        for field in target["fields"]:
            left, right = old.get(key, {}).get(field), new.get(key, {}).get(field)
            if left != right:
                yield {**dict(zip(target["key"], key)), "field": field, "before": left, "after": right}


def window_changes(before, rows, target):
    old, new = by_key(before, target), by_key(rows, target)
    return {
        "source_id": target["source_id"],
        "entered": [k[1] for k in sorted(new.keys() - old.keys())],
        "changed": list(business_diff(old, new, old.keys() & new.keys(), target)),
        "slid_out": [k[1] for k in sorted(old.keys() - new.keys())],
        "confirmed_deleted": [], "deleted_count": 0,
    }


def run(package, context, output):
    return _execute(Path(package), Path(output), context, None)


def replay(package, input_run, output):
    return _execute(Path(package), Path(output), {}, Path(input_run))


def _execute(package, output, context, input_run):
    target = read_json(package / "target.json")
    plan = read_json(package / "plan.json")
    mapping = read_json(package / "mapping.json")
    window = target["scope"]["mode"] == "window"
    start = datetime.now(timezone.utc)
    run_id = start.strftime("%Y%m%dT%H%M%S%fZ")
    folder = output / target["source_id"] / run_id
    folder.mkdir(parents=True)
    result = {
        "source_id": target["source_id"], "run_id": run_id,
        "flow_version": plan["flow_version"], "started_at": start.isoformat(),
        "baseline": None, "site_requests": 0,
    }

    if input_run is None:
        result["mode"] = "run"
        if context.get("catalog"):
            path = Path(context["catalog"])
            catalog = load_catalog(path)
            entry = source_entry(catalog, target, plan["flow_version"])
            result["baseline"] = entry["active_run_id"]
        (folder / "raw").mkdir()
        base_url = context["base_url"].rstrip("/")
        if window:
            tasks, attempts, records, facts = collect_window(plan, base_url, folder, target["scope"]["pages"])
        else:
            collector = collect_beisen if plan.get("adapter") == "beisen" else collect
            tasks, attempts, records, facts = collector(plan, base_url, folder)
        result["site_requests"] = len(attempts)
        write_lines(folder / "tasks.jsonl", tasks)
        write_lines(folder / "attempts.jsonl", attempts)
        write_lines(folder / "records.jsonl", records)
    else:
        original = read_json(input_run / "run.json")
        result.update(mode="replay", source_run_id=original["run_id"], baseline=original["baseline"])
        tasks = read_lines(input_run / "tasks.jsonl")
        attempts = read_lines(input_run / "attempts.jsonl")
        records = read_lines(input_run / "records.jsonl")
        report = read_json(input_run / "quality.json")
        facts = {k: report[k] for k in ("required_pages", "reached_end", "declared_total", "channels")
                 if k in report}

    rows = clean(records, target, mapping)
    write_lines(folder / "clean.jsonl", rows)
    quality = inspect(target, plan, facts, tasks, attempts, records, rows)
    baseline = result["baseline"]
    changes = {"baseline": baseline, "record_count": len(rows)}
    if window and baseline and input_run is None and quality["exit_code"] == 0:
        before = read_lines(folder.parent / baseline / "clean.jsonl")
        changes.update(window_changes(before, rows, target))
    write_lines(folder / "changes.jsonl", [] if window and quality["exit_code"] else [changes])
    if input_run is not None:
        old = by_key(read_lines(input_run / "clean.jsonl"), target)
        new = by_key(rows, target)
        write_lines(folder / "diff.jsonl", business_diff(old, new, old.keys() | new.keys(), target))

    result.update(finished_at=now(), exit_code=quality["exit_code"],
                  stop_reason=", ".join(quality["errors"]) or None)
    for name, data in [("quality.json", quality), ("run.json", result)]:
        (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if input_run is None and context.get("catalog") and result["exit_code"] == 0:
        entry["active_run_id"] = run_id
        save_catalog(path, catalog)
    return result
