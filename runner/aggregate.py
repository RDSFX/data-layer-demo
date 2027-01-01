import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from .catalog import read_json
from .news import publication_order


def aggregate(domain, catalog, output):
    catalog, output = Path(catalog), Path(output)
    companies, cities = Counter(), Counter()
    sources, unpublished, records = [], [], []
    for source_id, entry in read_json(catalog).items():
        if entry["domain"] != domain or not entry["enabled"]:
            continue
        run_id = entry["active_run_id"]
        if not run_id:
            unpublished.append(source_id)
            continue

        path = catalog.parent / "runs" / source_id / run_id / "clean.jsonl"
        count, latest, collected_at = 0, None, None
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                count += 1
                stamp = datetime.fromisoformat(row["collected_at"])
                if latest is None or stamp > latest:
                    latest, collected_at = stamp, row["collected_at"]
                if domain == "news":
                    records.append({k: v for k, v in row.items() if k not in ("raw_refs", "field_sources")})
                else:
                    companies[row.get("company") or "未知"] += 1
                    locations = {part.rsplit("·", 1)[-1].strip()
                                 for label in row.get("locations") or [] for part in label.split("/")}
                    cities.update(locations - {""})
        sources.append({"source_id": source_id, "run_id": run_id,
                        "collected_at": collected_at, "record_count": count})

    summary = {"domain": domain, "sources": sources, "unpublished": unpublished}
    if domain == "news":
        records.sort(key=lambda row: (row["source_id"], row["news_id"]))
        records.sort(key=publication_order, reverse=True)
        summary.update(total_records=len(records), records=records)
    else:
        summary.update(total_jobs=sum(s["record_count"] for s in sources),
                       companies=dict(companies), cities=dict(sorted(cities.items())))
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary
