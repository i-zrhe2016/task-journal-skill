# Task Journal

Task Journal 在工程任务结束时筛选值得复用的问题，写入项目的 `docs/journal/YYYY-MM-DD.md`。同一任务只记一条。无需定时轮询、后台服务或单独的 API Key。

![Task Journal 整体架构。单次调用或启用项目规则后，主 Agent 筛选并脱敏，journal.py 在本地校验、查重并写入项目日志。](docs/diagrams/architecture.svg)

## 什么值得记录

自动归档只问两个问题。

1. 哪条证据改变了判断，或影响了方案选择？
2. 下次遇到相同条件，可以先查什么，或避开什么坑？

两点都能说清才归档。一次失败如果排除了错误方向，也有记录价值。例行发布、机械修改、只有“重试成功”的过程默认跳过。

## 一条记录长什么样

以下为虚构示例。在 `docs/journal/` 中搜索 `【案例】` 或组件名即可回查。

### 16:42 +0800 · 【案例】缓存命中空列表时仍反复回源 · 已完成

- **遇到的问题**　空结果查询重复请求上游。
- **证据**　单测预填空列表，读两次仍触发两次回源。
- **决策依据**　键存在，但真假值判断把空列表当成未命中，因此改查键是否存在。
- **关键操作**　仅在键缺失时回源。
- **验证**　同一用例回源降至零次，缺失键仍能回源。仅验证单测。
- **经验**　排查重复回源时，分开测试缺失键和已缓存的空值。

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

> 使用 $task-journal 判断刚才的修复是否值得归档，保留关键证据和下次排查方法。

**以后在工程任务结束时自动筛选**，在目标项目中发送以下请求。

> 使用 $task-journal 为当前项目启用任务结束自动归档，保留原有 AGENTS.md 内容。

也可以在目标项目根目录手动执行。以下命令只适用于上面给出的本地安装路径。

```bash
python3 "$HOME/.agents/skills/task-journal/scripts/journal.py" --project . --enable-project
```

```powershell
py -3 "$HOME\.agents\skills\task-journal\scripts\journal.py" --project . --enable-project
```

启用操作只向项目根目录的 `AGENTS.md` 追加一段带标记的规则。已有相同规则时跳过。新会话读取规则后，由主 Agent 在最终回复前判断是否归档。团队成员需自行安装技能。停用时仅移除 `task-journal:begin` 至 `task-journal:end` 的标记区块，保留其他内容。

## 归档规则

![以缓存空列表为例，只有证据影响了判断且能给出可复用的排查方法，才自动归档为案例。](docs/diagrams/selection.svg)

- 等待 CI、等待确认、暂时中断或子任务结束时继续等待。若目标包含发布验收，PR 合并后仍需等待发布结果。
- 明确失败或终止时写明遗留事项。只读、仅规划、文件范围不含日志或用户要求立即停止时不写入。
- 自动归档由 Agent 判断价值，再调用 `journal.py --project . --case` 校验问题、证据、决策和经验。脚本只检查结构，无法判断结论是否成立。用户明确要求普通简记时仍可使用原命令，不加 `--case`。
- 已有项目规则不会被覆盖。新版本沿用原日志路径，不改写历史记录。强制关闭进程、未加载项目规则或无写权限都可能导致漏记。

## 数据与边界

![按任务 ID 跨日期查重。新 ID 写入当天日志，同 ID 正文一致时返回原路径，正文不同时报错并保留原文。](docs/diagrams/deduplication.svg)

- 日志使用执行机器的本地时间和 UTC 偏移。相同任务请复用稳定的 `id`。脚本跨日期查重，同 ID 内容冲突时保留原文并返回错误。
- 脚本在本地使用目录锁和临时文件替换，保留已有内容。若进程异常退出留下 `.task-journal.lock`，先确认没有写入进程再清理空锁目录。
- Agent 先提炼和脱敏，再由脚本检查常见凭证模式。检测有局限，禁止传入完整日志、密码、客户数据或私密链接。脚本不发起网络请求，也不会自动提交或推送日志。公开项目提交前请人工复核。
- `completed` 表示任务目标已完成。验证字段仍需写明覆盖范围。脚本校验输入结构，无法独立证明测试或部署成功。

## 开发与测试

[SKILL.md](SKILL.md) 定义任务判断及 JSON 示例，[journal.py](scripts/journal.py) 处理校验、去重和落盘。脚本只用 Python 标准库。在本仓库根目录运行以下命令。

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖案例字段与顺序、失败案例、旧规则兼容、跨日重试、同 ID 冲突、原文保留、非终态拒写、失败与终止、凭证拦截、无效输入、项目规则重复启用、并发写入和链接目录保护。
