"""只打包已核查的最小单卡任务。无远端操作，不枚举或复制任何 SSH 和主机配置。"""
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from bridge import VENDOR, check_vendor
from task14157 import ROOT, TASK, POLICY, ARCHIVE, ARCHIVE_HASH, check, input_root, read, sha, verify


def build():
    check_vendor()
    cfg=read(POLICY)
    root=input_root()
    original=verify(root,cfg)
    runner = ["rsi.py","task14157.py","cpu14157.py","bridge.py","worker.py","review.py",
              "tasks/14157.json","vendor/upstream.json","README.md"]
    runner += ["vendor/"+p for p in read(VENDOR/"upstream.json")["blobs"]]
    check(sha((root/ARCHIVE).read_bytes())==ARCHIVE_HASH, "无损输入摘要变化")
    inputs={ARCHIVE} | set(cfg["sources"]) | {"vllm-ascend/"+p for p in original.BLOBS} | {"vllm-ascend/LICENSE"}
    files = {"ascend-infra-rsi/"+name: ROOT/name for name in runner}
    files.update({TASK+"/"+name: root/name for name in inputs})
    folder=ROOT/"dist"
    folder.mkdir(exist_ok=True)
    data={}
    for name,p in sorted(files.items()):
        check(not p.is_symlink() and p.is_file() and p.resolve().is_relative_to(
              ROOT if name.startswith("ascend-infra-rsi/") else root), "打包路径异常 "+name)
        data[name]=p.read_bytes()
    data["SHA256SUMS"]="".join(f"{sha(v)}  {k}\n" for k,v in data.items()).encode()
    archive=folder/"ascend-rsi-14157-a3.zip"
    temp=archive.with_suffix(".partial")
    with zipfile.ZipFile(temp,"w") as z:
        for name,raw in data.items():
            z.writestr(zipfile.ZipInfo(name),raw,compress_type=zipfile.ZIP_STORED if name.endswith(".zip") else zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(temp) as z, tempfile.TemporaryDirectory(dir=folder) as tmp:
        check(not z.testzip() and all(z.read(n)==raw for n,raw in data.items()),"压缩包不完整")
        z.extractall(tmp)
        import os
        env=dict(os.environ,PYTHONUTF8="1")
        env.pop("ASCEND_RSI_TASK",None)
        subprocess.run([sys.executable,"-B","rsi.py","doctor"],cwd=Path(tmp)/"ascend-infra-rsi",
                       env=env,check=True)
    temp.replace(archive)
    digest=sha(archive.read_bytes())
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n",encoding="ascii")
    print(archive,digest)
    return archive


if __name__=="__main__":
    build()
