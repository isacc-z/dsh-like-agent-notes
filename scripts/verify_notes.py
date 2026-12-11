#!/usr/bin/env python3
"""
Agent Notes 确定性门禁校验器（verify_notes.py）。

每条错误都带门禁标签；各门禁的规则与扫描范围以 `docs/AGENTS.md` 的门禁清单为准：
  [TREE-GATE]      `.agents/notes/` 目录树、封闭分类集合与遗留路径
  [HEADER-GATE]    头部元数据块语法、Status 与所在生命周期目录一致
  [SKELETON-GATE]  各生命周期的二级标题骨架与 `implemented/` 禁用标题
  [LINK-GATE]      本地相对链接有效，`Supersedes:` / `Depends-On:` 关系合法
  [SLOP-GATE]      规格残留词与未解决占位符（`[待填写: …]` / `[待确认: …]`）
  [ORPHAN-GATE]    每篇 `implemented/` 记录至少被一份现行文档链接
  [DEADPATH-GATE]  行内反引号中的仓库路径必须存在
  [BUDGET-GATE]    常驻文档与领域规格的行数/字符数上限
归档完整性（[ARCHIVE-GATE]）由 `verify_archived_notes.py` 负责。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from note_tree import (
    MD_LINK_RE,
    NOTES_ROOT,
    REPO_ROOT,
    AgentNote,
    maintained_markdown_files,
    strip_inline_code,
    walk_note_tree,
)

GATE_LABELS: Tuple[str, ...] = (
    "TREE-GATE",
    "HEADER-GATE",
    "SKELETON-GATE",
    "LINK-GATE",
    "SLOP-GATE",
    "ORPHAN-GATE",
    "DEADPATH-GATE",
    "BUDGET-GATE",
    "ARCHIVE-GATE",
)

REQUIRED_H2S: Dict[str, List[str]] = {
    "proposed": ["## 问题", "## 提案", "## 曾考虑的备选方案", "## 验收标准", "## 风险"],
    "implemented": ["## 问题", "## 决策", "## 曾考虑的备选方案", "## 后果"],
    "rejected": ["## 问题", "## 提案", "## 曾考虑的备选方案"],
}

BANNED_IMPLEMENTED_H2_RE = re.compile(
    r"^## (?:提案|实施计划|迁移计划|验收标准|待办事项|后续计划|Proposal\b|Plan\b|Migration plan\b|Acceptance criteria\b)",
    re.IGNORECASE,
)

# implemented/ 正文与 docs/specs/<domain>.md 中禁止的未决规划用语（行内代码与围栏代码块除外）
SPECSPEAK_RE = re.compile(r"(?:\bTODO\b|\bFIXME\b|\bXXX\b|待实现|拟采用|计划在未来|将于下一阶段|尚未实现)")

# 模板占位与零脑补占位：允许出现在起草过程中，提交前必须清零
PLACEHOLDER_RE = re.compile(r"\[待(?:填写|确认)[:：]")

INLINE_CODE_RE = re.compile(r"`([^`]+)`")
REPO_PATH_PREFIXES = {
    "scripts",
    "docs",
    ".agents",
    "src",
    "packages",
    "apps",
    "lib",
    "tests",
    "cmd",
    "internal",
    "pkg",
    "services",
    "modules",
    "core",
}

LEGACY_FORBIDDEN_DIRS = ("docs/rfc", "docs/rfcs")
BUDGETS_PATH = REPO_ROOT / "scripts" / "doc_budgets.json"
ORPHAN_ENTRY_FILES = ("AGENTS.md", "docs/architecture.md")


def _rel(path: Path) -> str:
    return path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()


def check_legacy_paths(errors: List[str]) -> None:
    for rel in LEGACY_FORBIDDEN_DIRS:
        if (REPO_ROOT / rel).exists():
            errors.append(
                f"structure: [TREE-GATE] 禁止使用遗留目录 `{rel}/`，提案与决策统一放入 `.agents/notes/`"
            )


def check_note_format(
    note: AgentNote,
    all_notes_by_abs: Dict[Path, AgentNote],
    errors: List[str],
    *,
    allow_placeholders: bool = False,
) -> None:
    """校验单篇活跃 Note。`allow_placeholders=True` 仅用于刚由 `new` 生成、尚未填写的草稿。"""
    prefix = f"format: {note.rel_path}"

    for herr in note.metadata.header_errors:
        errors.append(f"{prefix} — [HEADER-GATE] {herr}")

    for line_no, line in note.prose_lines:
        if line.startswith("Status:"):
            errors.append(f"{prefix}:{line_no} — [HEADER-GATE] 正文中不得重复出现 `Status:` 行（仅限第 3 行）")

    h2s = note.h2_headings
    if not h2s or h2s[0] != "## 问题":
        first_got = h2s[0] if h2s else "<无二级标题>"
        errors.append(f"{prefix} — [SKELETON-GATE] 正文第一个二级标题必须为 `## 问题`（当前为: {first_got!r}）")

    for req_h2 in REQUIRED_H2S.get(note.lifecycle, []):
        if req_h2 not in h2s:
            errors.append(f"{prefix} — [SKELETON-GATE] 缺少 `{note.lifecycle}/` 必填章节 `{req_h2}`")

    if "## 曾考虑的备选方案" in h2s and not _section_has_content(note, "## 曾考虑的备选方案"):
        errors.append(f"{prefix} — [SKELETON-GATE] `## 曾考虑的备选方案` 章节为空")

    if note.lifecycle == "implemented":
        for h2 in h2s:
            if BANNED_IMPLEMENTED_H2_RE.match(h2):
                errors.append(
                    f"{prefix} — [SKELETON-GATE] `{h2}` 是提案期标题；`implemented/` 中应改写并折入 `## 决策`、`## 后果` 或 `## 验证`"
                )

    for line_no, line in note.prose_lines:
        cleaned = strip_inline_code(line)
        if note.lifecycle == "implemented":
            m = SPECSPEAK_RE.search(cleaned)
            if m:
                errors.append(
                    f"{prefix}:{line_no} — [SLOP-GATE] 已实现记录中残留未决用语 {m.group(0)!r}；请用现在时态描述已交付事实"
                )
        if not allow_placeholders and PLACEHOLDER_RE.search(cleaned):
            errors.append(f"{prefix}:{line_no} — [SLOP-GATE] 存在未解决的 `[待填写/待确认]` 占位，提交前必须清零")

    _check_note_links(note, all_notes_by_abs, errors)


def _section_has_content(note: AgentNote, target_h2: str) -> bool:
    in_section = False
    for _, line in note.prose_lines:
        if line.rstrip() == target_h2:
            in_section = True
            continue
        if in_section:
            if line.startswith("## "):
                break
            stripped = line.strip()
            if stripped and not stripped.startswith("<!--"):
                return True
    return False


def _resolve_local_link(source_file: Path, link_target: str) -> Optional[Path]:
    """解析本地相对路径 Markdown 链接（忽略 http/https/mailto 与纯锚点）。"""
    target = link_target.strip()
    if not target or target.startswith(("#", "http://", "https://", "mailto:")):
        return None
    path_part = target.split("#", 1)[0]
    if not path_part:
        return None
    return (source_file.parent / path_part).resolve()


def _check_note_links(note: AgentNote, all_notes_by_abs: Dict[Path, AgentNote], errors: List[str]) -> None:
    prefix = f"links: {note.rel_path} — [LINK-GATE]"

    for label, target in note.metadata.supersedes:
        resolved = _resolve_local_link(note.abs_path, target)
        if resolved is None or not resolved.exists():
            errors.append(f"{prefix} `Supersedes:` 链接目标不存在: [{label}]({target})")
            continue
        target_note = all_notes_by_abs.get(resolved)
        if target_note is None:
            errors.append(f"{prefix} `Supersedes:` 必须指向另一篇 Agent Note（当前指向: {target}）")
            continue
        if target_note.abs_path == note.abs_path:
            errors.append(f"{prefix} Agent Note 不能取代自身")
        if note.lifecycle == "implemented" and target_note.lifecycle == "proposed":
            errors.append(
                f"{prefix} 已实现的 Note 不能取代仍在 `proposed/` 的草稿（{target_note.rel_path}），请先将草稿转为 `rejected/`"
            )

    for label, target in note.metadata.depends_on:
        resolved = _resolve_local_link(note.abs_path, target)
        if resolved is None or not resolved.exists():
            errors.append(f"{prefix} `Depends-On:` 链接目标不存在: [{label}]({target})")
            continue
        target_note = all_notes_by_abs.get(resolved)
        if target_note is None:
            errors.append(f"{prefix} `Depends-On:` 必须指向另一篇 Agent Note（当前指向: {target}）")
            continue
        if note.lifecycle == "implemented" and target_note.lifecycle in ("proposed", "rejected"):
            errors.append(
                f"{prefix} 已实现的 Note 依赖的 `{target_note.rel_path}` 仍处于 `{target_note.lifecycle}/`，前置决策必须先落地"
            )

    for line_no, line in note.prose_lines:
        for label, target in MD_LINK_RE.findall(strip_inline_code(line)):
            resolved = _resolve_local_link(note.abs_path, target)
            if resolved is not None and not resolved.exists():
                errors.append(f"links: {note.rel_path}:{line_no} — [LINK-GATE] 失效的相对链接 `[{label}]({target})`")


def _extract_non_fenced_lines(file_path: Path) -> List[Tuple[int, str]]:
    """提取 Markdown 文件中非围栏代码块的行（返回 1-based 行号与行文本）。"""
    out: List[Tuple[int, str]] = []
    in_fence = False
    for idx, line in enumerate(file_path.read_text(encoding="utf-8").splitlines()):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append((idx + 1, line))
    return out


def _is_spec_file(rel_path: str) -> bool:
    return rel_path.startswith("docs/specs/") and rel_path != "docs/specs/README.md"


def check_maintained_docs(errors: List[str]) -> int:
    """[LINK-GATE] 与 [SLOP-GATE]：校验受维护文档（非 Note）的相对链接、规格残留词与未解决占位。返回扫描文件数。"""
    files = maintained_markdown_files(REPO_ROOT)
    for md_file in files:
        rel_md = _rel(md_file)
        is_spec = _is_spec_file(rel_md)
        for line_no, line in _extract_non_fenced_lines(md_file):
            cleaned = strip_inline_code(line)
            for label, target in MD_LINK_RE.findall(cleaned):
                resolved = _resolve_local_link(md_file, target)
                if resolved is not None and not resolved.exists():
                    errors.append(f"links: {rel_md}:{line_no} — [LINK-GATE] 失效的相对链接 `[{label}]({target})`")
            if is_spec:
                m = SPECSPEAK_RE.search(cleaned)
                if m:
                    errors.append(
                        f"format: {rel_md}:{line_no} — [SLOP-GATE] 领域规格中残留未决用语 {m.group(0)!r}；`docs/specs/` 只描述已交付事实"
                    )
            if PLACEHOLDER_RE.search(cleaned):
                errors.append(f"format: {rel_md}:{line_no} — [SLOP-GATE] 存在未解决的 `[待填写/待确认]` 占位，提交前必须清零")
    return len(files)


def check_orphan_implemented_notes(active_notes: List[AgentNote], errors: List[str]) -> None:
    """[ORPHAN-GATE]：每篇 implemented/ 记录必须被根 AGENTS.md、docs/architecture.md 或 docs/specs/**/*.md 链接。"""
    implemented_notes = [n for n in active_notes if n.lifecycle == "implemented"]
    if not implemented_notes:
        return

    entry_files = [REPO_ROOT / rel for rel in ORPHAN_ENTRY_FILES if (REPO_ROOT / rel).is_file()]
    specs_dir = REPO_ROOT / "docs" / "specs"
    if specs_dir.is_dir():
        entry_files.extend(sorted(specs_dir.rglob("*.md")))

    linked_targets: Set[Path] = set()
    for md_file in entry_files:
        for _, line in _extract_non_fenced_lines(md_file):
            for _, target in MD_LINK_RE.findall(strip_inline_code(line)):
                resolved = _resolve_local_link(md_file, target)
                if resolved is not None:
                    linked_targets.add(resolved)

    for note in implemented_notes:
        if note.abs_path.resolve() not in linked_targets:
            errors.append(
                f"orphan: {note.rel_path} — [ORPHAN-GATE] 未被根 `AGENTS.md`、`docs/architecture.md` 或 `docs/specs/*.md` 链接；"
                f"请把现行契约写入 `docs/specs/{note.metadata.domain}.md`（或其他上述文件）并链接本记录"
            )


def _is_concrete_repo_path_token(token: str) -> bool:
    """判定行内反引号中的字符串是否为指向当前仓库内具体文件/子目录的路径引用。"""
    tok = token.strip()
    if not tok or any(ch.isspace() for ch in tok):
        return False
    if any(ch in set("<>()*?{}[]|$:;=\"'~\\#") for ch in tok):
        return False
    if tok.startswith(("/", "-", "@", "http://", "https://", "mailto:")):
        return False
    if "..." in tok or "…" in tok or "yyyy-mm-dd" in tok:
        return False
    parts = tok.rstrip("/").split("/")
    if len(parts) < 2:
        return False
    return parts[0] in REPO_PATH_PREFIXES or (REPO_ROOT / parts[0]).is_dir()


def check_dead_code_paths(active_notes: List[AgentNote], errors: List[str]) -> None:
    """[DEADPATH-GATE]：受维护文档与 implemented/ 记录中行内反引号引用的仓库路径必须存在。"""
    scan_files = maintained_markdown_files(REPO_ROOT)
    scan_files += [n.abs_path for n in active_notes if n.lifecycle == "implemented"]

    seen: Set[Path] = set()
    for md_file in scan_files:
        resolved_md = md_file.resolve()
        if resolved_md in seen:
            continue
        seen.add(resolved_md)
        rel_md = _rel(resolved_md)
        for line_no, line in _extract_non_fenced_lines(resolved_md):
            for raw_token in INLINE_CODE_RE.findall(line):
                if not _is_concrete_repo_path_token(raw_token):
                    continue
                target_rel = raw_token.strip().rstrip("/")
                if not (REPO_ROOT / target_rel).exists():
                    errors.append(
                        f"dead-path: {rel_md}:{line_no} — [DEADPATH-GATE] 引用的仓库路径 `{raw_token.strip()}` 不存在"
                        "（文件移动或改名后请同步更新文档）"
                    )


def check_doc_budgets(errors: List[str], warnings: Optional[List[str]] = None) -> int:
    """[BUDGET-GATE]：校验 scripts/doc_budgets.json 声明的常驻文档与 docs/specs/*.md 上限。返回受控文件数。"""
    if not BUDGETS_PATH.exists():
        errors.append("budget: [BUDGET-GATE] 缺少预算配置 `scripts/doc_budgets.json`")
        return 0
    try:
        config = json.loads(BUDGETS_PATH.read_text(encoding="utf-8"))
    except ValueError as exc:
        errors.append(f"budget: [BUDGET-GATE] 无法解析 `scripts/doc_budgets.json`: {exc}")
        return 0

    budgets: Dict[str, Dict[str, int]] = dict(config.get("files", {}))
    spec_defaults: Dict[str, int] = config.get("spec_defaults", {"warn_lines": 160, "max_lines": 200, "max_chars": 10000})

    specs_dir = REPO_ROOT / "docs" / "specs"
    if specs_dir.is_dir():
        for spec_file in sorted(specs_dir.rglob("*.md")):
            rel_spec = _rel(spec_file)
            if rel_spec not in budgets:
                budgets[rel_spec] = {**spec_defaults, "required": False}

    checked = 0
    for rel_path, limits in budgets.items():
        abs_path = REPO_ROOT / rel_path
        if not abs_path.exists():
            if limits.get("required", True):
                errors.append(f"budget: [BUDGET-GATE] 缺少受预算管控的文档 `{rel_path}`")
            continue

        content = abs_path.read_text(encoding="utf-8")
        line_count = len(content.splitlines())
        char_count = len(content)
        max_chars = limits.get("max_chars")
        max_lines = limits.get("max_lines")
        warn_lines = limits.get("warn_lines")
        hint = (
            "请按 Components 拆分子规格，主文件保留摘要与链接"
            if _is_spec_file(rel_path)
            else "请按单事实归属下沉细节或合并重复表述"
        )

        if max_chars is not None and char_count > max_chars:
            errors.append(f"budget: `{rel_path}` — [BUDGET-GATE] 字符数超限（{char_count} > {max_chars}）。{hint}")
        if max_lines is not None and line_count > max_lines:
            errors.append(f"budget: `{rel_path}` — [BUDGET-GATE] 行数超限（{line_count} > {max_lines}）。{hint}")
        elif warn_lines is not None and line_count >= warn_lines and warnings is not None:
            warnings.append(f"budget-warn: `{rel_path}` — [BUDGET-GATE] 行数接近上限（{line_count}/{max_lines}），建议规划拆分")
        checked += 1

    return checked


def run_all_verifications() -> Tuple[List[str], List[str], List[AgentNote], int]:
    """运行除 [ARCHIVE-GATE] 外的全部门禁，返回 (errors, warnings, active_notes, 受维护文档数)。"""
    errors: List[str] = []
    warnings: List[str] = []

    check_legacy_paths(errors)
    all_notes, tree_errors = walk_note_tree(NOTES_ROOT, include_archived=True)
    errors.extend(tree_errors)

    all_notes_by_abs: Dict[Path, AgentNote] = {n.abs_path.resolve(): n for n in all_notes}
    active_notes = [n for n in all_notes if n.lifecycle != "archived"]

    for note in active_notes:
        check_note_format(note, all_notes_by_abs, errors)

    doc_count = check_maintained_docs(errors)
    check_orphan_implemented_notes(active_notes, errors)
    check_dead_code_paths(active_notes, errors)
    check_doc_budgets(errors, warnings)

    return errors, warnings, active_notes, doc_count


def main() -> int:
    errors, warnings, active_notes, doc_count = run_all_verifications()

    for w in warnings:
        print(f"  ! {w}", file=sys.stderr)

    if errors:
        print("verify_notes: 门禁发现以下违规：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    gates = " / ".join(g for g in GATE_LABELS if g != "ARCHIVE-GATE")
    print(f"verify_notes: {len(active_notes)} 篇活跃记录、{doc_count} 份受维护文档通过 {gates}。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
