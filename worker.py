"""运行单次候选。任务负责输入、语义与计时，框架负责步骤、源码绑定和回执。"""
import math
import os
from pathlib import Path
import platform
from statistics import median
import sys

from task_api import adapter, check, dump, read, sha, task_files
from bridge import project


def run(folder):
    plan = read(folder/"plan.json")
    cfg = read(folder.parent/"protocol.json")
    name, backend = cfg["task"], plan["backend"]
    check(backend in cfg["profiles"], "任务未注册所选后端")
    if backend=="npu":
        check(sys.platform=="linux" and os.getenv("ASCEND_RSI_LEASE")==plan["lease"] and plan["lease"],
              "缺少设备分配标识")
    check(task_files(name)==plan["task_files"], "任务适配器在启动前变化")
    task = adapter(name)
    info = task.setup(backend,folder)
    dump(folder/"environment.json",dict(backend=backend,pid=os.getpid(),python=platform.python_version(),task=name,details=info))
    impl={}
    for side,version in plan["sources"].items():
        path=folder/(side+".py")
        check(sha(path.read_bytes())==version, "加载前源码失配")
        fn=task.bind(path,backend)
        check(Path(fn.__code__.co_filename).resolve()==path.resolve(), "实际加载源码不符")
        impl[side]=fn
    execution={"status":"running","steps":[],"source_checks":[]}
    for step in project.project_steps(plan["settings"]):
        side=step["side"]
        fn=impl[side]
        path=folder/(side+".py")
        version=plan["sources"][side]
        check(sha(path.read_bytes())==version, "执行前源码失配")
        result=dict(loaded_sha256=version,backend=backend,step_id=step["id"])
        if step["phase"]=="quality":
            checks=[]
            for item in task.quality(fn,backend):
                check(type(item["ok"]) is bool, "正确性检查未返回布尔值")
                checks.append(item)
                if not item["ok"]:
                    break
            check(checks and [x["id"] for x in checks]==plan["quality_cases"][:len(checks)],"正确性检查缺失或顺序异常")
            passed=all(x["ok"] for x in checks)
            check(not passed or len(checks)==len(plan["quality_cases"]), "未覆盖全部正确性用例")
            result.update(passed=passed,cases=checks)
        else:
            values={}
            for tag in [plan["primary"], *plan["guards"]]:
                warmups=plan["warmups"] if step["id"].startswith("measurement-001-") else 0
                samples=task.measure(fn,backend,tag,warmups,plan["events"])
                check(len(samples)==plan["events"] and all(math.isfinite(x) and x>0 for x in samples),"计时异常")
                values[tag]={"median_us":median(samples),"samples_us":samples}
            result.update(scenarios=values,latency_us=values[plan["primary"]]["median_us"])
        check(sha(path.read_bytes())==version, "执行后源码失配")
        dump(folder/"execution"/step["id"]/"result.json",result)
        execution["steps"].append({"id":step["id"],"status":"completed"})
        execution["source_checks"].append({"verified":True,"sha256":version})
        dump(folder/"execution.json",execution)
        if result.get("passed") is False:
            break
    execution["status"]="completed"
    dump(folder/"execution.json",execution)


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
