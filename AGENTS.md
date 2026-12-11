# AGENTS.md

修改核心代码或模块边界前先读 [`docs/architecture.md`](docs/architecture.md) 与 [`docs/specs/README.md`](docs/specs/README.md)；编写或更新文档遵循 [`docs/AGENTS.md`](docs/AGENTS.md)。

## 工程纪律（Engineering Kernel）

### 1. 先想后写，不做静默假设
- 需求有歧义或边界缺失时，先列出假设并提问，不替用户做决定。
- 实现思路有明显隐患或有更低成本的替代方案时，直接指出并给出取舍。

### 2. 最小实现阶梯（命中即止）
写新代码前按顺序自检，某一步能解决就停止：
1. **砍需求（YAGNI）**：非核心路径的功能或配置项建议砍掉。
2. **复用现有**：复用代码库已有的函数、组件或能力边界。
3. **原生优先**：标准库或平台原生 API 能解决的，不写自定义封装。
4. **现有依赖**：已安装依赖能解决的，不为几十行逻辑引入新包。
5. **最小实现**：用直白的代码完成闭环；不提前编写无消费方的抽象接口、工厂或预留参数。

### 3. 手术刀式修改与目标驱动
- **只动相关代码**：改动面等于审查面；清理自己改动产生的无用导入或死代码，不顺手重构无关代码或格式。
- **先定标准再写码**：写核心逻辑或修 Bug 前先明确可验证的成功标准，验证通过才算完成。新行为按 Skill `tdd` 先写失败测试；疑难 Bug 按 Skill `diagnose` 先建能变红的反馈回路。

## 仓库目录结构（Repository Layout）

```text
.
├── docs/                 # 架构总览、领域规格 (specs/)、词汇表与文档标准 (AGENTS.md)
├── .agents/
│   ├── notes/            # Agent Note：proposed / implemented / rejected / archived
│   └── skills/           # 工作流技能（见下）
└── scripts/              # 门禁、Note CLI 与测试
```

技能：需求与设计 `/design`（内部调用 `grilling` 追问）→ 实现时 `tdd`、排障时 `diagnose` → 审查 `/review` → 落地文档 `/doc`（含安装包 `bundle/`）→ 复盘 `retro`；日常维护 `/simplify`；编写技能与常驻指令时用 `writing-for-agents`。

## 按改动选择验证（Verification）

| 改动或任务 | 验证命令 |
|---|---|
| 文档或 Agent Note | `python3 scripts/verify_notes.py && python3 scripts/verify_archived_notes.py` |
| CLI 或门禁行为 | `python3 scripts/test_note_system.py -k <用例名>`，选择能捕获回归的用例；影响跨用例或范围不明时去掉 `-k` 跑全套。 |
| 安装包源文件（见 `scripts/note_cli.py` 的 `BUNDLE_REL_FILES`） | 先运行 `python3 scripts/note_cli.py init --target .` 刷新 `.agents/skills/doc/bundle/`，再运行 `python3 scripts/test_note_system.py -k bundle` |
| 全仓巡检 | `python3 scripts/note_cli.py audit` |

涉及多类改动时覆盖各自的验证；已通过的检查若覆盖相同范围且输入未变，不必在提交前重复运行。

## 项目约定（Conventions）

全仓必须遵守的架构约束写在本节，每条 1~3 行并链接其决策记录。

- **领域术语一致**：代码中的核心概念、状态枚举与服务标识与 [`docs/glossary.md`](docs/glossary.md) 一致，不混用同义词。
- **结构化错误处理**：在外部输入、配置解析、文件持久化与跨进程边界显式校验。需要忽略预期失败时，`try` 只包住单条语句，异常变量具名，并注释说明忽略后状态仍然合法；不得用空 `catch` 返回虚假成功。
- **Agent Note**：只为跨模块或有长期取舍价值的决策编写，按 [`.agents/notes/README.md`](.agents/notes/README.md) 立项与流转，纯机械或局部修改豁免。检索决策时显式搜索 `.agents/notes/`（ripgrep 默认跳过隐藏目录）；`archived/` 是冻结历史，不作为现行权威（[决策](.agents/notes/implemented/process/2026-12-09-agent-note-governance-spec.md)）。
- **文档同步**：代码变更在同一提交中更新受影响的模块 `README.md`、[`docs/specs/`](docs/specs/README.md) 与注释契约。根目录 `CLAUDE.md` 软链接到本文件，直接编辑 `AGENTS.md`。
