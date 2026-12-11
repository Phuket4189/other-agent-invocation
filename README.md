# Other Agent Invocation

通过 MCP 把本机 Agent CLI 作为领域专家调用。Antigravity 或其他 MCP 宿主负责主任务，本服务负责启动子进程、传递专家指令与上下文、管理任务生命周期并回收结果。

## 设计

调用链：MCP 宿主 → 本服务 → 专家配置 → 本机 Codex / Claude Code / 自定义 CLI → 结果返回宿主。

- **MCP** 是执行与通信接口，适合多个宿主复用。
- **Skill** 是宿主侧使用说明，教主 Agent 选择专家、拆分任务和评估结果。
- **宿主插件** 可在后续提供安装及界面封装；首版直接运行独立 stdio MCP 服务。
- 专家由“角色指令 + Agent 后端 + 可选模型”组成。角色可共享后端，后端使用自身登录与模型配置。
- 本地调用描述的是 Agent 进程所在位置；模型推理位置由对应 Agent 配置决定。

## 安装与接入

需要 Python 3.11+，以及已安装并完成登录的 Codex 或 Claude Code CLI。

```bash
git clone https://github.com/Phuket4189/other-agent-invocation.git
cd other-agent-invocation
python3 -m venv .venv
.venv/bin/python -m pip install -e .
cp experts.example.json experts.json
```

编辑本地 `experts.json`：`executable` 默认从 PATH 查找，也可填写 CLI 绝对路径。设置 `model` 可指定模型，省略时沿用 CLI 默认模型及提供商配置。

在 Antigravity 或其他宿主的 MCP 配置中加入以下条目，将 `/absolute/path/other-agent-invocation` 替换为项目的真实绝对路径：

```json
{
  "mcpServers": {
    "other-agent-invocation": {
      "command": "/absolute/path/other-agent-invocation/.venv/bin/other-agent-invocation",
      "args": ["--config", "/absolute/path/other-agent-invocation/experts.json"]
    }
  }
}
```

GUI 宿主的 PATH 若缺少 CLI 或 Node，请在 MCP 条目的 `env.PATH` 中补全。重新加载服务后调用 `list_experts` 检查可执行文件是否可用，再用一个简单任务检查登录与模型链路。

[配套 Skill](skills/other-agent-invocation/SKILL.md) 可装入宿主识别的技能目录，用于指导自动分配任务。主 Agent 决定选哪个专家，本服务执行委派。

以上命令用于 macOS/Linux。Windows 的虚拟环境入口位于 `.venv\Scripts`；Windows 集成尚待验证。

配置在服务启动时加载；修改模型或专家后重新启动 MCP 服务。

## 预置专家

配置模板见 [experts.example.json](experts.example.json)，复制为本地 `experts.json` 后修改。

| 专家 | 后端 | 职责 |
| --- | --- | --- |
| `code-reviewer` | Codex | 代码审查、缺陷证据、修复建议 |
| `architect` | Claude Code | 模块边界、接口契约、架构权衡 |
| `test-analyst` | Codex | 边界条件、验收用例、回归范围 |

预置专家面向分析与审阅。Codex 使用 `read-only` sandbox 与 `approval_policy="never"`；Claude 使用 `dontAsk`、`Read/Grep/Glob` 工具及空 MCP 配置。Claude 工具限制是 CLI 调用配置，和 OS sandbox 属于两个层次。Agent 的登录状态、用户配置与模型可用性仍由各 CLI 自身管理。

增加专家时，在 `experts` 中增加条目。`backend` 取 `codex`、`claude` 或 `command`，角色文本放入 `instructions`。原生后端可用 `executable` 指定二进制绝对路径，用 `model` 显式选择该 CLI 接受的模型标识；省略时沿用 CLI 默认模型。

其他 Agent 可通过 `command` 接入：固定 argv 从 stdin 接收完整任务，stdout 返回文本，stderr 返回诊断，退出码 0 表示成功。`command` 配置由项目维护者编写，MCP 调用方只传专家名称与任务。启动采用 exec argv，任务文本通过 stdin 传递。

Gemini、OpenCode、Antigravity 作为被调用的子 Agent，目前属于待适配对象；需要分别核对其 headless CLI、SDK 或会话接口。Antigravity 作为 MCP 调用宿主与作为被调用 Agent，是两种独立集成方向。

## 工具接口

| 工具 | 参数 | 返回 |
| --- | --- | --- |
| `list_experts` | 无 | 名称、描述、后端、可执行文件可用性、模型配置 |
| `delegate_task` | `expert`, `task`, `cwd`, `context=""`, `timeout_seconds=600` | 立即返回任务 ID 与状态 |
| `get_task` | `job_id` | 状态、时间、退出码和错误 |
| `get_result` | `job_id`, `offset=0`, `limit=16000`, `stream="answer"` | 文本、下一偏移、更多页标记、产物目录 |
| `cancel_task` | `job_id` | 清理后的任务状态 |
| `list_tasks` | 无 | 当前服务会话的任务列表 |

任务状态为 `queued → running → completed/failed/timed_out/cancelled`。队列任务也可直接取消。默认并发 2，配置范围 1–32。超时范围 1–7200 秒，从运行阶段计算，排队时间单独保留在时间戳中。每个服务会话最多登记 1000 个任务。

调用示例，作为 `delegate_task` 参数：

```json
{
  "expert": "code-reviewer",
  "task": "审查 oai_bridge/manager.py 的取消处理，给出证据和回归测试建议。",
  "cwd": "/absolute/path/other-agent-invocation",
  "context": "服务通过 stdio MCP 调用本机 CLI，重点检查异步竞态。",
  "timeout_seconds": 180
}
```

宿主保存返回的 `id`，在执行其他独立工作后查询状态，完成时读取结果。失败时读取 `stream="stderr"` 和 `stream="stdout"`。原生后端的 `answer` 在答案生成前为空；日志始终通过显式 stdout/stderr 读取。自定义 command 的 answer 始终映射 stdout。

分页偏移单位为字节，单页上限 64000。UTF-8 字符被分页边界拆开时，文本视图使用替换字符，完整本地文件保留原始字节。任务文本与 context 合计上限 200000 字符。

## 生命周期与当前边界

- 每次委派开启新的 CLI 会话；由宿主显式传递上下文、目标和验收标准。首版尚未实现原生会话续聊、图片附件和父会话自动继承。
- 任务注册表属于当前 MCP 服务进程。正常退出时取消任务并清理进程；服务重启后保留磁盘产物，历史任务 API 恢复尚未实现。
- macOS/POSIX 上按进程组清理；主动脱离该进程组的外部进程需自行管理。Windows 当前代码仅终止直接子进程，Windows 集成尚待验证。
- 状态、stdout、stderr 与最终答案保存在配置指定的数据目录；每个任务目录权限为 0700。首版保留日志供检查，自动轮转和磁盘配额尚未实现。
- `OAI_DEPTH` 通过环境传递并限制桥接递归；这是协作约定机制，独立运行的外部服务拥有自己的环境。
- 可执行文件可用性检查和模型登录健康检查分开。只有真实任务成功才证明当前后端调用链可用。
- Claude JSON 结果解析上限 8 MB，超出后返回失败并保留 stdout。Codex 退出码 0 但缺少最终答案时同样返回失败。

## 验证

自动测试涵盖：提示词传递、分页、退出码、stderr、超时、队列、取消、并发取消与调用者取消、参数校验、递归限制、缺失命令、退出清理、最终答案流稳定性，以及真实 stdio MCP 握手和工具调用。

```bash
.venv/bin/python -m unittest discover -s tests -v
```

真实后端冒烟验证会调用本机 Agent，沿用其现有登录与模型配置：

```bash
.venv/bin/python tests/live_smoke.py
```

初始 macOS 冒烟验证中，Codex 与 Claude 均返回 `OAI_BRIDGE_OK`，状态 `completed`，退出码 0。详情保存在本机 `data/live-smoke/results.json`；其中含 CLI 运行诊断，按本机产物管理。

首版的宿主集成验收完成于标准 MCP 客户端。Antigravity 内工具发现与调用属于尚待宿主验证的部分。
