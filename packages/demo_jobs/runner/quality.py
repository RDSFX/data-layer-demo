from collections import Counter

from .clean import missing


def inspect(target, plan, facts, tasks, attempts, records, rows):
    pages = {t["page"] for t in tasks if t["kind"] == "list" and t["status"] == "completed"}
    missing_pages = sorted(set(range(1, facts["required_pages"] + 1)) - pages)
    listing = [r for r in records if r["kind"] == "list"]
    raw_keys = {r["job_id"] for r in listing if isinstance(r["job_id"], str) and r["job_id"].strip()}
    details = {r["job_id"] for r in records if r["kind"] == "detail"}
    missing_details = sorted(raw_keys - details)
    report = {
        **facts, "logical_tasks": len(tasks), "attempts": len(attempts),
        "completed_pages": len(pages), "missing_pages": missing_pages,
        "missing_details": missing_details, "raw_list_rows": len(listing),
        "unique_jobs": len(raw_keys), "clean_records": len(rows),
    }
    if missing_pages or not facts["reached_end"] or (plan["details_required"] and missing_details):
        report["exit_code"] = 3
        report["errors"] = [t["task_id"] + ": " + t["error"] for t in tasks if "error" in t]
        return report

    # The source is fixed. Only matching source rows may satisfy a raw job key.
    invalid_raw = [r["raw_ref"] for r in listing
                   if not isinstance(r["job_id"], str) or not r["job_id"].strip()]
    valid = [row for row in rows if row.get("source_id") == target["source_id"]
             and isinstance(row.get("job_id"), str) and row["job_id"].strip()]
    counts = Counter(row["job_id"] for row in valid)
    duplicates = sorted(key for key, count in counts.items() if count > 1)
    by_id = {row["job_id"]: row for row in valid}
    clean_keys = set(by_id)
    total = facts["declared_total"]
    gap = abs(total - len(raw_keys)) if type(total) is int and total >= 0 else None
    errors = []
    if not raw_keys or invalid_raw or len(valid) != len(rows) or duplicates or raw_keys != clean_keys:
        errors.append("invalid_keys")
    if gap is None or gap > target["coverage"]["max_gap"]:
        errors.append("count_gap")

    stats = {}
    for name, kind in target["fields"].items():
        allowed = target.get("enums", {}).get(name)
        absent, invalid = 0, []
        for job_id in sorted(raw_keys):
            value = by_id.get(job_id, {}).get(name)
            if missing(value):
                absent += 1
                continue
            type_ok = (kind == "string" and isinstance(value, str)) or (
                kind == "string[]" and isinstance(value, list)
                and all(isinstance(v, str) and v.strip() for v in value)
            )
            if not type_ok or (allowed is not None and value not in allowed):
                invalid.append(job_id)
        rate = absent / len(raw_keys) if raw_keys else None
        limit = target["max_missing"][name]
        stats[name] = {"missing_fraction": f"{absent}/{len(raw_keys)}", "missing_rate": rate,
                       "max_missing": limit, "invalid_ids": invalid}
        if invalid or (rate is not None and rate > limit):
            errors.append(name)

    report.update(
        missing=sorted(raw_keys - clean_keys), extra=sorted(clean_keys - raw_keys),
        invalid_raw_keys=invalid_raw, invalid_clean_keys=len(rows) - len(valid),
        duplicate_keys=duplicates, gap=gap, field_stats=stats, errors=errors,
        exit_code=2 if errors else 0,
    )
    return report
