# 领域规格（Living Specs）

`docs/specs/` 为每个领域（`Domain`）存放一份现行契约：当前已交付的系统是什么、遵循什么约束。决策原因与放弃的方案在 [`.agents/notes/`](../../.agents/notes/README.md)。

1. **一个领域一份规格**：`docs/specs/<domain>.md` 与 Note 头部的 `Domain:` 对应，`note_cli.py check-conflicts` 据此召回。超出预算时按组件拆为 `docs/specs/<domain>-<component>.md`。
2. **只写现状**：不写演进叙事，不写未来计划；验收条件留在 `proposed/` Note 中，落地后在这里写成不变量。
3. **随落地同步**：Note 进入 `implemented/` 并改变领域契约时，在同一变更中更新对应规格，并在相关契约处链接该 Note。

## 已登记的领域规格

- [`agent-governance.md`](agent-governance.md) — Agent Note 治理体系的组件与不变量。
