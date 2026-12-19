"""接入锁定版本 InferRSI 的原生 project 配对评测器。"""
import hashlib
from pathlib import Path
import math
from statistics import median
import sys
from task_api import ROOT, check, read, sha

VENDOR = ROOT / "vendor"
LOCK = VENDOR / "upstream.json"
PIN = "e1e4b57922a715b53ae09478d2e63aef7fdbe2c2"


def check_vendor():
    spec = read(LOCK)
    check(spec["commit"] == PIN and len(spec["blobs"]) == 6, "InferRSI 锁文件不匹配")
    for path, digest in spec["blobs"].items():
        raw = (VENDOR/path).read_bytes().replace(b"\r\n", b"\n")
        check(hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() == digest, "上游文件变化 " + path)


check_vendor()
sys.path.insert(0, str(VENDOR / "src"))
from inferrsi.harness.evaluator import project
from inferrsi.harness.records.artifact_primitives import file_lock
check(VENDOR in Path(project.__file__).resolve().parents, "同名包遮蔽了固定版 InferRSI")


def assess(folder, plan):
    execution = read(folder/"execution.json")
    expected = project.project_steps(plan["settings"])
    records = execution["steps"]
    check(len(records)<=len(expected), "回执过多")
    for entry, result in zip(expected, records):
        side = entry["side"]
        code = folder/(side+".py")
        check(sha(code.read_bytes()) == plan["sources"][side], "候选版本发生变化")
        payload = read(folder/"execution"/entry["id"]/"result.json")
        check(payload["loaded_sha256"] == plan["sources"][side] and
              payload["backend"] == plan["backend"] and payload["step_id"] == entry["id"], "回执与执行计划不符")
        if entry["phase"] == "quality" and payload["passed"]:
            cases=payload["cases"]
            ids=plan.get("quality_cases")
            if ids is None:
                # 兼容已封存的旧协议，旧版只接受逐位一致的张量输出。
                baseline=read(folder/"execution"/"quality-baseline"/"result.json")["cases"]
                ids=[x["id"] for x in baseline]
            check(ids and [x["id"] for x in cases]==ids and all(x["ok"] is True for x in cases),
                  "精度覆盖或输入状态异常")
            if plan.get("quality_mode","bitwise")=="bitwise":
                check(all(x["identical"] and x["intact"] and x["max_abs"]==0
                          and (plan["backend"]=="cpu" or x["repeated"]) for x in cases),
                      "位模式或只读输入不一致")
        if entry["phase"] == "measurement":
            for tag in [plan["primary"],*plan["guards"]]:
                scenario = payload["scenarios"][tag]
                values = scenario["samples_us"]
                check(len(values)==plan["events"] and all(
                    type(v) in (float,int) and math.isfinite(v) and v>0 for v in values)
                    and median(values)==scenario["median_us"], "计时样本不完整或无效")
            check(payload["latency_us"]==payload["scenarios"][plan["primary"]]["median_us"], "主指标失配")
    assessment = project.assess_project(folder, plan["settings"], execution)
    if assessment["status"] != "completed":
        return assessment
    limits = {}
    for tag in plan["guards"]:
        sides = {"baseline": [], "candidate": []}
        for step in expected:
            if step["phase"] == "measurement":
                value = read(folder/"execution"/step["id"]/"result.json")["scenarios"][tag]["median_us"]
                sides[step["side"]].append(value)
        ratios = project.paired_statistics(**sides, direction="minimize", min_improvement_pct=0,
                                           point_gate_passed=False)
        interval = ratios.get("interval")
        limit = 1/(1+plan["guard_regression_pct"]/100)
        limits[tag] = {"interval": interval, "limit": limit,
                       "safe": bool(interval and interval[0] >= limit)}
    assessment["guards"] = limits
    return assessment
