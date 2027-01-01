import json
import re
from datetime import datetime, timezone
from http.client import HTTPException
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def fetch(task, base_url, plan, folder, attempts):
    """One task can make several requests. Only timeouts are retried."""
    request = base_url + task["path"]
    if "body" in task:
        request = Request(request, data=json.dumps(task["body"], ensure_ascii=False).encode("utf-8"),
                          headers={"Content-Type": "application/json", "Accept": "application/json"})
    elif plan.get("headers"):
        request = Request(request, headers=plan["headers"])
    for number in range(1, plan["timeout_retries"] + 2):
        if attempts and plan.get("request_delay_sec"):
            sleep(plan["request_delay_sec"])
        task["attempts"] = number
        attempt = {"task_id": task["task_id"], "attempt_no": number,
                   "started_at": now(), "http_status": None, "raw_path": None}
        attempts.append(attempt)
        try:
            try:
                response = urlopen(request, timeout=plan["timeout_seconds"])
            except HTTPError as error:
                response = error
            with response:
                attempt["http_status"] = response.code
                body = response.read().decode("utf-8")
                suffix = "html" if response.headers.get_content_type() == "text/html" else "json"
        except (OSError, HTTPException) as error:
            reason = error.reason if isinstance(error, URLError) else error
            attempt["status"] = "timeout" if isinstance(reason, TimeoutError) else "error"
            attempt["error"] = str(reason)
        else:
            code = attempt["http_status"]
            name = task["task_id"] if code == 200 else f"{task['task_id']}.attempt{number}"
            attempt["raw_path"] = f"raw/{name}.{suffix}"
            (folder / attempt["raw_path"]).write_text(body, encoding="utf-8", newline="")
            if code == 200:
                attempt["status"] = "ok"
                return body
            attempt["status"] = "timeout" if code in (408, 504) else "error"
        if attempt["status"] != "timeout":
            break
    task["error"] = attempt.get("error") or f"HTTP {attempt['http_status']}"
    return None


def script_body(body, script_id):
    script_id = re.escape(script_id)
    match = re.search(rf"""<script\b[^>]*\bid=["']{script_id}["'][^>]*>(.*?)</script>""",
                      body, re.DOTALL)
    return match.group(1) if match else None


def record(task, attempt, payload, row=None, key="job_id"):
    position = f"row{row}" if row else f"attempt{attempt['attempt_no']}"
    return {
        "kind": task["kind"], "task_id": task["task_id"], key: payload.get("id"),
        "raw_ref": f"{task['task_id']}:{position}", "raw_path": attempt["raw_path"],
        "attempt_no": attempt["attempt_no"], "collected_at": now(), "payload": payload,
    }


def collect(plan, base_url, folder):
    tasks, attempts, records = [], [], []
    facts = {"required_pages": 1, "reached_end": False, "declared_total": None}
    parents = {}
    seen_cursors = set()
    path = plan["start"]
    while True:
        page = facts["required_pages"]
        task = {"task_id": f"L{page}", "kind": "list", "page": page, "path": path,
                "parents": [f"L{page - 1}"] if page > 1 else [], "status": "failed"}
        tasks.append(task)
        body = fetch(task, base_url, plan, folder, attempts)
        if body is None:
            break
        if page == 1:
            body = script_body(body, plan["script_id"])
            if body is None:
                task["error"] = "missing list script"
                break
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            task["error"] = "invalid list JSON"
            break
        if (not isinstance(data, dict) or not isinstance(data.get("items"), list)
                or not all(isinstance(item, dict) for item in data["items"])
                or not isinstance(data.get("has_next"), bool)):
            task["error"] = "invalid list response"
            break
        if page == 1:
            facts["declared_total"] = data.get("total")
        task["status"] = "completed"
        for row, item in enumerate(data["items"], 1):
            records.append(record(task, attempts[-1], item, row))
            job_id = item.get("id")
            if isinstance(job_id, str) and job_id.strip():
                sources = parents.setdefault(job_id, [])
                if task["task_id"] not in sources:
                    sources.append(task["task_id"])
        if not data["has_next"]:
            facts["reached_end"] = True
            break
        facts["required_pages"] += 1
        cursor = data.get("next")
        if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
            task["error"] = "missing or repeated cursor"
            break
        seen_cursors.add(cursor)
        path = plan["next_page"].format(cursor=quote(cursor, safe=""))

    if facts["reached_end"]:
        for index, (job_id, sources) in enumerate(parents.items(), 1):
            task = {"task_id": f"D{index:02d}", "kind": "detail", "job_id": job_id,
                    "parents": sources, "path": plan["detail"].format(id=quote(job_id, safe="")),
                    "status": "failed"}
            tasks.append(task)
            body = fetch(task, base_url, plan, folder, attempts)
            if body is None:
                continue
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                task["error"] = "invalid detail JSON"
                continue
            if not isinstance(data, dict) or data.get("id") != job_id:
                task["error"] = "detail identity mismatch"
                continue
            task["status"] = "completed"
            records.append(record(task, attempts[-1], data))
    return tasks, attempts, records, facts
