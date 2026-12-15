"""Frozen, resumable thesis experiments; no training and no implicit API calls.

Network preparation, execution and reporting are separate commands. Every selected
sample stays in the denominator, even after download, conversion or process failure.
"""

import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import urllib.error
import urllib.request

from .errors import IR4CADError
from .importers.whucad import UPSTREAM_REVISION
from .io import read_json, sha256, write_json

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "experiments/current"
MESH_REV = "795fbf9951f204cbf4ee30e372c1a1ce9fdfae2e"
BREP_REV = "864668c06d09fbf1d0e0e40af12bc1e87d93a8e3"
SPLIT_URL = (
    f"https://raw.githubusercontent.com/fazhihe/WHUCAD/{UPSTREAM_REVISION}/"
    "data/train_val_test_split_data_split.json"
)
DEFAULT_CONFIG = {
    "protocol": "current",
    "seed": 20261207,
    "mesh_seed": 42,
    "mesh_samples": 5000,
    "scale": 1.0,
    "encoding": "quantized",
    "counts_per_stratum": {"validation": 20, "test": 120},
    "backends": ["cadquery", "freecad"],
    "property_tolerances": {"volume_relative_error": 1e-6, "area_relative_error": 1e-6,
                            "bbox_relative_error": 1e-6, "symmetric_difference_relative_volume": 1e-6},
    "analytic_volume_tolerance": 1e-7,
    "sample_timeout_seconds": 180,
    "backend_timeout_seconds": 60,
    "selection": "SHA256(seed|split|stratum|official_id), smallest hashes; no success-based replacement",
    "weighting": "report strata separately; balanced pooled rate is not the population rate",
    "reference_frame": "unaltered upstream coordinates, no centering/scaling/ICP; normalized length mapped 1:1",
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def select_ids(split_data, split, stratum, count, seed):
    if stratum not in ("manual", "augmented"):
        raise ValueError("unknown stratum")
    ids = split_data[split]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate official IDs")
    pool = [s for s in ids if (int(s.split('/')[0]) >= 100) == (stratum == "manual")]
    if count <= 0 or count > len(pool):
        raise ValueError("sample count must be positive and no larger than the stratum")
    ranked = sorted(pool, key=lambda x: hashlib.sha256(f"{seed}|{split}|{stratum}|{x}".encode()).hexdigest())
    return ranked[:count], len(pool)


def fetch_bytes(url, *, max_bytes=24_000_000, attempts=3):
    for i in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "IR4CAD-thesis/0.1"})
            with urllib.request.urlopen(request, timeout=40) as response:
                content = response.read(max_bytes + 1)
            if len(content) > max_bytes:
                raise IR4CADError("download exceeds explicit size limit")
            return content
        except urllib.error.HTTPError as exc:
            if exc.code == 404 or i + 1 == attempts:
                raise
        except (OSError, TimeoutError):
            if i + 1 == attempts:
                raise
        time.sleep(1 + i * 2)


def download(url, dest, kind, expected=None):
    dest = Path(dest)
    if dest.exists() and expected and sha256(dest) == expected:
        return {"status": "ok", "path": str(dest.relative_to(ROOT)), "sha256": expected, "url": url}
    try:
        content = fetch_bytes(url)
        if kind == "stp_blob":
            data = json.loads(content)
            if data.get("encoding") != "base64":
                raise IR4CADError("unexpected Gitee blob encoding")
            content = base64.b64decode(data["content"])
            # Git object identity is independent from our local SHA-256 manifest.
            git_sha = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
            if git_sha != url.rsplit('/', 1)[-1]:
                raise IR4CADError("Gitee blob SHA-1 integrity mismatch")
        if kind == "h5" and not content.startswith(b"\x89HDF\r\n\x1a\n"):
            raise IR4CADError("not an HDF5 response")
        if kind.startswith("stp") and b"ISO-10303-21" not in content[:200]:
            raise IR4CADError("not a STEP response")
        if kind == "stl" and (content.lstrip().startswith(b"<") or len(content) < 84):
            raise IR4CADError("not an STL response")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(content)
        tmp.replace(dest)
        return {"status": "ok", "path": str(dest.relative_to(ROOT)), "sha256": sha256(dest), "url": url}
    except Exception as exc:
        return {"status": "unavailable", "url": url, "error": f"{type(exc).__name__}: {exc}"}


def cached_tree(url, cache):
    cache = Path(cache)
    if not cache.exists():
        write_json(cache, json.loads(fetch_bytes(url)))
    data = read_json(cache)
    if data.get("truncated"):
        raise IR4CADError("refusing a truncated reference tree")
    return data["tree"]


def prepare(protocol=PROTOCOL, workers=4):
    protocol = Path(protocol)
    protocol.mkdir(parents=True, exist_ok=True)
    config_file = protocol / "config.json"
    if config_file.exists():
        config = read_json(config_file)
    else:
        config = DEFAULT_CONFIG.copy()
        write_json(config_file, config)
    split_file = protocol / "official_split.json"
    if not split_file.exists():
        split_file.write_bytes(fetch_bytes(SPLIT_URL))
    split_data = read_json(split_file)
    sets = {k: set(v) for k, v in split_data.items()}
    if any(sets[a] & sets[b] for a, b in [("train", "test"), ("train", "validation"), ("test", "validation")]):
        raise IR4CADError("official splits overlap")
    manifest_path = protocol / "manifest.json"
    previous = read_json(manifest_path) if manifest_path.exists() else {}
    if previous and previous["config_sha256"] != sha256(config_file):
        raise IR4CADError("config changed: use a new protocol directory")
    old = {r["id"]: r for r in previous.get("samples", [])}
    records, populations = [], {}
    for split, count in config["counts_per_stratum"].items():
        populations[split] = {}
        for stratum in ("manual", "augmented"):
            selected, population = select_ids(split_data, split, stratum, count, config["seed"])
            populations[split][stratum] = population
            for official_id in selected:
                records.append({"id": official_id, "split": split, "stratum": stratum})
    # Manual STEP folders have non-UTF8 names in the upstream tree: address by blob SHA.
    root_api = f"https://gitee.com/api/v5/repos/fred926/whucad-brep/git/trees/{BREP_REV}"
    cache = ROOT / "data/thesis_v1/reference_tree_cache"
    try:
        root = cached_tree(root_api, cache / "root.json")
        brep = next(r for r in root if r["path"] == "Brep")
        folders = cached_tree(brep["url"], cache / "folders.json")
        manual_blobs = {}
        for folder in sorted({r["id"].split('/')[0] for r in records if r["stratum"] == "manual"}):
            row = next(r for r in folders if r["path"].startswith(folder))
            manual_blobs[folder] = {r["path"]: r for r in cached_tree(row["url"], cache / f"{folder}.json")}
    except Exception as exc:
        manual_blobs = {}
        print(f"STEP tree unavailable: {type(exc).__name__}: {exc}", flush=True)

    def one(row):
        official_id = row["id"]
        folder, name = official_id.split('/')
        prior = old.get(official_id, {})
        root = ROOT / "data/thesis_v1" / row["split"]
        requests = [
            ("sequence", f"https://raw.githubusercontent.com/fazhihe/WHUCAD/{UPSTREAM_REVISION}/data/vec/{official_id}.h5",
             root / "sequences" / f"{official_id}.h5", "h5"),
            ("mesh", f"https://gitee.com/fred926/whucad-mesh/raw/{MESH_REV}/Mesh/{official_id}.stl",
             root / "reference_meshes" / f"{official_id}.stl", "stl"),
        ]
        if row["stratum"] == "manual":
            blob = manual_blobs.get(folder, {}).get(name + ".stp")
            if blob:
                requests.append(("step", blob["url"], root / "reference_step" / f"{official_id}.stp", "stp_blob"))
            else:
                row["step"] = {"status": "unavailable", "error": "STEP blob not found in pinned tree"}
        else:
            requests.append(("step", f"https://gitee.com/fred926/whucad-brep/raw/{BREP_REV}/Brep/{official_id}.stp",
                             root / "reference_step" / f"{official_id}.stp", "stp"))
        for kind, url, dest, fmt in requests:
            row[kind] = download(url, dest, fmt, prior.get(kind, {}).get("sha256"))
        return row

    manifest = {
        "protocol": config["protocol"], "config_sha256": sha256(config_file),
        "official_split_sha256": sha256(split_file), "official_split_url": SPLIT_URL,
        "dataset_revision": UPSTREAM_REVISION, "mesh_revision": MESH_REV, "brep_revision": BREP_REV,
        "populations": populations, "samples": records,
        "note": "Fixed balanced subset of official splits, NOT all WHUCAD and NOT a pooled population estimate",
    }
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {pool.submit(one, r): i for i, r in enumerate(records)}
        for n, job in enumerate(as_completed(jobs), 1):
            records[jobs[job]] = job.result()
            write_json(manifest_path, manifest)
            if n % 20 == 0 or n == len(records):
                print(f"prepare {n}/{len(records)}", flush=True)
    print({k: Counter(r.get(k, {}).get("status") for r in records) for k in ("sequence", "mesh", "step")})
    return manifest


def wilson(success, attempted, z=1.959963984540054):
    if not attempted:
        return None
    if not 0 <= success <= attempted:
        raise ValueError("invalid binomial counts")
    p = success / attempted
    den = 1 + z * z / attempted
    center = (p + z * z / (2 * attempted)) / den
    radius = z * math.sqrt(p * (1 - p) / attempted + z * z / (4 * attempted**2)) / den
    return [max(0.0, center - radius), min(1.0, center + radius)]


def frozen_environment(config, manifest):
    sources = {str(p.relative_to(ROOT)): sha256(p) for p in sorted((ROOT / 'src/ir4cad').rglob('*.py'))}
    versions = {}
    for name in ("ir4cad", "cadquery", "cadquery-ocp", "numpy", "scipy", "trimesh", "pydantic", "h5py"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    from .backends.runner import find_freecad
    exe = find_freecad()
    runtime_files = {}
    if exe:
        for p in [Path(exe), Path(exe).with_name('python.exe'), Path(exe).parent.parent / 'lib/FreeCAD.pyd']:
            if p.exists():
                runtime_files[str(p)] = sha256(p)
    return {"config": config, "manifest_sha256": digest(manifest), "source_hashes": sources,
            "versions": versions, "python": sys.version, "platform": platform.platform(),
            "freecad_cmd": exe, "runtime_sha256": runtime_files,
            "llm_config": {k: os.environ.get(k) for k in ("IR4CAD_LLM_BASE_URL", "IR4CAD_LLM_MODEL",
                                                          "IR4CAD_LLM_MAX_TOKENS")}}


def analytic_inputs(protocol=PROTOCOL):
    import itertools
    import numpy as np
    from .schema import CADDocument
    dest = Path(protocol) / 'analytic_inputs'
    dest.mkdir(parents=True, exist_ok=True)
    sources = list(sorted((ROOT / 'examples').glob('*.ir.json')))
    base = read_json(ROOT / 'examples/block.ir.json')
    for scale, angle, shift in itertools.product((0.25, 1.0, 4.0), (0, 37, 90), ((0, 0, 0), (3, -2, 5))):
        theta = math.radians(angle)
        rot = np.array([[math.cos(theta), -math.sin(theta), 0], [math.sin(theta), math.cos(theta), 0], [0, 0, 1]])
        doc = json.loads(json.dumps(base))
        doc['model_id'] = f'block_s{scale}_r{angle}_t{int(any(shift))}'
        for op in doc['operations']:
            if op['kind'] == 'sketch':
                op['frame']['origin'] = list(shift)
                op['frame']['x_axis'] = rot[:, 0].tolist()
                for loop in op['loops']:
                    for curve in loop['curves']:
                        for k in ('start', 'end'):
                            curve[k] = (np.array(curve[k]) * scale).tolist()
            elif op['kind'] == 'extrude':
                op['forward'] *= scale
        corners = np.array(list(itertools.product((0, 80), (0, 50), (0, 20)))) * scale
        corners = corners @ rot.T + np.array(shift)
        doc['source'] = {'dataset': 'IR4CAD analytic metamorphic control', 'expected': {
            'volume': 80000 * scale**3, 'area': 13200 * scale**2,
            'bbox_min': corners.min(axis=0).tolist(), 'bbox_max': corners.max(axis=0).tolist()}}
        out = dest / (doc['model_id'] + '.ir.json')
        CADDocument.model_validate(doc).save(out)
        sources.append(out)
    return [{"id": p.stem.replace('.ir', ''), "split": "analytic", "stratum": "analytic",
             "sequence": {"status": "ok", "path": str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p),
                          "sha256": sha256(p)}} for p in sources]


def reference_properties(path):
    import cadquery as cq
    shape = cq.importers.importStep(str(path)).val()
    box = shape.BoundingBox()
    return {'valid': bool(shape.isValid()), 'solid_count': len(shape.Solids()),
            'volume': float(shape.Volume()), 'area': float(shape.Area()),
            'bbox_min': [box.xmin, box.ymin, box.zmin], 'bbox_max': [box.xmax, box.ymax, box.zmax],
            'units': 'mm', 'reference': str(path), 'reference_sha256': sha256(path)}


def worker(job_path):
    from .pipeline import pipeline
    from .metrics import compare_properties, relative_error
    job = read_json(job_path)
    config, row, out = job['config'], job['sample'], Path(job['output'])
    start = time.perf_counter()
    source = ROOT / row['sequence']['path']
    if sha256(source) != row['sequence']['sha256']:
        raise IR4CADError("input hash changed")
    ref = ROOT / row['mesh']['path'] if row.get('mesh', {}).get('status') == 'ok' else None
    if ref and sha256(ref) != row['mesh']['sha256']:
        raise IR4CADError("mesh hash changed")
    summary = pipeline(source, out, backends=config['backends'], mode=job['mode'],
                       encoding=config['encoding'], scale=config['scale'], prefix=job['prefix'],
                       mesh_samples=config['mesh_samples'], seed=config['mesh_seed'],
                       timeout=config['backend_timeout_seconds'], reference=ref)
    if row.get('step', {}).get('status') == 'ok':
        try:
            p = ROOT / row['step']['path']
            if sha256(p) != row['step']['sha256']:
                raise IR4CADError('reference STEP hash changed')
            if any('geometry' in b for b in summary['backends'].values()):
                reference = reference_properties(p)
                summary['official_step_properties'] = reference
                for name, result in summary['backends'].items():
                    if 'geometry' in result:
                        comp = {'type': 'official_step_reference', 'actual': name,
                                **compare_properties(result['geometry'], reference)}
                        try:
                            import cadquery as cq
                            a = cq.importers.importStep(result['step']).val()
                            b = cq.importers.importStep(str(p)).val()
                            difference = abs(a.cut(b).Volume()) + abs(b.cut(a).Volume())
                            comp['symmetric_difference_relative_volume'] = difference / max(abs(b.Volume()), 1e-12)
                        except Exception as exc:
                            comp['boolean_evaluation_error'] = str(exc)
                        summary['comparisons'].append(comp)
        except Exception as exc:
            summary['evaluation_errors'].append({'type': 'official_step_reference', 'error': str(exc)})
    if row['split'] == 'analytic':
        expected = read_json(source)['source'].get('expected', {})
        for name, result in summary['backends'].items():
            if 'geometry' not in result or 'volume' not in expected:
                continue
            actual = result['geometry']
            check = {'type': 'analytic_reference', 'actual': name,
                     'volume_relative_error': relative_error(actual['volume'], expected['volume'])}
            if 'area' in expected:
                check['area_relative_error'] = relative_error(actual['area'], expected['area'])
            if 'bbox_min' in expected:
                import numpy as np
                diag = float(np.linalg.norm(np.array(expected['bbox_max']) - expected['bbox_min']))
                check['bbox_relative_error'] = max(float(np.linalg.norm(np.subtract(actual[k], expected[k])))
                                                   for k in ('bbox_min', 'bbox_max')) / diag
            check['passes'] = (actual['valid'] and actual['solid_count'] == 1 and
                               all(v <= config['analytic_volume_tolerance'] for k, v in check.items()
                                   if k.endswith('_relative_error')))
            summary['comparisons'].append(check)
    summary['experiment_sample'] = {k: row[k] for k in ('id', 'split', 'stratum')}
    summary['experiment_fingerprint'] = job['fingerprint']
    summary['worker_seconds'] = time.perf_counter() - start
    summary['ground_truth_evaluated'] = any(c['type'] in ('external_reference', 'official_step_reference',
                                                        'analytic_reference') for c in summary['comparisons'])
    write_json(out / 'summary.json', summary)


def run(protocol=PROTOCOL, output=None, suite='validation', mode='rule', workers=2, prefix=False):
    protocol = Path(protocol)
    output = Path(output or ROOT / 'runs/current')
    if mode != 'rule' and not all(os.environ.get(k) for k in
                                 ('IR4CAD_LLM_BASE_URL', 'IR4CAD_LLM_MODEL', 'IR4CAD_LLM_API_KEY')):
        raise IR4CADError('API not configured; no substitute or fabricated LLM results will be run')
    config, manifest = read_json(protocol / 'config.json'), read_json(protocol / 'manifest.json')
    if sha256(protocol / 'config.json') != manifest['config_sha256']:
        raise IR4CADError('config differs from frozen sampling manifest')
    if sha256(protocol / 'official_split.json') != manifest['official_split_sha256']:
        raise IR4CADError('official split changed')
    env = frozen_environment(config, manifest)
    fingerprint = digest(env)
    env_file = output / 'environment.json'
    if env_file.exists() and digest(read_json(env_file)) != fingerprint:
        raise IR4CADError('code/data/environment changed: use a NEW output directory, never mix results')
    write_json(env_file, env)
    snapshot = output / 'source_snapshot.zip'
    if not snapshot.exists():
        import zipfile
        with zipfile.ZipFile(snapshot, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for folder in ('src', 'tests', 'scripts'):
                for p in (ROOT / folder).rglob('*.py'):
                    archive.write(p, str(p.relative_to(ROOT)))
            for name in ('pyproject.toml', 'requirements-local-lock.txt'):
                archive.write(ROOT / name, name)
    if not (output / 'pip-freeze.txt').exists():
        r = subprocess.run([sys.executable, '-m', 'pip', 'freeze'], capture_output=True, check=True)
        (output / 'pip-freeze.txt').write_bytes(r.stdout)
    rows = analytic_inputs(protocol) if suite == 'analytic' else [r for r in manifest['samples'] if r['split'] == suite]
    suite_dir = output / (f'{suite}_{mode}' + ('_prefix' if prefix else ''))
    suite_dir.mkdir(parents=True, exist_ok=True)
    ids = [r['id'] for r in rows]
    lock = {"fingerprint": fingerprint, "ids": ids, "mode": mode, "prefix": prefix,
            "input_hashes": {r['id']: r.get('sequence', {}).get('sha256') for r in rows}}
    if (suite_dir / 'selection.json').exists() and read_json(suite_dir / 'selection.json') != lock:
        raise IR4CADError('suite inputs changed; use a new output directory')
    write_json(suite_dir / 'selection.json', lock)

    def one(row):
        target = suite_dir / row['id'].replace('/', '__')
        target.mkdir(parents=True, exist_ok=True)
        job = {'sample': row, 'config': config, 'output': str(target.resolve()),
               'mode': mode, 'prefix': prefix, 'fingerprint': fingerprint}
        receipt = target / 'receipt.json'
        if receipt.exists():
            done = read_json(receipt)
            if done['job_sha256'] != digest(job):
                raise IR4CADError('stale job receipt')
            return done
        start = time.perf_counter()
        if row.get('sequence', {}).get('status') != 'ok':
            result = {'status': 'data_unavailable', 'error': row.get('sequence', {}).get('error', '')}
        else:
            job_path = write_json(target / 'job.json', job)
            command = [sys.executable, '-m', 'ir4cad.experiments', 'worker', str(job_path.resolve())]
            proc = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            try:
                stdout, stderr = proc.communicate(timeout=config['sample_timeout_seconds'])
                result = {'status': 'completed' if proc.returncode == 0 else 'worker_failed',
                          'returncode': proc.returncode}
            except subprocess.TimeoutExpired:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], capture_output=True)
                else:
                    proc.kill()
                stdout, stderr = proc.communicate()
                result = {'status': 'timeout', 'error': 'sample process tree exceeded frozen timeout'}
            (target / 'worker.stdout.log').write_bytes(stdout)
            (target / 'worker.stderr.log').write_bytes(stderr)
        result.update({'job_sha256': digest(job), 'sample': row['id'], 'seconds': time.perf_counter() - start,
                       'summary': str(target / 'summary.json') if (target / 'summary.json').exists() else None,
                       'summary_sha256': sha256(target / 'summary.json') if (target / 'summary.json').exists() else None})
        input_status = target / 'input_status.json'
        if input_status.exists():
            result['decode_status'] = read_json(input_status).get('status', 'unknown')
            result['decode_failed'] = result['decode_status'] in ('failed', 'unresolved')
        write_json(receipt, result)
        return result

    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {pool.submit(one, r): r for r in rows}
        for n, job in enumerate(as_completed(jobs), 1):
            result = job.result()
            if n % 10 == 0 or result['status'] != 'completed' or n == len(rows):
                print(f"{suite}/{mode}{'/prefix' if prefix else ''}: {n}/{len(rows)} {result['sample']} {result['status']}",
                      flush=True)
    write_json(suite_dir / 'completed.json', {'completed_at_utc': datetime.now(timezone.utc).isoformat(),
                                             'attempted': len(rows), 'fingerprint': fingerprint})
    return suite_dir


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare')
    p.add_argument('--protocol', type=Path, default=PROTOCOL)
    p.add_argument('--workers', type=int, default=4)
    p = sub.add_parser('run')
    p.add_argument('--protocol', type=Path, default=PROTOCOL)
    p.add_argument('--output', type=Path, default=ROOT / 'runs/current')
    p.add_argument('--suite', choices=['analytic', 'validation', 'test'], default='validation')
    p.add_argument('--mode', choices=['rule', 'llm', 'multi-agent'], default='rule')
    p.add_argument('--workers', type=int, default=2)
    p.add_argument('--prefix', action='store_true')
    p = sub.add_parser('worker')
    p.add_argument('job', type=Path)
    p = sub.add_parser('report')
    p.add_argument('--protocol', type=Path, default=PROTOCOL)
    p.add_argument('--output', type=Path, default=ROOT / 'runs/current')
    args = vars(parser.parse_args(argv))
    command = args.pop('command')
    if command == 'worker':
        worker(args['job'])
    elif command == 'report':
        from .experiment_report import report
        report(**args)
    else:
        globals()[command](**args)


if __name__ == '__main__':
    main()
