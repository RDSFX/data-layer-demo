import json
from datetime import date, datetime, timezone
from random import uniform
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .collect import fetch, record, script_body


def collect_window(plan, base_url, folder, pages):
    tasks, attempts, records = [], [], []
    path = plan["start"]
    ssr = plan["mode"] == "ssr"
    panews = plan.get("adapter") == "panews"
    plan = dict(plan, timeout_retries=0)
    for page in range(1, pages + 1):
        if panews:
            size = plan["page_size"]
            path = plan["start"].format(take=size, skip=(page - 1) * size)
        task = {"task_id": f"L{page}", "kind": "list", "page": page, "path": path,
                "parents": [f"L{page - 1}"] if page > 1 else [], "status": "failed"}
        tasks.append(task)
        plan["request_delay_sec"] = uniform(2.5, 4.5) if ssr else 0.8
        body = fetch(task, base_url, plan, folder, attempts)
        if body is None:
            break
        if ssr:
            body = script_body(body, plan["script_id"])
        try:
            data = json.loads(body or "")
        except json.JSONDecodeError:
            task["error"] = "invalid list JSON"
            break
        if panews:
            if isinstance(data, dict):
                if (data.get("success") is False or data.get("error")
                        or any(str(data.get(k)) in {"401", "403", "429", "503"} for k in ("status", "code"))):
                    task["error"] = "PANews rejected list request"
                    break
                data = data.get("data")
            data = {"items": data}
        if (not isinstance(data, dict) or not isinstance(data.get("items"), list)
                or not all(isinstance(item, dict) for item in data["items"])):
            task["error"] = "invalid list response"
            break
        task["status"] = "completed"
        for index, item in enumerate(data["items"], 1):
            entry = record(task, attempts[-1], item, index, key="news_id")
            if type(entry["news_id"]) is int:
                entry["news_id"] = str(entry["news_id"])
            records.append(entry)
        if page < pages and not panews:
            template = plan["next_page"]
            if "{cursor}" in template:
                cursor = data.get("next")
                if not isinstance(cursor, str) or not cursor:
                    task["error"] = "missing cursor"
                    break
                path = template.format(cursor=quote(cursor, safe=""))
            else:
                path = template.format(page=page + 1)
    facts = {"required_pages": pages, "reached_end": len(tasks) == pages
             and all(t["status"] == "completed" for t in tasks)}
    return tasks, attempts, records, facts


def publication(value, zone, field, localize=False):
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        stamp = datetime.fromisoformat(value)
    local = ZoneInfo(zone)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=local)
    if field == "publish_date":
        return stamp.astimezone(local).date().isoformat()
    return (stamp.astimezone(local) if localize else stamp).isoformat()


def publication_order(row):
    stamp = row.get("published_at") or row.get("publish_date")
    if not stamp:
        return ()
    if len(stamp) == 10:
        return (date.fromisoformat(stamp),)
    instant = datetime.fromisoformat(stamp).astimezone(timezone.utc)
    return instant.date(), instant.time()
