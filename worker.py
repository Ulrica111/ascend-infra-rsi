"""每次尝试单独启动，输入均为控制器生成的可信源码。"""
import importlib.metadata
import itertools
import os
from pathlib import Path
import platform
from statistics import median
import sys
import time

from task14157 import (input_root, verify, ref_module, kernel, cases, edge_cases,
                       read, dump, check, sha, table, CASES)
from bridge import project


def bits(x):
    return x.contiguous().view(torch.uint8)


def compare(fn, host, oracle, target, repeat):
    data = [x.to(target, copy=True) for x in host]
    fn(*data)
    got = data[0].cpu().clone()
    repeat_ok = True
    if repeat:
        data[0].copy_(host[0])
        fn(*data)
        repeat_ok = torch.equal(bits(got), bits(data[0].cpu()))
    intact = all(torch.equal(bits(x), bits(y.cpu())) for x, y in zip(host[1:], data[1:]))
    same = torch.equal(bits(got), bits(oracle))
    return dict(ok=same and intact and repeat_ok, identical=same, intact=intact,
                repeated=repeat_ok if repeat else None, elements=got.numel(),
                max_abs=float((got.float()-oracle.float()).abs().max()))


def measure(fn, data, backend, warmups, events):
    src = data[0].clone()
    for _ in range(warmups):
        data[0].copy_(src)
        fn(*data)
    if backend == "cpu":
        data[0].copy_(src)
        t = time.perf_counter_ns()
        fn(*data)
        times = [(time.perf_counter_ns() - t)/1000]
    else:
        device = torch.npu
        device.synchronize()
        pairs = [(device.Event(enable_timing=True), device.Event(enable_timing=True)) for _ in range(events)]
        for begin, end in pairs:
            data[0].copy_(src)
            begin.record()
            fn(*data)
            end.record()
        device.synchronize()
        times = [begin.elapsed_time(end)*1000 for begin,end in pairs]
    check(min(times) > 0, "计时异常")
    return {"median_us": median(times), "samples_us": times}


def run(folder):
    plan = read(folder/"plan.json")
    cfg = read(folder.parent/"protocol.json")
    root, backend = input_root(), plan["backend"]
    check(backend in ("cpu", "npu"), "未知执行环境")
    original = verify(root, cfg)
    ref = ref_module(original)
    target = "cpu"
    info = dict(backend=backend, pid=os.getpid(), torch=torch.__version__, python=platform.python_version())
    if backend == "npu":
        check(sys.platform == "linux" and os.getenv("ASCEND_RSI_LEASE") == plan["lease"] != "",
              "未传入有效的设备分配标识")
        check(os.getenv("ASCEND_LAUNCH_BLOCKING") != "1", "同步调试不可用于计时")
        original.setup(folder)
        env = read(folder/"env.json")
        check("910_93" in env["device"], "此任务配置仅面向昇腾 A3 910_93 系列")
        target = "npu:0"
        info.update(device=env["device"], mapping=os.getenv("ASCEND_RT_VISIBLE_DEVICES"),
                    cann=os.getenv("ASCEND_HOME_PATH"), lease=plan["lease"])
        for pkg in ("torch-npu","triton-ascend","vllm","vllm-ascend"):
            info[pkg] = importlib.metadata.version(pkg)
    dump(folder/"environment.json", info)
    sources = {s: folder/(s+".py") for s in ("baseline","candidate")}
    functions = {}
    for side, path in sources.items():
        check(sha(path.read_bytes()) == plan["sources"][side], "加载前源码失配")
        functions[side] = kernel(path, backend)
        check(Path(functions[side].__code__.co_filename).resolve() == path.resolve(), "调用路径不符")
    execution = {"status":"running", "steps":[], "source_checks":[]}
    tags = [plan["primary"], *plan["guards"]]
    inputs = {}
    rows = table(root/CASES)
    for step in project.project_steps(plan["settings"]):
        side = step["side"]
        fn = functions[side]
        path = sources[side]
        version = sha(path.read_bytes())
        check(version == plan["sources"][side], "执行前源码失配")
        result = dict(loaded_sha256=version, backend=backend, step_id=step["id"])
        if step["phase"] == "quality":
            checks = []
            seq = itertools.chain(edge_cases(torch, ref), cases(root, original, ref, torch, snapshots=backend=="cpu"))
            for tag, host, expected in seq:
                outcome = compare(fn, host, expected, target, backend=="npu")
                checks.append({"id":tag, **outcome})
                if not outcome["ok"]:
                    break
            result.update(passed=all(i["ok"] for i in checks), cases=checks)
        else:
            values = {}
            for tag in tags:
                if tag not in inputs:
                    inputs[tag] = original.inputs(torch,ref,rows[tag])
                host = inputs[tag]
                data = [x.to(target, copy=True) for x in host]
                warmups = plan["warmups"] if step["id"].startswith("measurement-001-") else 0
                values[tag] = measure(fn, data, backend, warmups, plan["events"])
                if backend == "npu":
                    check(torch.equal(bits(data[0].cpu()), bits(ref.pytorch_apply_penalties(
                        host[0].clone(), *host[1:]))), "计时输出不正确 " + tag)
            result.update(scenarios=values, latency_us=values[plan["primary"]]["median_us"])
        check(sha(path.read_bytes()) == version, "执行后源码失配")
        dump(folder/"execution"/step["id"]/"result.json", result)
        execution["steps"].append({"id":step["id"],"status":"completed"})
        execution["source_checks"].append({"verified":True, "sha256":version})
        dump(folder/"execution.json",execution)
        if result.get("passed") is False:
            break
    execution["status"] = "completed"
    dump(folder/"execution.json",execution)


if __name__ == "__main__":
    import torch
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    with torch.inference_mode():
        run(Path(sys.argv[1]).resolve())
