"""Run independent TGn-B cohorts with mandatory audit/report barriers."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
import time
import traceback
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/"scripts"))
from scripts.prepare_tgnb_receiver_training import atomic,load,sha,stamp
from scripts.prepare_tgnb_mcs3_dense_system_campaign import validate_recipe,dependency_halt
from scripts.run_tgnb_receiver_training import runner_lock,process_identity
from scripts import run_system_error_rate as legacy
from scripts.newmodel_guard_evidence import bind_guard_evidence,verify_guard_evidence


def _launch_gate(parent):
    from scripts.validate_tgnb_mcs3_dense_system_launch import validate_launch
    result=validate_launch(parent)
    if result.get("passed") is not True:raise ValueError("Launch acceptance did not pass")
    return result


def _analyze(output,manifest):
    from paper_experiments.system_error_metrics import analyze_case
    return analyze_case(output,manifest,bootstrap_replicates=0)


def _verify_stage(stage):
    from scripts.verify_tgnb_mcs3_dense_system_campaign import verify_stage
    result=verify_stage(stage,allow_partial=False)
    if result.get("passed") is not True or result.get("complete") is not True:
        raise ValueError("Cohort verification is not complete and passing")
    return result


def _build_report(parent,out,through):
    from scripts.build_tgnb_mcs3_dense_system_report import build_report
    return build_report(parent,out,through_stage=through,bootstrap_replicates=2000,seed=20261012)


def _verify_public_report(directory):
    from scripts.build_tgnb_mcs3_dense_system_report import verify_public_report
    return verify_public_report(directory)


def _verify_report(parent,directory,through):
    checked=_verify_public_report(directory)
    manifest=load(Path(directory)/"report_manifest.json")
    if (checked.get("passed") is not True or manifest.get("through_stage")!=through or
        manifest.get("packets_per_point")!=100*through or manifest.get("status")!="complete"):
        raise ValueError("Cumulative report identity/status differs")
    private=Path(directory).parent/(Path(directory).name+"_audit.json")
    if sha(private)!=manifest.get("strict_audit_sha256"):
        raise ValueError("Cumulative report private audit changed")
    audit=load(private)
    if (audit.get("passed") is not True or audit.get("complete") is not True or
        audit.get("through_stage")!=through or audit.get("packets_per_point")!=100*through or
        audit.get("parent_config_sha256")!=sha(Path(parent)/"config.json")):
        raise ValueError("Cumulative report is not bound to this parent recipe")
    return manifest


def method_config(cfg,method):
    """The frozen legacy verifier receives this method's own weight binding."""
    return dict(cfg,**cfg["method_bindings"][method])


def verify_raw(raw,raw_path,case,cfg,method):
    worker=Path(cfg["backend_paths"][method])
    legacy._verify_raw_case(raw,raw_path,case,cfg["methods"][method],method_config(cfg,method),worker)
    verify_guard_evidence(raw,cfg,worker)
    expected=cfg["method_bindings"][method]
    if raw.get("weights",{}).get("source_sha256")!=expected["weights_sha256"]:
        raise ValueError("Method-specific backend header differs")


def recover_uncommitted_guard_binding(raw,case,cfg,method,result_path):
    """Repair only a completed raw attempt interrupted before passive binding.

    The original case.json is retained byte-for-byte before adding evidence.
    A committed job or an existing guard binding is never rewritten.
    """
    if Path(result_path).exists():raise ValueError("Committed jobs cannot acquire a new raw binding")
    if raw.get("guard_runtime") is not None:return raw
    worker=Path(cfg["backend_paths"][method]);raw_path=Path(raw["output_dir"])/"case.json"
    legacy._verify_raw_case(raw,raw_path,case,cfg["methods"][method],method_config(cfg,method),worker)
    original=raw_path.read_bytes()
    if load(raw_path)!=raw:raise ValueError("Recovered raw record changed during inspection")
    backup=raw_path.with_name("case_before_guard_binding_"+uuid.uuid4().hex+".json")
    with backup.open("xb") as stream:stream.write(original)
    if sha(backup)!=sha(raw_path):raise ValueError("Raw binding recovery backup differs")
    raw=dict(raw,guard_binding_recovery=dict(original_manifest=str(backup),original_sha256=sha(backup),
        recovered_utc=stamp(),scope="Passive existing-log binding only; no receiver output was changed"))
    return bind_guard_evidence(raw,worker)


def _halt(parent):
    if (parent/"CANCEL_REQUESTED").exists() or (parent/"CANCELLED_BY_USER.json").exists():return "cancelled"
    if (parent/"PAUSE_REQUESTED").exists():return "paused"
    return dependency_halt(load(parent/"config.json"))


def _completed_result(result,case,cfg,method):
    expected=dict(status="completed",method=method,mode=cfg["methods"][method],case_id=case["case_id"],
        snr_db=case["snr_db"],scenario=case["scenario"],mcs=case["mcs"],packet_count=case["packet_count"],
        packet_manifest=case["manifest"],packet_manifest_sha256=case["manifest_sha256"])
    if any(result.get(k)!=v for k,v in expected.items()):raise ValueError("Recovered job identity differs")
    raw_path=Path(result["raw_case_json"])
    if sha(raw_path)!=result["raw_case_sha256"]:raise ValueError("Recovered raw manifest changed")
    raw=load(raw_path)
    verify_raw(raw,raw_path,case,cfg,method)
    if _analyze(raw["output_dir"],load(case["manifest"]))!=result["metrics"]:
        raise ValueError("Recovered metrics differ from the bound observations")
    return result


def run_stage(parent,stage,*,case_timeout=7200,on_progress=None):
    """Each method has its own backend; only committed full batches are reused."""
    parent,stage=Path(parent),Path(stage)
    cfg=load(stage/"config.json");cases=load(stage/"cases.json")
    reports=stage/"job_results";reports.mkdir(exist_ok=True)
    expected={f"{m}__{c['case_id']}" for m in cfg["methods"] for c in cases}
    if {p.stem for p in reports.glob("*.json")}-expected:raise ValueError("Unexpected cohort job result")
    done={};active={};failures=[];mutex=threading.RLock();abort=threading.Event();began=time.monotonic()
    previous=load(stage/"campaign_progress.json")
    previous_elapsed=float(previous.get("elapsed_seconds",0))
    for case in cases:
        if sha(case["stimulus"])!=case["stimulus_sha256"] or sha(case["manifest"])!=case["manifest_sha256"]:
            raise ValueError("Stimulus/packet manifest changed")
        for method in cfg["methods"]:
            job=f"{method}__{case['case_id']}";path=reports/(job+".json")
            if path.exists():done[job]=_completed_result(load(path),case,cfg,method)

    def update(status="running"):
        counts={m:sum(r["method"]==m for r in done.values()) for m in cfg["methods"]}
        costs={m:sum(r.get("wall_seconds",0) for r in done.values() if r["method"]==m) for m in cfg["methods"]}
        eta=max((costs[m]/counts[m]*(len(cases)-counts[m]) for m in counts if counts[m]),default=None)
        progress=dict(status=status,stage_index=cfg["stage_index"],updated_utc=stamp(),pid=__import__("os").getpid(),
            completed_jobs=len(done),total_jobs=len(expected),completed_packet_trials=sum(r["packet_count"] for r in done.values()),
            total_packet_trials=len(expected)*10,method_completed_jobs=counts,active=dict(active),failures=list(failures),
            estimated_remaining_seconds=eta,elapsed_seconds=previous_elapsed+time.monotonic()-began)
        atomic(stage/"campaign_progress.json",progress)
        if on_progress:on_progress(progress)

    def worker(method,mode):
        backend=Path(cfg["backend_paths"][method])
        try:
            if _halt(parent) or abort.is_set():return
            manifest=load(backend/"backend.json")
            if manifest.get("estimator","cpp")!=cfg["method_bindings"][method]["estimator"]:
                raise ValueError("Method backend estimator differs")
            with mutex:active[method]="compile verification";update()
            legacy.backend.compile_backend(backend)
            for case in cases:
                job=f"{method}__{case['case_id']}"
                if job in done:continue
                if _halt(parent) or abort.is_set():break
                if sha(case["stimulus"])!=case["stimulus_sha256"] or sha(case["manifest"])!=case["manifest_sha256"]:
                    raise ValueError("Trial input changed")
                with mutex:active[method]=case["case_id"];update()
                attempts=sorted(p for p in (backend/"cases").glob(case["case_id"]+"__a*") if p.is_dir())
                complete=[load(p/"case.json") for p in attempts if (p/"case.json").is_file() and load(p/"case.json").get("status")=="completed"]
                if complete:
                    raw=complete[-1]
                    raw=recover_uncommitted_guard_binding(raw,case,cfg,method,reports/(job+".json"))
                else:
                    number=max((int(p.name.rsplit("__a",1)[1]) for p in attempts),default=0)+1
                    raw=legacy.backend.run_case(backend,stimulus=case["stimulus"],case_name=case["case_id"]+f"__a{number:02d}",
                        mode=mode,timeout_seconds=case_timeout,packet_stride_samples=case["stride_samples"])
                    raw=bind_guard_evidence(raw,backend)
                raw_path=Path(raw["output_dir"])/"case.json"
                verify_raw(raw,raw_path,case,cfg,method)
                metrics=_analyze(raw["output_dir"],load(case["manifest"]))
                result=dict(status="completed",method=method,mode=mode,case_id=case["case_id"],snr_db=case["snr_db"],
                    scenario=case["scenario"],mcs=case["mcs"],packet_count=case["packet_count"],
                    raw_case_json=str(raw_path),raw_case_sha256=sha(raw_path),packet_manifest=case["manifest"],
                    packet_manifest_sha256=case["manifest_sha256"],wall_seconds=raw["wall_seconds"],metrics=metrics)
                with mutex:
                    atomic(reports/(job+".json"),result);done[job]=result;update()
                print(stamp(),job,"completed",flush=True)
        except Exception as error:
            abort.set()
            with mutex:
                failures.append(dict(method=method,error=str(error),traceback=traceback.format_exc()));update("failed")
        finally:
            with mutex:active.pop(method,None)

    update()
    with ThreadPoolExecutor(max_workers=len(cfg["methods"])) as pool:
        list(pool.map(lambda item:worker(*item),cfg["methods"].items()))
    status="failed" if failures else "completed" if len(done)==len(expected) else (_halt(parent) or "incomplete")
    update(status)
    return status


def verify_completion(parent,stage):
    """A later stage can only follow a content-bound audit plus cumulative report."""
    parent,stage=Path(parent),Path(stage)
    record=load(stage/"stage_completion.json")
    index=load(stage/"config.json")["stage_index"]
    if record.get("stage_index")!=index or record.get("packets_per_point")!=100*index:
        raise ValueError("Stage completion index/count differs")
    if record.get("passed") is not True or record.get("config_sha256")!=sha(stage/"config.json") or record.get("parent_config_sha256")!=sha(parent/"config.json"):
        raise ValueError("Stage completion recipe binding changed")
    for path,digest in record["artifacts_sha256"].items():
        p=Path(path).resolve()
        if not p.is_relative_to(parent) or sha(p)!=digest:raise ValueError("Stage audit/report changed")
    _verify_stage(stage)
    manifest=Path(record["report_manifest"]).resolve()
    if str(manifest) not in record["artifacts_sha256"]:
        raise ValueError("Stage completion does not bind its report manifest")
    _verify_report(parent,manifest.parent,index)
    return record


def commit_stage_barrier(parent,stage,through):
    parent,stage=Path(parent),Path(stage)
    if (stage/"stage_completion.json").exists():return verify_completion(parent,stage)
    audit=_verify_stage(stage)
    audit_path=stage/"final_audit.json"
    if audit_path.exists():
        previous=load(audit_path)
        if previous.get("passed") is not True or previous.get("complete") is not True:
            raise ValueError("Existing final audit is not passing; retain evidence")
        if previous.get("config_sha256") not in (None,sha(stage/"config.json")):
            raise ValueError("Existing final audit belongs to another cohort")
    else:atomic(audit_path,audit)
    reports=parent/"reports";reports.mkdir(exist_ok=True)
    # Immutable report attempts permit recovery after interruption without
    # overwriting partial scientific output or assuming it was complete.
    destination=reports/f"cumulative{through*100:03d}"
    candidates=[destination,*sorted(reports.glob(destination.name+"__a*"))]
    result=None
    for folder in candidates:
        manifest=folder/"report_manifest.json"
        if manifest.is_file():
            record=load(manifest)
            if record.get("status")=="complete" and record.get("through_stage")==through:
                _verify_report(parent,folder,through)
                result=dict(passed=True,manifest=str(manifest),output_dir=str(folder));break
    if result is None:
        if destination.exists():destination=reports/(destination.name+"__a"+uuid.uuid4().hex)
        result=_build_report(parent,destination,through)
    if result.get("passed") is not True:raise ValueError("Cumulative report did not pass")
    manifest=Path(result["manifest"]).resolve()
    if not manifest.is_relative_to(parent/"reports") or not manifest.is_file():raise ValueError("Report outside parent")
    report=_verify_report(parent,manifest.parent,through)
    # Report API validates content; bind every emitted result byte at barrier.
    artifacts={str(p.resolve()):sha(p) for p in manifest.parent.iterdir() if p.is_file()}
    artifacts[str(audit_path)]=sha(audit_path)
    private_audit=manifest.parent.parent/(manifest.parent.name+"_audit.json")
    if not private_audit.is_file():raise ValueError("Cumulative private audit missing")
    artifacts[str(private_audit)]=sha(private_audit)
    record=dict(passed=True,stage_index=through,packets_per_point=through*100,committed_utc=stamp(),
        config_sha256=sha(stage/"config.json"),parent_config_sha256=sha(parent/"config.json"),
        report_manifest=str(manifest),artifacts_sha256=artifacts)
    atomic(stage/"stage_completion.json",record)
    return record


def execute(parent,*,resume=False,case_timeout=7200):
    parent=Path(parent).resolve()
    with runner_lock(parent):
        cfg=validate_recipe(parent)
        previous=load(parent/"campaign_progress.json")
        if previous.get("status")=="cancelled" or _halt(parent)=="cancelled":return "cancelled"
        if previous.get("status")!="awaiting_preflight" and previous.get("status")!="completed" and not resume:
            raise ValueError("Interrupted/paused campaign requires explicit Resume")
        identity=process_identity();atomic(parent/"runner_identity.json",identity)
        start=time.monotonic();old_elapsed=float(previous.get("elapsed_seconds",0));completed_stages=0
        progress=dict(previous,**identity)
        def update(status,stage,**extra):
            progress.update(status=status,stage=stage,updated_utc=stamp(),elapsed_seconds=old_elapsed+time.monotonic()-start,
                completed_stages=completed_stages,**extra)
            atomic(parent/"campaign_progress.json",progress)
        try:
            if _halt(parent):update(_halt(parent),"paused_before_launch");return _halt(parent)
            _launch_gate(parent)
            for row in cfg["stages"]:
                stage=Path(row["run_dir"])
                if (stage/"stage_completion.json").exists():
                    verify_completion(parent,stage);completed_stages+=1;continue
                if _halt(parent):update(_halt(parent),"between_stages");return _halt(parent)
                index=row["stage_index"]
                def child_progress(child):
                    update("running" if child["status"]=="completed" else child["status"],"simulation",current_stage=index,
                        completed_jobs=completed_stages*120+child["completed_jobs"],
                        completed_packet_trials=completed_stages*1200+child["completed_packet_trials"],
                        total_jobs=240,total_packet_trials=2400,active=child["active"],failures=child["failures"],
                        estimated_remaining_seconds=child["estimated_remaining_seconds"],
                        eta_scope="Current cohort only; later cohort execution and audit/report time excluded")
                status=run_stage(parent,stage,case_timeout=case_timeout,on_progress=child_progress)
                if status!="completed":update(status,"simulation",current_stage=index);return status
                if _halt(parent):update(_halt(parent),"before_stage_audit",active={});return _halt(parent)
                update("running","stage_audit_and_report",current_stage=index,active={})
                commit_stage_barrier(parent,stage,index)
                completed_stages+=1
                update("running","stage_committed",current_stage=index,completed_jobs=completed_stages*120,
                       completed_packet_trials=completed_stages*1200,active={})
            validate_recipe(parent)
            update("completed","complete",completed_jobs=240,completed_packet_trials=2400,
                estimated_remaining_seconds=0,finished_utc=stamp(),active={},failures=[])
            return "completed"
        except BaseException as error:
            update("interrupted" if isinstance(error,KeyboardInterrupt) else "failed","exception",error=str(error),traceback=traceback.format_exc())
            raise


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("run",));parser.add_argument("--run-dir",required=True)
    parser.add_argument("--resume",action="store_true");parser.add_argument("--case-timeout",type=float,default=7200)
    args=parser.parse_args(argv)
    result=execute(args.run_dir,resume=args.resume,case_timeout=args.case_timeout)
    return 0 if result=="completed" else 75 if result=="paused" else 76 if result=="cancelled" else 1


if __name__=="__main__":raise SystemExit(main())
