import json

from .clean import missing
from .collect import fetch, record


def collect_beisen(plan, base_url, folder):
    tasks, attempts, records = [], [], []
    channels = {}
    size = plan["page_size"]
    for name, filters in plan["channels"].items():
        channel = channels[name] = {"required_pages": 1, "declared_total": None}
        page = 0
        while page < channel["required_pages"]:
            task = {
                "task_id": f"{name}-L{page}", "kind": "list", "channel": name, "page": page,
                "path": plan["list_endpoint"], "status": "failed",
                "parents": [f"{name}-L0"] if page else [],
                "body": {**plan["payload_template"], **filters, "PageIndex": page, "PageSize": size},
            }
            tasks.append(task)
            body = fetch(task, base_url, plan, folder, attempts)
            page += 1
            if body is None:
                break
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                task["error"] = "invalid list JSON"
                break
            if (not isinstance(data, dict) or data.get("Code") != 200
                    or not isinstance(data.get("Data"), list)
                    or not all(isinstance(item, dict) for item in data["Data"])):
                task["error"] = "invalid Beisen list response"
                break
            if task["page"] == 0:
                total = data.get("Count")
                if total is None:
                    total = data.get("Total")
                if type(total) is not int or total < 0:
                    task["error"] = "invalid declared total"
                    break
                channel["declared_total"] = total
                channel["required_pages"] = max(1, (total + size - 1) // size)
            task["status"] = "completed"
            for row, item in enumerate(data["Data"], 1):
                key = item.get("Id")
                if missing(key):
                    key = item.get("JobAdId")
                entry = record(task, attempts[-1], item, row)
                entry.update(channel=name, job_id=str(key) if type(key) is int else key)
                records.append(entry)

    facts = {
        "channels": channels,
        "required_pages": sum(c["required_pages"] for c in channels.values()),
        "declared_total": next(iter(channels.values()))["declared_total"] if len(channels) == 1 else None,
        "reached_end": all(t["status"] == "completed" for t in tasks),
    }
    return tasks, attempts, records, facts
