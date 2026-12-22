"""从当前隔离工作区读取源码和配置，评测程序保存在工作区以外。"""
import json
import os
from pathlib import Path
import runpy

reserve = runpy.run_path("allocation.py")["reserve"]
alignment = json.loads(Path("defaults.json").read_text(encoding="utf-8"))["alignment"]
checks = {
    "zero": reserve(0, 16) == 0,
    "aligned": reserve(32, 16) == 32,
    "tail": reserve(17, 16) == 32,
    "default_alignment": alignment == 16,
}
Path(os.environ["RSI_RESULT"]).write_text(json.dumps({"checks": checks}), encoding="utf-8")
