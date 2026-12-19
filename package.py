"""仅打包控制器、已注册任务及适配器声明的只读输入。"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from bridge import VENDOR, check_vendor
from task_api import ROOT, DEFAULT, adapter, config, task_files, check, read, sha


def build(name=DEFAULT):
    check_vendor()
    config(name)
    task=adapter(name)
    task.doctor()
    runner = ["rsi.py","task_api.py","bridge.py","worker.py","review.py",
              "vendor/upstream.json","README.md"]
    runner += ["vendor/"+p for p in read(VENDOR/"upstream.json")["blobs"]]
    runner += list(task_files(name))
    files = {"ascend-infra-rsi/"+s:(ROOT,ROOT/s) for s in runner}
    for relative, pair in getattr(task,"bundle",lambda: {})().items():
        check(relative and not Path(relative).is_absolute() and ".." not in Path(relative).parts
              and "\\" not in relative and ":" not in relative,"非法导出文件名")
        files["data/"+relative] = pair
    folder=ROOT/"dist"
    folder.mkdir(exist_ok=True)
    data={}
    for key,(root,p) in sorted(files.items()):
        check(not p.is_symlink() and p.is_file() and p.resolve().is_relative_to(root.resolve()),
              "打包路径异常 "+key)
        data[key]=p.read_bytes()
    data["SHA256SUMS"]="".join(f"{sha(v)}  {k}\n" for k,v in data.items()).encode()
    archive=folder/f"ascend-rsi-{name}.zip"
    temp=archive.with_suffix(".partial")
    with zipfile.ZipFile(temp,"w") as z:
        for key,raw in data.items():
            z.writestr(zipfile.ZipInfo(key),raw,compress_type=zipfile.ZIP_STORED if key.endswith(".zip") else zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(temp) as z, tempfile.TemporaryDirectory(dir=folder) as tmp:
        check(not z.testzip() and all(z.read(n)==raw for n,raw in data.items()),"压缩包不完整")
        z.extractall(tmp)
        env=dict(os.environ,PYTHONUTF8="1")
        env.pop("ASCEND_RSI_TASK",None)
        subprocess.run([sys.executable,"-B","rsi.py","doctor","--task",name],cwd=Path(tmp)/"ascend-infra-rsi",
                       env=env,check=True)
    temp.replace(archive)
    digest=sha(archive.read_bytes())
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n",encoding="ascii")
    print(archive,digest)
    return archive


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--task",default=DEFAULT)
    build(cli.parse_args().task)
