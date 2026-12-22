"""只读重判和经验检索。CPU 记录只能产生语义建议，不能参加 NPU 性能排名。"""
import argparse
import json
from pathlib import Path
import sys
from rsi import RUNS, checksums, grade
from task_api import read, check, sha, dump, ROOT, DEFAULT, config, run_for, require_task
from bridge import assess


def validate(run):
    if read(run/"protocol.json").get("protocol") == 2:
        from experiment.campaign import verify
        return verify(run)
    check(read(run/"SHA256.json") == checksums(run), "实验摘要不匹配")
    summary = read(run/"summary.json")
    cfg = read(run/"protocol.json")
    ledger = [json.loads(x) for x in (run/"ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    check(ledger and summary["rounds"] == ledger, "台账与汇总不一致")
    previous = summary["initial"]
    for row in ledger:
        name = row["id"]
        check(name.isidentifier(), "非法实验标识")
        folder = run/name
        plan = read(folder/"plan.json")
        check(plan["backend"] == summary["backend"] and plan["sources"] == row["sources"], "来源不一致")
        check(row["sources"]["baseline"] == (summary["initial"] if name=="final" else previous), "父版本不符")
        if row["action"]=="STOP_ERROR":
            continue
        result = assess(folder,plan)
        check(result == read(folder/"assessment.json"), "重判不一致 " + name)
        check(grade(name,summary["backend"],result,cfg) == row["action"], "晋级逻辑不一致")
        if row["action"]=="SCREEN_PASS":
            previous = row["sources"]["candidate"]
    expected = previous if summary["status"] in ("A3_SCREEN_CONFIRMED","NPU_SCREEN_CONFIRMED") else summary["initial"]
    check(summary["parent"] == expected, "父版本指针异常")
    return summary


def collect(run):
    s = validate(run)
    name=s["task"]
    check(name.replace("-","_").isidentifier() or name.isdecimal(),"非法任务名")
    check(s["id"]==run.name,"运行目录不匹配")
    out = ROOT/"knowledge"/name/s["id"]
    out.mkdir(parents=True,exist_ok=True)
    records = []
    lines = ["# "+name+" 实验复盘", "", "## 范围", "",
             "实验编号 `"+s["id"]+"`。控制器状态 `"+s["status"]+"`。",
             "本次运行没有自动合并补丁。"]
    if s.get("prior_run"):
        lines.append("已读取同后端历史复盘 `"+s["prior_run"]+"`，新候选优先。")
    if s["backend"]=="cpu":
        lines += ["", "**仅 CPU 回放。** 结果不能用于 NPU 性能排名或自动发布。"]
    lines += ["","## 逐轮判定","","| 轮次 | 语义通过 / 实测 | 处理 | 根据 |","|---|---:|---|---|"]
    for r in s["rounds"]:
        trial = run/r["id"]
        plan = read(trial/"plan.json")
        action = r["action"]
        if s.get("protocol") == 2:
            tip=r["reason"]
        elif action=="REJECTED_AS_EXPECTED":
            tip="故障注入已触发正确性拒绝。保留失败输入作为回归检查。"
        elif action=="DIAGNOSTIC_ONLY":
            tip="已完成离线验证。保留原始版本，不按 CPU 计时推断设备收益。"
        elif action=="CPU_NOISY":
            tip="自对照波动过大，仅保留功能验证，禁止采用性能结论。"
        elif action=="ROLLBACK_QUALITY":
            tip="先还原失败用例，修复后才能重测。"
        elif action=="AA_OK":
            tip="自对照在本轮预设范围内，仍需独立复验。"
        elif action.startswith("STOP"):
            tip="暂停搜索，查看本轮 worker.log、环境和失败回执。"
        elif action=="SCREEN_PASS":
            tip="仅通过本轮筛选，核对 final 及整任务缺口。"
        else:
            tip="检查配对区间、对照退化与命中路径，保持原父版本。"
        records.append(dict(task=s["task"],backend=s["backend"],run=s["id"],id=r["id"],
                      action=action,source=r["sources"]["candidate"],base=s["initial"],
                      hypothesis=r["hypothesis"],falsifier=plan["mechanism"].get("falsifier", "按协议检查项与指标判定"),
                      first_failure=r.get("first_failure"),next_step=tip,approved_for_release=False,
                      receipts=str((trial/"assessment.json").relative_to(ROOT).as_posix()),
                      evidence_sha256=sha((trial/"assessment.json").read_bytes())))
        label = f"{r['passed']} / {r['checked']}" if "checked" in r else "未完成"
        if "metrics" in r:
            records[-1]["metrics"] = r["metrics"]
        if "candidate" in r:
            label = f"{sum(r['candidate'].values())} / {len(r['candidate'])}"
        lines.append(f"| [{r['id']}](../../../runs/{s['id']}/{r['id']}/assessment.json) | {label} | {action} | "
                     + (r.get("first_failure") or r["reason"])+" |")
    metrics = [(r["id"], k, m) for r in s["rounds"] for k, m in r.get("metrics", {}).items()]
    if metrics:
        lines += ["", "## 配对判定", "", "区间为按优化方向归一的比值，大于 1 表示改善。自对照行检查噪声。",
                  "", "| 轮次 | 指标 | 单位 | 方向 | 比值区间 | 通过 |",
                  "|---|---|---|---|---|---|"]
        for trial_id, key, m in metrics:
            bounds = " ~ ".join(f"{v:.5g}" for v in (m["interval"] or [])) or "不可用"
            ok = "是" if m["passed"] else "否"
            lines.append(f"| {trial_id} | {key} | {m['unit']} | {m['direction']} | {bounds} | {ok} |")
    lines += ["","## 下轮建议",""]+["- **"+r["id"]+"**  "+r["next_step"] for r in records]
    lines += ["","## 未完成的验收",""]+["- "+v for v in s["blocked"]]
    lines += ["",f"[逐轮台账](../../../runs/{s['id']}/ledger.jsonl) · [完整汇总](../../../runs/{s['id']}/summary.json)"]
    dump(out/"records.json", records)
    report = out/"复盘.md"
    content = "\n".join(lines)+"\n"
    report.write_text(content, encoding="utf-8")
    check(report.read_text(encoding="utf-8")==content and content.count("## 逐轮判定")==1, "复盘写入异常")
    print(report)
    return records


def latest(backend,name=DEFAULT):
    aliases = [name,*config(name).get("previous_names",[])]
    check(all(a.replace("-","_").isidentifier() or a.isdecimal() for a in aliases),"任务名异常")
    paths = [p for a in aliases for p in (ROOT/"knowledge"/a).glob("*-"+backend+"/records.json")]
    for path in sorted(paths,key=lambda p:p.parent.name,reverse=True):
        records = read(path)
        if records:
            run = RUNS/path.parent.name
            summary=validate(run)
            check(summary["task"] in aliases and summary["backend"] == backend and all(
                sha((ROOT/r["receipts"]).read_bytes())==r["evidence_sha256"] for r in records),
                "记录与实验不符")
            check([r["source"] for r in records] == [r["sources"]["candidate"] for r in summary["rounds"]]
                  and [r["action"] for r in records] == [r["action"] for r in summary["rounds"]],
                  "经验条目与原始判定不符")
            return records
    return []


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--task",default=DEFAULT)
    p.add_argument("--run",type=Path)
    p.add_argument("--backend",choices=["cpu","npu"],default="cpu")
    p.add_argument("--find",action="store_true")
    args=p.parse_args()
    if args.find:
        print(json.dumps(latest(args.backend,args.task),ensure_ascii=False,indent=2))
    else:
        path=args.run or run_for(args.task,args.backend)
        if path is None:
            sys.exit("未找到对应实验")
        require_task(path,args.task)
        collect(path.resolve())
