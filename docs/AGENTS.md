# AGENTS.md — 文档标准（Documentation Standard）

本文件定义文档分层与单事实归属、写作规则、预算处理顺序，以及全部门禁的规则与扫描范围。编写文档使用 [`/doc`](../.agents/skills/doc/SKILL.md)；Agent Note 的格式与生命周期见 [Note 规范](../.agents/notes/README.md)。

## 1. 文档分层：单事实归属（One Home Per Fact）

每项事实只有一个归属文件，其他位置用相对链接指向它，不复制正文：

| 层级 | 路径 | 职责 | 不放入 |
|---|---|---|---|
| 根 `AGENTS.md` | [`AGENTS.md`](../AGENTS.md) | 每次会话都需要的全仓约定（每条 1~3 行，带归属链接）、仓库结构与验证命令 | 背景叙事、模块细节、下层文档已有的规则 |
| 子树 `AGENTS.md` | `docs/AGENTS.md`、`.agents/notes/**/AGENTS.md`、`src/<dir>/AGENTS.md` | 只在该子树生效的操作纪律 | 根 `AGENTS.md` 已有的规则、所属规范手册已有的规则 |
| 架构总览 | [`docs/architecture.md`](architecture.md) | 全局拓扑、模块关系与边界 | 类型定义（→ 领域规格）、单模块配置（→ 模块 README）、决策原因（→ Agent Note） |
| 领域规格 | [`docs/specs/<domain>.md`](specs/README.md) | 一个领域的类型、跨模块协议、组件边界与不变量 | 全局叙事、历史备选方案 |
| 模块 `README.md` | `src/<module>/README.md`、`packages/<pkg>/README.md` | 单模块职责、配置、入口 API 与已知限制 | 源码注释的复述、其他模块的职责 |
| 词汇表 | [`docs/glossary.md`](glossary.md) | 本项目特有的术语与命名 | 实现细节、通用编程概念（超时、错误类型等） |
| Agent Note | [`.agents/notes/`](../.agents/notes/README.md) | 决策原因、放弃的方案、后果与验证 | 现行契约的唯一陈述（现行契约写在上面各层） |
| 工作流技能 | [`.agents/skills/`](../.agents/skills/doc/SKILL.md) | 各阶段的操作步骤；写法见 [`writing-for-agents`](../.agents/skills/writing-for-agents/SKILL.md) | 规则本身（链接到上面的归属文件） |

## 2. 写作规则

- **只写当前状态**：常规文档、领域规格与模块 README 只陈述已交付行为；演进过程留在 Git 历史或 Agent Note。现行文档可以链接 `archived/` 记录作为历史依据，链接措辞须标明是历史，现行契约由所在文档自己陈述。
- **陈述完整契约**：保留前置/后置条件、失败语义、所有权与不显然的不变量；删除推导过程叙事、代码字面复述与修饰性形容词。
- **不编造未确认的细节**：起草时用 `[待确认: 问题]` 标出未敲定的值，`new` 生成的模板用 `[待填写: …]` 标出待写内容；两者都必须在提交前清零。
- **移动即修链接**：移动或重命名文件时，在同一变更中修复所有入站链接与反引号路径。
- **词汇表格式**：表头为"术语 | 定义 | 避免使用"。同一概念有多个说法时选定一个，其余列入"避免使用"；定义 1~2 句，说明它是什么，而不是它做什么；术语确定时即时写入，不攒到最后。

## 3. 预算超限的处理顺序

[`scripts/doc_budgets.json`](../scripts/doc_budgets.json) 规定常驻文档与 `docs/specs/<domain>.md` 的行数/字符数上限。超限时依次：

1. **下沉或拆分**：模块细节移到模块 README，或拆出子规格 `docs/specs/<domain>-<component>.md`，原处保留摘要与链接。
2. **压缩**：合并重复表述。
3. **提额**：前两步完成后仍确需常驻空间，才在变更中上调阈值并说明理由。

## 4. 门禁清单

`python3 scripts/verify_notes.py` 运行前 8 项，`python3 scripts/verify_archived_notes.py` 运行 `[ARCHIVE-GATE]`，`python3 scripts/note_cli.py audit` 运行全部 9 项。"受维护文档"指根 `AGENTS.md`、`docs/**/*.md`、`.agents/notes/` 下的 `README.md` 与各级 `AGENTS.md`、`.agents/skills/*/SKILL.md`（不含 `doc/bundle/` 副本）。所有门禁跳过围栏代码块；除 `[DEADPATH-GATE]` 外也跳过行内代码。

| 门禁 | 规则 | 范围 |
|---|---|---|
| `[TREE-GATE]` | 生命周期与分类目录封闭；文件名 `yyyy-mm-dd-topic.md`；禁止 `INDEX.md` 与 `docs/rfc*/` 遗留目录 | `.agents/notes/` |
| `[HEADER-GATE]` | 头部块语法；`Status:` 与所在目录一致 | 活跃 Note |
| `[SKELETON-GATE]` | 必填二级标题；备选方案章节非空；`implemented/` 禁用提案期标题 | 活跃 Note |
| `[LINK-GATE]` | 本地相对链接目标存在（不校验锚点）；`Supersedes:` / `Depends-On:` 指向 Note，`implemented/` 不得依赖 `proposed/` 或 `rejected/` | 活跃 Note、受维护文档 |
| `[SLOP-GATE]` | 无 `[待填写: …]` / `[待确认: …]`；无未决用语（`TODO`、`FIXME`、`XXX`、`待实现`、`拟采用`、`计划在未来`、`将于下一阶段`、`尚未实现`） | 占位：活跃 Note、受维护文档；未决用语：`implemented/`、`docs/specs/<domain>.md` |
| `[ORPHAN-GATE]` | 每篇 `implemented/` 记录至少被根 `AGENTS.md`、`docs/architecture.md` 或 `docs/specs/**/*.md` 链接一次 | `implemented/` |
| `[DEADPATH-GATE]` | 行内反引号中的仓库路径存在（含 `<>`、`*` 等占位符号的写法不检查） | 受维护文档、`implemented/` |
| `[BUDGET-GATE]` | 不超过 `scripts/doc_budgets.json` 上限 | 该文件列出的文档、`docs/specs/**/*.md` |
| `[ARCHIVE-GATE]` | 归档目录封闭；第 3、4 行为 `Status: implemented` 与 `Archived: YYYY-MM-DD`；SHA-256 清单与磁盘一致且相对 Git 基线仅追加 | `.agents/notes/archived/` |

门禁只检查结构与词汇。以下问题没有门禁，由作者与 [`/review`](../.agents/skills/review/SKILL.md) 判断：同一规则在多处复述、备选方案是否真实评估过、`## 后果` 是否同时写了收益与代价、链接到归档记录时措辞是否标明为历史。
