import argparse
import importlib.util
import json
import os
import sys
from .errors import IR4CADError
from .io import write_json
from .schema import CADDocument


def print_json(value):
    print(json.dumps(value, indent=2, ensure_ascii=False))


def run_options(p):
    p.add_argument("--backends", nargs="+", choices=["cadquery", "freecad"], default=["cadquery"])
    p.add_argument("--mode", choices=["rule", "llm", "multi-agent"], default="rule")
    p.add_argument(
        "--prefix",
        action="store_true",
        help="debug: stop before first unsupported feature; NOT full reconstruction",
    )
    p.add_argument("--encoding", choices=["quantized", "continuous"], default="quantized")
    p.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="source normalized length to mm multiplier; not inferred original units",
    )
    p.add_argument("--freecad-cmd")
    p.add_argument("--timeout", type=float, default=120)
    p.add_argument("--mesh-samples", type=int, default=5000)
    p.add_argument("--seed", type=int, default=42)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ir4cad", description="IR4CAD: portable CAD reconstruction experiments"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="inspect runtimes without exposing API keys")
    p = sub.add_parser("fetch", help="download a small pinned WHUCAD convenience subset")
    p.add_argument("--output", default="data/whucad_samples")
    p.add_argument("--count", type=int, default=12)
    p.add_argument("--subset", choices=["manual", "augmented"], default="manual")
    p = sub.add_parser("audit", help="inspect real 33-column WHUCAD sequences")
    p.add_argument("source")
    p.add_argument("--output", default="runs/audit.json")
    p = sub.add_parser("convert", help="WHUCAD to validated portable IR")
    p.add_argument("source")
    p.add_argument("--output", required=True)
    p.add_argument("--prefix", action="store_true")
    p.add_argument("--encoding", choices=["quantized", "continuous"], default="quantized")
    p.add_argument("--scale", type=float, default=1)
    p = sub.add_parser("inverse", help="weak STEP/BREP to IR reconstruction (planar prismatic only)")
    p.add_argument("source")
    p.add_argument("--output", required=True)
    p = sub.add_parser("validate")
    p.add_argument("source")
    p = sub.add_parser("schema")
    p.add_argument("--output", default="docs/ir.schema.json")
    p = sub.add_parser("compile", help="export a runnable backend script + IR bundle")
    p.add_argument("source")
    p.add_argument("--backend", choices=["cadquery", "freecad"], required=True)
    p.add_argument("--output", required=True)
    p = sub.add_parser("codegen", help="IR to platform modeling-step programs (CadQuery/FreeCAD/COM)")
    p.add_argument("source")
    p.add_argument(
        "--platforms",
        nargs="+",
        choices=["cadquery", "freecad", "sw_api", "inventor_api"],
        default=["cadquery", "freecad"],
    )
    p.add_argument("--output", required=True)
    p = sub.add_parser("verify-codegen", help="run a generated script and compare it to the direct backend")
    p.add_argument("source")
    p.add_argument("--backend", choices=["cadquery", "freecad"], required=True)
    p.add_argument("--output", required=True)
    p = sub.add_parser("run")
    p.add_argument("source")
    p.add_argument("--output", required=True)
    p.add_argument("--reference", help="reference STL in the SAME coordinate system and units")
    run_options(p)
    p = sub.add_parser("benchmark")
    p.add_argument("source")
    p.add_argument("--output", required=True)
    p.add_argument("--limit", type=int)
    p.add_argument("--reference-dir")
    run_options(p)
    p = sub.add_parser("compare")
    p.add_argument("actual")
    p.add_argument("reference")
    p.add_argument("--samples", type=int, default=10000)
    p.add_argument("--output", default="runs/comparison.json")
    p = sub.add_parser("serve", help="read-only local results dashboard")
    p.add_argument("--runs", default="runs")
    p.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    try:
        cmd = args.command
        if cmd == "doctor":
            from .backends.runner import find_freecad

            print_json(
                {
                    "python": sys.version,
                    "executable": sys.executable,
                    "cadquery_installed": importlib.util.find_spec("cadquery") is not None,
                    "freecad_cmd": find_freecad(),
                    "llm_configured": all(
                        os.environ.get(x)
                        for x in ["IR4CAD_LLM_BASE_URL", "IR4CAD_LLM_MODEL", "IR4CAD_LLM_API_KEY"]
                    ),
                    "training_required": False,
                }
            )
        elif cmd == "fetch":
            from .dataset import download_samples

            print_json(download_samples(args.output, args.count, args.subset))
        elif cmd == "audit":
            from .dataset import audit_directory

            report = audit_directory(args.source)
            write_json(args.output, report)
            print_json(report)
        elif cmd == "convert":
            from .importers.whucad import import_whucad

            doc = import_whucad(args.source, encoding=args.encoding, scale=args.scale, prefix=args.prefix)
            doc.save(args.output)
            print_json(
                {
                    "output": args.output,
                    "partial": doc.partial,
                    "unresolved": sum(o.kind == "unresolved" for o in doc.operations),
                }
            )
        elif cmd == "inverse":
            from .importers.step_inverse import import_step_reverse

            doc = import_step_reverse(args.source)
            doc.save(args.output)
            print_json({"output": args.output, "model_id": doc.model_id, "warnings": doc.warnings})
        elif cmd == "validate":
            doc = CADDocument.load(args.source)
            print_json(
                {
                    "valid": True,
                    "model_id": doc.model_id,
                    "operations": len(doc.operations),
                    "partial": doc.partial,
                    "reconstructable": not any(o.kind == "unresolved" for o in doc.operations),
                }
            )
        elif cmd == "schema":
            write_json(args.output, CADDocument.model_json_schema())
            print(args.output)
        elif cmd == "compile":
            from .backends.runner import compile_bundle

            print(compile_bundle(CADDocument.load(args.source), args.backend, args.output))
        elif cmd == "codegen":
            from .codegen import codegen_ir, write_codegen

            doc = CADDocument.load(args.source)
            result = codegen_ir(doc, args.platforms)
            written = write_codegen(result, args.output, base=doc.model_id)
            write_json(f"{args.output}/codegen.json", result)
            print_json({"written": written, "steps": result["step_count"],
                        "platforms": sorted(result["platforms"])})
        elif cmd == "verify-codegen":
            from .codegen import verify

            doc = CADDocument.load(args.source)
            check = (
                verify.verify_cadquery(doc, args.output)
                if args.backend == "cadquery"
                else verify.verify_freecad(doc, args.output)
            )
            write_json(f"{args.output}/verify.json", check)
            print_json(check)
            return 0 if check["passes"] else 1
        elif cmd in ("run", "benchmark"):
            options = {
                k: getattr(args, k)
                for k in [
                    "backends",
                    "mode",
                    "prefix",
                    "encoding",
                    "scale",
                    "freecad_cmd",
                    "timeout",
                    "mesh_samples",
                    "seed",
                ]
            }
            if cmd == "run":
                from .pipeline import pipeline

                result = pipeline(args.source, args.output, reference=args.reference, **options)
                print_json(result)
                return 0 if result["status"] == "ok" else (2 if result["status"] == "partial" else 1)
            from .benchmark import benchmark

            if args.limit is not None and args.limit <= 0:
                raise IR4CADError("limit must be positive")
            result = benchmark(
                args.source, args.output, limit=args.limit, reference_dir=args.reference_dir, **options
            )
            print_json(result)
            return (
                0
                if result["sample_count"]
                and all(s["full_execution_success"] == s["attempted"] for s in result["statistics"].values())
                else 1
            )
        elif cmd == "compare":
            from .metrics import compare_meshes

            result = compare_meshes(args.actual, args.reference, count=args.samples)
            write_json(args.output, result)
            print_json(result)
        elif cmd == "serve":
            from .server import serve

            serve(args.runs, args.port)
        return 0
    except (IR4CADError, ValueError, OSError) as exc:
        print(f"IR4CAD: {exc}", file=sys.stderr)
        return 1