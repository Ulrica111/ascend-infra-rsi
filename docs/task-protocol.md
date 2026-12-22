# 工程任务接入协议 2

目标是让工程作者通过命令和结果文件接入实验。核心负责冻结基线、应用补丁、隔离工作区、校验回执、统计和复盘。任务作者负责构建、输入、参考答案、实际执行路径和测量边界。协议版本仅标记任务格式，与上游框架的版本无关。

## 从一个可运行的任务开始

在仓库根目录执行下列命令。需要 Python 3.11+ 和 Git，测试 C 模板时另需 GCC。

```bash
python -B rsi.py init --task my-project
python -B rsi.py doctor --task my-project
python -B rsi.py replay --task my-project
python -B rsi.py status --task my-project
python -B rsi.py verify --task my-project
python -B review.py --find --task my-project
```

`init` 在 Git 忽略的 `local_tasks/my-project/` 复制一份可运行的 [修复模板](../tasks/project-check/task.json)，拒绝覆盖同名任务。需要编译和配对测量时可加 `--template project-batch`，参考 [C 工程](../tasks/project-batch/task.json)。初次运行验证的是模板。接入自己的工程时，需要替换工程来源、补丁、检查条件和命令，再运行 `doctor` 和 `replay`。团队共享的任务放在 `tasks/<名称>/`。

## 最小配置

以下示例对应修复模板中的完整修复。将它保存为任务目录中的 `task.json` 时，将 `task` 改为该目录的名称。

```json
{
  "protocol": 2,
  "task": "my-project",
  "goal": "修复分配粒度并保留原有行为",
  "project": {"files": ["allocation.py", "defaults.json"]},
  "files": ["check.py"],
  "editable": ["allocation.py", "defaults.json"],
  "checks": {"zero": "pass", "aligned": "pass", "tail": "fail", "default_alignment": "fail"},
  "profiles": {
    "cpu": {"check": ["{python}", "{task}/check.py"], "timeout_s": 30}
  },
  "candidates": [
    {"id": "fix", "patch": "complete.patch", "hypothesis": "同时修复计算与默认值"}
  ]
}
```

### 1. 选择工程来源

- **文件快照**　`project.files` 中的路径相对任务的 `project/` 子目录。仅复制显式列出的普通文件。适合最小复现、生成代码或离线资料。
- **外部 Git 工程**　用下面的对象替换 `project`，路径可以是本地绝对路径，或相对任务目录的仓库根路径。将 `commit` 替换为 `git rev-parse HEAD` 的完整输出。引擎使用本地 `git archive` 读取指定提交，不读取未提交修改，也不会拉取远程分支或切换工作分支。

```json
{
  "git": "/work/ascend-project",
  "commit": "0123456789abcdef0123456789abcdef01234567"
}
```

Git 快照遵循导出规则，不带 `.git`。当前不展开 Git 子模块和符号链接。需要这些依赖时，先整理成显式文件快照，或通过已审核的构建程序准备依赖。不要让驱动从原工程路径加载旧版本。工作区和输出目录会占用本地磁盘，需为基线及两份构建副本预留空间。

### 2. 固定候选与判定器

| 字段 | 含义 |
|---|---|
| `files` | 相对任务目录的驱动脚本、输入和参考数据。配置与候选补丁自动加入。避免写入敏感信息 |
| `editable` | 允许补丁修改的工程相对路径。文件精确匹配，目录以 `/` 结尾，如 `src/`。禁止绝对路径和上级跳转 |
| `candidates` | 每个候选提供唯一小写 `id`、任务内补丁路径 `patch`、假设 `hypothesis`，可补充 `falsifier`。各自独立对比同一提交，可修改同一行 |
| `checks` | 原版每一项预期为 `pass`、`fail` 或 `any`。候选必须全部为真。`fail` 要求原版确实复现已知错误。`any` 适用于旧版行为不受约束的新增能力 |
| `negative` | 可选错误对照，如 `{"patch":"negative.patch","fails":"zero"}`。指定的检查必须原版通过、对照失败，否则终止 |
| `pending` | 尚需人工、设备或完整工程验收的字符串列表 |
| `metadata` | 自定义 JSON 对象，可记录领域、模型、拓扑、版本等。无需在核心注册类别 |

补丁使用标准 Git diff 格式，可包含多个文件及新增、删除。可在开发用的独立工作区用 `git diff --binary --output=/path/to/fix.patch <基线提交> -- src/` 生成。新文件需先纳入该开发工作区的索引。检查补丁内容后再放进任务目录。引擎不提交或合并代码。`doctor` 在临时副本逐个试应用补丁并检查范围，不调用工程的构建、检查或测量命令。

### 3. 接入任意工具链

每个 `profiles.cpu` 或 `profiles.npu` 配置都有独立的命令和超时。命令为 argv 数组，直接启动程序，工作目录是本步骤对应的工程副本。需要流水线或多进程时，用自有脚本封装。每个步骤都是新进程，同一轮同一侧共享工作目录和构建结果。基线与候选的目录不同。

| 步骤 | 行为 |
|---|---|
| `build` | 可选。编译或准备工作区，成功退出码为 0。允许新增构建产物，禁止改写或删除已有源文件 |
| `check` | 必需。写入 `{"checks":{"zero":true,"tail":false}}` 这一类 JSON。键必须与所有声明的检查完全一致，值必须是布尔值 |
| `measure` | 可选。每次返回一组指标，如 `{"metrics":{"items_per_batch":3.4,"buffer_size":16}}`。每个指标都必须是有限正数 |
| `timeout_s` | 单次命令的超时秒数。命令崩溃、非零退出、缺失或无效回执都按执行故障处理，不能当作成功复现 |
| `env` | 可选的非敏感字符串环境变量映射。系统继承当前环境，CPU 模式再覆盖设备可见性变量。切勿在配置和日志中写入密钥 |

`check` 和 `measure` 将 UTF-8 JSON 写入环境变量 `RSI_RESULT` 指向的文件，允许附带 `details`。业务检查失败也要正常写回并返回 0。stdout 与 stderr 保存为日志。参考 [Python 驱动](../tasks/project-check/check.py) 与 [直接输出回执的 C 工程](../tasks/project-batch/project/batch.c)。

- argv 占位符有 `{python}`、`{task}`、`{workspace}`，依次表示当前解释器、冻结任务目录和当前工程副本。驱动可用 `RSI_TASK_DIR`、`RSI_WORKSPACE` 获得相应路径。
- `RSI_SIDE` 标记 `baseline` 或 `candidate`。`RSI_BACKEND` 为 `cpu` 或 `npu`。`RSI_PHASE` 区分 `build`、`check`、`warmup`、`measure`。`RSI_STEP` 标识当前步骤。`RSI_SOURCE_SHA256` 是当前源码清单摘要。
- 确认构建产物、模块导入和设备实际调用路径指向当前副本。推荐在 `details` 中记录加载路径、产物摘要、输入版本、命中记录或各进程结果。源码摘要无法自行证明内核命中。

### 4. 定义评测与复盘

配置 `measure` 时所有基线检查都必须为 `pass`。配套的 `metrics` 和 `pairs` 放到同一个执行配置内。每项声明单位、方向和一个百分比阈值。示例中吞吐目标严格超过 5%，缓冲上限允许增加 2%。

```json
{
  "pairs": 8,
  "warmups": 1,
  "aa_noise_pct": 3,
  "metrics": {
    "throughput": {"unit": "items/s", "direction": "maximize", "min_improvement_pct": 5},
    "memory": {"unit": "MiB", "direction": "minimize", "max_regression_pct": 2}
  }
}
```

测量先执行两份基线的 A/A 自对照。再按配置执行错误对照和候选。每轮先检查正确性，随后按 InferRSI 的 AB/BA 顺序交替采集。`pairs` 至少为 6。`warmups` 默认 0，预热回执不计入判定。命令需自行完成进程内预热、设备同步、聚合和多进程清理。进程之间的预热只影响共享缓存等外部状态。

配对比值统一为越大越好。对于最大化，计算候选除以基线，对于最小化，计算基线除以候选。收益门槛要求 95% 配对区间下界严格超过目标。保护指标要求区间下界达到允许退化的边界。所有指标都要通过。零值、负值、复杂谓词和人工判据请分别用 `checks`、外部判定程序或 `pending` 表达。

- `STOP_BASELINE` 表示基线没有复现预期。`STOP_BAD_JUDGE` 表示错误对照未按预期失败。`STOP_ERROR` 表示命令、补丁或回执异常。检查对应日志后再重试。
- `ROLLBACK_QUALITY` 表示候选未通过功能检查。`NO_SELECTION` 表示指标不足以证明满足门槛。之后仍可评测独立候选。
- `CPU_NOISY` 仅保留功能结论。`DIAGNOSTIC_ONLY` 和 `CPU_REPLAY_COMPLETE` 都不提供 NPU 性能证据。`SCREEN_PASS` 只表示设备筛选阶段通过。检查每轮 `action` 和 `blocked`，不能用退出码代替最终验收。

`runs/<运行编号>/` 包含任务协议、输入及基线摘要、补丁、日志、逐步结果、汇总与台账。`verify` 对冻结的回执重新计算判定，不重新执行工程命令。`knowledge/<任务名>/<运行编号>/` 保存复盘与结构化记录。`find` 显示最近一次同后端复盘。协议 2 按声明顺序评测所有候选，暂不根据历史自动生成或跳过补丁。

## 使用边界

只执行可信的配置、驱动和补丁。临时目录提供副本隔离，命令仍拥有当前用户的系统权限。设备可见性变量无法代替操作系统隔离。未经分配不得连接设备。`npu` 入口要求显式租约与 Linux 环境，设备调度、卡空闲判定与集群进程回收由外部系统保证。当前两个示例都只有 CPU 配置。

`python -B package.py --task my-project` 只适用于显式文件快照。引擎不会自动把外部 Git 仓库放进压缩包。分享前检查配置、驱动与输入。压缩包不包含编译器和系统依赖。
