def missing(value):
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def clean(records, target, mapping):
    listings, details = {}, {}
    for record in records:
        job_id = record["job_id"]
        if not isinstance(job_id, str) or not job_id.strip():
            continue
        if record["kind"] == "list":
            listings.setdefault(job_id, []).append(record)
        else:
            details[job_id] = record

    rows = []
    for job_id, entries in listings.items():
        detail = details.get(job_id)
        sources = {"list": entries[0], "detail": detail}
        refs = [entry["raw_ref"] for entry in entries]
        if detail:
            refs.append(detail["raw_ref"])
        row = {"source_id": target["source_id"], "domain": target["domain"],
               "collected_at": entries[0]["collected_at"], "raw_refs": refs, "field_sources": {}}
        for field, field_type in target["fields"].items():
            rule = mapping[field]
            origin = sources[rule["source"]]
            info = row["field_sources"][field] = dict(rule)
            row[field] = None
            if origin is None:
                info["reason"] = "detail_missing"
                continue
            for name in ("raw_ref", "raw_path", "attempt_no"):
                info[name] = origin[name]
            path = rule["path"]
            payload = origin["payload"]
            if path not in payload:
                info["reason"] = "path_unmatched"
            elif missing(payload[path]):
                info["reason"] = "source_empty"
            else:
                value = payload[path]
                if field_type == "string[]" and isinstance(value, str):
                    value = [value]
                row[field] = value
        rows.append(row)
    return rows
