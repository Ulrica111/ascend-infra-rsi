"""#14157 的数据、依赖与候选生成。只接受冻结的基线，源码不写回任务仓库。"""
import ast
import csv
import hashlib
import io
import zipfile
import importlib.util
import json
import os
from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parent
TASK = "12月任务-vllm-ascend-apply_penalties-14157"
KERNEL = "vllm-ascend/vllm_ascend/worker/v2/sample/penalties.py"
CASES = "14157-验收与实验用例表.csv"
ACC = "14157-A3-精度基线.csv"
SNAP = "A3-original-20261218"
GPU = "RTX5060-14157/comparison.csv"
ARCHIVE = "H20-14157/snapshots.zip"
ARCHIVE_HASH = "4e9bf7a4e09eee747efd9afa712e8c63ad9eb35e77a6a027de2efb6ec87eae81"
POLICY = ROOT / "tasks" / "14157.json"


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


def table(file, key="编号"):
    with file.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    data = {x[key]: x for x in rows}
    check(len(data) == len(rows) and rows, "重复或空数据 " + str(file))
    return data


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def input_root():
    return Path(os.getenv("ASCEND_RSI_TASK", ROOT.parent / TASK)).resolve()


def verify(root, cfg):
    for file, digest in cfg["sources"].items():
        check(sha((root/file).read_bytes().replace(b"\r\n", b"\n")) == digest, "输入失配 " + file)
    original = load_module("rsi_baseline", root/"baseline.py")
    check(original.COMMIT == cfg["commit"] and len(original.cases()) == 72, "基线版本或矩阵不一致")
    data = table(root / CASES)
    expected = {f"{p}-{i+1:02}" for p,n in [("OP",24),("ACC",48),("EDGE",12),("E2E",36)] for i in range(n)}
    check(set(data) == expected, "120 个用例不完整")
    return original


def history(root):
    gpu = table(root/GPU, "case")
    check(set(gpu) == {f"ACC-{i+1:02}" for i in range(48)}, "GPU 对照缺失")
    return {"default_gpu_bitwise_matches": sum(int(x["different"]) == 0 for x in gpu.values()),
            "default_gpu_above_1e-5": sum(int(x["above_1e-5"]) for x in gpu.values()),
            "fusion_off_matches": sum(int(x["no_fusion_diff"]) == 0 for x in gpu.values()),
            "cases": len(gpu), "evidence": GPU}


def source(root):
    return (root/KERNEL).read_text(encoding="utf-8")


def variant(parent, item):
    old, new = item["old"], item["new"]
    check(parent.count(old) == 1 and old != new, "候选无法唯一应用")
    out = parent.replace(old, new)
    ast.parse(out)
    return out


def ref_module(original):
    import torch
    import numpy as np
    # 从已校验仓库测试中仅加载纯 CPU 函数，避免导入设备插件。
    path = original.SRC / original.TEST / "test_penality.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    keep = {"pack_prompt_bin_mask", "unpack_prompt_bin_mask", "pytorch_apply_penalties", "create_test_data"}
    tree.body = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name in keep]
    check({f.name for f in tree.body} == keep, "原版参考函数缺失")
    ref = types.ModuleType("rsi_cpu_ref")
    ref.torch, ref.np = torch, np
    exec(compile(tree, str(path), "exec"), ref.__dict__)
    return ref


def restore(path, tag):
    """还原原任务 H20-14157 中去重打包的 A3 .pt，输出段为输入的异或差。"""
    import numpy as np
    with zipfile.ZipFile(path) as archive:
        header = archive.read(tag+".header")
        layout = json.loads(archive.read(tag+".json"))
        check(len(layout) == 10, "无损快照布局错误")
        out = io.BytesIO()
        offset = 0
        for n,(gap,key) in enumerate(layout):
            out.write(header[offset:offset+gap])
            offset += gap
            chunk = archive.read("pieces/"+key)
            if n==0:
                first = chunk
            if n==9:
                chunk = np.bitwise_xor(np.frombuffer(chunk,np.uint8),np.frombuffer(first,np.uint8)).tobytes()
            out.write(chunk)
        out.write(header[offset:])
        return out.getvalue()


def cases(root, original, ref, torch, *, snapshots):
    if not snapshots:
        check(sha((root/ARCHIVE).read_bytes()) == ARCHIVE_HASH, "压缩输入摘要失配")
    index = {x.split()[1]: x.split()[0] for x in (root/SNAP/"SHA256SUMS").read_text().splitlines()}
    hashes = table(root/ACC)
    for i in range(1,49):
        tag = f"ACC-{i:02}"
        name = tag+".pt"
        raw = (root/SNAP/name).read_bytes() if snapshots else restore(root/ARCHIVE,tag)
        check(sha(raw) == index[name], "快照摘要失配 " + tag)
        saved = torch.load(io.BytesIO(raw), weights_only=True, map_location="cpu")
        host, recorded = saved["inputs"], saved["original"]
        del raw
        oracle = ref.pytorch_apply_penalties(host[0].clone(), *host[1:])
        bits = oracle.contiguous().view(torch.uint8)
        check(sha(bits.numpy().tobytes()) == hashes[tag]["原始输出张量SHA256"], "历史输出摘要失配 " + tag)
        check(torch.equal(bits, recorded.contiguous().view(torch.uint8)), "A3 原版与 CPU 不一致 " + tag)
        yield tag, host, oracle


def edge_cases(torch, ref):
    # 合成附加诊断，独立命名，避免代替原矩阵中的 EDGE 验收。
    for v in (31, 32, 33, 4095, 4096, 4097, 151936):
        data = list(ref.create_test_data(num_tokens=16, num_status=2, vocab_size=v,
                    num_speculative_tokens=7, dtype=torch.float32, seed=7, device="cpu",
                    spec_decode_groups=True, penalty_config=(1.1, 0.1, 0.1)))
        data[2][:8] = v-1
        data[2][8:] = 0
        data[4][1], data[5][1], data[6][1] = 1., 0., 0.
        yield f"repeat-{v}", data, ref.pytorch_apply_penalties(data[0].clone(), *data[1:])


def kernel(path, backend):
    if backend == "cpu":
        from cpu14157 import compile_cpu
        return compile_cpu(path)
    module = load_module("rsi_" + path.stem + "_" + sha(path.read_bytes())[:12], path)
    check(Path(module.__file__).resolve() == path.resolve(), "NPU 导入未命中")
    return module.apply_penalties
