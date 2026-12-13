"""Small, explicit, revision-pinned downloads; no training dependencies."""

from collections import Counter
from pathlib import Path
import time
import urllib.request
from .importers.whucad import UPSTREAM_REVISION, audit
from .io import write_json, sha256
from .errors import IR4CADError


def download_samples(output, count=12, subset="manual"):
    if subset not in ("manual", "augmented"):
        raise IR4CADError("subset must be manual or augmented")
    if not 1 <= count <= 1000:
        raise IR4CADError(
            "sample count must be between 1 and 1000; use your own dataset for full experiments"
        )
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    manifest = {
        "repository": "https://github.com/fazhihe/WHUCAD",
        "revision": UPSTREAM_REVISION,
        "selection": f"first N {subset} files, convenience subset; NOT an unbiased benchmark",
        "samples": [],
    }
    for index in range(count):
        name = f"{100000000 + index:09d}.h5" if subset == "manual" else f"{index:08d}.h5"
        folder = "0100" if subset == "manual" else "0000"
        source = f"data/vec/{folder}/{name}"
        url = f"https://raw.githubusercontent.com/fazhihe/WHUCAD/{UPSTREAM_REVISION}/{source}"
        dest = output / name
        if not dest.exists():
            error = None
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(url, timeout=30) as response:
                        content = response.read()
                    tmp = dest.with_suffix(".part")
                    tmp.write_bytes(content)
                    tmp.replace(dest)
                    error = None
                    break
                except OSError as exc:
                    error = exc
                    time.sleep(min(attempt + 1, 3))
            if error:
                write_json(output / "manifest.json", manifest)
                raise IR4CADError(f"download failed for {source}: {type(error).__name__}")
        # Validate existing files too; never trust a non-HDF5 response.
        audit(dest)
        manifest["samples"].append({"path": dest.name, "source_path": source, "sha256": sha256(dest)})
        write_json(output / "manifest.json", manifest)
    return manifest


def audit_directory(source):
    source = Path(source)
    files = [source] if source.is_file() else sorted(source.rglob("*.h5")) + sorted(source.rglob("*.npy"))
    records, commands = [], Counter()
    for path in files:
        try:
            record = audit(path)
            commands.update(record["commands"])
            record["status"] = "ok"
        except Exception as exc:
            record = {"path": str(path), "status": "failed", "error": str(exc)}
        records.append(record)
    return {"file_count": len(files), "commands": dict(commands), "records": records}
