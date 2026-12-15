"""Independent diagnostics; never edit a model from the frozen main experiment."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess

from ir4cad.backends.runner import find_freecad, run_backend
from ir4cad.io import read_json, write_json
from ir4cad.metrics import compare_meshes
from ir4cad.schema import CADDocument

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "runs/current/supplementary")
    out = parser.parse_args().output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    doc = CADDocument.load(ROOT / "examples/block.ir.json")
    result = run_backend(doc, "cadquery", out / "mesh_reference")
    if result["status"] != "ok":
        raise RuntimeError(result)
    mesh = result["stl"]
    distances = [compare_meshes(mesh, mesh, count=5000, seed=s) for s in (42, 43, 44)]
    repeatable = distances[0] == compare_meshes(mesh, mesh, count=5000, seed=42)
    native = {"available": False, "passed": False}
    exe = find_freecad()
    if exe:
        # This is a freshly created dedicated diagnostic model, never a main-run artifact.
        fresh = run_backend(doc, "freecad", out / "native_reference")
        if fresh["status"] == "ok":
            script = out / "edit_native.py"
            target = out / "native_edit.json"
            target.unlink(missing_ok=True)
            script.write_text(EDIT_SCRIPT, encoding="utf8")
            runtime = Path(exe).with_name("python.exe")
            env = os.environ.copy()
            for key in ("PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
                env.pop(key, None)
            if runtime.is_file():
                env["PYTHONPATH"] = str(Path(exe).parent.parent / "lib")
            else:
                runtime = Path(exe)
            env.update(NATIVE_INPUT=fresh["native"], NATIVE_OUTPUT=str(out / "edited.FCStd"),
                       EDIT_RESULT=str(target))
            proc = subprocess.run([str(runtime), str(script)], env=env, capture_output=True, timeout=60)
            (out / "edit.stdout.log").write_bytes(proc.stdout)
            (out / "edit.stderr.log").write_bytes(proc.stderr)
            native = {"available": True, "passed": False, "returncode": proc.returncode}
            if proc.returncode == 0 and target.exists():
                values = read_json(target)
                native.update(values)
                native["passed"] = (values["valid"] and values["solid_count"] == 1
                                    and math.isclose(values["before"], 80000, rel_tol=1e-8)
                                    and math.isclose(values["after"], 84000, rel_tol=1e-8)
                                    and values["length"] == 21)
    report = {"same_seed_repeatable": repeatable, "self_mesh_distances": distances,
              "native_edit": native, "scope": "Independent diagnostics; not WHUCAD accuracy or LLM results."}
    write_json(out / "report.json", report)
    print(json.dumps(report, indent=2))
    if not repeatable or (native["available"] and not native["passed"]):
        raise SystemExit(1)


EDIT_SCRIPT = """def main():
    import FreeCAD as App
    import os
    import json
    from pathlib import Path
    d = App.openDocument(os.environ['NATIVE_INPUT'])
    try:
        feature = d.getObject('base_tool')
        before = feature.Shape.Volume
        feature.LengthFwd = 21
        d.recompute()
        result = {'before': before, 'after': feature.Shape.Volume, 'length': feature.LengthFwd.Value,
                  'valid': feature.Shape.isValid(), 'solid_count': len(feature.Shape.Solids)}
        d.saveAs(os.environ['NATIVE_OUTPUT'])
        Path(os.environ['EDIT_RESULT']).write_text(json.dumps(result), encoding='utf8')
    finally:
        App.closeDocument(d.Name)
main()
"""

if __name__ == "__main__":
    main()
