"""Build and verify the supported template-only work order without overstating coverage."""
import argparse
from pathlib import Path
import json
import shutil
import pdf_text_fit
import subprocess
import xml.etree.ElementTree as ET
import zipfile

from pptx_audit import audit, fingerprint, read_json, render, write_json
from pptx_build import adapt
from pptx_opc import GuardError
from preview_readback import verify as verify_png


def pipeline(a):
    case=read_json(a.case)
    plans=read_json(a.plan)
    contract=read_json(a.contract)
    cid=case.get("case_id")
    shape=case.get("output_contract")
    if not isinstance(cid,str) or not cid or not shape or contract.get("case_id")!=cid:
        raise ValueError("original case ID, contract and reviewed scope must match")
    if not a.task.read_text(encoding="utf-8-sig").strip():
        raise ValueError("original task required")
    if a.output.is_symlink() or (a.output.exists() and (not a.output.is_dir() or any(a.output.iterdir()))):
        raise ValueError("choose a new or empty output folder")
    if a.output.resolve() in {f.resolve().parent for f in (a.case,a.task,a.plan,a.contract,a.template)}:
        raise ValueError("keep supplied inputs separate from outputs")
    a.output.mkdir(parents=False,exist_ok=True)
    deck=a.output/"slides.pptx"
    adapt(a.template,plans,a.source_root,deck)
    log=[]
    issues=[]
    fit_contract=None
    fit_invalid=False
    if a.typography_contract is not None:
        try:
            if a.typography_contract.is_symlink():raise ValueError("typography contract cannot be a symlink")
            fit_contract=pdf_text_fit.short_read(a.typography_contract,1 << 20)
            if pdf_text_fit.slots(fit_contract)["case_id"]!=cid:
                raise ValueError("typography contract has wrong case_id")
        except (ValueError,TypeError,OSError) as e:
            fit_contract=None
            fit_invalid=True
            issues.append({"code":"typography_contract_invalid","decision":"manual_review","detail":str(e)})
    rd=a.output/"render"
    pdf=receipt=None
    render_report=None
    try:
        render(deck,rd,png=True)
        pdf=rd/"slides.pdf"; receipt=rd/"render_receipt.json"
    except (GuardError,ValueError,OSError,subprocess.TimeoutExpired) as exc:
        issues.append({"code":"render_unavailable","detail":str(exc)})
    try:
        checked=audit(a.template,deck,contract,a.source_root,pdf,receipt,a.output/"source-review")
    except (GuardError,ValueError,TypeError,KeyError,OSError,AttributeError,ET.ParseError,
            zipfile.BadZipFile,RuntimeError,subprocess.TimeoutExpired) as e:
        # Keep the generated editable deck, any successful export and a real
        # partial result even when an independent auditor cannot complete.
        checked={"case_id":cid,"status":"unverifiable","pages":[],
                 "issues":[{"code":"audit_unavailable","decision":"manual_review",
                            "detail":str(e)}]}

    audit_path=a.output/"slide-audit.json"
    write_json(audit_path,checked)
    issues.extend(checked["issues"])
    if pdf is not None:
        try:
            render_report=verify_png(deck,pdf,receipt,85)
            write_json(a.output/"preview-readback.json",render_report)
            issues.extend(render_report["issues"])
        except (ImportError,OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as e:
            issues.append({"code":"preview_unverified","detail":str(e)})
    if isinstance(checked.get("render"),dict) and checked["render"].get("status")=="unverifiable":
        issues.append({"code":"pdf_unverified"})
    if fit_contract is not None:
        if pdf is None:
            issues.append({"code":"typography_unverified","detail":"no actual PDF was rendered"})
        else:
            try:
                tf=pdf_text_fit.run(pdf_text_fit.short_read(pdf,96 << 20),fit_contract)
                if tf["pdf_sha256"]!=fingerprint(pdf):
                    issues.append({"code":"stale_typography_evidence"})
                write_json(a.output/"typography-readback.json",tf)
                issues.extend(tf["issues"])
                if "ink_scope" in tf or any("font_audit" in item for item in tf["checks"]):
                    issues.extend(pdf_text_fit.check_record(a.output/"typography-readback.json",tf))
                for check in tf["checks"]:
                    audit_fonts=check.get("font_audit")
                    if audit_fonts:
                        decisions=audit_fonts["decisions"]
                        faces=sorted({(v["decision"],v.get("pdf_face") or "(unknown)") for v in decisions})
                        log.append("PDF font evidence: page %s / %s / requested %s / %s / %s. See typography-readback.json." %
                                   (check["page"],check["slot"],audit_fonts["policy"]["requested_family"],
                                    audit_fonts["status"],", ".join(f"{f}: {t}" for t,f in faces) or "no observation"))
            except (OSError,ValueError,RuntimeError,AttributeError) as e:
                issues.append({"code":"typography_unverified","detail":str(e)})
        shutil.copyfile(a.typography_contract,a.output/"reviewed-typography-contract.json")
    # Avoid claiming that a deck generated from a blank/template plan preserves an arbitrary source draft.
    log.append("Filled reviewed template placeholders and retained original embedded image bytes.")
    log.append("Did not edit an arbitrary original draft, infer scientific claims, or certify visual quality outside the checks.")
    shutil.copyfile(a.plan,a.output/"applied-plan.json")
    shutil.copyfile(a.contract,a.output/"reviewed-audit-contract.json")
    files=[x.relative_to(a.output).as_posix() for x in sorted(a.output.rglob("*")) if x.is_file()]
    outcome={
        "case_id":cid,"status":("partial" if checked["status"]=="unverifiable" or pdf is None or fit_invalid else
                                 "review" if issues else "ok"),"artifacts":files,
        "sources":[{"role":role,"file":path.name,"sha256":fingerprint(path)} for role,path in
                   (("case",a.case),("task",a.task),("template",a.template),("plan",a.plan),("audit_contract",a.contract))],
        "page_evidence":checked.get("pages",[]),"uncertainty":"Local checks against a reviewed scope, not official quality or rubric scores. Manual review for fonts, overlap, storytelling, and any undeclared constraints.",
        "change_log":log,"issues":issues,
    }
    if "draft" in checked:
        draft=checked["draft"]
        outcome["draft_preservation"]={k:v for k,v in draft.items() if k!="slides"}
        if "sha256" in draft:
            outcome["sources"].append({"role":"starting_deck","file":draft["file"],"sha256":draft["sha256"]})
        log.append("Original draft check (same-order editable text, native speaker notes and embedded image bytes): "+draft["status"]+". See slide-audit.json; not a check of rich formatting or playback.")
    if isinstance(shape,dict) and shape.get("type")=="object" and isinstance(shape.get("required"),list):
        missing=[x for x in shape["required"] if x not in outcome]
        if missing:
            issues.append({"code":"unmapped_output_contract","fields":missing})
            outcome["status"]="partial"
    else:
        issues.append({"code":"unverified_output_contract_shape"})
        outcome["status"]="partial"
    write_json(a.output/"result.json",outcome)
    return outcome


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("case","task","template","plan","contract","source-root","output"):
        p.add_argument("--"+k,type=Path,required=True)
    p.add_argument("--typography-contract",type=Path)
    a=p.parse_args()
    try:
        out=pipeline(a)
        print(json.dumps({"case_id":out["case_id"],"status":out["status"],"artifacts":len(out["artifacts"]),"issues":out["issues"]},ensure_ascii=True))
        return 0 if out["status"]=="ok" else 2
    except (GuardError,ValueError,KeyError,TypeError,OSError,subprocess.TimeoutExpired) as e:
        print(json.dumps({"status":"blocked","detail":str(e)},ensure_ascii=True))
        return 2

if __name__=="__main__":raise SystemExit(main())
