# 领域规格：Agent Note 治理体系（`agent-governance`）

本规格描述本仓库治理子系统的组件与不变量。门禁的规则与扫描范围见 [门禁清单](../AGENTS.md)（第 4 节），Note 格式与流转见 [Note 规范](../../.agents/notes/README.md)；决策原因见 [治理体系决策记录](../../.agents/notes/implemented/process/2026-12-09-agent-note-governance-spec.md)。

## 1. 组件

| 组件 | 路径 | 职责 |
|---|---|---|
| `ci-gates` | `scripts/note_tree.py`, `scripts/verify_notes.py`, `scripts/verify_archived_notes.py`, `scripts/note_cli.py`, `scripts/doc_budgets.json` | 解析内核、9 项门禁、生命周期 CLI 与 `init` 安装。 |
| `docs-specs` | `AGENTS.md`, `docs/`, `.agents/notes/` | 分层文档与 Note 目录树。 |
| `note-skills` | `.agents/skills/` | 9 个工作流技能：`/design` 澄清设计并立项（调用 `grilling` 逐轮追问），`tdd` 与 `diagnose` 用于实现与排障，`/review` 分规范轴与规格轴审查，`/doc` 写现行文档与落地 Note，`retro` 把会话教训转为门禁或审查规则，`/simplify` 精简代码与巡检文档，`writing-for-agents` 规定技能与常驻指令的写法。安装资源集中在 `/doc` 的 `bundle/`；技能取舍见 [技能纪律决策记录](../../.agents/notes/implemented/process/2026-12-11-adopt-matt-pocock-skill-disciplines.md)。 |

## 2. 不变量

1. **路径即状态**：Note 的生命周期与分类只由路径表达；头部 `Status:` 必须与路径一致，不另存状态字段。
2. **生命周期迁移**：`proposed` → `implemented` 或 `rejected` 只经 `note_cli.py transition`；`implemented` → `archived` 只经 `note_cli.py archive`。除此之外只有删除（规则见 Note 规范第 6.1 节），没有其他迁移。
3. **`transition` 是机械步骤**：成功移动即返回 `0`，随后列出尚未满足的门禁项；正文是否改写到位由提交前的 `verify_notes.py` 判定。
4. **`archive` 不替人判断链接**：它把入站链接机械改指归档路径并逐条列出；每条链接改指现行权威、标为历史引用或删除，由执行者决定。
5. **`check-conflicts` 不做语义裁决**：第一、二层为确定性校验与按 `Domain`/`Components` 的召回，第三层只输出核对问题与文件路径。
6. **归档仅追加**：`archived/manifest.json` 中的条目一经写入，不得删除或改变哈希；以 `NOTE_ARCHIVE_BASE_REF`（默认 `HEAD`）为 Git 基线比对。
7. **退出码**：门禁脚本与 `audit` 发现任一错误时返回 `1`；`check-conflicts` 在目标记录有门禁错误时返回 `1`。
