"""以工程目录为 cwd 的外部命令协议。每个步骤有独立日志与 JSON 回执。"""
import os
import signal
import subprocess
import sys
import time

from task_api import check, dump, read
from .workspace import digest, file_hash, regular


def run_process(argv, cwd, env, log, timeout):
    with log.open("xb") as stream:
        with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              stdout=stream, stderr=subprocess.STDOUT,
                              start_new_session=os.name == "posix") as child:
            try:
                code = child.wait(timeout=timeout)
            except BaseException as exc:
                if os.name == "posix":
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    child.kill()
                child.wait()
                if isinstance(exc, subprocess.TimeoutExpired):
                    raise ValueError(f"命令超时 {timeout}s，详见 {log}") from exc
                raise
    check(code == 0, f"命令退出码 {code}，详见 {log}")


class Commands:
    def __init__(self, profile, backend, task, work, folder, sources):
        self.profile = profile
        self.backend = backend
        self.task = task
        self.work = work
        self.folder = folder
        self.sources = sources

    def __call__(self, step, phase, side):
        cwd = self.work / side
        prefix = self.folder / step
        result = prefix.with_suffix(".json")
        log = prefix.with_suffix(".log")
        check(not result.exists(), "步骤回执不应预先存在")
        env = {k: v for k, v in os.environ.items() if not k.startswith("RSI_")}
        env.update(self.profile.get("env", {}))
        env.update(RSI_TASK_DIR=str(self.task), RSI_WORKSPACE=str(cwd), RSI_RESULT=str(result),
                   RSI_SIDE=side, RSI_BACKEND=self.backend, RSI_PHASE=phase, RSI_STEP=step,
                   RSI_SOURCE_SHA256=self.sources[side], PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        if self.backend == "cpu":
            env.update(CUDA_VISIBLE_DEVICES="-1", ASCEND_RT_VISIBLE_DEVICES="")
            env.pop("ASCEND_RSI_LEASE", None)
        key = "measure" if phase == "warmup" else phase
        argv = [s.replace("{python}", sys.executable).replace("{task}", str(self.task))
                .replace("{workspace}", str(cwd)) for s in self.profile[key]]
        start = time.monotonic()
        run_process(argv, cwd, env, log, self.profile["timeout_s"])
        if phase == "build":
            dump(result, {"built": True})
        check(result.is_file() and not result.is_symlink(), f"{step} 没有写入 RSI_RESULT")
        dump(prefix.with_suffix(".receipt.json"), dict(
            step=step, phase=phase, side=side, backend=self.backend, source=self.sources[side],
            command=digest(self.profile[key]), result=file_hash(result),
            elapsed_s=round(time.monotonic() - start, 4)))
        return read(result)


def preserved(folder, profile, backend, sources):
    """重判仅读取原始结果，不加载任务代码。"""
    def lookup(step, phase, side):
        key = "measure" if phase == "warmup" else phase
        receipt = read(regular(folder, step + ".receipt.json"))
        result = regular(folder, step + ".json")
        for k, value in dict(step=step, phase=phase, side=side, backend=backend,
                             source=sources[side], command=digest(profile[key]),
                             result=file_hash(result)).items():
            check(receipt[k] == value, f"步骤 {step} 的 {k} 不匹配")
        regular(folder, step + ".log")
        return read(result)
    return lookup
