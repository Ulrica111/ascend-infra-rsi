"""工程任务协议。领域元数据不参与路由，应用通过 argv 和 JSON 回执接入。"""
import math
from pathlib import Path
import re

from task_api import check


def string(value):
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def fields(obj, required, optional=()):
    check(isinstance(obj, dict), "配置项应为对象")
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    check(not missing, f"缺少字段 {sorted(missing)}")
    check(not extra, f"未知字段 {sorted(extra)}")


def relative(name):
    """跨平台路径。拒绝盘符、别名、目录穿越和 Git 管理目录。"""
    check(string(name) and "\\" not in name and ":" not in name, f"非法路径 {name!r}")
    for part in name.split("/"):
        check(part and part == part.rstrip(". ") and part.lower() != ".git"
              and not Path(part).is_reserved(), f"非法路径 {name!r}")
    return name


def paths(items):
    check(isinstance(items, list), "路径应为数组")
    normalized = {relative(p).casefold() for p in items}
    check(len(normalized) == len(items), "路径重复")


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def validate_profile(p):
    fields(p, ["check", "timeout_s"], ["build", "measure", "metrics", "pairs",
                                       "warmups", "aa_noise_pct", "env"])
    for key in ("build", "check", "measure"):
        if key in p:
            argv = p[key]
            check(isinstance(argv, list) and argv and all(string(s) for s in argv),
                  f"{key} 必须是非空 argv 字符串数组")
    env = p.get("env", {})
    check(isinstance(env, dict) and all(re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", k)
          and not k.upper().startswith(("RSI_", "ASCEND_RSI_")) and string(v)
          for k, v in env.items()), "非法环境变量")
    check(number(p["timeout_s"]) and p["timeout_s"] > 0, "timeout_s 必须为正数")
    if "measure" not in p:
        check(not {"metrics", "pairs", "warmups", "aa_noise_pct"}.intersection(p),
              "存在测量配置但未声明 measure")
        return
    check(type(p.get("pairs")) is int and p["pairs"] >= 6, "配对测量至少需要 6 对样本")
    check(type(p.get("warmups", 0)) is int and p.get("warmups", 0) >= 0, "预热次数非法")
    limit = p.get("aa_noise_pct", 3)
    check(number(limit) and 0 < limit < 100, "自对照噪声阈值非法")
    metrics = p.get("metrics")
    check(isinstance(metrics, dict) and metrics, "measure 需要声明 metrics")
    for key, metric in metrics.items():
        fields(metric, ["direction", "unit"], ["min_improvement_pct", "max_regression_pct"])
        check(string(key) and string(metric["unit"]) and metric["direction"] in
              ("minimize", "maximize"), f"指标 {key} 的单位或方向无效")
        gates = set(metric) & {"min_improvement_pct", "max_regression_pct"}
        check(len(gates) == 1, f"指标 {key} 需要指定一个收益或退化阈值")
        gate = gates.pop()
        value = metric[gate]
        check(number(value) and value >= 0 and
              (value < 100 or (gate == "min_improvement_pct" and metric["direction"] == "maximize")),
              f"指标 {key} 百分比阈值非法")


def validate(cfg):
    fields(cfg, ["protocol", "task", "goal", "project", "editable", "checks",
                 "profiles", "candidates"], ["files", "negative", "pending", "metadata"])
    check(type(cfg["protocol"]) is int and cfg["protocol"] == 2, "需要任务协议 2")
    check(string(cfg["goal"]) and isinstance(cfg.get("metadata", {}), dict), "目标或元数据非法")
    check(isinstance(cfg.get("pending", []), list) and
          all(string(s) for s in cfg.get("pending", [])), "pending 必须是字符串数组")
    src = cfg["project"]
    check(isinstance(src, dict), "project 必须是对象")
    if "git" in src:
        fields(src, ["git", "commit"])
        check(string(src["git"]) and string(src["commit"]) and
              re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", src["commit"]),
              "本地 Git 工程需指定完整 commit SHA")
    else:
        fields(src, ["files"])
        paths(src["files"])
        check(src["files"], "工程快照为空")
    paths(cfg.get("files", []))
    editable = cfg["editable"]
    check(isinstance(editable, list) and editable and all(string(p) for p in editable),
          "需要声明可编辑文件或目录")
    for p in editable:
        relative(p.removesuffix("/"))
    checks = cfg["checks"]
    check(isinstance(checks, dict) and checks and all(string(k) and v in ("pass", "fail", "any")
          for k, v in checks.items()), "checks 必须逐项声明原版预期 pass / fail / any")
    profiles = cfg["profiles"]
    check(isinstance(profiles, dict) and profiles and profiles.keys() <= {"cpu", "npu"},
          "需要声明 cpu 或 npu 执行配置")
    for p in profiles.values():
        validate_profile(p)
        if "measure" in p:
            check(all(v == "pass" for v in checks.values()), "配对测量要求基线正确，修复请先独立回归")
    if "negative" in cfg:
        neg = cfg["negative"]
        fields(neg, ["patch", "fails"])
        relative(neg["patch"])
        check(string(neg["fails"]) and checks.get(neg["fails"]) == "pass",
              "错误对照必须指定一个原版通过的检查项")
    variants = cfg["candidates"]
    check(isinstance(variants, list) and variants, "至少声明一个候选")
    seen = {"aa", "negative", "baseline", "final", "inputs"}
    for spec in variants:
        fields(spec, ["id", "patch", "hypothesis"], ["falsifier"])
        key = spec["id"]
        check(string(key) and re.fullmatch("[a-z][a-z0-9_-]*", key) and key not in seen
              and not Path(key).is_reserved(), f"非法或重复候选名 {key!r}")
        check(string(spec["hypothesis"]) and string(spec.get("falsifier", "default")), "请填写候选假设")
        seen.add(key)
        relative(spec["patch"])
    return cfg


def inputs(cfg):
    """任务目录中允许打包和冻结的文件，外部 Git 工程不在其中。"""
    names = {"task.json", *cfg.get("files", [])}
    names.update("project/" + p for p in cfg["project"].get("files", []))
    names.update(c["patch"] for c in cfg["candidates"])
    if "negative" in cfg:
        names.add(cfg["negative"]["patch"])
    paths(sorted(names))
    return sorted(names)
