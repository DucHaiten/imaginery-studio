from pathlib import Path
import argparse, hashlib, json, sys

VALID_STATUS = {"CHUA_THUC_HIEN", "DANG_THUC_HIEN", "CHUA_DAT", "DAT"}
def digest(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def validate(root, state):
    root=Path(root).resolve(); errors=[]
    canonical=json.loads((root/"baseline/workflow.json").read_text())
    order=[s for g in canonical["groups"] for s in g["steps"]]
    actual=state.get("steps",{}); expected={s["id"] for s in order}
    if set(actual)!=expected:errors.append("ledger must preserve all 107 exact step IDs")
    if state.get("workflow_sha256")!=digest(root/"baseline/workflow.json"):errors.append("frozen workflow hash changed")
    for source in order:
        sid=source["id"]; record=actual.get(sid,{})
        if record.get("status") not in VALID_STATUS:errors.append(sid+": invalid status")
        if record.get("depends_on")!=source["depends_on"]:errors.append(sid+": dependencies were changed")
        if record.get("status") in {"DANG_THUC_HIEN", "CHUA_DAT", "DAT"} or record.get("started_at"):
            if any(actual.get(dep,{}).get("status")!="DAT" for dep in source["depends_on"]):errors.append(sid+": prerequisite not passed before step started")
        if record.get("status")!="DAT":continue
        checks=record.get("checks",[])
        if not checks or not all(x.get("passed") is True for x in checks):errors.append(sid+": missing or failed check verdict")
        if record.get("unresolved_defects"):errors.append(sid+": unresolved defects")
        if not record.get("started_at") or not record.get("finished_at"):errors.append(sid+": execution timestamps missing")
        if record.get("result",{}).get("verdict")!="DAT":errors.append(sid+": missing result verdict")
        evidence=record.get("evidence",[])
        if not evidence:errors.append(sid+": no evidence")
        for item in evidence:
            rel=item.get("path",""); p=(root/rel).resolve()
            if not rel or not p.is_relative_to(root):errors.append(sid+": evidence path escapes project");continue
            if not p.is_file():errors.append(sid+": missing evidence "+rel);continue
            if digest(p)!=item.get("sha256"):errors.append(sid+": evidence hash changed "+rel)
    calculated={g["gate_id"]:("DAT" if all(actual.get(s["id"],{}).get("status")=="DAT" for s in g["steps"]) else "CHUA_THUC_HIEN") for g in canonical["groups"]}
    for key,val in state.get("gates",{}).items():
        if val=="DAT" and calculated.get(key)!="DAT":errors.append(key+": gate marked passed with incomplete steps")
    return {"valid":not errors,"errors":errors,"calculated_gates":calculated,"passed_steps":sum(x.get("status")=="DAT" for x in actual.values()),"total_steps":len(order),"next_step":next((s["id"] for s in order if actual.get(s["id"],{}).get("status")!="DAT"),None),"scope":"structural evidence validation; not a substitute for renderer, GPU or human quality tests"}

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument("--state",type=Path);a=p.parse_args()
    s=a.state or a.root/"ledger/workflow-state.json"; report=validate(a.root,json.loads(s.read_text()));print(json.dumps(report,ensure_ascii=False,indent=2));return 0 if report["valid"] else 1
if __name__=="__main__":sys.exit(main())
