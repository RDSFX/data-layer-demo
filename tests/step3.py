import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runner.quality import channel_coverage

PACKAGES = ROOT / "packages"
FLOW = ROOT / "bin/flow"
WORK = (Path("runs") / datetime.now(timezone.utc).strftime("step3-%Y%m%dT%H%M%S%fZ")).resolve()
CATALOG = WORK / "catalog.json"
HEY, MED = "heytea_jobs", "mindray_jobs"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cli(entry, *args, code=0):
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", entry, *args,
                             "--catalog", "catalog.json"], cwd=WORK,
                            capture_output=True, encoding="utf-8")
    assert result.returncode == code, (result.returncode, result.stdout, result.stderr)
    if "--replay" in args:
        assert "--replay" in result.stderr and "--catalog" in result.stderr and "error:" in result.stderr
    return result.stdout


class Beisen(BaseHTTPRequestHandler):
    def log_request(self, *args):
        self.server.requests.append((self.command, self.path))

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
        page, size = body["PageIndex"], body["PageSize"]
        tea = body.get("ClassificationOne") == ["3"]
        if tea:
            channel = "functional"
            ids = [*range(1, 3410), 3409] if size == 100 else range(1, 22)
        else:
            channel = (body["Category"] or ["all"])[0]
            ids = {"all": range(1, 52), "a": range(1, 32), "b": range(31, 52)}[channel]
        self.server.pages.append((channel, page, size))
        rows = []
        for i in ids[page * size:(page + 1) * size]:
            cities = ["上海"] if tea else ["北京"]
            if tea and i == 1:
                cities = ["上海", "上海", "广东省·深圳市/广州市", "深圳市"]
            rows.append({"Id" if i % 2 else "JobAdId": i, "JobAdName": f"职位{i}",
                         "LocNames": cities, "Duty": "分析数据", "Require": "熟悉 SQL"})
        payload = {"Code": 200, "Data": rows, "Count" if tea else "Total": len(ids)}
        case = self.server.case
        if case == "gap":
            payload["Total"] = {"a": 32, "b": 20}[channel]
        fail = channel == "a" and page == 1
        if fail and case == "invalid":
            del payload["Data"]
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(503 if fail and case == "http" else 200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def check(q, pages, jobs, gap=0):
    assert q["required_pages"] == q["completed_pages"] == pages and q["missing_pages"] == [], q
    assert q["unique_jobs"] == jobs and q["gap"] == gap, q


def collect(server, source, size, expected, jobs, **changes):
    package = WORK / "packages" / source / "v1"
    if changes or size != read(PACKAGES / source / "plan.json")["page_size"]:
        package = shutil.copytree(package, WORK / "variants" / source, dirs_exist_ok=True)
        plan = package / "plan.json"
        write(plan, dict(read(plan), page_size=size, request_delay_sec=0, **changes))
    before = read(CATALOG)[source]["active_run_id"]
    server.pages.clear()
    start = len(server.requests)
    assert read(package / "target.json")["coverage"]["max_gap"] == 0
    assert read(package / "plan.json")["details_required"] is False
    gap = sum(abs(total - unique) for _, total, unique in expected.values())
    code = 2 if gap else 0
    result = json.loads(cli(package / "bin/flow", "--base-url",
                            f"http://127.0.0.1:{server.server_port}", code=code))
    run_id = result["run_id"]
    folder = WORK / "runs" / source / run_id
    q = read(folder / "quality.json")
    pages = [(k, p, size) for k, (n, _, _) in expected.items() for p in range(n)]
    assert sorted(server.pages) == sorted(pages), server.pages
    assert server.requests[start:] == [("POST", "/api/Jobad/GetJobAdPageList")] * len(pages)
    assert read(folder / "run.json")["site_requests"] == len(pages)
    assert q["channels"].keys() == expected.keys()
    for name, (count, total, unique) in expected.items():
        channel = q["channels"][name]
        check(channel, count, unique, abs(total - unique))
        assert channel["declared_total"] == total
    check(q, len(pages), jobs, gap)
    assert q["clean_records"] == jobs and q["missing_details"] == []
    assert q["errors"] == (["count_gap"] if gap else [])
    assert q["declared_total"] == (jobs + gap if len(expected) == 1 else None)
    assert q["exit_code"] == code
    active = read(CATALOG)[source]["active_run_id"]
    assert before != run_id and active == (before if gap else run_id)
    print(source, run_id, f"pages={len(pages)} jobs={jobs} gap={gap} exit={code}")
    return run_id


def aggregate(server, sources, companies, cities, unpublished):
    start = len(server.requests)
    cli(FLOW, "--aggregate", "recruitment", "--output", ".")
    assert len(server.requests) == start
    summary = read(WORK / "summary.json")
    assert summary["total_jobs"] == sum(companies.values())
    assert summary["companies"] == companies and summary["cities"] == cities, summary
    assert summary["unpublished"] == unpublished
    rows = summary["sources"]
    assert len(rows) == len(sources)
    assert {r["source_id"]: (r["run_id"], r["record_count"]) for r in rows} == sources
    assert all(datetime.fromisoformat(r["collected_at"]).utcoffset() is not None for r in rows)
    print("aggregate requests=0", companies, unpublished)


def check_stops(server, active):
    flow = WORK / "variants" / MED / "bin/flow"
    for case in ("http", "invalid"):
        server.case = case
        server.pages.clear()
        result = json.loads(cli(flow, "--base-url", f"http://127.0.0.1:{server.server_port}", code=3))
        q = read(WORK / "runs" / MED / result["run_id"] / "quality.json")
        assert server.pages == [("a", 0, 15), ("a", 1, 15), ("b", 0, 15), ("b", 1, 15)]
        assert q["channels"]["a"]["missing_pages"] == [1, 2]
        check(q["channels"]["b"], 2, 21)
        assert read(CATALOG)[MED]["active_run_id"] == active
    server.case = None


def main(server):
    server.requests, server.pages, server.case = [], [], None
    print("workdir", WORK, flush=True)
    for total, expected in [(None, None), (False, None), (True, None), (-1, None),
                            ("1", None), (1.5, None), (0, 0), (2, 2)]:
        channels = {"a": {"declared_total": total, "required_pages": 1}}
        gap = channel_coverage(channels, [], [])["a"]["gap"]
        assert gap == expected

    package = shutil.copytree(PACKAGES / HEY, WORK / "fixture" / HEY)
    adapter = Path("adapters/example.py")
    (package / adapter).parent.mkdir(exist_ok=True)
    (package / adapter).write_text("# 发布测试\n", encoding="utf-8")
    cli(FLOW, "--package", package, "--publish")
    installed = WORK / "packages" / HEY / "v1"
    assert (installed / adapter).read_text(encoding="utf-8") == "# 发布测试\n"
    cli(FLOW, "--package", PACKAGES / MED, "--publish")
    hey = collect(server, HEY, 20, {"functional": (2, 21, 21)}, 21)
    cli(installed / "bin/flow", "--replay", WORK / "runs" / HEY / hey, code=2)
    channels = {k: {"Category": [k]} for k in ("a", "b")}
    split = collect(server, MED, 30, {"a": (2, 31, 31), "b": (1, 21, 21)}, 51, channels=channels)
    with (WORK / "runs" / MED / split / "clean.jsonl").open(encoding="utf-8") as stream:
        jobs = {job["job_id"]: job for job in map(json.loads, stream)}
    assert jobs["31"]["raw_refs"] == ["a-L1:row1", "b-L0:row1"]
    server.case = "gap"
    collect(server, MED, 15, {"a": (3, 32, 31), "b": (2, 20, 21)}, 51, channels=channels)
    check_stops(server, split)
    print("adapters, replay conflict, total validation, channel gaps and stops passed")
    med = collect(server, MED, 50, {"all": (2, 51, 51)}, 51)
    collect(server, HEY, 100, {"functional": (35, 3410, 3409)}, 3409)

    aggregate(server, {HEY: (hey, 21), MED: (med, 51)}, {"喜茶": 21, "迈瑞医疗": 51},
              {"上海": 21, "深圳市": 1, "广州市": 1, "北京": 51}, [])
    for name in ("summary.json", "catalog.json"):
        shutil.copyfile(WORK / name, WORK / "before" / name)
    catalog = read(CATALOG)
    catalog[MED]["enabled"] = False
    catalog["pending_jobs"] = dict(catalog[HEY], active_run_id=None)
    write(CATALOG, catalog)
    aggregate(server, {HEY: (hey, 21)}, {"喜茶": 21}, {"上海": 21, "深圳市": 1, "广州市": 1}, ["pending_jobs"])


if __name__ == "__main__":
    (WORK / "before").mkdir(parents=True, exist_ok=True)
    with HTTPServer(("127.0.0.1", 0), Beisen) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            main(server)
        finally:
            server.shutdown()
