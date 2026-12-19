"""按输入顺序返回给定 token 预算能容纳的最长请求前缀长度。"""


def admit(lengths, budget):
    total = 0
    for i, length in enumerate(lengths):
        if total + length > budget:
            return i
        total += length
    return len(lengths)
