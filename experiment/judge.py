"""实时执行和离线重判共享同一条判定路径。"""
from bridge import project
from task_api import check
from .protocol import fields, number


def cases(payload, expected):
    fields(payload, ["checks"], ["details"])
    values = payload["checks"]
    check(isinstance(values, dict) and values.keys() == expected.keys()
          and all(type(v) is bool for v in values.values()), "检查项缺失、多余或未返回布尔值")
    return values


def statistics(metric, left, right, noise):
    direction = metric["direction"]
    lower = direction == "minimize"
    gain = metric.get("min_improvement_pct", 0)
    report = project.paired_statistics(
        left, right, direction=direction, min_improvement_pct=gain,
        point_gate_passed=False, decides=True)
    bounds = report.get("interval")
    passed = False
    if bounds and noise is not None:
        delta = noise / 100
        lo, hi = (1/(1+delta), 1/(1-delta)) if lower else (1-delta, 1+delta)
        passed = bounds[0] >= lo and bounds[1] <= hi
    elif bounds and "max_regression_pct" in metric:
        delta = metric["max_regression_pct"] / 100
        passed = bounds[0] >= (1/(1+delta) if lower else 1-delta)
    elif bounds:
        passed = report["gate_relation"] == "above_gate"
    return dict(passed=passed, interval=bounds, direction=direction, unit=metric["unit"],
                median_speedup=report.get("median_speedup"), status=report["status"])


def paired(profile, step, aa):
    metrics = profile["metrics"]
    settings = dict(quality_command=profile["check"], measure_command=profile["measure"],
                    warmups=profile.get("warmups", 0), repetitions=profile["pairs"])
    samples = {side: {k: [] for k in metrics} for side in ("baseline", "candidate")}
    for item in project.project_steps(settings):
        if item["phase"] == "quality":
            continue
        phase = "warmup" if item["phase"] == "warmup" else "measure"
        payload = step(item["id"], phase, item["side"])
        fields(payload, ["metrics"], ["details"])
        values = payload["metrics"]
        check(isinstance(values, dict) and values.keys() == metrics.keys() and
              all(number(v) and v > 0 for v in values.values()), "测量需返回所有指标的有限正数")
        if phase == "measure":
            for key, value in values.items():
                samples[item["side"]][key].append(value)
    noise = profile.get("aa_noise_pct", 3) if aa else None
    return {key: statistics(metric, samples["baseline"][key], samples["candidate"][key], noise)
            for key, metric in metrics.items()}


def evaluate(cfg, backend, spec, step):
    profile = cfg["profiles"][backend]
    expected = cfg["checks"]
    row = {"id": spec["id"], "hypothesis": spec["hypothesis"]}

    def decision(action, reason):
        return dict(row, action=action, reason=reason)

    for side in ("baseline", "candidate"):
        if "build" in profile:
            check(step("build-" + side, "build", side) == {"built": True}, "构建回执无效")
        actual = cases(step("check-" + side, "check", side), expected)
        row[side] = actual
        if side == "baseline":
            incorrect = [k for k, v in expected.items() if v != "any" and actual[k] != (v == "pass")]
            if incorrect:
                return decision("STOP_BASELINE", "基线未复现预期 " + ", ".join(incorrect))

    failed = [k for k, passed in row["candidate"].items() if not passed]
    if spec["id"] == "negative":
        if spec["fails"] in failed:
            return decision("REJECTED_AS_EXPECTED", "错误对照被指定用例拒绝")
        return decision("STOP_BAD_JUDGE", "指定检查未发现已知错误")
    aa = spec["id"] == "aa"
    if failed:
        return decision("STOP_BASELINE" if aa else "ROLLBACK_QUALITY",
                        "检查失败 " + ", ".join(failed))
    if "measure" in profile:
        metrics = row["metrics"] = paired(profile, step, aa)
        unsafe = [k for k, v in metrics.items() if not v["passed"]]
        if aa:
            if unsafe:
                return decision("CPU_NOISY" if backend == "cpu" else "STOP_DRIFT",
                                "自对照波动 " + ", ".join(unsafe))
            return decision("AA_OK", "自对照通过")
        if unsafe:
            return decision("NO_SELECTION", "未证实满足阈值 " + ", ".join(unsafe))
    if backend == "cpu":
        return decision("DIAGNOSTIC_ONLY", "离线检查通过，仅供诊断")
    return decision("SCREEN_PASS", "通过本轮筛选，仍需独立验收")
