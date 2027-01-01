import json
import os
import shutil
from pathlib import Path


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_catalog(path):
    return read_json(path) if path.exists() else {}


def save_catalog(path, catalog):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def source_entry(catalog, target, version):
    return catalog.setdefault(target["source_id"], {
        "domain": target["domain"], "enabled": True,
        "active_version": version, "active_run_id": None,
    })


def publish(package, catalog):
    package, path = Path(package), Path(catalog)
    target = read_json(package / "target.json")
    version = read_json(package / "plan.json")["flow_version"]
    destination = path.parent / "packages" / target["source_id"] / version

    # The development package can itself be the parent of the version directory.
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("target.json", "plan.json", "mapping.json"):
        shutil.copy2(package / name, destination / name)
    runtime = Path(__file__).resolve().parents[1]
    folders = [runtime / "bin", runtime / "runner"]
    if (package / "adapters").is_dir():
        folders.append(package / "adapters")
    for source in folders:
        shutil.copytree(source, destination / source.name, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))

    data = load_catalog(path)
    entry = source_entry(data, target, version)
    entry["active_version"] = version
    save_catalog(path, data)
    return entry
