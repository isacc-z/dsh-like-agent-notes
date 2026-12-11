#!/usr/bin/env python3
"""
Agent Notes 生命周期 CLI（note_cli.py）。

子命令：
  new             生成带 `[待填写: …]` 占位的 proposed/ 草稿，并输出冲突召回
  check-conflicts 三级冲突检测：确定性校验与并发草稿 / 同作用域召回 / 交给宿主 Agent 判断的核对清单
  transition      proposed/ -> implemented/ 或 rejected/ 的机械流转（改写状态行与骨架标题、修复链接），随后列出待完成的正文改写
  archive         将 implemented/ 记录封存到 archived/{class}/，追加 SHA-256 清单，并逐条列出需要人工处理的入站链接
  pitfalls        列出 rejected/ 记录的否决原因与 Reintroduction 条件
  audit           运行全部门禁并按门禁分组输出
  list            按生命周期或领域列出 Agent Notes
  init            把 Note 目录、门禁脚本与全部工作流技能安装到目标项目，保留宿主已有文件
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from note_tree import (
    ACTIVE_LIFECYCLES,
    MD_LINK_RE,
    NOTE_CLASSES,
    NOTES_ROOT,
    REPO_ROOT,
    SLUG_RE,
    AgentNote,
    maintained_markdown_files,
    walk_note_tree,
)
from verify_archived_notes import verify_or_seal_archive
from verify_notes import GATE_LABELS, check_note_format, run_all_verifications

GATE_LABEL_RE = re.compile(r"\[([A-Z]+-GATE)\]")


def _today_str() -> str:
    return datetime.date.today().isoformat()


def _resolve_note_arg(path_str: str, all_notes: List[AgentNote]) -> Optional[AgentNote]:
    cand = Path(path_str)
    if not cand.is_absolute():
        cand = (REPO_ROOT / cand).resolve()
    else:
        cand = cand.resolve()
    for n in all_notes:
        if n.abs_path.resolve() == cand:
            return n
    return None


def cmd_new(args: argparse.Namespace) -> int:
    if args.note_class not in NOTE_CLASSES:
        print(f"错误: 未知的分类 {args.note_class!r}，可选值: {', '.join(NOTE_CLASSES)}", file=sys.stderr)
        return 1
    if not SLUG_RE.match(args.slug):
        print(f"错误: slug {args.slug!r} 必须仅由小写字母、数字和连字符组成", file=sys.stderr)
        return 1
    if not SLUG_RE.match(args.domain):
        print(f"错误: domain {args.domain!r} 必须仅由小写字母、数字和连字符组成", file=sys.stderr)
        return 1

    comps = [c.strip() for c in args.components.split(",") if c.strip()]
    if not comps or any(not SLUG_RE.match(c) for c in comps):
        print("错误: components 必须为逗号分隔的小写字母/数字/连字符标识", file=sys.stderr)
        return 1

    date_str = args.date or _today_str()
    rel_path = f"proposed/{args.note_class}/{date_str}-{args.slug}.md"
    abs_path = NOTES_ROOT / rel_path
    if abs_path.exists():
        print(f"错误: 目标提案文件已存在: .agents/notes/{rel_path}", file=sys.stderr)
        return 1

    header_lines = [
        f"# Agent Note: {args.title.strip()}",
        "",
        "Status: proposed",
        f"Domain: {args.domain}",
        f"Components: {', '.join(comps)}",
    ]
    if args.supersedes:
        header_lines.append(f"Supersedes: {args.supersedes}")
    if args.depends_on:
        header_lines.append(f"Depends-On: {args.depends_on}")

    body_template = "\n".join(
        header_lines
        + [
            "",
            "## 问题",
            "",
            "[待填写: 背景、痛点与约束；只描述问题，不预设解法]",
            "",
            "## 提案",
            "",
            "[待填写: 拟议的变更、接口契约与演进步骤]",
            "",
            "## 曾考虑的备选方案",
            "",
            "[待填写: **方案名称。** 不予采纳，因为……（至少一个真实评估过的方案）]",
            "",
            "## 验收标准",
            "",
            "[待填写: 可观测的完成判据，推荐 Given / When / Then]",
            "",
            "## 风险",
            "",
            "[待填写: 代价、取舍与缓解措施]",
            "",
        ]
    )

    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text(body_template, encoding="utf-8")
    print(f"已创建提案草稿: .agents/notes/{rel_path}（填写全部 `[待填写: …]` 后复跑 check-conflicts）")

    ns = argparse.Namespace(path=str(abs_path.relative_to(REPO_ROOT)), json=False, draft=True)
    return cmd_check_conflicts(ns)


def cmd_check_conflicts(args: argparse.Namespace) -> int:
    """
    三级冲突检测：
      - 第一层（确定性）：目标记录的门禁错误，以及同作用域的 proposed/ 并发草稿
      - 第二层（召回）：同 Domain 或重叠 Components 的 implemented/ 决策、rejected/ 否决原因与 docs/specs/<domain>.md
      - 第三层（判断）：输出核对问题与需对照的文件路径，由宿主 Agent 阅读后判断；脚本不做语义裁决
    """
    all_notes, tree_errors = walk_note_tree(NOTES_ROOT, include_archived=True)
    all_by_abs = {n.abs_path.resolve(): n for n in all_notes}
    target = _resolve_note_arg(args.path, all_notes)
    if target is None:
        print(f"错误: 在 .agents/notes/ 目录树中找不到指定文件: {args.path}", file=sys.stderr)
        return 1

    format_errors: List[str] = list(tree_errors)
    if target.lifecycle != "archived":
        check_note_format(target, all_by_abs, format_errors, allow_placeholders=getattr(args, "draft", False))

    target_comps = set(target.metadata.components)
    target_domain = target.metadata.domain
    superseded_paths: Set[Path] = set()
    for _, link_target in target.metadata.supersedes:
        resolved = (target.abs_path.parent / link_target.split("#", 1)[0]).resolve()
        superseded_paths.add(resolved)

    concurrent_races: List[Dict[str, object]] = []
    related_implemented: List[Dict[str, object]] = []
    related_rejected: List[Dict[str, object]] = []

    for note in all_notes:
        if note.abs_path.resolve() == target.abs_path.resolve():
            continue
        if note.lifecycle == "archived":
            continue  # 物理跳过归档目录

        overlap_comps = sorted(target_comps & set(note.metadata.components))
        same_domain = bool(target_domain and note.metadata.domain == target_domain)
        if not overlap_comps and not same_domain:
            continue

        item: Dict[str, object] = {
            "path": f".agents/notes/{note.rel_path}",
            "title": note.metadata.title,
            "domain": note.metadata.domain,
            "overlap_components": overlap_comps,
            "same_domain": same_domain,
        }

        if note.lifecycle == "proposed":
            concurrent_races.append(item)
        elif note.lifecycle == "implemented":
            item["explicitly_superseded"] = note.abs_path.resolve() in superseded_paths
            related_implemented.append(item)
        elif note.lifecycle == "rejected":
            item["rejection_reason"] = note.metadata.status_reason or ""
            item["reintroduction"] = note.metadata.reintroduction or ""
            related_rejected.append(item)

    spec_file = REPO_ROOT / "docs" / "specs" / f"{target_domain}.md"
    constitution_file = REPO_ROOT / "AGENTS.md"
    glossary_file = REPO_ROOT / "docs" / "glossary.md"

    report = {
        "target_note": f".agents/notes/{target.rel_path}",
        "title": target.metadata.title,
        "lifecycle": target.lifecycle,
        "domain": target_domain,
        "components": target.metadata.components,
        "stage1_blockers": format_errors,
        "stage1_concurrent_races": concurrent_races,
        "stage2_active_implemented": related_implemented,
        "stage2_rejected_pitfalls": related_rejected,
        "stage2_domain_spec": f"docs/specs/{target_domain}.md" if spec_file.exists() else None,
        "stage3_review_targets": {
            "root_rules": "AGENTS.md" if constitution_file.exists() else None,
            "glossary": "docs/glossary.md" if glossary_file.exists() else None,
            "questions": [
                "[RULE-CHECK] 本提案是否违背根 `AGENTS.md` 中的全仓约定？",
                "[SUPERSEDE-CHECK] 本提案是否推翻或修改了第二层召回的 `implemented/` 决策，却未在 `Supersedes:` 中声明？",
                "[PITFALL-CHECK] 本提案是否重复了第二层召回的 `rejected/` 方案，且其 `Reintroduction:` 条件尚未满足？",
                "[GLOSSARY-CHECK] 本提案的领域名词是否与 `docs/glossary.md` 一致？",
            ],
        },
    }

    if getattr(args, "json", False):
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 1 if format_errors else 0

    print(f"=== 冲突检测报告: .agents/notes/{target.rel_path} ===")
    print(f"标题: {target.metadata.title}")
    print(f"作用域: Domain={target_domain} | Components={', '.join(target.metadata.components)}")
    print()

    print("[第一层：确定性校验与并发草稿]")
    if format_errors:
        print(f"  ✗ {len(format_errors)} 个门禁错误：")
        for err in format_errors:
            print(f"    - {err}")
    else:
        print("  ✓ 头部、骨架、链接与占位校验通过。")

    if concurrent_races:
        print(f"  ! {len(concurrent_races)} 篇同作用域的 `proposed/` 草稿，需协调范围或依赖：")
        for race in concurrent_races:
            print(
                f"    - {race['path']} 《{race['title']}》 (重叠组件: {', '.join(race['overlap_components']) or '同领域'})"
            )
    else:
        print("  ✓ 无同作用域的 `proposed/` 草稿。")
    print()

    print("[第二层：同作用域召回（不含 archived/）]")
    if spec_file.exists():
        print(f"  • 领域规格: docs/specs/{target_domain}.md")
    if related_implemented:
        print(f"  • {len(related_implemented)} 篇现行 `implemented/` 决策：")
        for imp in related_implemented:
            sup_tag = " [已在 Supersedes 中声明]" if imp["explicitly_superseded"] else ""
            print(
                f"    - {imp['path']} 《{imp['title']}》 (重叠组件: {', '.join(imp['overlap_components']) or '同领域'}){sup_tag}"
            )
    else:
        print("  • 无同作用域的 `implemented/` 决策。")

    if related_rejected:
        print(f"  ! {len(related_rejected)} 条同作用域的 `rejected/` 记录：")
        for rej in related_rejected:
            print(f"    - {rej['path']} 《{rej['title']}》")
            print(f"      否决原因: {rej['rejection_reason']}")
            if rej.get("reintroduction"):
                print(f"      翻转条件 (Reintroduction): {rej['reintroduction']}")
    else:
        print("  ✓ 无同作用域的 `rejected/` 记录。")
    print()

    print("[第三层：由宿主 Agent 阅读上述文件后逐项判断]")
    for idx, q in enumerate(report["stage3_review_targets"]["questions"], start=1):
        print(f"    {idx}. {q}")

    return 1 if format_errors else 0


def _rewrite_relative_links_on_move(text: str, old_dir: Path, new_dir: Path) -> str:
    """当文件在不同目录间移动时，自动重算并更新其中的本地相对路径 Markdown 链接。"""

    def _repl(match: re.Match[str]) -> str:
        label, target = match.group(1), match.group(2)
        t_clean = target.strip()
        if not t_clean or t_clean.startswith(("#", "http://", "https://", "mailto:")):
            return match.group(0)
        parts = t_clean.split("#", 1)
        path_part = parts[0]
        anchor = f"#{parts[1]}" if len(parts) > 1 else ""
        if not path_part:
            return match.group(0)
        abs_target = (old_dir / path_part).resolve()
        if not abs_target.exists():
            return match.group(0)
        new_rel = Path(os.path.relpath(abs_target, new_dir)).as_posix()
        return f"[{label}]({new_rel}{anchor})"

    return MD_LINK_RE.sub(_repl, text)


def _update_inbound_links_across_repo(old_abs: Path, new_abs: Path) -> List[Tuple[str, int, str]]:
    """
    Note 移动后修复受维护文档与活跃 Note 中指向旧路径的入站链接。
    返回被改写的链接 (文件相对路径, 行号, 链接文字)；不扫描 archived/ 正文与 doc/bundle/ 派生副本。
    """
    old_resolved, new_resolved = old_abs.resolve(), new_abs.resolve()
    md_files = list(maintained_markdown_files(REPO_ROOT))
    for lc in ACTIVE_LIFECYCLES:
        lc_dir = NOTES_ROOT / lc
        if lc_dir.is_dir():
            md_files.extend(sorted(p for p in lc_dir.rglob("*.md") if p.name != "AGENTS.md"))

    rewritten: List[Tuple[str, int, str]] = []
    for md_file in md_files:
        if md_file.resolve() in (old_resolved, new_resolved):
            continue
        rel_md = md_file.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        lines = md_file.read_text(encoding="utf-8").split("\n")
        changed = False
        for idx, line in enumerate(lines):

            def _fix_inbound(match: re.Match[str]) -> str:
                label, target = match.group(1), match.group(2).strip()
                if not target or target.startswith(("#", "http://", "https://", "mailto:")):
                    return match.group(0)
                path_part, sep, anchor = target.partition("#")
                if not path_part or (md_file.parent / path_part).resolve() != old_resolved:
                    return match.group(0)
                rewritten.append((rel_md, idx + 1, label))
                new_rel = Path(os.path.relpath(new_resolved, md_file.parent.resolve())).as_posix()
                return f"[{label}]({new_rel}{sep}{anchor})"

            new_line = MD_LINK_RE.sub(_fix_inbound, line)
            if new_line != line:
                lines[idx] = new_line
                changed = True
        if changed:
            md_file.write_text("\n".join(lines), encoding="utf-8")

    return rewritten


def _scaffold_implemented_body(text: str) -> str:
    """把提案期二级标题改为已实现骨架标题：提案→决策、验收标准→验证、风险→后果。正文仍需改写为现在时态。"""
    mapping = {"## 提案": "## 决策", "## 验收标准": "## 验证", "## 风险": "## 后果"}
    out: List[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and line.rstrip() in mapping:
            line = mapping[line.rstrip()]
        out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def cmd_transition(args: argparse.Namespace) -> int:
    """
    机械流转：改写状态行（implemented 时同时改写骨架标题）、移动文件并修复链接，成功即返回 0。
    正文是否已改写到位由随后列出的门禁项与提交前的 verify_notes.py 判定。
    """
    target_lc = args.target_lifecycle
    all_notes, _ = walk_note_tree(NOTES_ROOT, include_archived=True)
    note = _resolve_note_arg(args.path, all_notes)
    if note is None:
        print(f"错误: 找不到指定的 Agent Note: {args.path}", file=sys.stderr)
        return 1
    if note.lifecycle != "proposed":
        print(f"错误: 仅允许从 `proposed/` 流转（当前位于 `{note.lifecycle}/`）；归档请使用 archive", file=sys.stderr)
        return 1
    if target_lc == "rejected" and not (args.reason and args.reason.strip()):
        print("错误: 流转至 `rejected` 必须提供 `--reason \"<单行否决原因>\"`", file=sys.stderr)
        return 1
    if note.metadata.status_kind != "proposed":
        print("错误: 第 3 行必须为 `Status: proposed` 才能流转；请先修复头部", file=sys.stderr)
        return 1

    new_rel = f"{target_lc}/{note.note_class}/{note.abs_path.name}"
    new_abs = NOTES_ROOT / new_rel
    if new_abs.exists():
        print(f"错误: 目标路径已存在文件: .agents/notes/{new_rel}", file=sys.stderr)
        return 1

    lines = note.abs_path.read_text(encoding="utf-8").splitlines()
    if target_lc == "implemented":
        lines[2] = "Status: implemented"
    else:
        lines[2] = f"Status: rejected — {args.reason.strip()}"
        reintro = (getattr(args, "reintroduction", "") or "").strip()
        if reintro:
            insert_idx = 3
            while insert_idx < len(lines) and lines[insert_idx] != "":
                insert_idx += 1
            lines.insert(insert_idx, f"Reintroduction: {reintro}")

    updated_text = "\n".join(lines) + "\n"
    if target_lc == "implemented":
        updated_text = _scaffold_implemented_body(updated_text)
    updated_text = _rewrite_relative_links_on_move(updated_text, note.abs_path.parent, new_abs.parent)

    new_abs.parent.mkdir(parents=True, exist_ok=True)
    new_abs.write_text(updated_text, encoding="utf-8")
    note.abs_path.unlink()
    rewritten = _update_inbound_links_across_repo(note.abs_path, new_abs)

    print(f"已流转: .agents/notes/{note.rel_path} -> .agents/notes/{new_rel}")
    for rel_md, line_no, label in rewritten:
        print(f"  入站链接已改指新路径: {rel_md}:{line_no} [{label}]")

    all_after, _ = walk_note_tree(NOTES_ROOT, include_archived=True)
    all_by_abs = {n.abs_path.resolve(): n for n in all_after}
    moved_note = all_by_abs.get(new_abs.resolve())
    pending: List[str] = []
    if moved_note:
        check_note_format(moved_note, all_by_abs, pending)
    if pending:
        print("\n待完成（提交前 verify_notes.py 会拦截以下各项）：")
        for err in pending:
            print(f"  - {err}")
    if target_lc == "implemented":
        print(
            "\n待完成：把正文改写为现在时态（`## 后果` 写明收益与代价），并在 "
            f"`docs/specs/{note.metadata.domain}.md`（或根 `AGENTS.md`、`docs/architecture.md`）写入现行契约、链接本记录 [ORPHAN-GATE]。"
        )
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    all_notes, _ = walk_note_tree(NOTES_ROOT, include_archived=True)
    note = _resolve_note_arg(args.path, all_notes)
    if note is None:
        print(f"错误: 找不到指定的 Agent Note: {args.path}", file=sys.stderr)
        return 1
    if note.lifecycle != "implemented":
        print(
            f"错误: 仅允许归档 `implemented/` 记录（当前为 `{note.lifecycle}/`；过时提案请 transition 为 rejected）",
            file=sys.stderr,
        )
        return 1

    archive_date = args.date or _today_str()
    new_rel = f"archived/{note.note_class}/{note.abs_path.name}"
    new_abs = NOTES_ROOT / new_rel
    if new_abs.exists():
        print(f"错误: 归档目标文件已存在: .agents/notes/{new_rel}", file=sys.stderr)
        return 1

    lines = note.abs_path.read_text(encoding="utf-8").splitlines()
    new_lines = lines[:3] + [f"Archived: {archive_date}"] + lines[3:]
    new_abs.parent.mkdir(parents=True, exist_ok=True)
    new_abs.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    note.abs_path.unlink()

    rewritten = _update_inbound_links_across_repo(note.abs_path, new_abs)
    ok, errors, _ = verify_or_seal_archive(write_mode=True)
    if not ok:
        print("错误: 归档封存校验失败：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"已归档并追加 SHA-256 清单: .agents/notes/{note.rel_path} -> .agents/notes/{new_rel}")
    if rewritten:
        print(f"\n以下 {len(rewritten)} 处入站链接已机械改指归档路径，需逐条处理（三选一）：")
        for rel_md, line_no, label in rewritten:
            print(f"  - {rel_md}:{line_no} [{label}]")
        print(
            "  1. 改指现行权威（docs/specs/、模块 README 或取代它的 implemented/ 记录）；\n"
            "  2. 有意引用历史时保留，并把链接措辞改为历史依据（如「历史决策记录」），现行契约由所在文档自己陈述；\n"
            "  3. 不再需要时删除。"
        )
    return 0


def cmd_pitfalls(args: argparse.Namespace) -> int:
    all_notes, _ = walk_note_tree(NOTES_ROOT, include_archived=False)
    rejected = [n for n in all_notes if n.lifecycle == "rejected"]

    if args.domain:
        rejected = [n for n in rejected if n.metadata.domain == args.domain]
    if args.component:
        rejected = [n for n in rejected if args.component in n.metadata.components]

    if not rejected:
        print("当前范围内没有 `rejected/` 记录。")
        return 0

    print(f"=== 被否决的方案（共 {len(rejected)} 条）===")
    for n in rejected:
        comps_str = ", ".join(n.metadata.components)
        print(f"- [{n.date}] 《{n.metadata.title}》 (Domain: {n.metadata.domain} | Components: {comps_str})")
        print(f"  否决结论: {n.metadata.status_reason}")
        if n.metadata.reintroduction:
            print(f"  翻转条件 (Reintroduction): {n.metadata.reintroduction}")
        print(f"  文档路径: .agents/notes/{n.rel_path}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    """运行全部门禁（verify_notes 的 8 项与 [ARCHIVE-GATE]），按门禁分组输出；供 /simplify 巡检或定时任务调用。"""
    errors, warnings, active_notes, doc_count = run_all_verifications()
    _, arch_errors, _ = verify_or_seal_archive(write_mode=False)
    errors.extend(arch_errors)

    by_gate: Dict[str, List[str]] = {gate: [] for gate in GATE_LABELS}
    for err in errors:
        m = GATE_LABEL_RE.search(err)
        by_gate.setdefault(m.group(1) if m else "UNLABELED", []).append(err)

    all_notes, _ = walk_note_tree(NOTES_ROOT, include_archived=True)
    counts = {lc: sum(1 for n in all_notes if n.lifecycle == lc) for lc in (*ACTIVE_LIFECYCLES, "archived")}

    if getattr(args, "json", False):
        report = {
            "healthy": not errors,
            "counts": counts,
            "maintained_docs": doc_count,
            "gates": {gate: {"ok": not errs, "errors": errs} for gate, errs in by_gate.items()},
            "warnings": warnings,
        }
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if not errors else 1

    print("=== Agent Notes 巡检报告 ===")
    print(" | ".join(f"{lc}={n}" for lc, n in counts.items()) + f" | 受维护文档={doc_count}")
    print()
    for gate, errs in by_gate.items():
        print(f"  [{gate}] {'✓' if not errs else f'✗ {len(errs)} 项'}")

    if warnings:
        print("\n预警：")
        for w in warnings:
            print(f"  ! {w}")

    if errors:
        print("\n阻断项：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("\n结论: 全部门禁通过。")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    all_notes, _ = walk_note_tree(NOTES_ROOT, include_archived=args.include_archived)
    if args.lifecycle:
        all_notes = [n for n in all_notes if n.lifecycle == args.lifecycle]
    if args.domain:
        all_notes = [n for n in all_notes if n.metadata.domain == args.domain]

    if not all_notes:
        print("未找到匹配的 Agent Note。")
        return 0

    for n in all_notes:
        comps = ",".join(n.metadata.components)
        print(
            f"[{n.lifecycle}/{n.note_class}] {n.date} | domain={n.metadata.domain or '-'} | "
            f"components={comps or '-'} | {n.metadata.title} (.agents/notes/{n.rel_path})"
        )
    return 0


PORTABLE_AGENTS_SNIPPET = """
- **架构与文档同步**：修改模块边界或核心逻辑前查阅 [`docs/architecture.md`](docs/architecture.md) 与 [`docs/specs/README.md`](docs/specs/README.md)；编写或更新文档遵循 [`docs/AGENTS.md`](docs/AGENTS.md)，提交前运行 `python3 scripts/verify_notes.py && python3 scripts/verify_archived_notes.py`。
- **仅为持久决策依据编写 Agent Note**：跨模块架构调整或具有长期取舍价值的设计按 [`.agents/notes/README.md`](.agents/notes/README.md) 立项或更新，纯机械或局部修改豁免。检索决策时显式搜索 `.agents/notes/`（ripgrep 默认跳过隐藏目录）；`archived/` 是冻结历史，不作为现行权威。
"""

DOC_SKILL = Path(".agents/skills/doc/SKILL.md")
BUNDLE_REL_FILES = (
    ".agents/notes/README.md",
    ".agents/notes/AGENTS.md",
    ".agents/notes/implemented/AGENTS.md",
    ".agents/notes/archived/AGENTS.md",
    ".agents/skills/design/SKILL.md",
    ".agents/skills/review/SKILL.md",
    ".agents/skills/simplify/SKILL.md",
    ".agents/skills/grilling/SKILL.md",
    ".agents/skills/tdd/SKILL.md",
    ".agents/skills/diagnose/SKILL.md",
    ".agents/skills/retro/SKILL.md",
    ".agents/skills/writing-for-agents/SKILL.md",
    "docs/AGENTS.md",
    "scripts/note_tree.py",
    "scripts/verify_notes.py",
    "scripts/verify_archived_notes.py",
    "scripts/note_cli.py",
    "scripts/doc_budgets.json",
)


def _copy_init_file(src: Path, dst: Path, *, refresh: bool = False) -> None:
    """保留宿主已有文件；仅在本仓库显式初始化时刷新派生安装包。"""
    if dst.is_symlink() or (dst.exists() and not refresh):
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def cmd_init(args: argparse.Namespace) -> int:
    """从工作区或者独立 doc 安装包部署 Agent Notes，保留宿主已有文件。"""
    source_doc = REPO_ROOT / DOC_SKILL
    if not source_doc.is_file() and REPO_ROOT.name == "bundle":
        source_doc = REPO_ROOT.parent / "SKILL.md"
    sources = [(REPO_ROOT / rel, Path(rel)) for rel in BUNDLE_REL_FILES]
    missing = [src for src in [source_doc, *(src for src, _ in sources)] if not src.is_file()]
    if missing:
        for src in missing:
            print(f"安装资源缺失: {src}", file=sys.stderr)
        return 1

    target_root = Path(args.target).resolve()
    target_root.mkdir(parents=True, exist_ok=True)

    # 1. 创建 .agents/notes/{lifecycle}/{class} 空目录树与 manifest.json
    for lc in list(ACTIVE_LIFECYCLES) + ["archived"]:
        for cls_name in NOTE_CLASSES:
            (target_root / ".agents" / "notes" / lc / cls_name).mkdir(parents=True, exist_ok=True)

    manifest_target = target_root / ".agents" / "notes" / "archived" / "manifest.json"
    if not manifest_target.exists():
        manifest_target.write_text('{\n  "version": 1,\n  "files": {}\n}\n', encoding="utf-8")

    for src, rel in sources:
        _copy_init_file(src, target_root / rel)
    _copy_init_file(source_doc, target_root / DOC_SKILL)

    # 3. 初始化 docs/architecture.md、docs/glossary.md 与 docs/specs/README.md（仅当目标项目尚不存在时写入初始模板）
    arch_dst = target_root / "docs" / "architecture.md"
    if not arch_dst.exists():
        arch_dst.parent.mkdir(parents=True, exist_ok=True)
        arch_dst.write_text(
            "# 系统架构总览（Architecture Overview）\n\n"
            "本文件描述项目的整体架构拓扑、核心模块关系与扩展点。各子系统的详细协议与类型定义见 "
            "[`docs/specs/README.md`](specs/README.md)；历史设计决策与取舍依据见 "
            "[`.agents/notes/README.md`](../.agents/notes/README.md)。\n",
            encoding="utf-8",
        )

    glossary_dst = target_root / "docs" / "glossary.md"
    if not glossary_dst.exists():
        glossary_dst.write_text(
            "# 领域词汇表\n\n本项目特有的术语；格式规则见 [文档标准](AGENTS.md) 第 2 节。\n\n"
            "| 术语 | 定义 | 避免使用 |\n|---|---|---|\n",
            encoding="utf-8",
        )

    specs_readme_dst = target_root / "docs" / "specs" / "README.md"
    if not specs_readme_dst.exists():
        specs_readme_dst.parent.mkdir(parents=True, exist_ok=True)
        specs_readme_dst.write_text(
            "# 领域规格（Living Specs）\n\n"
            "`docs/specs/` 存放项目各业务领域（`Domain`）的**现行架构蓝图**。与记录决策取舍的 "
            "[`.agents/notes/`](../../.agents/notes/README.md) 不同，本目录只以现在时态描述当前已交付的系统事实。\n\n"
            "## 已登记的领域规格\n\n"
            "- （随交付变更在此登记对应的领域规格。）\n",
            encoding="utf-8",
        )

    # 4. 非破坏性合并或创建根目录 .rgignore
    rgignore_dst = target_root / ".rgignore"
    archive_ignore_rule = ".agents/notes/archived/"
    if rgignore_dst.exists():
        rg_text = rgignore_dst.read_text(encoding="utf-8")
        if archive_ignore_rule not in rg_text:
            rgignore_dst.write_text(
                rg_text.rstrip() + f"\n\n# 默认屏蔽已冻结的历史归档 Agent Notes\n{archive_ignore_rule}\n",
                encoding="utf-8",
            )
    else:
        rgignore_dst.write_text(f"{archive_ignore_rule}\n", encoding="utf-8")

    # 5. 非破坏性合并或创建根目录 AGENTS.md，并建立 CLAUDE.md 软链接
    agents_dst = target_root / "AGENTS.md"
    if agents_dst.exists():
        existing_agents = agents_dst.read_text(encoding="utf-8")
        if ".agents/notes/README.md" not in existing_agents:
            agents_dst.write_text(
                existing_agents.rstrip() + "\n" + PORTABLE_AGENTS_SNIPPET,
                encoding="utf-8",
            )
    else:
        agents_dst.write_text("# AGENTS.md\n" + PORTABLE_AGENTS_SNIPPET, encoding="utf-8")

    claude_symlink = target_root / "CLAUDE.md"
    if not claude_symlink.exists() and not claude_symlink.is_symlink():
        try:
            claude_symlink.symlink_to("AGENTS.md")
        except OSError:
            shutil.copy2(agents_dst, claude_symlink)

    bundle_root = target_root / DOC_SKILL.parent / "bundle"
    for src, rel in sources:
        _copy_init_file(src, bundle_root / rel, refresh=target_root == REPO_ROOT)

    print(f"已成功将 Agent Notes 治理体系初始化至: {target_root}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Agent Notes 生命周期 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new", help="创建符合规范的 proposed/ 提案模板")
    p_new.add_argument("--class", dest="note_class", required=True, choices=NOTE_CLASSES, help="提案分类")
    p_new.add_argument("--title", required=True, help="提案中文标题")
    p_new.add_argument("--slug", required=True, help="文件名英文短横线标识（如 unified-session-store）")
    p_new.add_argument("--domain", required=True, help="所属业务领域标识（如 agent-governance）")
    p_new.add_argument("--components", required=True, help="受影响组件列表，用英文逗号分隔")
    p_new.add_argument("--supersedes", default="", help="可选：取代的旧 Note 相对 Markdown 链接")
    p_new.add_argument("--depends-on", default="", help="可选：依赖的前置 Note 相对 Markdown 链接")
    p_new.add_argument("--date", default="", help="可选：指定 YYYY-MM-DD 日期，默认为今天")

    p_chk = sub.add_parser("check-conflicts", help="对指定 Note 运行三级冲突检测")
    p_chk.add_argument("path", help="Agent Note 文件路径")
    p_chk.add_argument("--json", action="store_true", help="以 JSON 格式输出报告")

    p_trans = sub.add_parser("transition", help="将提案机械流转至 implemented 或 rejected")
    p_trans.add_argument("path", help="源 Agent Note 文件路径")
    p_trans.add_argument("target_lifecycle", choices=("implemented", "rejected"), help="目标生命周期")
    p_trans.add_argument("--reason", default="", help="目标为 rejected 时必填：单行否决原因")
    p_trans.add_argument(
        "--reintroduction",
        default="",
        help="可选：目标为 rejected 时，写明未来可重新评估该方案的条件",
    )

    p_arch = sub.add_parser("archive", help="将 implemented/ 记录封存至 archived/ 并追加 SHA-256 清单")
    p_arch.add_argument("path", help="待归档的 implemented/ Agent Note 路径")
    p_arch.add_argument("--date", default="", help="可选：归档日期 YYYY-MM-DD，默认为今天")

    p_pit = sub.add_parser("pitfalls", help="列出 rejected/ 记录的否决原因与翻转条件")
    p_pit.add_argument("--domain", default="", help="按领域过滤")
    p_pit.add_argument("--component", default="", help="按受影响组件过滤")

    p_audit = sub.add_parser("audit", help="运行全部 9 项门禁并按门禁分组输出")
    p_audit.add_argument("--json", action="store_true", help="以 JSON 格式输出巡检报告")

    p_list = sub.add_parser("list", help="列出仓库中的 Agent Notes")
    p_list.add_argument("--lifecycle", default="", help="按生命周期过滤")
    p_list.add_argument("--domain", default="", help="按领域过滤")
    p_list.add_argument("--include-archived", action="store_true", help="包含已归档的记录")

    p_init = sub.add_parser("init", help="将本套 Agent Notes 治理体系一键无损移植到目标项目目录")
    p_init.add_argument("--target", required=True, help="目标项目根目录路径")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "new": cmd_new,
        "check-conflicts": cmd_check_conflicts,
        "transition": cmd_transition,
        "archive": cmd_archive,
        "pitfalls": cmd_pitfalls,
        "audit": cmd_audit,
        "list": cmd_list,
        "init": cmd_init,
    }
    return dispatch[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
