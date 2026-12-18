"""仅用于 #14157 的 CPU 语义回放。按 program id 串行执行源码，耗时不能外推至 NPU。"""
import ast
import numpy as np
import torch

from task14157 import check


class Vector(np.ndarray):
    def to(self, dtype):
        return self.astype(dtype, copy=False)

    def __mul__(self, value):
        # Triton 将 int32 计数乘 FP32 标量的结果保留在 FP32。
        if self.dtype in (np.int32, np.bool_) and isinstance(value, (np.floating, float)):
            return self.astype(np.float32) * np.float32(value)
        return super().__mul__(value)

    __rmul__ = __mul__


class Pointer:
    def __init__(self, tensor, offset=0):
        self.data = tensor.reshape(-1)
        self.offset = offset

    def __add__(self, offset):
        return Pointer(self.data, self.offset + offset)

    def index(self, mask):
        idx = self.offset if mask is None else self.offset[mask]
        if isinstance(idx, int):
            check(0 <= idx < self.data.size, "标量越界")
        else:
            check(not np.any(idx < 0), "不允许负下标")
        return idx


class Operations:
    constexpr = int
    int32 = np.int32
    float32 = np.float32
    @staticmethod
    def where(condition, yes, no):
        return np.where(condition, yes, no).astype(np.float32, copy=False).view(Vector)
    minimum = staticmethod(min)
    maximum = staticmethod(max)
    range = staticmethod(range)

    @staticmethod
    def full(shape, value, dtype):
        return np.full(shape, value, dtype=dtype).view(Vector)

    @staticmethod
    def arange(lo, hi):
        return np.arange(lo, hi, dtype=np.int32).view(Vector)

    @staticmethod
    def cdiv(a, b):
        return (a + b - 1) // b

    def program_id(self, dim):
        check(dim == 0, "仅支持一维 grid")
        return self.pid

    @staticmethod
    def load(ptr, mask=None, other=0):
        values = ptr.data[ptr.index(mask)]
        if mask is None:
            return values.item() if values.ndim == 0 else values.view(Vector)
        out = np.full(mask.shape, other, dtype=ptr.data.dtype).view(Vector)
        out[mask] = values
        return out

    @staticmethod
    def store(ptr, values, mask):
        ptr.data[ptr.index(mask)] = values[mask]


def compile_cpu(path, workers=48):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    kernel = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_penalties_kernel")
    kernel.decorator_list = []
    wrapper = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "apply_penalties")
    block = next(n for n in tree.body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", None) == "VOCAB_BLOCK_SIZE")
    tree.body = [block, kernel, wrapper]
    ops = Operations()
    env = dict(torch=torch, tl=ops, triton=ops, get_vectorcore_num=lambda: workers)
    exec(compile(tree, str(path), "exec"), env)
    fn = env["_penalties_kernel"]

    class Launch:
        def __getitem__(self, grid):
            check(grid == (workers,), "未覆盖的 grid")
            def launch(*args, **kwargs):
                def pack(x):
                    if not torch.is_tensor(x):
                        return x
                    check(x.is_contiguous(), "CPU 回放只支持连续输入")
                    return Pointer((x.float() if x.dtype == torch.bfloat16 else x).numpy())
                packed = [pack(x) for x in args]
                for ops.pid in range(grid[0]):
                    fn(*packed, **kwargs)
                if args[0].dtype == torch.bfloat16:
                    args[0].copy_(torch.from_numpy(packed[0].data).view_as(args[0]))
            return launch

    env["_penalties_kernel"] = Launch()
    return env["apply_penalties"]
