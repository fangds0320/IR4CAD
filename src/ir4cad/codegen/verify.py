"""Execute generated programs, retain artifacts, and compare to the direct backend."""
from pathlib import Path
import os
import subprocess
import sys
import time

from ..backends.runner import find_freecad, run_backend
from ..errors import BackendUnavailable, IR4CADError
from ..io import read_json, write_json
from ..metrics import compare_step_files, geometry_passes


CADQUERY_RUNNER = r'''import importlib.util
import json
from pathlib import Path
import cadquery as cq
spec = importlib.util.spec_from_file_location("generated_model", {script!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
solids = module.build()
shape = solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)
if not shape.isValid() or not shape.Solids():
    raise RuntimeError("generated model is invalid or empty")
bb = shape.BoundingBox()
stats = {{"valid": bool(shape.isValid()), "solid_count": len(shape.Solids()),
         "volume": float(shape.Volume()), "area": float(shape.Area()),
         "bbox_min": [bb.xmin, bb.ymin, bb.zmin], "bbox_max": [bb.xmax, bb.ymax, bb.zmax],
         "center_of_mass": list(shape.Center().toTuple()),
         "face_count": len(shape.Faces()), "edge_count": len(shape.Edges()), "units": "mm"}}
out = Path({output!r})
cq.exporters.export(shape, str(out / "model.step"))
cq.exporters.export(shape, str(out / "model.stl"), tolerance=0.001, angularTolerance=0.05)
(out / "geometry.json").write_text(json.dumps(stats), encoding="utf8")
'''

FREECAD_RUNNER = r'''import json
from pathlib import Path
import FreeCAD as App
import Part
import MeshPart
namespace = {{"__file__": {script!r}, "__name__": "__main__"}}
try:
    exec(compile(Path({script!r}).read_text(encoding="utf8"), {script!r}, "exec"), namespace)
    objects = namespace["objects"]
    selected = [objects[o] for o in namespace["OUTPUTS"]]
    shape = selected[0].Shape if len(selected) == 1 else Part.makeCompound([o.Shape for o in selected])
    if shape.isNull() or not shape.isValid() or not shape.Solids:
        raise RuntimeError("generated model is invalid or empty")
    bb = shape.BoundBox
    stats = {{"valid": bool(shape.isValid()), "solid_count": len(shape.Solids),
             "volume": float(shape.Volume), "area": float(shape.Area),
             "bbox_min": [bb.XMin, bb.YMin, bb.ZMin], "bbox_max": [bb.XMax, bb.YMax, bb.ZMax],
             "center_of_mass": list(shape.CenterOfGravity),
             "face_count": len(shape.Faces), "edge_count": len(shape.Edges), "units": "mm"}}
    out = Path({output!r})
    Part.export(selected, str(out / "model.step"))
    mesh = MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.001, AngularDeflection=0.05, Relative=False)
    mesh.write(str(out / "model.stl"))
    namespace["DOC"].saveAs(str(out / "model.FCStd"))
    (out / "geometry.json").write_text(json.dumps(stats), encoding="utf8")
finally:
    for name in list(App.listDocuments()):
        App.closeDocument(name)
'''


def _execute_script(script, backend, output, *, freecad_cmd=None, timeout=120):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    # Fixed artifact names only: a failed rerun must not leave a previous success.
    for name in ("geometry.json", "model.step", "model.stl", "model.FCStd"):
        (output / name).unlink(missing_ok=True)
    env = os.environ.copy()
    exe = sys.executable
    template = CADQUERY_RUNNER
    if backend == "freecad":
        found = find_freecad(freecad_cmd)
        if not found:
            raise BackendUnavailable("FreeCADCmd unavailable; set IR4CAD_FREECAD_CMD")
        exe_path = Path(found)
        bundled = exe_path.with_name("python.exe")
        exe = str(bundled if bundled.is_file() else exe_path)
        for key in ("PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
            env.pop(key, None)
        if bundled.is_file():
            env["PYTHONPATH"] = str(exe_path.parent.parent / "lib")
        template = FREECAD_RUNNER
    if backend == "freecad":
        # FreeCAD startup can reset __main__ globals; keep runner state local.
        template = "def main():\n" + "\n".join("    " + line for line in template.splitlines()) + "\nmain()\n"
    runner = output / "run_generated.py"
    runner.write_text(template.format(script=str(Path(script).resolve()), output=str(output)), encoding="utf8")
    startup = None
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    try:
        proc = subprocess.run([exe, str(runner)], env=env, capture_output=True,
                              timeout=timeout, startupinfo=startup)
    except subprocess.TimeoutExpired as exc:
        (output / "stdout.log").write_bytes(exc.stdout or b"")
        (output / "stderr.log").write_bytes(exc.stderr or b"")
        raise IR4CADError(f"generated {backend} program timed out after {timeout}s") from exc
    (output / "stdout.log").write_bytes(proc.stdout)
    (output / "stderr.log").write_bytes(proc.stderr)
    if proc.returncode != 0 or not (output / "geometry.json").exists():
        raise IR4CADError(f"generated {backend} script failed: {proc.stderr.decode(errors='replace')[-2000:]}")
    return read_json(output / "geometry.json")


def run_generated(doc, backend, steps, output, *, freecad_cmd=None, timeout=120):
    from .neutral import codegen_ir
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    doc.save(output / "model.ir.json")
    (output / "backend_result.json").unlink(missing_ok=True)
    for name in ("geometry.json", "model.step", "model.stl", "model.FCStd"):
        (output / name).unlink(missing_ok=True)
    try:
        block = codegen_ir(doc, [backend], steps=steps)["platforms"][backend]
        script = output / ("model.cq.py" if backend == "cadquery" else "model.FCMacro")
        script.write_text(block["code"], encoding="utf8")
        write_json(output / "executed_steps.json", [s.to_dict() for s in steps])
        geometry = _execute_script(script, backend, output, freecad_cmd=freecad_cmd, timeout=timeout)
        result = {"backend": backend, "status": "partial" if doc.partial else "ok",
                  "geometry": geometry, "step": str(output / "model.step"),
                  "stl": str(output / "model.stl"), "script": str(script),
                  "executed_steps": str(output / "executed_steps.json"),
                  "editable_native_history": backend == "freecad"}
        if backend == "freecad":
            result["native"] = str(output / "model.FCStd")
    except Exception as exc:
        result = {"backend": backend, "status": "unavailable" if isinstance(exc, BackendUnavailable) else "failed",
                  "error": str(exc), "error_type": type(exc).__name__}
    result.update(seconds=time.perf_counter() - start, partial=doc.partial, execution="generated_script")
    write_json(output / "backend_result.json", result)
    return result


def _verify(doc, backend, output):
    from .neutral import build_steps
    output = Path(output).resolve()
    direct = run_backend(doc, backend, output / "direct")
    generated = run_generated(doc, backend, build_steps(doc), output / "generated")
    if direct["status"] != "ok" or generated["status"] != "ok":
        check = {"passes": False, "status": "failed", "direct": direct, "generated_result": generated}
    else:
        comparison = compare_step_files(generated["step"], direct["step"])
        passes = geometry_passes(comparison)
        check = {"passes": passes, "status": "ok" if passes else "mismatch", "generated": comparison,
                 "script": generated["script"], "tolerance": 1e-6,
                 "direct_volume": direct["geometry"]["volume"], "generated_volume": generated["geometry"]["volume"]}
    write_json(output / "verify.json", check)
    return check


def verify_cadquery(doc, output):
    return _verify(doc, "cadquery", output)


def verify_freecad(doc, output):
    return _verify(doc, "freecad", output)
