"""实验控制器。默认仅执行单线程 CPU 回放，胜者不写回工作仓库。"""
import argparse
from datetime import datetime, timezone
import difflib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from task_api import (ROOT, RUNS, DEFAULT, adapter, check, config, dump, read,
                      run_for, sha, task_files, task_names, variant, checksums, require_task,
                      require_backend, initialize)
from bridge import PIN, assess, file_lock

CONTROL = {"id":"aa", "hypothesis":"同源码自对照", "falsifier":"漂移超过阈值"}
FILES = ("rsi.py","task_api.py","bridge.py","worker.py","review.py","vendor/upstream.json")


def flags(cfg, backend):
    profile = cfg["profiles"][backend]
    return dict(quality_command=["worker.py","quality"], measure_command=["worker.py","measurement"],
                scope=profile["scope"],
                quality_key="passed", metric_key="latency_us", metric_unit="us",
                direction="minimize", min_improvement_pct=cfg["min_improvement_pct"],
                decision="paired", warmups=0, repetitions=profile["pairs"])


def grade(name, backend, assessment, cfg):
    verdict = assessment["verdict"]
    if name == "negative":
        return "REJECTED_AS_EXPECTED" if (assessment["reason"] == "candidate_check_rejected"
                                           and verdict == "FAIL") else "STOP_BAD_JUDGE"
    if name == "aa":
        interval = assessment.get("paired_statistics",{}).get("interval") or []
        limit = cfg["aa_noise_pct"]/100
        stable = bool(interval and interval[0] >= 1/(1+limit) and interval[1] <= 1/(1-limit))
        if not interval:
            return "STOP_UNQUALIFIED"
        return "AA_OK" if stable else ("CPU_NOISY" if backend=="cpu" else "STOP_DRIFT")
    if assessment.get("quality_passed") is False:
        return "ROLLBACK_QUALITY"
    if assessment["status"] != "completed":
        return "INCONCLUSIVE"
    if backend == "cpu":
        return "DIAGNOSTIC_ONLY"
    if verdict == "PASS" and all(g["safe"] for g in assessment["guards"].values()):
        return "SCREEN_PASS"
    return "ROLLBACK" if verdict == "FAIL" else "INCONCLUSIVE"


def attempt(run, cfg, backend, lease, item, before, after):
    name = item["id"]
    folder = run/name
    folder.mkdir()
    cpu = backend == "cpu"
    profile = cfg["profiles"][backend]
    plan = dict(backend=backend, settings=flags(cfg,backend), mechanism=item, lease=lease,
                sources={"baseline":sha(before.encode()), "candidate":sha(after.encode())},
                primary=profile["primary"], guards=profile["guards"], task_files=task_files(cfg["task"]),
                quality_cases=cfg["quality_cases"], quality_mode=cfg.get("quality_mode","predicate"),
                guard_regression_pct=cfg["guard_regression_pct"], warmups=profile["warmups"],
                events=profile["events"])
    dump(folder/"plan.json", plan)
    for side, content in (("baseline",before),("candidate",after)):
        (folder/(side+".py")).write_bytes(content.encode())
    (folder/"change.diff").write_bytes("".join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),
                         fromfile="a/"+cfg["source_path"],
                         tofile="b/"+cfg["source_path"])).encode())
    start = time.monotonic()
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    if cpu:
        env.update(CUDA_VISIBLE_DEVICES="-1",ASCEND_RT_VISIBLE_DEVICES="")
    else:
        env["TRITON_CACHE_DIR"] = str(folder/"jit-cache")
    print("运行",name,backend,flush=True)
    try:
        with (folder/"worker.log").open("wb") as log:
            subprocess.run([sys.executable,"-B",str(ROOT/"worker.py"),str(folder)], env=env, cwd=ROOT,
                           stdout=log, stderr=subprocess.STDOUT, timeout=cfg["timeout_s"], check=True)
        check(task_files(cfg["task"])==plan["task_files"], "执行期间任务文件改变")
        check(read(folder/"plan.json")==plan and read(run/"protocol.json")==cfg, "执行中协议变动")
        assessment = assess(folder,plan)
        action = grade(name, backend, assessment,cfg)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError) as err:
        assessment = {"status":"infrastructure_failure","verdict":"INCONCLUSIVE","reason":str(err)}
        action = "STOP_ERROR"
    dump(folder/"assessment.json",assessment)
    row = dict(id=name, verdict=assessment["verdict"], reason=assessment["reason"], action=action,
               sources=plan["sources"], elapsed_s=round(time.monotonic()-start,2),
               interval=assessment.get("paired_statistics",{}).get("interval"),
               speedup=assessment.get("speedup"), hypothesis=item["hypothesis"])
    if (folder/"execution/quality-candidate/result.json").is_file():
        checked=read(folder/"execution/quality-candidate/result.json")["cases"]
        row.update(checked=len(checked), passed=sum(x["ok"] for x in checked),
                   first_failure=next((x["id"] for x in checked if not x["ok"]),None))
    print(name, action, row["reason"],flush=True)
    with (run/"ledger.jsonl").open("a",encoding="utf-8") as file:
        file.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+"\n")
    return row


def next_variants(cfg, previous, baseline):
    # 仅用相同基线同后端的历史决定顺序。未尝试的新变体优先，已知错误最后复查。
    actions = {r["source"]: r["action"] for r in previous if r["base"] == sha(baseline.encode())}
    def priority(item):
        result = actions.get(sha(variant(baseline,item).encode()))
        return 0 if result is None else (2 if result=="ROLLBACK_QUALITY" else 1)
    ids = [v["id"] for v in cfg["variants"]]
    check(len(set(ids))==len(ids) and all(v.isidentifier() and v not in
          ("aa","negative","final") for v in ids),"候选标识非法或重复")
    check(1 <= cfg["rounds"] <= 6 and len(ids)>0, "每次实验允许 1 至 6 个候选")
    return sorted(cfg["variants"], key=priority)[:cfg["rounds"]]


def campaign(backend,lease,name=DEFAULT):
    cfg=config(name)
    if cfg.get("protocol") == 2:
        from experiment.campaign import start
        return start(cfg, backend, lease)
    require_backend(cfg,backend,lease)
    task=adapter(name)
    details=task.doctor()
    from review import latest
    previous=latest(backend,name)
    a=parent=task.source()
    order = next_variants(cfg,previous,a)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run = RUNS/(stamp+"-"+backend)
    run.mkdir()
    print(run,flush=True)
    dump(run/"protocol.json",cfg)
    meta = dict(id=run.name, task=cfg["task"], backend=backend, upstream=PIN,
                prior_run=previous[0]["run"] if previous else None,
                mechanism_order=[x["id"] for x in order],
                implementation={**{f:sha((ROOT/f).read_bytes()) for f in FILES},**task_files(name)},
                details=details, task_accepted=False, status="RUNNING",
                parent=sha(a.encode()), initial=sha(a.encode()), rounds=[],
                blocked=cfg.get("pending",[]).copy())
    if backend=="cpu":
        meta["blocked"].append("CPU 回放不提供 NPU 性能证据")
    dump(run/"summary.json",meta)
    def record(item, before, after):
        row = attempt(run,cfg,backend,lease,item,before,after)
        meta["rounds"].append(row)
        dump(run/"summary.json",meta)
        return row
    try:
        for item in [CONTROL, cfg["negative"]]+order:
            proposed = parent if item is CONTROL else variant(parent,item)
            row = record(item,parent,proposed)
            if row["action"].startswith("STOP"):
                meta["status"] = row["action"]
                break
            if row["action"]=="SCREEN_PASS":
                parent=proposed
                meta["parent"]=sha(parent.encode())
        else:
            if backend=="npu" and parent!=a:
                final = record(dict(id="final",hypothesis="新进程复验当前优胜者与原始基线",
                                    falsifier="不再稳定领先则退回起点"),a,parent)
                if final["action"]=="SCREEN_PASS":
                    meta["status"]="NPU_SCREEN_CONFIRMED"
                    (run/"screened.py").write_bytes(parent.encode())
                else:
                    meta.update(status="FINAL_NOT_CONFIRMED",parent=meta["initial"])
            else:
                meta["status"]="CPU_REPLAY_COMPLETE" if backend=="cpu" else "NO_SELECTION"
    finally:
        if meta["status"]=="RUNNING":
            meta["status"]="INTERRUPTED"
        if meta["status"]!="NPU_SCREEN_CONFIRMED":
            meta["parent"]=meta["initial"]
        dump(run/"summary.json",meta)
        dump(run/"SHA256.json",checksums(run))
    print(meta["status"],flush=True)
    if backend=="npu" and meta["status"] in ("NPU_SCREEN_CONFIRMED","NO_SELECTION"):
        from review import collect
        collect(run)
    return int(meta["status"].startswith("STOP") or meta["status"] in ("INTERRUPTED","FINAL_NOT_CONFIRMED"))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["list","init","doctor","replay","npu","status","verify"])
    parser.add_argument("--task", default=DEFAULT, help="已注册的任务名称")
    parser.add_argument("--lease",help="NPU 已分配的独占租约标识，必须与环境一致")
    parser.add_argument("--run",type=Path)
    parser.add_argument("--template", default="project-check", help="初始化时复制的工程任务模板")
    args=parser.parse_args()
    if args.action=="init":
        initialize(args.task, args.template)
        return 0
    if args.action=="list":
        for name in task_names():
            cfg=config(name)
            print(name, "协议 "+str(cfg.get("protocol",1)), ",".join(cfg["profiles"]), cfg["goal"], sep=" | ")
        return 0
    if args.action=="doctor":
        cfg=config(args.task)
        if cfg.get("protocol") == 2:
            from experiment.workspace import doctor
            details = doctor(cfg)
        else:
            details = adapter(args.task).doctor()
        print(json.dumps({"task":cfg["task"],"InferRSI":PIN,"profiles":list(cfg["profiles"]),
                          "details":details},indent=2,ensure_ascii=False))
        return 0
    if args.action in ("status","verify"):
        run=args.run or run_for(args.task)
        check(run is not None, "当前还没有实验")
        require_task(run,args.task)
        if args.action=="verify":
            if read(run/"protocol.json").get("protocol") == 2:
                from experiment.campaign import verify
                verify(run)
                print("工程实验回执、逐步重判和台账一致")
                return 0
            check(read(run/"SHA256.json")==checksums(run),"实验文件缺失或曾被修改")
            for row in read(run/"summary.json")["rounds"]:
                folder=run/row["id"]
                if row["action"]!="STOP_ERROR":
                    check(assess(folder,read(folder/"plan.json"))==read(folder/"assessment.json"),
                          "离线重判未能复现")
            print("回执摘要和 InferRSI 离线重判一致")
        else:
            print(json.dumps(read(run/"summary.json"), ensure_ascii=False,indent=2))
        return 0
    RUNS.mkdir(exist_ok=True)
    with file_lock(RUNS/"campaign.lock"):
        return campaign("cpu" if args.action=="replay" else "npu",args.lease,args.task)


if __name__=="__main__":
    try:
        sys.exit(main())
    except (OSError,ValueError,KeyError) as error:
        sys.exit(str(error))
