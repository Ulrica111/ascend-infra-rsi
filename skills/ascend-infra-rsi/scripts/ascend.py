"""提供给 Codex 的 #14157 入口。默认只检查，任何操作都不会访问远端。"""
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
    parser.add_argument("action", nargs="?", default="doctor",
                        choices=["doctor","replay","status","verify","review","find","package"])
    parser.add_argument("--root", type=Path, default=PROJECT)
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    if args.root is None:
        parser.error("请使用 --root 或设置 ASCEND_RSI_ROOT 指定项目根目录")
    base = args.root.resolve()
    if not (base/"rsi.py").is_file():
        parser.error("未找到 Ascend Infra RSI，请指定 --root")
    py = sys.executable
    if args.action=="replay":
        local = base.parent/"12月任务-vllm-ascend-apply_penalties-14157"/".verify-cpu"/"Scripts"/"python.exe"
        if local.is_file():
            py = str(local)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", OMP_NUM_THREADS="1",
               MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", CUDA_VISIBLE_DEVICES="-1",
               ASCEND_RT_VISIBLE_DEVICES="")
    def launch(*cmd):
        subprocess.run([py,"-B",*cmd], cwd=base, env=env, check=True)
    opt = ["--run",str(args.run.resolve())] if args.run else []
    if opt and args.action not in ("review","verify","status"):
        parser.error("此操作不接受 --run")
    if args.action=="find":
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
        launch("review.py","--run",run)
    else:
        launch("rsi.py",args.action,*opt)


if __name__=="__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
