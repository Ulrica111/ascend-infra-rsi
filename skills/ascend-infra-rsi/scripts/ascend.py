"""Ascend Infra RSI 的本地 Skill 入口。默认列出任务，不执行远程操作。"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
if not (PROJECT/"rsi.py").is_file():
    PROJECT = Path(os.environ["ASCEND_RSI_ROOT"]) if os.getenv("ASCEND_RSI_ROOT") else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="list",
                        choices=["list","init","doctor","replay","status","verify","review","find","package"])
    parser.add_argument("--task", default="self-check", help="任务目录名")
    parser.add_argument("--root", type=Path, default=PROJECT)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--template", default="project-check", help="新建任务的模板")
    args = parser.parse_args()
    if args.root is None:
        parser.error("请使用 --root 或设置 ASCEND_RSI_ROOT 指定项目根目录")
    base = args.root.resolve()
    if not (base/"rsi.py").is_file():
        parser.error("未找到 Ascend Infra RSI，请指定 --root")
    py = sys.executable
    if args.action=="replay":
        py = os.getenv("ASCEND_RSI_PYTHON",sys.executable)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", OMP_NUM_THREADS="1",
               MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", CUDA_VISIBLE_DEVICES="-1",
               ASCEND_RT_VISIBLE_DEVICES="")
    def launch(*cmd):
        subprocess.run([py,"-B",*cmd,"--task",args.task], cwd=base, env=env, check=True)
    opt = ["--run",str(args.run.resolve())] if args.run else []
    if opt and args.action not in ("review","verify","status"):
        parser.error("此操作不接受 --run")
    if args.action=="init":
        launch("rsi.py","init","--template",args.template)
    elif args.action=="find":
        launch("review.py","--find")
    elif args.action=="review":
        launch("review.py",*opt)
    elif args.action=="package":
        launch("package.py")
    elif args.action=="replay":
        launch("rsi.py","doctor")
        launch("review.py","--find")
        before=set((base/"runs").glob("*T*Z-cpu"))
        launch("rsi.py","replay")
        new=set((base/"runs").glob("*T*Z-cpu"))-before
        if len(new)!=1:
            sys.exit("未能唯一确定本次运行，请用 review --run 指定实验目录")
        run=str(new.pop())
        launch("rsi.py","verify","--run",run)
        if not (base/"knowledge"/args.task/Path(run).name/"records.json").is_file():
            launch("review.py","--run",run)
    else:
        launch("rsi.py",args.action,*opt)


if __name__=="__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
