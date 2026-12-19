"""通用实验协议与受信任的任务适配器加载。"""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
DEFAULT = "self-check"
RUNS = ROOT/"runs"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def variant(parent, item):
    old, new = item["old"], item["new"]
    check(parent.count(old) == 1 and old != new, "候选无法唯一应用")
    out = parent.replace(old, new)
    ast.parse(out)
    return out


def task_dir(name):
    check(isinstance(name,str) and re.fullmatch(r"[a-z][a-z0-9_-]*",name), "任务名只能使用小写字母、数字、_ 和 -")
    paths = [ROOT/d/name for d in ("tasks", "local_tasks") if (ROOT/d/name/"task.json").is_file()]
    check(len(paths)==1, f"未找到任务或同名任务冲突 {name}")
    return paths[0]


def task_names():
    return sorted({p.parent.name for d in ("tasks","local_tasks") for p in (ROOT/d).glob("*/task.json")})


def config(name):
    cfg = read(task_dir(name)/"task.json")
    check(cfg["task"] == name, "任务名和目录不一致")
    ids = cfg["quality_cases"]
    check(ids and len(ids)==len(set(ids)) and all(isinstance(i,str) and i for i in ids), "正确性用例为空或重复")
    check(cfg["negative"]["id"]=="negative", "缺少错误对照")
    for backend, profile in cfg["profiles"].items():
        tags=[profile["primary"], *profile["guards"]]
        check(backend in ("cpu","npu") and len(set(tags))==len(tags), "后端或场景错误")
        check(profile["pairs"]>=6 and profile["events"]>0 and profile["warmups"]>=0, "采样数不足")
    check(0<=cfg["min_improvement_pct"]<100 and 0<cfg["aa_noise_pct"]<100 and
          0<=cfg["guard_regression_pct"]<100 and cfg["timeout_s"]>0, "阈值或超时无效")
    return cfg


def adapter(name):
    folder = task_dir(name)
    sys.path.insert(0,str(folder))
    return load_module("task_"+name.replace("-","_"),folder/"adapter.py")


def task_files(name):
    folder = task_dir(name)
    paths = [folder/"task.json",folder/"adapter.py"]+[folder/p for p in config(name).get("files",[])]
    for p in paths:
        check(p.resolve().is_relative_to(folder.resolve()) and p.is_file() and not p.is_symlink(),"任务文件异常")
    return {p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in paths}


def run_for(name, backend=None):
    """按任务与后端选择最近一次运行，允许本地设置旧任务别名。"""
    cfg=config(name)
    aliases={name,*cfg.get("previous_names",[])}
    for run in sorted(RUNS.glob("*T*Z-"+(backend or "*")),reverse=True):
        if (run/"summary.json").is_file() and read(run/"summary.json")["task"] in aliases:
            return run
    return None
