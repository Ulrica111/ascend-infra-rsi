"""只从明确列出的文件或本地 Git 提交创建独立副本。"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from task_api import ROOT, check, read, sha, task_dir
from .protocol import inputs, relative


def digest(value):
    return sha(json.dumps(value, sort_keys=True, ensure_ascii=False,
                          allow_nan=False, separators=(",", ":")).encode())


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def regular(root, name):
    path = root / relative(name)
    check(path.resolve().is_relative_to(root.resolve()) and path.is_file() and not path.is_symlink(),
          f"任务文件缺失、越界或为链接 {name}")
    return path


def manifest(root):
    result = {}
    for p in sorted(root.rglob("*")):
        name = relative(p.relative_to(root).as_posix())
        check(not p.is_symlink(), f"不接受符号链接 {name}")
        if not p.is_dir():
            check(p.is_file(), f"异常文件 {name}")
            result[name] = file_hash(p)
    return result


def git(folder, *args, data=None, output=subprocess.PIPE):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CEILING_DIRECTORIES=str(folder.parent), GIT_TERMINAL_PROMPT="0",
               GIT_NO_LAZY_FETCH="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    cmd = ["git", "-c", "core.autocrlf=false", *args]
    try:
        res = subprocess.run(cmd, cwd=folder, env=env, input=data, stdout=output,
                             stderr=subprocess.PIPE, timeout=300)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Git 操作超时") from exc
    check(res.returncode == 0, f"Git {args[0]} 失败 " + res.stderr.decode(errors="replace")[-1000:])
    return res.stdout


def export_git(src, folder, dest):
    repo = (folder / src["git"]).resolve()
    rev = src["commit"]
    check(repo.is_dir(), f"找不到本地工程 {repo}")
    check(git(repo, "rev-parse", "--show-toplevel").decode().strip().replace("\\", "/").casefold()
          == repo.as_posix().casefold(), "git 需指向仓库根目录")
    check(git(repo, "cat-file", "-t", rev).strip() == b"commit", "基线必须是 commit")
    tree = git(repo, "ls-tree", "-rz", rev)
    check(not any(item.startswith(b"160000 ") for item in tree.split(b"\0")),
          "请将子模块导出成普通文件快照并显式列出")
    with tempfile.TemporaryFile() as stream:
        git(repo, "archive", "--format=tar", rev, output=stream)
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:") as tar:
            for item in tar:
                path = dest / relative(item.name)
                if item.isdir():
                    continue
                check(item.isfile(), f"需要普通文件快照 {item.name}")
                path.parent.mkdir(exist_ok=True, parents=True)
                with tar.extractfile(item) as data, path.open("xb") as target:
                    shutil.copyfileobj(data, target)
                path.chmod(0o755 if item.mode & 0o111 else 0o644)


def changes(before, after, editable):
    changed = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
    check(changed, "候选没有改变任何工程文件")
    for name in changed:
        check(any(name.startswith(p) if p.endswith("/") else p == name for p in editable),
              f"补丁超出 editable 范围 {name}")
    return changed


@dataclass
class Workspace:
    task: Path
    source: Path
    files: dict
    base: dict

    def copy(self, dest, cfg, patch=None):
        shutil.copytree(self.source, dest)
        if not patch:
            return self.base, []
        # 在不属于任何 Git 仓库的临时副本中应用，禁止修改父仓库的索引。
        git(dest, "apply", "--whitespace=nowarn", "-", data=(self.task / patch).read_bytes())
        after = manifest(dest)
        return after, changes(self.base, after, cfg["editable"])

    def verify(self):
        check(self.files == manifest(self.task), "实验中任务文件被修改")


@contextmanager
def frozen(cfg):
    folder = task_dir(cfg["task"])
    cache = ROOT / ".cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        root = Path(temp).resolve()
        task = root / "task"
        for name in inputs(cfg):
            path = regular(folder, name)
            (task / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, task / name)
        check(read(task / "task.json") == cfg, "任务配置在冻结期间变化")
        if "git" in cfg["project"]:
            source = root / "source"
            source.mkdir()
            export_git(cfg["project"], folder, source)
        else:
            source = task / "project"
            check(sorted(manifest(source)) == sorted(cfg["project"]["files"]),
                  "工程目录中存在未列入 project.files 的输入")
        base = manifest(source)
        check(base, "基线为空")
        yield Workspace(task, source, manifest(task), base)


def doctor(cfg):
    with frozen(cfg) as ws:
        for profile in cfg["profiles"].values():
            for phase in ("build", "check", "measure"):
                for arg in profile.get(phase, []):
                    if arg.startswith("{task}/"):
                        regular(ws.task, arg.removeprefix("{task}/"))
        edits = {}
        specs = list(cfg["candidates"])
        if "negative" in cfg:
            specs.insert(0, dict(cfg["negative"], id="negative"))
        for spec in specs:
            with tempfile.TemporaryDirectory(dir=ws.task.parent) as temp:
                _, edits[spec["id"]] = ws.copy(Path(temp) / "trial", cfg, spec["patch"])
        return dict(protocol=2, source_sha256=digest(ws.base), files=len(ws.base),
                    changes=edits, commands_executed=False)
