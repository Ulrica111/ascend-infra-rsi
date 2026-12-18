# Ascend Infra RSI · #14157 单算子试点

这一版支持 [vLLM-Ascend #14157](https://github.com/vllm-project/vllm-ascend/issues/14157) 的 `apply_penalties`。它从指定原版生成隔离的候选副本，用 InferRSI 的原生配对评测器读取实测回执，保存每一步并按上轮证据安排候选。默认只用 CPU。框架服务、调度、图和 HCCL 尚未接入。所有运行都保留源仓库原状。

## 克隆后先检查评测器

需要 Python 3.11 或更高版本。下面的命令只用标准库和仓库内的 InferRSI 模块，无需设备或实验数据。

```bash
python -B -c "from bridge import check_vendor; check_vendor()"
python -B -m unittest -v test_stage1
```

**公开仓库仅包含代码与任务配置。** 完整回放还需要配套的本地 #14157 任务目录。请通过 `ASCEND_RSI_TASK` 指定它，文件名及校验值见 [任务清单](tasks/14157.json)。该目录需要有匹配版本的 vllm-ascend 源码、baseline.py、测试表、参考结果和原始 A3 快照。CPU 回放读取 `A3-original-20261218/ACC-01.pt` 至 `ACC-48.pt`。打包另需 `H20-14157/snapshots.zip`。没有配套文件时，`doctor`、`replay` 和 `package` 无法完整运行。全新克隆可运行 6 项测试，依赖本地任务或实验回执的 4 项会显示跳过。

## 从 Codex 使用

[Skill 入口](skills/ascend-infra-rsi/SKILL.md) 可直接在仓库中使用。单独安装 Skill 后，可通过 `ASCEND_RSI_ROOT` 指定本仓库的绝对路径。加载 `$ascend-infra-rsi` 后可以输入下面的任一请求。

- `$ascend-infra-rsi 查看 #14157 最近一次复盘和未完成验证，不启动新实验`
- `$ascend-infra-rsi 离线重跑 #14157，检查两个候选和故障注入结果`
- `$ascend-infra-rsi 根据 #14157 的失败样本提出一个新候选，先仅做 CPU 语义回放`
- `$ascend-infra-rsi 生成 #14157 单卡离线包，不连接设备`

不通过对话时，进入本项目根目录执行以下命令。Windows 用 UTF-8 终端。入口对 replay 自动选择相邻任务下的 `.verify-cpu/Scripts/python.exe`，本次为 PyTorch 2.10.0+cpu。其他机器需要 Python 3.11+、CPU PyTorch、NumPy 和相同的任务输入文件。`ASCEND_RSI_TASK` 可指向另一个完整任务目录。

```powershell
$env:PYTHONUTF8='1'
$entry = 'skills/ascend-infra-rsi/scripts/ascend.py'
python -B $entry doctor
python -B $entry status
python -B $entry find
python -B $entry verify
python -B $entry replay
python -B $entry package
python -B -m unittest -v test_stage1
```

`doctor` 核对源码、协议和用例清单，不探测设备。`status` 读最新实验，`find` 提供最近已核验的 CPU 经验。`verify` 重算实验文件摘要并从回执重新调用原评测器。`review` 额外核对版本链、动作和台账后生成复盘。后三个涉及指定实验的命令 `status`、`verify`、`review` 可带 `--run <实验目录>`。运行全部 10 项测试需要完整任务目录和至少一次已完成的 CPU 回放。

## 技术边界

| 来源 | 代码落点 | 本版实际作用 |
|---|---|---|
| [InferRSI 固定快照](https://github.com/InferMatrixLab/InferRSI/tree/e1e4b57922a715b53ae09478d2e63aef7fdbe2c2) | `vendor/`、`bridge.py` | 按 Apache-2.0 保留 LICENSE 和五个未改动的 Python 模块，校验 Git blob。直接调用 project_steps、assess_project、paired_statistics、file_lock。本项目实现外层会话，未安装完整 InferRSI 服务或 CLI |
| [EvoKernel](https://github.com/infinigence/EvoInf-EvoKernel) | `rsi.py`、`worker.py` | 借鉴提交隔离、独立执行进程、最佳版本和逐轮台账。每个尝试有前后源码校验和超时，使用项目内非阻塞锁 |
| [ForgeKernel](https://github.com/OpenBMB/ForgeKernel) | `tasks/14157.json`、`review.py` | 每个变更先声明假设与证伪条件。正确性错误先回退，保留反例。后续同后端、同原版的候选优先尝试新代码，将曾出错的同一源码排后 |

这是一套供可信开发者使用的实验环境。哈希检查支持追溯与检测意外修改。同一用户有权重写输出与摘要，进程隔离不提供针对恶意候选的安全沙箱。只运行自行审核的代码。系统不会自动合并或推送提交，也不会修改用户现有 Skill 或任何验收门槛。

## 一个实验怎样进行

1. 核对 `fdc6fdf55b4445169b76b0cd87521e63c6cff216` 对应的四个 Git 文件对象、输入表和历史摘要。原任务的 120 个计划项包含 36 个服务用例，单算子试点不声称完成全部 120 项。
2. 原始 A 与相同代码做自对照。独立的故障注入版本故意丢掉前序草稿，必须在正确性阶段被拒绝。系统不向当前环境部署该版本。
3. 初始候选 `tile2048` 将词表块从 4096 减为 2048。`draft_sum` 分开计算草稿增量与历史计数。每轮基于当前父版本应用一处变更。CPU 不更新 A3 父版本。NPU 候选只有实际通过配对评估与负面对照才进入下一轮，末尾新进程与原始 A 重新配对。
4. 比较 48 个 ACC 用例、7 个额外合成边界，包括重复草稿、未开启请求、词表 31/32/33、4095/4096/4097 与 151936。检查输出位模式和只读输入。附加边界不是原表中全部 12 个 EDGE 测试。NPU 路径还重复运行检查稳定性。
5. `runs/<id>` 内保存 protocol、summary、ledger.jsonl、SHA256.json，以及逐轮 plan、change.diff、源码、回执和 assessment。`knowledge/14157/<id>` 保存记录与复盘。历史按后端分开。候选模板位于 `tasks/14157.json`，可增加合法唯一的 id、唯一可替换的 old/new、hypothesis 和 falsifier。保持不同候选在父版本上仍能唯一应用。控制器默认两个候选，每次最多六个。相同输入和候选只在需要复现时重跑。

**CPU 回放的含义。** `cpu14157.py` 只实现本任务使用的一部分 Triton 操作，按原 wrapper 和 kernel 函数体串行解释 48 个程序。逐个验证历史 .pt 的 SHA-256，使用限制反序列化，检查独立 CPU 参考、A3 历史原版与候选输出。CPU 用较小的 OP-15 和 OP-13/16 做六对 AB/BA 流程检验，预热一次。CPU 报告的倍率和 InferRSI 性能判定只描述解释器，不可用来排序 A3 候选。它不能证明编译成功、设备并行无竞争或实际加速。

**完整验收仍需补充。** 历史默认 GPU 与原版 A3 有 24/48 组逐位一致，8,813 个元素绝对误差超过 1e-5。关闭 GPU 浮点融合的 48/48 是诊断依据，不能替代默认 GPU 的正式口径。另需补足真机时间线、完整目标版本、端到端输出与服务指标，本控制器的 `task_accepted` 始终为 false。

## A3 单卡包

`package` 在 `dist/` 生成 ZIP 和 SHA-256，按文件白名单封装，解压到独立临时目录后执行 doctor。包内没有私钥、连接信息、模型、设备配置、独立的 .pt 文件、整个仓库或本机虚拟环境。包含执行所需的快照源码、测试表、参考结果摘要、评测器、本说明和约 105 MB 的无损合成测试输入及原始输出压缩包。解压后的两个同级目录请保持原名。

仅在已分配独占空闲设备的隔离 Linux A3 容器内执行以下步骤。需要预装匹配的 torch、torch_npu、CANN、Triton-Ascend、vLLM、vllm-ascend、pytest 和 NumPy。原版材料来自 A3 Ascend910_9382、CANN 9.2.0、torch 2.10.0、预装 vLLM 0.30.0 系列，以实际回执为准。单个逻辑设备 `npu:0`，TP1。必须由调度系统或设备持有人提前确保该逻辑卡可独占，保留平台设备映射。

```bash
sha256sum -c SHA256SUMS
cd ascend-infra-rsi
python -B rsi.py doctor
# 由外层已授权分配流程提供非敏感的 ASCEND_RSI_LEASE 标识。未设置会停止。
python -B rsi.py npu --lease "${ASCEND_RSI_LEASE:?missing allocation}"
python -B rsi.py verify
python -B review.py --backend npu
```

租约字段是显式确认标识，不具备跨作业抢占检测或实际资源分配能力，不能填写凭据。入口不会连接 SSH、创建云实例、杀其他任务或变更系统依赖。NPU 模式从内嵌无损快照包逐组还原 48 个 ACC 的原始输入与输出，先对 .pt 校验 SHA-256，再核对独立 CPU 输出及历史 A3 结果。不能假定不同平台相同随机种子一定生成同一张量。OP 计时数据仍在目标机用相同参数生成，两侧共用同一批输入。若软件栈变化使其不一致，应新建经审核的基线，不能绕过校验。

NPU 模式以 OP-03 为主、OP-01/02/04 为约束，10 对交替测量，每侧每对 27 次 Event 取中位数，首次预热 12 次。计时前恢复 logits。当前预设 3% 改善、3% 对照退化上限与 3% 自对照容许范围是试点配置，需结合空闲真机噪声标定。这些是进程内交替测量，不能自行证明各对独立。超过自对照范围、证据缺失和计时异常会阻断选择。`A3_SCREEN_CONFIRMED` 仅表示单卡初筛及新进程复验通过。若存在 `STOP_ERROR`，先查对应轮次的 `worker.log`，不要自动重试或重置设备。
