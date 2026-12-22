# Ascend Infra RSI

Ascend Infra RSI 是面向昇腾基础设施的通用自进化实验框架。工程通过任务协议提供源码、候选补丁、构建与验收命令。引擎管理独立工作区、正确性检查、配对测量和实验复盘。接入新工程无需注册领域类型或修改核心代码。

**开发状态**　工程协议 2 支持本地 Git 提交和显式文件快照，兼容原有 Python 函数任务。当前由开发者或外部工具提供候选。硬件执行与业务验收依赖任务命令，内置示例仅用 CPU。

## 快速开始

新工程建议使用 Python 3.11+ 和 Git。以下命令创建一个独立的本地任务，验证多文件补丁、错误对照和修复回归。

```bash
python -B rsi.py list
python -B rsi.py init --task my-project
python -B rsi.py doctor --task my-project
python -B rsi.py replay --task my-project
python -B rsi.py verify --task my-project
python -B rsi.py status --task my-project
```

预期错误对照被拒绝，单文件修复仍有一项检查失败，完整修复通过离线检查。用 [工程接入指南](docs/task-protocol.md) 替换模板中的基线、候选和验收程序。

| 可运行示例 | 能力 |
|---|---|
| [project-check](tasks/project-check/task.json) | 已知错误复现、Python 与配置联合修复 |
| [project-batch](tasks/project-batch/task.json) | C 工程构建、自对照、不同方向的多指标配对判定，需 GCC |
| [self-check](tasks/self-check/task.json) | 原有单函数 CPU 自检，保留旧任务入口 |

可直接使用 `python -B rsi.py replay --task project-batch`。运行 `python -B -m unittest -v` 检查两种协议。缺少 GCC 时跳过 C 集成测试。

## 技术边界

| 来源 | 代码落点 | 本版实际作用 |
|---|---|---|
| [InferRSI 固定快照](https://github.com/InferMatrixLab/InferRSI/tree/e1e4b57922a715b53ae09478d2e63aef7fdbe2c2) | `vendor/`、`bridge.py` | 按 Apache-2.0 保留 LICENSE 和五个未改动的 Python 模块，校验 Git blob。直接调用 project_steps、assess_project、paired_statistics、file_lock。本项目实现外层会话，未安装完整 InferRSI 服务或 CLI |
| [EvoKernel](https://github.com/infinigence/EvoInf-EvoKernel) | `rsi.py`、`worker.py` | 借鉴提交隔离、独立执行进程、最佳版本和逐轮台账。每个尝试有前后源码校验和超时，使用项目内非阻塞锁 |
| [ForgeKernel](https://github.com/OpenBMB/ForgeKernel) | `task_api.py`、`review.py` | 每个变更先声明假设与证伪条件。正确性错误先回退，保留反例。后续同后端、同原版的候选优先尝试新代码，将曾出错的同一源码排后 |

这是一套供可信开发者使用的实验环境。哈希检查支持追溯与检测意外修改。同一用户有权重写输出与摘要，进程隔离不提供针对恶意候选的安全沙箱。只运行自行审核的代码。系统不会自动合并或推送提交，也不会修改用户现有 Skill 或任何验收门槛。

## 工程实验流程

1. 固定外部 Git 提交或任务文件快照，检查补丁范围。每个候选都在独立副本中与同一原版比较。
2. 用任务提供的命令构建和检查。修复任务可以指定哪些原版用例必须失败，候选必须全部通过。
3. 若配置测量，先用相同源码进行自对照，再对通过检查的候选执行配对测量。支持多个最大化及最小化目标和退化约束。
4. 记录原始回执、源码摘要、补丁、日志和逐轮判定。工程实验直接生成复盘，CPU 不会晋级或自动写回代码。

## 兼容原有函数任务

1. 读取选定任务的协议，固定原始实现、正确性用例、主指标、对照场景和预算。任务文件的摘要随实验保存。
2. 运行同源码自对照，再注入已知错误。裁判如果没有拒绝错误候选，系统停止后续搜索。
3. 每轮从当前保留的源码生成独立候选。先验证正确性，再交替执行 AB 和 BA，使用 InferRSI 的配对区间判定。异常、缺失证据或对照退化都会阻止晋级。
4. CPU 回放只验证流程和语义。对于已接入 NPU 的任务，获选版本还要在新进程中对比原始基线。框架不会自动合并代码或发布版本。
5. `runs/<运行标识>` 保存实验输入、候选、差异、回执和台账。`knowledge/<任务名>/<运行标识>` 保存经验与复盘。下次实验优先尝试新候选，降低已知错误的优先级。当前策略只重排已声明的候选，不会自行训练模型或修改验收规则。

### 函数适配器接口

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

下表列举部分工程的验证思路，任务协议不限定领域。

| 方向 | 建议对照 | 关键检查 |
|---|---|---|
| 算子 | 固定形状和输入分布 | 精度、尾块、原地语义、实际内核命中 |
| 调度 | 固定到达轨迹和混合负载 | 请求公平性、队列等待、KV 缓存回收 |
| 计算图 | 相同输入下的即时执行与图重放 | 重放命中、重捕获、输出和内存占用 |
| 通信 | 固定拓扑和路由分布 | 全部 rank 的输出、最慢 rank 完成时间、同步顺序 |

## 打包与设备执行

工程任务需用显式文件快照打包，外部 Git 工程默认不导出。`package` 在 `dist/` 生成指定任务的 ZIP 和 SHA-256，并在独立临时目录中检验解压后的输入。打包命令不会连接设备。只有声明了 `npu` 后端、完成实际设备分配且确认卡空闲的任务，才可在隔离 Linux 容器中启动设备实验。

`python -B rsi.py npu --task <任务名> --lease <分配标识>` 要求标识与环境变量 `ASCEND_RSI_LEASE` 一致。使用非敏感标识，不要填写凭据。该字段不负责分配设备或检测其他租户。项目文件锁只防止同一份工作目录内的并发实验。

## 可选集成

如需在 Codex 中使用，可通过 [项目 Skill](skills/ascend-infra-rsi/SKILL.md) 列出适配器、发起 CPU 回放、核查回执和生成复盘。若将 Skill 单独安装，设置 `ASCEND_RSI_ROOT` 指向仓库根目录。`ASCEND_RSI_PYTHON` 可选择已准备好的任务 Python 环境。

- `$ascend-infra-rsi 列出当前可用的任务和后端`
- `$ascend-infra-rsi 在 CPU 上运行框架自检，确认错误候选被拒绝`
- `$ascend-infra-rsi 查看选定任务最近一次复盘，说明下一轮先验证什么`

命令行入口为 `python -B skills/ascend-infra-rsi/scripts/ascend.py <操作> --task <任务名>`。`init` 从模板创建本地工程任务，`doctor` 检查输入，`replay` 运行并复盘，`status` 查看结果，`verify` 重判，`find` 检索经验，`review` 重新生成复盘，`package` 打包。`status`、`verify` 和 `review` 可用 `--run <目录>` 指定已有实验。
