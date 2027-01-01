from collections import Counter

from .clean import missing


def list_keys(records, key="job_id"):
    return {r[key] for r in records if isinstance(r[key], str) and r[key].strip()}


def channel_coverage(channels, tasks, listing):
    coverage = {}
    for name, channel in channels.items():
        pages = {t["page"] for t in tasks if t["kind"] == "list"
                 and t["channel"] == name and t["status"] == "completed"}
        keys = list_keys(r for r in listing if r["channel"] == name)
        required, total = channel["required_pages"], channel["declared_total"]
        coverage[name] = {
            "required_pages": required, "completed_pages": len(pages),
            "missing_pages": sorted(set(range(required)) - pages),
            "declared_total": total, "unique_jobs": len(keys),
            "gap": abs(total - len(keys)) if type(total) is int and total >= 0 else None,
        }
    return coverage


def inspect(target, plan, facts, tasks, attempts, records, rows):
    listing = [r for r in records if r["kind"] == "list"]
    key = target["key"][-1]
    window = target["scope"]["mode"] == "window"
    raw_keys = list_keys(listing, key)
    report = dict(facts)
    if "channels" in facts:
        # The same job can count toward two channel totals but only one source row.
        channels = channel_coverage(facts["channels"], tasks, listing)
        report["channels"] = channels
        if len(channels) > 1:
            report["declared_total"] = None
        completed = sum(c["completed_pages"] for c in channels.values())
        missing_pages = [f"{name}:{p}" for name, c in channels.items() for p in c["missing_pages"]]
        gaps = [c["gap"] for c in channels.values()]
    else:
        pages = {t["page"] for t in tasks if t["kind"] == "list" and t["status"] == "completed"}
        completed = len(pages)
        missing_pages = sorted(set(range(1, facts["required_pages"] + 1)) - pages)
        total = facts.get("declared_total")
        gaps = [abs(total - len(raw_keys)) if type(total) is int and total >= 0 else None]
    if window:
        report.update(global_coverage=None, unique_news=len(raw_keys))
    else:
        report["unique_jobs"] = len(raw_keys)
    details = {r[key] for r in records if r["kind"] == "detail"}
    missing_details = sorted(raw_keys - details) if plan["details_required"] else []
    report.update(
        logical_tasks=len(tasks), attempts=len(attempts),
        completed_pages=completed, missing_pages=missing_pages,
        missing_details=missing_details, raw_list_rows=len(listing),
        clean_records=len(rows),
    )
    if missing_pages or not facts["reached_end"] or missing_details:
        report["exit_code"] = 3
        errors = [t["task_id"] + ": " + t["error"] for t in tasks if t.get("error")]
        if not errors:
            if missing_pages:
                errors.append(f"missing_pages={missing_pages}")
            if not facts["reached_end"]:
                errors.append("reached_end=false")
            if missing_details:
                errors.append(f"missing_details={missing_details}")
        report["errors"] = errors
        return report

    # The source is fixed. Only matching source rows may satisfy a raw job key.
    invalid_raw = [r["raw_ref"] for r in listing
                   if not isinstance(r[key], str) or not r[key].strip()]
    valid = [row for row in rows if row.get("source_id") == target["source_id"]
             and isinstance(row.get(key), str) and row[key].strip()]
    counts = Counter(row[key] for row in valid)
    duplicates = sorted(key for key, count in counts.items() if count > 1)
    by_id = {row[key]: row for row in valid}
    clean_keys = set(by_id)
    errors = []
    if not raw_keys or invalid_raw or len(valid) != len(rows) or duplicates or raw_keys != clean_keys:
        errors.append("invalid_keys")
    if not window and any(g is None or g > target["coverage"]["max_gap"] for g in gaps):
        errors.append("count_gap")

    stats = {}
    for name, kind in target["fields"].items():
        allowed = target.get("enums", {}).get(name)
        absent, invalid = 0, []
        for item_id in sorted(raw_keys):
            value = by_id.get(item_id, {}).get(name)
            if missing(value):
                absent += 1
                continue
            type_ok = (kind == "string" and isinstance(value, str)) or (
                kind == "string[]" and isinstance(value, list)
                and all(isinstance(v, str) and v.strip() for v in value)
            )
            if not type_ok or (allowed is not None and value not in allowed):
                invalid.append(item_id)
        rate = absent / len(raw_keys) if raw_keys else None
        limit = target["max_missing"][name]
        stats[name] = {"missing_fraction": f"{absent}/{len(raw_keys)}", "missing_rate": rate,
                       "max_missing": limit, "invalid_ids": invalid}
        if invalid or (rate is not None and rate > limit):
            errors.append(name)

    report.update(
        missing_keys=sorted(raw_keys - clean_keys), extra_keys=sorted(clean_keys - raw_keys),
        invalid_raw_keys=invalid_raw, invalid_clean_keys=len(rows) - len(valid),
        duplicate_keys=duplicates, gap=sum(gaps) if None not in gaps else None,
        field_stats=stats, errors=errors,
        exit_code=2 if errors else 0,
    )
    return report
