# Task Journal

让 AI 在一项工程任务结束时，留下一条能帮下一位接手者的记录。

Task Journal 将关键变更、决策依据和验证结果写入项目的 `docs/journal/YYYY-MM-DD.md`。同一任务的排障、重试、修复和验收合并为一条记录。无需定时轮询、后台服务或单独的模型 API Key。

## 一条记录长什么样

以下为虚构的示例。

### 16:42 +0800 · 修复缓存空值误判 · 已完成

- **关键操作**　仅在键缺失时回源。
- **决策依据**　空列表也是有效结果。按真假值判断会让空结果反复请求上游。
- **验证**　缺失键、空列表和非空列表共 3 个单测通过，未验证生产流量。
- **证据**　`tests/test_cache.py`

## 快速开始

使用支持 Agent Skills 的 Codex 和 Python 3.9+。已安装技能可直接跳到第二步。

### 1. 安装到本地 Codex

在 Linux 或 macOS 终端运行以下命令。

```bash
git clone https://github.com/i-zrhe2016/task-journal-skill.git "$HOME/.agents/skills/task-journal"
```

在 Windows PowerShell 中运行以下命令。

```powershell
git clone https://github.com/i-zrhe2016/task-journal-skill.git "$HOME\.agents\skills\task-journal"
```

### 2. 选择记录范围

**只记录当前任务**，在目标项目的 Codex 会话中发送以下请求。

> 使用 $task-journal 总结刚才的修复，记录关键决策和实际验证结果。

**以后每次工程任务结束时记录**，在目标项目中发送以下请求。

> 使用 $task-journal 为当前项目启用任务结束自动归档，保留原有 AGENTS.md 内容。

也可以在目标项目根目录手动执行。以下命令只适用于上面给出的本地安装路径。

```bash
python3 "$HOME/.agents/skills/task-journal/scripts/journal.py" --project . --enable-project
```

```powershell
py -3 "$HOME\.agents\skills\task-journal\scripts\journal.py" --project . --enable-project
```

启用操作只向项目根目录的 `AGENTS.md` 追加一段带标记的规则。已有相同规则时跳过。新会话读取规则后，由主 Agent 在最终回复前判断是否归档。团队成员需自行安装技能。停用时仅移除 `task-journal:begin` 至 `task-journal:end` 的标记区块，保留其他内容。

## 什么情况下写日志

| 情况 | 行为 |
| --- | --- |
| 修复完成、架构决定已确认、发布验收结束 | 合并为一条总结，按实际证据记录 |
| 任务明确失败或终止且仍允许写入 | 记录最后状态、失败原因和遗留事项 |
| 等待 CI、等待确认、暂时中断、子任务结束 | 等待主任务结束 |
| 问答、纯搜索、琐碎修改、仅维护日志 | 跳过 |
| 只读请求或限定修改范围不含日志 | 不写文件 |
| 用户要求立即停止一切操作 | 立即停止 |

以用户的验收目标为准。若目标包含发布验收，PR 合并后仍需等待发布结果。技能依赖 Agent 调用，强制关闭进程、未加载项目规则或无写权限都可能导致漏记。没有安装全局 Hook，也没有定时补录。

## 数据与边界

- 日志使用执行机器的本地时间和 UTC 偏移。相同任务请复用稳定的 `id`。脚本跨日期查重，同 ID 内容冲突时保留原文并返回错误。
- 脚本在本地使用目录锁和临时文件替换，保留已有内容。若进程异常退出留下 `.task-journal.lock`，先确认没有写入进程再清理空锁目录。
- Agent 先提炼和脱敏，再由脚本检查常见凭证模式。检测有局限，禁止传入完整日志、密码、客户数据或私密链接。脚本不发起网络请求，也不会自动提交或推送日志。公开项目提交前请人工复核。
- `completed` 表示任务目标已完成。验证字段仍需写明覆盖范围。脚本校验输入结构，无法独立证明测试或部署成功。

## 开发与测试

[SKILL.md](SKILL.md) 定义任务判断及 JSON 示例，[journal.py](scripts/journal.py) 处理校验、去重和落盘。脚本只用 Python 标准库。在本仓库根目录运行以下命令。

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖跨日重试、同 ID 冲突、原文保留、非终态拒写、失败与终止、凭证拦截、无效输入、项目规则重复启用、并发写入和链接目录保护。
