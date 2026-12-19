# Ascend Infra RSI

Ascend Infra RSI 基于 InferRSI，为昇腾推理系统提供通用的自进化实验框架，面向算子、调度、计算图和通信优化。它把候选生成、独立评测、版本回退和经验复用放在同一套流程中，具体任务通过适配器接入。

**开发状态**　公共版本包含实验控制器、配对评测器和无需加速卡的 CPU 自检。实际硬件和推理框架的支持范围由安装的任务适配器决定。

## 快速开始

需要 Python 3.11 或更高版本。下面的命令只用标准库和仓库内的 InferRSI 模块，无需设备或实验数据。

```bash
python -B rsi.py list
python -B rsi.py replay --task self-check
python -B review.py --task self-check
python -B rsi.py verify --task self-check
python -B -m unittest -v test_stage1
```

`self-check` 是内置的 CPU 自检，使用合成输入验证正常候选与错误候选的处理。预期输出包括 `REJECTED_AS_EXPECTED` 和 `CPU_REPLAY_COMPLETE`。自检不使用真实业务数据，不提供昇腾性能结论。

## 技术边界

| 来源 | 代码落点 | 本版实际作用 |
|---|---|---|
| [InferRSI 固定快照](https://github.com/InferMatrixLab/InferRSI/tree/e1e4b57922a715b53ae09478d2e63aef7fdbe2c2) | `vendor/`、`bridge.py` | 按 Apache-2.0 保留 LICENSE 和五个未改动的 Python 模块，校验 Git blob。直接调用 project_steps、assess_project、paired_statistics、file_lock。本项目实现外层会话，未安装完整 InferRSI 服务或 CLI |
| [EvoKernel](https://github.com/infinigence/EvoInf-EvoKernel) | `rsi.py`、`worker.py` | 借鉴提交隔离、独立执行进程、最佳版本和逐轮台账。每个尝试有前后源码校验和超时，使用项目内非阻塞锁 |
| [ForgeKernel](https://github.com/OpenBMB/ForgeKernel) | `task_api.py`、`review.py` | 每个变更先声明假设与证伪条件。正确性错误先回退，保留反例。后续同后端、同原版的候选优先尝试新代码，将曾出错的同一源码排后 |

这是一套供可信开发者使用的实验环境。哈希检查支持追溯与检测意外修改。同一用户有权重写输出与摘要，进程隔离不提供针对恶意候选的安全沙箱。只运行自行审核的代码。系统不会自动合并或推送提交，也不会修改用户现有 Skill 或任何验收门槛。

## 一个实验怎样进行

1. 读取选定任务的协议，固定原始实现、正确性用例、主指标、对照场景和预算。任务文件的摘要随实验保存。
2. 运行同源码自对照，再注入已知错误。裁判如果没有拒绝错误候选，系统停止后续搜索。
3. 每轮从当前保留的源码生成独立候选。先验证正确性，再交替执行 AB 和 BA，使用 InferRSI 的配对区间判定。异常、缺失证据或对照退化都会阻止晋级。
4. CPU 回放只验证流程和语义。对于已接入 NPU 的任务，获选版本还要在新进程中对比原始基线。框架不会自动合并代码或发布版本。
5. `runs/<运行标识>` 保存实验输入、候选、差异、回执和台账。`knowledge/<任务名>/<运行标识>` 保存经验与复盘。下次实验优先尝试新候选，降低已知错误的优先级。当前策略只重排已声明的候选，不会自行训练模型或修改验收规则。

## 接入任务

适配器把具体框架、卡型和工作负载留在任务目录。团队共享的任务放进 `tasks/<名称>/`，只用于开发的任务放进已忽略的 `local_tasks/<名称>/`。名称使用小写英文字母开头，可包含数字、下划线和连字符。两个目录不得重名。

| 文件或接口 | 职责 |
|---|---|
| [task.json](tasks/self-check/task.json) | 声明后端、测试顺序、计时场景、预热次数、阈值、错误对照与候选假设 |
| [adapter.py](tasks/self-check/adapter.py) | 实现下面的输入、执行、验证和测量接口。额外实现文件在 `files` 中逐一声明 |
| `doctor()`、`source()` | 核验依赖与输入，返回可记录的环境信息和待优化 Python 源码 |
| `setup(backend, folder)`、`bind(path, backend)` | 在工作进程内初始化环境，返回从指定路径加载的可调用函数 |
| `quality(fn, backend)` | 按协议顺序逐条返回包含 `id` 和布尔值 `ok` 的检查结果。逐位比较模式还要报告输入状态、位模式、最大误差与重复执行结果 |
| `measure(fn, backend, tag, warmups, events)` | 按指定场景返回正的微秒样本。当前通用判据以延迟越低越好为目标 |
| `bundle()` | 可选。为离线包提供明确允许导出的输入文件。分享前检查包内数据 |

框架面向四类优化，真正的正确性标准和测量边界需要由对应适配器实现。

| 方向 | 建议对照 | 关键检查 |
|---|---|---|
| 算子 | 固定形状和输入分布 | 精度、尾块、原地语义、实际内核命中 |
| 调度 | 固定到达轨迹和混合负载 | 请求公平性、队列等待、KV 缓存回收 |
| 计算图 | 相同输入下的即时执行与图重放 | 重放命中、重捕获、输出和内存占用 |
| 通信 | 固定拓扑和路由分布 | 全部 rank 的输出、最慢 rank 完成时间、同步顺序 |

## 打包与设备执行

`package` 在 `dist/` 生成指定任务的 ZIP 和 SHA-256，并在独立临时目录中检验解压后的输入。打包命令不会连接设备。只有声明了 `npu` 后端、完成实际设备分配且确认卡空闲的任务，才可在隔离 Linux 容器中启动设备实验。

`python -B rsi.py npu --task <任务名> --lease <分配标识>` 要求标识与环境变量 `ASCEND_RSI_LEASE` 一致。使用非敏感标识，不要填写凭据。该字段不负责分配设备或检测其他租户。项目文件锁只防止同一份工作目录内的并发实验。

## 可选集成

如需在 Codex 中使用，可通过 [项目 Skill](skills/ascend-infra-rsi/SKILL.md) 列出适配器、发起 CPU 回放、核查回执和生成复盘。若将 Skill 单独安装，设置 `ASCEND_RSI_ROOT` 指向仓库根目录。`ASCEND_RSI_PYTHON` 可选择已准备好的任务 Python 环境。

- `$ascend-infra-rsi 列出当前可用的任务和后端`
- `$ascend-infra-rsi 在 CPU 上运行框架自检，确认错误候选被拒绝`
- `$ascend-infra-rsi 查看选定任务最近一次复盘，说明下一轮先验证什么`

命令行入口为 `python -B skills/ascend-infra-rsi/scripts/ascend.py <操作> --task <任务名>`。`doctor` 检查输入，`replay` 运行并复盘，`status` 查看结果，`verify` 重判，`find` 检索经验，`review` 重新生成复盘，`package` 打包。`status`、`verify` 和 `review` 可用 `--run <目录>` 指定已有实验。
