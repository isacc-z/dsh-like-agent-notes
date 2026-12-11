# 系统架构总览（Architecture Overview）

本文件描述本仓库的模块拓扑与边界。各领域的契约见 [`docs/specs/`](specs/README.md)，决策原因见 [`.agents/notes/`](../.agents/notes/README.md)。

## 1. 领域地图

| 领域 (`Domain`) | 领域规格 | 组件 (`Components`) | 源码路径 |
|---|---|---|---|
| `agent-governance` | [`docs/specs/agent-governance.md`](specs/agent-governance.md) | `ci-gates`, `docs-specs`, `note-skills` | `scripts/`, `docs/`, `.agents/` |

## 2. 模块边界

1. **单一解析内核**：活跃 Note 的目录扫描与头部/正文解析只在 `scripts/note_tree.py` 中实现；`verify_notes.py` 与 `note_cli.py` 通过它读取 Note。`verify_archived_notes.py` 只校验归档文件的前 4 行与哈希，不解析正文。
2. **读写分离**：`verify_notes.py` 只读；`verify_archived_notes.py` 只在 `--write` 时追加 `manifest.json`；对 Note 目录树的其余写操作只由 `note_cli.py` 的 `new`、`transition`、`archive`、`init` 执行。
3. **安装包是派生副本**：`.agents/skills/doc/bundle/` 由本仓库同路径源文件生成（`note_cli.py init --target .`），不直接编辑；测试校验两者逐字节一致。
4. **零第三方依赖**：脚本只使用 Python 3 标准库；归档基线比对在有 Git 时调用 `git`，没有 Git 时跳过基线比对。
