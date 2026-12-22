"""同一冻结基线上的独立候选实验。原仓库、暂存区和分支不参与执行。"""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile

from bridge import PIN
from task_api import ROOT, RUNS, check, checksums, dump, read, require_backend
from .commands import Commands, preserved
from .judge import evaluate
from .protocol import validate
from .workspace import changes, digest, file_hash, frozen, regular


def sequence(cfg, backend):
    if "measure" in cfg["profiles"][backend]:
        yield {"id": "aa", "hypothesis": "同一基线的两份独立副本应稳定"}
    if "negative" in cfg:
        yield dict(cfg["negative"], id="negative", hypothesis="已知错误应被预期检查拦截")
    yield from cfg["candidates"]


def trial(run, ws, cfg, backend, spec):
    folder = run / spec["id"]
    folder.mkdir()
    with tempfile.TemporaryDirectory(dir=ws.task.parent) as tmp:
        work = Path(tmp)
        ws.copy(work / "baseline", cfg)
        candidate, edited = ws.copy(work / "candidate", cfg, spec.get("patch"))
        if "patch" in spec:
            (folder / "change.patch").write_bytes((ws.task / spec["patch"]).read_bytes())
        sources = dict(baseline=digest(ws.base), candidate=digest(candidate))
        dump(folder / "plan.json", dict(mechanism=spec, sources=sources,
             changes={p: candidate.get(p) for p in edited}))
        step = Commands(cfg["profiles"][backend], backend, ws.task, work, folder, sources)
        row = evaluate(cfg, backend, spec, step)
        ws.verify()
        # 允许产生构建输出，不允许重写或删除已冻结的源文件。
        for side, files in (("baseline", ws.base), ("candidate", candidate)):
            for name, value in files.items():
                check(file_hash(regular(work / side, name)) == value, f"实验中源码改变 {side}/{name}")
        return dict(row, sources=sources)


def status(backend, rows):
    if rows and rows[-1]["action"].startswith("STOP"):
        return rows[-1]["action"]
    if backend == "cpu":
        return "CPU_REPLAY_COMPLETE"
    return "NPU_SCREEN_COMPLETE" if any(r["action"] == "SCREEN_PASS" for r in rows) else "NO_SELECTION"


def start(cfg, backend, lease=None):
    require_backend(cfg, backend, lease)
    with frozen(cfg) as ws:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        run = RUNS / (stamp + "-" + backend)
        run.mkdir(parents=True)
        print(run, flush=True)
        dump(run / "protocol.json", cfg)
        dump(run / "baseline.json", ws.base)
        dump(run / "inputs.json", ws.files)
        blocked = list(cfg.get("pending", [])) + ["需独立验收，未自动写回工程"]
        if backend == "cpu":
            blocked.append("CPU 回放不提供 NPU 性能证据")
        if "negative" not in cfg:
            blocked.append("未配置独立错误对照")
        implementation = {p.relative_to(ROOT).as_posix(): file_hash(p)
                          for p in sorted((ROOT / "experiment").glob("*.py"))}
        meta = dict(protocol=2, id=run.name, task=cfg["task"], backend=backend, upstream=PIN,
                    initial=digest(ws.base), inputs=digest(ws.files), implementation=implementation,
                    python=sys.version.split()[0], rounds=[], status="RUNNING",
                    blocked=blocked, task_accepted=False)
        dump(run / "summary.json", meta)
        try:
            for spec in sequence(cfg, backend):
                row = trial(run, ws, cfg, backend, spec)
                dump(run / spec["id"] / "assessment.json", row)
                with (run / "ledger.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                meta["rounds"].append(row)
                print(row["id"], row["action"], row["reason"], flush=True)
                dump(run / "summary.json", meta)
                if row["action"].startswith("STOP"):
                    break
            meta["status"] = status(backend, meta["rounds"])
        except Exception as exc:
            meta.update(status="STOP_ERROR", error=str(exc))
            raise
        finally:
            if meta["status"] == "RUNNING":
                meta["status"] = "INTERRUPTED"
            dump(run / "summary.json", meta)
            dump(run / "SHA256.json", checksums(run))
        print(meta["status"], flush=True)
        if not meta["status"].startswith("STOP"):
            from review import collect
            collect(run)
        return int(meta["status"].startswith("STOP"))


def verify(run):
    check(read(run / "SHA256.json") == checksums(run), "实验文件缺失或曾被修改")
    cfg = validate(read(run / "protocol.json"))
    meta = read(run / "summary.json")
    base, inputs = read(run / "baseline.json"), read(run / "inputs.json")
    backend = meta["backend"]
    check(meta["protocol"] == 2 and meta["task"] == cfg["task"] and meta["id"] == run.name and
          backend in cfg["profiles"] and meta["task_accepted"] is False and meta["upstream"] == PIN
          and meta["initial"] == digest(base) and meta["inputs"] == digest(inputs),
          "任务、工程、后端或运行标识不一致")
    check(meta["status"] not in ("STOP_ERROR", "INTERRUPTED", "RUNNING"), "实验未完成，不能重判")
    rows = []
    for spec in sequence(cfg, backend):
        folder = run / spec["id"]
        plan = read(folder / "plan.json")
        candidate = dict(base)
        if "patch" in spec:
            check(file_hash(folder / "change.patch") == inputs[spec["patch"]], "补丁摘要不一致")
            for path, value in plan["changes"].items():
                if value is None:
                    del candidate[path]
                else:
                    candidate[path] = value
            changes(base, candidate, cfg["editable"])
        sources = dict(baseline=digest(base), candidate=digest(candidate))
        check(plan["sources"] == sources and plan["mechanism"] == spec, "候选来源不一致")
        step = preserved(folder, cfg["profiles"][backend], backend, sources)
        row = dict(evaluate(cfg, backend, spec, step), sources=sources)
        check(row == read(folder / "assessment.json"), f"离线重判不一致 {spec['id']}")
        rows.append(row)
        if row["action"].startswith("STOP"):
            break
    ledger = [json.loads(line) for line in (run / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    check(rows == meta["rounds"] == ledger and status(backend, rows) == meta["status"],
          "台账、汇总或判定不一致")
    return meta
