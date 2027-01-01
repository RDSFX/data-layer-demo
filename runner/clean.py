from .news import publication


def missing(value):
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def clean(records, target, mapping):
    key = target["key"][-1]
    listings, details = {}, {}
    for record in records:
        item_id = record[key]
        if not isinstance(item_id, str) or not item_id.strip():
            continue
        if record["kind"] == "list":
            listings.setdefault(item_id, []).append(record)
        else:
            details[item_id] = record

    rows = []
    for item_id, entries in listings.items():
        detail = details.get(item_id)
        sources = {"list": entries[0], "detail": detail}
        refs = [entry["raw_ref"] for entry in entries]
        if detail:
            refs.append(detail["raw_ref"])
        row = {"source_id": target["source_id"], "domain": target["domain"],
               "collected_at": entries[0]["collected_at"], "raw_refs": refs, "field_sources": {}}
        for field, field_type in target["fields"].items():
            rule = mapping[field]
            info = row["field_sources"][field] = dict(rule)
            if rule["source"] in ("target", "scope"):
                config = target if rule["source"] == "target" else target["scope"]
                row[field] = config.get(rule["path"])
                continue
            origin = sources[rule["source"]]
            row[field] = None
            if origin is None:
                info["reason"] = "detail_missing"
                continue
            for name in ("raw_ref", "raw_path", "attempt_no"):
                info[name] = origin[name]
            path = rule["path"]
            payload = origin["payload"]
            if "fallback" in rule and missing(payload.get(path)):
                path = info["path"] = rule["fallback"]
            if path not in payload:
                info["reason"] = "path_unmatched"
            elif missing(payload[path]):
                info["reason"] = "source_empty"
            else:
                value = payload[path]
                if field == key and type(value) is int:
                    value = str(value)
                if "prefix" in rule:
                    value = rule["prefix"] + str(value)
                if field in ("published_at", "publish_date"):
                    try:
                        value = publication(value, target["timezone"], field, rule.get("localize", False))
                    except (ValueError, TypeError):
                        info["reason"] = "conversion_failed"
                        continue
                if field_type == "string[]" and isinstance(value, str):
                    value = [value]
                row[field] = value
        rows.append(row)
    return rows
