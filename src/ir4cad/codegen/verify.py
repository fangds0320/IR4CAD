"""Run a generated platform script and compare it with the direct backend.

This is the offline "code generator is correct" check: the same IR is rebuilt
two ways (direct backend call vs generated script) and their geometry compared.
"""

from pathlib import Path

from ..backends.runner import find_freecad, run_backend
from ..errors import IR4CADError, UnsupportedFeature
from ..io import read_json
from ..metrics import compare_properties


def verify_cadquery(doc, output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    from .cadquery import compile_cadquery
    from .neutral import build_steps

    block = compile_cadquery(doc, build_steps(doc))
    script = output / "model.cq.py"
    script.write_text(block["code"], encoding="utf-8")
    direct = run_backend(doc, "cadquery", output / "direct")
    generated = _run_cadquery_script(script, output / "generated")
    return _verdict(direct, generated, script)


RUNNER = '''
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import importlib.util

spec = importlib.util.spec_from_file_location("generated", r"{script}")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
solids = module.build()
shape = solids[0] if len(solids) == 1 else None
if shape is None:
    import cadquery as cq
    shape = cq.Compound.makeCompound(solids)
bb = shape.BoundingBox()
stats = {{
    "valid": bool(shape.isValid()),
    "solid_count": len(shape.Solids()),
    "volume": float(shape.Volume()),
    "area": float(shape.Area()),
    "bbox_min": [bb.xmin, bb.ymin, bb.zmin],
    "bbox_max": [bb.xmax, bb.ymax, bb.zmax],
    "center_of_mass": list(shape.Center().toTuple()),
    "face_count": len(shape.Faces()),
    "edge_count": len(shape.Edges()),
    "units": "mm",
}}
Path(r"{out}").write_text(json.dumps(stats), encoding="utf-8")
'''


def _run_cadquery_script(script, output):
    import subprocess
    import sys

    output.mkdir(parents=True, exist_ok=True)
    geometry = output / "geometry.json"
    runner = output / "run_generated.py"
    runner.write_text(RUNNER.format(script=str(script), out=str(geometry)), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(runner)], capture_output=True, timeout=180)
    (output / "stdout.log").write_bytes(proc.stdout)
    (output / "stderr.log").write_bytes(proc.stderr)
    if proc.returncode != 0 or not geometry.exists():
        raise IR4CADError(f"generated CadQuery script failed: {proc.stderr.decode(errors='replace')[-2000:]}")
    return read_json(geometry)


def verify_freecad(doc, output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    from .freecad import compile_freecad
    from .neutral import build_steps

    block = compile_freecad(doc, build_steps(doc))
    script = output / "model.FCMacro"
    script.write_text(block["code"], encoding="utf-8")
    direct = run_backend(doc, "freecad", output / "direct")
    generated = _run_freecad_macro(script, output / "generated")
    return _verdict(direct, generated, script)


MACRO_RUNNER = '''
import json
from pathlib import Path

output = r"{out}"
namespace = {{"__file__": r"{script}", "__name__": "__main__"}}
code = Path(r"{script}").read_text(encoding="utf-8")
exec(compile(code, r"{script}", "exec"), namespace)
objects = namespace["objects"]
DOC = namespace["DOC"]
selected = [objects[o] for o in namespace["OUTPUTS"]]
shape = selected[0].Shape if len(selected) == 1 else None
if shape is None:
    import Part
    shape = Part.makeCompound([o.Shape for o in selected])
bb = shape.BoundBox
stats = {{
    "valid": shape.isValid(),
    "solid_count": len(shape.Solids),
    "volume": shape.Volume,
    "area": shape.Area,
    "bbox_min": [bb.XMin, bb.YMin, bb.ZMin],
    "bbox_max": [bb.XMax, bb.YMax, bb.ZMax],
    "center_of_mass": list(shape.CenterOfGravity),
    "face_count": len(shape.Faces),
    "edge_count": len(shape.Edges),
    "units": "mm",
}}
Path(output).write_text(json.dumps(stats), encoding="utf-8")
'''


def _run_freecad_macro(script, output):
    import os
    import subprocess

    exe = find_freecad()
    if not exe:
        raise UnsupportedFeature("FreeCADCmd unavailable; cannot execute a generated macro")
    output.mkdir(parents=True, exist_ok=True)
    geometry = output / "geometry.json"
    runner = output / "run_generated.py"
    runner.write_text(MACRO_RUNNER.format(script=str(script), out=str(geometry)), encoding="utf-8")
    env = os.environ.copy()
    for key in ["PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"]:
        env.pop(key, None)
    exe_path = Path(exe)
    runtime = exe_path.with_name("python.exe")
    if not runtime.is_file():
        runtime = exe_path
    if runtime != exe_path:
        env["PYTHONPATH"] = str(exe_path.parent.parent / "lib")
    proc = subprocess.run([str(runtime), str(runner)], env=env, capture_output=True, timeout=180)
    (output / "stdout.log").write_bytes(proc.stdout)
    (output / "stderr.log").write_bytes(proc.stderr)
    if proc.returncode != 0 or not geometry.exists():
        raise IR4CADError(f"generated FreeCAD macro failed: {proc.stderr.decode(errors='replace')[-2000:]}")
    return read_json(geometry)


def _verdict(direct, generated, script):
    if "geometry" not in direct:
        raise IR4CADError(f"direct backend failed: {direct.get('error')}")
    comparison = compare_properties(generated, direct["geometry"])
    return {
        "script": str(script),
        "generated": {k: comparison[k] for k in ("volume_relative_error", "area_relative_error",
                                                 "bbox_relative_error", "solid_count_match")},
        "tolerance": 1e-6,
        "passes": (
            comparison["volume_relative_error"] <= 1e-6
            and comparison["area_relative_error"] <= 1e-6
            and comparison["bbox_relative_error"] <= 1e-6
            and comparison["solid_count_match"]
        ),
        "direct_volume": direct["geometry"]["volume"],
        "generated_volume": generated["volume"],
        "status": "ok" if comparison["solid_count_match"] else "mismatch",
    }