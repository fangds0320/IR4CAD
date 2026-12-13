"""Run reproducibility/mesh-noise and native FreeCAD edit supplementary checks."""
import json,os,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from ir4cad.io import read_json,write_json,sha256
from ir4cad.metrics import compare_meshes
from ir4cad.schema import CADDocument
from ir4cad.backends.runner import run_backend

root=Path(__file__).resolve().parents[1]; out=root/'runs/thesis_v1/supplementary';out.mkdir(parents=True,exist_ok=True)
summary_path=root/'runs/thesis_v1/analytic_rule/block/summary.json'; source=read_json(summary_path)
meshes=[]
for backend in ('cadquery','freecad'):
 p=Path(source['backends'][backend]['stl'])
 if p.exists(): meshes.append((backend,p))
noise=[]
for backend,p in meshes:
 for n in (1000,5000,20000):
  for seed in (42,43,44,45,46):
   noise.append({'backend':backend,'samples':n,'seed':seed,**compare_meshes(p,p,count=n,seed=seed)})
# Repeated call with the same frozen seed must be exactly reproducible.
repeat=[compare_meshes(p,p,count=5000,seed=42) for _,p in meshes]
repeatable=all(a==b for a,b in zip(repeat,[compare_meshes(p,p,count=5000,seed=42) for _,p in meshes]))
# A controlled 1%-length perturbation measures sensitivity and is clearly not a thesis model result.
sensitivity=[]
try:
 import cadquery as cq
 source_shape=cq.importers.importStep(source['backends']['cadquery']['step']).val()
 box=source_shape.BoundingBox()
 # Export an independently scaled comparison, retaining origin and orientation.
 perturbed=source_shape.scale(1.01)
 perturbed_path=out/'block_control_scale_plus_1pct.stl'
 perturbed.exportStl(str(perturbed_path),tolerance=0.001,angularTolerance=0.05)
 for n in (5000,20000):
  sensitivity.append({'samples':n,'seed':42,**compare_meshes(source['backends']['cadquery']['stl'],perturbed_path,count=n,seed=42)})
except Exception as e:
 sensitivity.append({'error':type(e).__name__+': '+str(e)})
# Recompute a FreeCAD-native feature after changing its extrusion length.
freecad=source['backends']['freecad'].get('native')
# Create an isolated, fresh native file; never mutate the original experiment artifact.
base_native=out/'native_edit_base'
base_result=run_backend(CADDocument.load(root/'examples/block.ir.json'),'freecad',base_native)
freecad=base_result.get('native')
edit={"available":False}
if freecad and Path(freecad).is_file():
 exe=Path(read_json(root/'runs/thesis_v1/environment.json')['freecad_cmd']); py=exe.with_name('python.exe')
 if py.is_file():
  script=out/'edit_native.py'; result=out/'native_edit.json'
  script.write_text("""import FreeCAD as App,json,os\nd=App.openDocument(os.environ['IR4CAD_NATIVE'])\no=d.getObject('base_tool')\nbefore=o.Shape.Volume\no.LengthFwd=21.0\nd.recompute()\nafter=o.Shape.Volume\nd.save()\nwith open(os.environ['IR4CAD_NATIVE_RESULT'],'w') as f:json.dump({'before':before,'after':after,'valid':o.Shape.isValid(),'solids':len(o.Shape.Solids),'feature_type':o.TypeId,'new_length':float(o.LengthFwd.Value)},f)\nApp.closeDocument(d.Name)\n""",encoding='utf-8')
  env=os.environ.copy();env.update(IR4CAD_NATIVE=freecad,IR4CAD_NATIVE_RESULT=str(result),PYTHONPATH=str(exe.parent.parent/'lib'))
  env.pop('PYTHONHOME',None);env.pop('QT_PLUGIN_PATH',None);env.pop('QT_QPA_PLATFORM_PLUGIN_PATH',None)
  proc=subprocess.run([str(py),str(script)],env=env,capture_output=True,timeout=60)
  if proc.returncode==0 and result.exists():
   edit={'available':True,'passed':True,**read_json(result),'stdout':proc.stdout.decode(errors='replace')[-1000:]}
  else:edit={'available':True,'passed':False,'returncode':proc.returncode,'stderr':proc.stderr.decode(errors='replace')[-2000:]}
write_json(out/'metric_stability.json',{'mesh_self_distance':noise,'same_seed_bitwise_repeatable':repeatable,
 'controlled_1pct_scale_sensitivity':sensitivity,'freecad_native_edit':edit,
 'warning':'STL self-distance is an empirical sampling/tessellation noise floor, not CAD truth; perturbation is a diagnostic, not a WHUCAD experiment.'})
print(json.dumps({'samples':len(noise),'repeatable':repeatable,'sensitivity':sensitivity,'native_edit':edit},indent=2))
