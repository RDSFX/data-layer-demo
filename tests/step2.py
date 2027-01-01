import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "packages/demo_jobs"
RUNS = Path("runs")
CATALOG = Path("catalog.json")
sys.path[:0] = [str(ROOT), str(ROOT / "plain-data-layer/src/plain_data_layer/testkit")]

from mock_server import FixtureMockServer
import runner
from runner import clean, collect, write_lines


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def active():
    return read(CATALOG)["demo_jobs"]["active_run_id"] if CATALOG.exists() else None


def contents(folder):
    return {p: (p.stat().st_mtime_ns, p.read_text(encoding="utf-8"))
            for p in folder.rglob("*") if p.is_file()}


def replace_key(records, target, mapping):
    rows = clean(records, target, mapping)
    next(row for row in rows if row["job_id"] == "J03")["job_id"] = "J04"
    return rows


def wrong_path(records, target, mapping):
    broken = dict(mapping, require=dict(mapping["require"], path="qualifications"))
    rows = clean(records, target, mapping)
    j02 = [r for r in records if r["job_id"] == "J02"]
    next(row for row in rows if row["job_id"] == "J02").update(clean(j02, target, broken)[0])
    return rows


def missing_page(*args):
    tasks, attempts, records, facts = collect(*args)
    # Inject a faulty page ledger without changing list records or the declared total.
    facts["required_pages"] = 3
    tasks[1]["page"] = 1
    tasks.insert(2, dict(tasks[1], task_id="L3", page=3, parents=["L2"]))
    assert [t["page"] for t in tasks if t["kind"] == "list"] == [1, 1, 3]
    assert all("error" not in t for t in tasks)
    return tasks, attempts, records, facts


def interrupt(path, rows):
    if path.name == "clean.jsonl":
        write_lines(path, rows[:1])
        raise OSError("interrupted while writing clean.jsonl")
    write_lines(path, rows)


def main():
    with FixtureMockServer() as server:
        context = {"base_url": server.base_url, "catalog": CATALOG}

        def execute(case, code, source=None):
            server.reset_all()
            before = active()
            if source is None:
                result = runner.run(PACKAGE, context, RUNS)
            else:
                with patch("socket.socket.connect", side_effect=AssertionError("network in replay")):
                    result = runner.replay(PACKAGE, source, RUNS)
            folder = RUNS / "demo_jobs" / result["run_id"]
            run = read(folder / "run.json")
            q = read(folder / "quality.json")
            assert run["exit_code"] == q["exit_code"] == code
            assert run["site_requests"] == server.official_request_count == (0 if source else 6)
            assert active() == (run["run_id"] if case == "R01" else before)
            print(case, run, "active_run_id", before, "->", active(), flush=True)
            return folder, q

        first, _ = execute("R01", 0)
        r01 = first.name
        with patch.object(runner, "clean", replace_key):
            _, q = execute("key", 2)
        assert q["unique_jobs"] == q["clean_records"] == 3
        assert q["missing_keys"] == ["J03"] and q["extra_keys"] == ["J04"]
        print("missing_keys", q["missing_keys"], "extra_keys", q["extra_keys"])

        with patch.object(runner, "clean", wrong_path):
            source, q = execute("mapping", 2)
        stats = q["field_stats"]["require"]
        assert stats["missing_fraction"] == "1/3" and stats["max_missing"] == 0.05
        print("require", stats)
        original = contents(source)
        replay, _ = execute("replay", 0, source)
        assert replay != source and contents(source) == original
        run = read(replay / "run.json")
        assert run["mode"] == "replay" and run["source_run_id"] == source.name
        assert run["baseline"] == read(source / "run.json")["baseline"] == r01
        rows = lines(replay / "clean.jsonl")
        assert next(r["require"] for r in rows if r["job_id"] == "J02") == "熟悉 SQL"
        diff = lines(replay / "diff.jsonl")
        assert diff == [{"source_id": "demo_jobs", "job_id": "J02", "field": "require",
                         "before": None, "after": "熟悉 SQL"}]
        print("diff", diff, "input unchanged")

        with patch.object(runner, "collect", missing_page):
            folder, q = execute("pages", 3)
        assert q["missing_pages"] == [2] and read(folder / "run.json")["stop_reason"]
        print("missing_pages", q["missing_pages"])

        before = active()
        server.reset_all()
        with patch.object(runner, "write_lines", interrupt):
            try:
                runner.run(PACKAGE, context, RUNS)
            except OSError as exc:
                assert str(exc) == "interrupted while writing clean.jsonl"
                print("interrupted", exc, "site_requests", server.official_request_count,
                      "active_run_id", before, "->", active())
            else:
                raise AssertionError("write interruption was not triggered")
        assert active() == before == r01


if __name__ == "__main__":
    main()
