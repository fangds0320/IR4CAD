import os
from pathlib import Path
import shutil
import subprocess
import time
from ..errors import BackendUnavailable, IR4CADError, UnsupportedFeature
from ..io import read_json, write_json


def find_freecad(explicit=None):
    candidates = [
        explicit,
        os.environ.get("IR4CAD_FREECAD_CMD"),
        shutil.which("FreeCADCmd"),
        shutil.which("freecadcmd"),
        shutil.which("FreeCADCmd.exe"),
    ]
    root = Path(__file__).resolve().parents[3]
    for base in [root / ".tools", Path("C:/Program Files"), Path("D:/Program Files")]:
        if base.exists():
            candidates.extend(str(p) for p in base.glob("*FreeCAD*/bin/FreeCADCmd.exe"))
            candidates.extend(str(p) for p in base.glob("*FreeCAD*/bin/freecadcmd.exe"))
    for path in candidates:
        if path and Path(path).is_file():
            return str(Path(path).resolve())
    return None


def run_backend(doc, backend, output, *, freecad_cmd=None, timeout=120):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    doc.save(output / "model.ir.json")
    start = time.perf_counter()
    result_path = output / "backend_result.json"
    # Remove stale success marker before a new attempt.
    if result_path.exists():
        result_path.unlink()
    try:
        unresolved = [o for o in doc.operations if o.kind == "unresolved"]
        if unresolved:
            raise UnsupportedFeature(f"{unresolved[0].source_command}: {unresolved[0].reason}")
        if backend == "cadquery":
            from .cadquery_backend import reconstruct

            result = reconstruct(doc, output)
        elif backend == "freecad":
            exe = find_freecad(freecad_cmd)
            if not exe:
                raise BackendUnavailable("FreeCADCmd unavailable; set IR4CAD_FREECAD_CMD or --freecad-cmd")
            env = os.environ.copy()
            env.update(IR4CAD_INPUT=str(output / "model.ir.json"), IR4CAD_OUTPUT=str(output))
            # Do not inherit Conda Qt/Python paths into FreeCAD's bundled runtime.
            for key in ["PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"]:
                env.pop(key, None)
            startup = None
            if os.name == "nt":
                startup = subprocess.STARTUPINFO()
                startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            runtime_exe = (
                str(Path(exe).with_name("python.exe")) if Path(exe).with_name("python.exe").is_file() else exe
            )
            if runtime_exe != exe:
                env["PYTHONPATH"] = str(Path(exe).parent.parent / "lib")
            proc = subprocess.run(
                [runtime_exe, str(Path(__file__).with_name("freecad_runtime.py"))],
                env=env,
                capture_output=True,
                timeout=timeout,
                startupinfo=startup,
            )
            (output / "stdout.log").write_bytes(proc.stdout)
            (output / "stderr.log").write_bytes(proc.stderr)
            if not result_path.exists():
                raise IR4CADError(f"FreeCAD exited {proc.returncode} without a result; see stdout/stderr.log")
            result = read_json(result_path)
            if proc.returncode != 0 or result.get("status") == "failed":
                raise IR4CADError(result.get("error", f"FreeCAD exit {proc.returncode}"))
        else:
            raise IR4CADError(f"unknown backend {backend}")
    except Exception as exc:
        result = {
            "backend": backend,
            "status": "unavailable" if isinstance(exc, BackendUnavailable) else "failed",
            "error": str(exc),
            "error_type": type(exc).__name__,
            "seconds": time.perf_counter() - start,
            "partial": doc.partial,
        }
    write_json(result_path, result)
    return result


def compile_bundle(doc, backend, output):
    """Produce a reviewable, runnable bundle. No generated LLM code is executed."""
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    doc.save(output / "model.ir.json")
    if backend == "freecad":
        runtime = Path(__file__).with_name("freecad_runtime.py").read_text(encoding="utf-8")
        header = (
            "import os\nfrom pathlib import Path\n"
            'os.environ["IR4CAD_INPUT"] = str(Path(__file__).with_name("model.ir.json"))\n'
            'os.environ["IR4CAD_OUTPUT"] = str(Path(__file__).parent / "output")\n'
        )
        (output / "build.py").write_text(header + runtime, encoding="utf-8")
    else:
        (output / "build.py").write_text(
            "from pathlib import Path\nfrom ir4cad.schema import CADDocument\n"
            "from ir4cad.backends.runner import run_backend\n"
            "p=Path(__file__).parent\n"
            'result=run_backend(CADDocument.load(p/"model.ir.json"), "cadquery", p/"output")\n'
            'print(result)\nraise SystemExit(0 if result["status"] in ("ok","partial") else 1)\n',
            encoding="utf-8",
        )
    return str(output / "build.py")
