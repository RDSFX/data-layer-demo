import json
import shutil
import sys
from datetime import datetime, timezone
from email.message import Message
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.response import addinfourl

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "plain-data-layer/src/plain_data_layer/testkit")]
from mock_server import FixtureMockServer
from runner import aggregate, publish, read_json, read_lines, run, save_catalog

WORK = Path("runs") / datetime.now(timezone.utc).strftime("step4-%Y%m%dT%H%M%S%fZ")
CAT = WORK / "catalog.json"
RUNS = WORK / "runs"
DEMO = ROOT / "packages/demo_news"


def sequence(server):
    cases = read_json(server.news_dir / "assertions.json")
    times = {"N5": "2027-01-01 12:30:00", "N4": "2027-01-01T04:30:00+00:00",
             "N3": "2027-01-01T03:00:00+00:00", "N2": "2027-01-01"}
    runs = {None: None}
    for case in cases:
        label = case["batch"]
        batch = server.news_batches[label]
        for page in [batch["first"], *batch["second"]["attempts"]]:
            for item in page.get("items", []):
                key = item["id"]
                item["publish_date" if key == "N2" else "published_at"] = times.get(key, "2026-12-31")
                item["url"] = "https://news.example.org/" + key
                if key != "N5":
                    item["summary"] = item["title"]
        if label == "N02":
            batch["first"]["items"][1]["title"] = "第四条修订"
        server.reset_all()
        server.set_news_batch(label)
        with patch("runner.collect.sleep") as delay:
            result = run(DEMO, {"base_url": server.base_url, "catalog": CAT}, RUNS)
        delay.assert_called_once_with(0.8)
        runs[label] = result["run_id"]
        folder = RUNS / "demo_news" / runs[label]
        assert result == read_json(folder / "run.json")
        q = read_json(folder / "quality.json")
        changes = read_lines(folder / "changes.jsonl")
        assert result["exit_code"] == q["exit_code"] == case["exit_code"]
        assert result["baseline"] == runs[case["baseline"]]
        assert read_json(CAT)["demo_news"]["active_run_id"] == runs[case["active"]]
        assert q["global_coverage"] is None and q.get("declared_total") is None
        assert q["completed_pages"] == case["completed_pages"]
        assert q["attempts"] == server.official_request_count == result["site_requests"] == 2
        assert [r["path"] for r in server.request_log] == [
            "/latest", "/api/news?cursor=" + batch["second"]["input_cursor"]]
        if label != "N03":
            rows = read_lines(folder / "clean.jsonl")
            assert [r["news_id"] for r in rows] == case["ids"]
            fraction = "0/4" if label == "N01" else "1/4"
            assert q["field_stats"]["summary"]["missing_fraction"] == fraction
        if label == "N01":
            assert changes == [{"baseline": None, "record_count": 4}]
        elif label == "N02":
            assert changes == [dict(case["changes"], source_id="demo_news", baseline=runs["N01"],
                                    record_count=4, deleted_count=0, changed=[{
                                        "source_id": "demo_news", "news_id": "N4", "field": "title",
                                        "before": "第四条", "after": "第四条修订"}])]
            assert rows[0]["published_at"] == "2027-01-01T12:30:00+08:00"
            assert rows[-1]["published_at"] == rows[-1]["publish_date"] == "2027-01-01"
        else:
            assert not changes and q["missing_pages"] == [2]
            assert result["stop_reason"] == "L2: invalid list response"
            assert read_lines(folder / "attempts.jsonl")[-1]["http_status"] == 200
        print(label, runs[label], "exit", q["exit_code"], "active", runs[case["active"]])
    return runs["N02"]


def response(item, ssr, code=200):
    body = json.dumps({"items": [item], "next": 2}, ensure_ascii=False)
    if ssr:
        body = f'<script id="news" type="application/json">{body}</script>'
    headers = Message()
    headers["Content-Type"] = "text/html" if ssr else "application/json"
    return addinfourl(BytesIO(body.encode("utf-8")), headers, "http://127.0.0.1/", code)


def check_modes():
    package = shutil.copytree(DEMO, WORK / "sample")
    plan, target = read_json(package / "plan.json"), read_json(package / "target.json")
    target.update(source_id="alpha_news", media_source="快讯甲")
    target["scope"]["pages"] = 3
    save_catalog(package / "target.json", target)
    context = {"base_url": "http://127.0.0.1", "catalog": CAT}
    first = {"id": "N4", "title": "甲", "published_at": "2027-01-01T04:30:00+00:00"}
    second = {"id": "A", "title": "乙", "published_at": "2027-01-01T05:00:00+00:00"}
    for mode in ("api", "ssr"):
        plan.update(mode=mode, script_id="news", next_page="/news?page={page}", timeout_retries=1)
        save_catalog(package / "plan.json", plan)
        for status in (403, 429, 503, 504, "timeout"):
            failure = TimeoutError("timeout") if status == "timeout" else response({}, False, status)
            replies = [response(first, mode == "ssr"), failure]
            with patch("runner.collect.urlopen", side_effect=replies) as fetch, patch("runner.collect.sleep") as wait:
                result = run(package, context, RUNS)
            assert result["exit_code"] == 3 and fetch.call_count == result["site_requests"] == 2
            assert fetch.call_args.args[0].endswith("/news?page=2")
            assert result["stop_reason"] == "L2: " + ("timeout" if status == "timeout" else f"HTTP {status}")
            assert "alpha_news" not in read_json(CAT)
            assert wait.call_count == 1
            seconds = wait.call_args.args[0]
            assert (2.5 <= seconds <= 4.5) if mode == "ssr" else (seconds == 0.8)
        print(mode, "delay and immediate stop passed", seconds)
    target["scope"]["pages"] = 2
    save_catalog(package / "target.json", target)
    early, late = "2027-01-01T16:00:00+08:00", "2027-01-01T09:00:00+00:00"
    with (patch("runner.collect.urlopen", side_effect=[response(first, True), response(second, True)]),
          patch("runner.collect.sleep"), patch("runner.collect.now", side_effect=[early, early, late, late])):
        result = run(package, context, RUNS)
    assert result["exit_code"] == 0 and result["site_requests"] == 2
    return result["run_id"], late


def main():
    print("workdir", WORK.resolve())
    publish(DEMO, CAT)
    with FixtureMockServer() as server:
        active = sequence(server)
    other, latest = check_modes()
    catalog = read_json(CAT)
    catalog["pending"] = dict(catalog["demo_news"], active_run_id=None)
    catalog["off"] = dict(catalog["demo_news"], enabled=False)
    catalog["jobs"] = dict(catalog["demo_news"], domain="recruitment")
    save_catalog(CAT, catalog)
    with patch("socket.socket.connect", side_effect=AssertionError("network")):
        summary = aggregate("news", CAT, WORK)
    assert summary == read_json(WORK / "summary.json")
    assert summary["total_records"] == 6 and summary["unpublished"] == ["pending"]
    assert [(s["source_id"], s["run_id"], s["record_count"]) for s in summary["sources"]] == [
        ("demo_news", active, 4), ("alpha_news", other, 2)]
    assert summary["sources"][1]["collected_at"] == latest
    assert [(r["source_id"], r["news_id"]) for r in summary["records"]] == [
        ("alpha_news", "A"), ("alpha_news", "N4"), ("demo_news", "N4"),
        ("demo_news", "N5"), ("demo_news", "N3"), ("demo_news", "N2")]
    print("news summary passed", summary["total_records"], "records")


if __name__ == "__main__":
    main()
