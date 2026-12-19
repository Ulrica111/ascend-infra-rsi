"""不依赖设备或第三方库的控制器自检。"""
from pathlib import Path
from time import perf_counter_ns

from task_api import check, load_module, sha

FILE = Path(__file__).with_name("baseline.py")
CHECKS = [
    ("empty", (), 1, 0),
    ("exact", (2, 3), 5, 2),
    ("overflow", (4, 4), 7, 1),
    ("fifo", (8, 1), 3, 0),
]
INPUTS = {"mixed": (3, 11, 1, 9, 5, 2) * 128, "short": (1, 2, 3) * 24}


def source():
    return FILE.read_text(encoding="utf-8")


def doctor():
    compile(source(),str(FILE),"exec")
    return {"source_sha256":sha(source().encode()), "checks":len(CHECKS), "devices_accessed":False}


def setup(backend, folder):
    check(backend=="cpu", "自检仅支持 CPU")
    return doctor()


def bind(path, backend):
    return load_module("self_check_"+path.stem,path).admit


def quality(fn, backend):
    for tag, lengths, budget, expected in CHECKS:
        actual = fn(lengths,budget)
        yield {"id":tag,"ok":actual==expected,"actual":actual,"expected":expected}


def measure(fn, backend, tag, warmups, events):
    lengths = INPUTS[tag]
    budget = sum(lengths)//2
    for _ in range(warmups):
        fn(lengths,budget)
    values = []
    for _ in range(events):
        started = perf_counter_ns()
        for _ in range(32):
            fn(lengths,budget)
        values.append((perf_counter_ns()-started)/32000)
    return values
