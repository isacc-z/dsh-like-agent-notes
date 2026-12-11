#!/usr/bin/env python3
"""
Agent Note 目录树扫描与文档结构解析内核（零第三方依赖，纯 Python 3 标准库）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
NOTES_ROOT = REPO_ROOT / ".agents" / "notes"

ACTIVE_LIFECYCLES: Tuple[str, ...] = ("proposed", "implemented", "rejected")
ARCHIVE_LIFECYCLE: str = "archived"
NOTE_CLASSES: Tuple[str, ...] = (
    "feature",
    "bug-fix",
    "simplification",
    "architecture",
    "process",
    "testing",
)

NOTES_ROOT_ALLOWLIST = {"AGENTS.md", "CLAUDE.md", "README.md"}
LIFECYCLE_ROOT_ALLOWLIST = {"AGENTS.md", "CLAUDE.md"}
FORBIDDEN_ROOT_FILES = {"INDEX.md"}

FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)\.md$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
HEADER_KV_RE = re.compile(r"^([A-Za-z-]+): (.*)$")

ALLOWED_HEADER_KEYS = {
    "Status",
    "Archived",
    "Domain",
    "Components",
    "Supersedes",
    "Depends-On",
    "Reintroduction",
}


@dataclass
class NoteMetadata:
    title: str
    status_raw: str
    status_kind: str  # "proposed" | "implemented" | "rejected" | "invalid"
    status_reason: Optional[str] = None
    archived_date: Optional[str] = None
    domain: str = ""
    components: List[str] = field(default_factory=list)
    supersedes: List[Tuple[str, str]] = field(default_factory=list)
    depends_on: List[Tuple[str, str]] = field(default_factory=list)
    reintroduction: Optional[str] = None
    raw_headers: Dict[str, str] = field(default_factory=dict)
    header_errors: List[str] = field(default_factory=list)
    body_start_line: int = 1


@dataclass
class AgentNote:
    lifecycle: str
    note_class: str
    rel_path: str  # 相对于 .agents/notes 的 POSIX 路径
    abs_path: Path
    date: str
    topic: str
    lines: List[str]
    prose_lines: List[Tuple[int, str]]  # (行号 1-based, 去除围栏代码块后的文本)
    h2_headings: List[str]
    metadata: NoteMetadata


def strip_inline_code(line: str) -> str:
    """移除行内反引号代码片段，避免对示例标识符产生误报。"""
    return re.sub(r"`[^`]*`", "", line)


def maintained_markdown_files(repo_root: Path = REPO_ROOT) -> List[Path]:
    """
    返回受门禁维护的非 Note Markdown 文件：根 `AGENTS.md`、`docs/**/*.md`、
    `.agents/notes/` 的说明文件（README.md 与各级 AGENTS.md）以及 `.agents/skills/*/SKILL.md`。
    `doc/bundle/` 是派生副本，不在其中；归档 Note 正文也不在其中。
    """
    files: List[Path] = []
    root_agents = repo_root / "AGENTS.md"
    if root_agents.is_file():
        files.append(root_agents)
    docs_dir = repo_root / "docs"
    if docs_dir.is_dir():
        files.extend(sorted(docs_dir.rglob("*.md")))
    notes_root = repo_root / ".agents" / "notes"
    candidates = [notes_root / "README.md", notes_root / "AGENTS.md"]
    candidates += [notes_root / lc / "AGENTS.md" for lc in (*ACTIVE_LIFECYCLES, ARCHIVE_LIFECYCLE)]
    files.extend(p for p in candidates if p.is_file())
    skills_dir = repo_root / ".agents" / "skills"
    if skills_dir.is_dir():
        files.extend(sorted(p for p in skills_dir.glob("*/SKILL.md") if p.is_file()))
    return files


def extract_prose_and_h2s(lines: List[str], body_start_idx: int) -> Tuple[List[Tuple[int, str]], List[str]]:
    """过滤 ``` 围栏代码块，返回正文行列表（带 1-based 行号）和所有二级标题。"""
    prose_lines: List[Tuple[int, str]] = []
    h2_headings: List[str] = []
    in_fence = False

    for idx in range(body_start_idx, len(lines)):
        line = lines[idx]
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        line_no = idx + 1
        prose_lines.append((line_no, line))
        if line.startswith("## "):
            h2_headings.append(line.rstrip())

    return prose_lines, h2_headings


def _parse_link_list(raw_val: str, key_name: str, errors: List[str]) -> List[Tuple[str, str]]:
    """解析 Supersedes / Depends-On 中的相对 Markdown 链接列表。"""
    val = raw_val.strip()
    if not val or val.lower() == "none":
        return []
    links = MD_LINK_RE.findall(val)
    if not links:
        errors.append(
            f"头部 `{key_name}:` 必须为 `none` 或相对路径 Markdown 链接 `[标题](路径.md)`（当前值: {raw_val!r}）"
        )
        return []
    # 检查除链接与逗号空格外是否夹杂纯文本
    cleaned = MD_LINK_RE.sub("", val).replace(",", "").strip()
    if cleaned:
        errors.append(
            f"头部 `{key_name}:` 包含无法识别的非链接文本 {cleaned!r}，多个链接请用英文逗号分隔"
        )
    return links


def parse_note_file(abs_path: Path, lifecycle: str, note_class: str, rel_path: str, date: str, topic: str) -> AgentNote:
    """解析单篇 Agent Note 的头部元数据块与正文结构。"""
    text = abs_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    header_errors: List[str] = []

    if len(lines) > 0 and lines[0].strip() == "---":
        header_errors.append("严禁使用 YAML Frontmatter（`---`），请使用 `# Agent Note: <标题>` 开头的标准头部块")

    title = ""
    if not lines or not re.match(r"^# Agent Note: \S+", lines[0]):
        header_errors.append("第 1 行必须为 `# Agent Note: <非空中文标题>`")
    else:
        title = lines[0][len("# Agent Note: ") :].strip()

    if len(lines) < 2 or lines[1] != "":
        header_errors.append("第 2 行必须为空行")

    raw_headers: Dict[str, str] = {}
    idx = 2
    while idx < len(lines) and lines[idx] != "":
        line = lines[idx]
        if "：" in line and not HEADER_KV_RE.match(line):
            header_errors.append(f"第 {idx + 1} 行头部字段请使用英文半角冒号加空格 `: `（当前行: {line!r}）")
            idx += 1
            continue
        m = HEADER_KV_RE.match(line)
        if not m:
            header_errors.append(f"第 {idx + 1} 行不是合法的 `Key: Value` 头部字段（当前行: {line!r}）")
            idx += 1
            continue
        key, val = m.group(1), m.group(2).strip()
        if key not in ALLOWED_HEADER_KEYS:
            header_errors.append(
                f"第 {idx + 1} 行包含未知的头部字段 `{key}:`（允许字段: {', '.join(sorted(ALLOWED_HEADER_KEYS))}）"
            )
        if key in raw_headers:
            header_errors.append(f"第 {idx + 1} 行重复定义了头部字段 `{key}:`")
        raw_headers[key] = val
        idx += 1

    # 检查第 3 行必须为 Status:
    if len(lines) < 3 or not lines[2].startswith("Status: "):
        header_errors.append("第 3 行必须为 `Status: <状态>`")

    status_raw = raw_headers.get("Status", "")
    status_kind = "invalid"
    status_reason: Optional[str] = None

    if status_raw == "proposed":
        status_kind = "proposed"
    elif status_raw == "implemented":
        status_kind = "implemented"
    elif status_raw.startswith("rejected — "):
        reason = status_raw[len("rejected — ") :].strip()
        if reason:
            status_kind = "rejected"
            status_reason = reason
        else:
            header_errors.append("`Status: rejected — <原因>` 必须提供非空的单行否决原因")
    elif status_raw.startswith("rejected"):
        header_errors.append("`rejected` 状态行格式必须为 `Status: rejected — <单行原因>`（注意使用破折号 ` — `）")

    # 校验 Status 与所在生命周期目录一致性
    if lifecycle in ACTIVE_LIFECYCLES and status_kind != lifecycle:
        header_errors.append(
            f"第 3 行状态 `Status: {status_raw}` 与所在生命周期目录 `{lifecycle}/` 不一致"
        )
    elif lifecycle == ARCHIVE_LIFECYCLE:
        if status_kind != "implemented":
            header_errors.append(f"归档记录第 3 行必须保持 `Status: implemented`（当前为: {status_raw!r}）")
        if len(lines) < 4 or not lines[3].startswith("Archived: "):
            header_errors.append("归档记录第 4 行必须紧跟 `Archived: YYYY-MM-DD`")

    archived_date = raw_headers.get("Archived")
    if lifecycle != ARCHIVE_LIFECYCLE and archived_date is not None:
        header_errors.append("活跃生命周期记录不得包含 `Archived:` 头部字段")
    if lifecycle == ARCHIVE_LIFECYCLE and archived_date is not None:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", archived_date):
            header_errors.append(f"`Archived:` 日期格式必须为 `YYYY-MM-DD`（当前为: {archived_date!r}）")

    # Domain 与 Components 校验（对活跃记录强制要求）
    domain = raw_headers.get("Domain", "").strip()
    if lifecycle in ACTIVE_LIFECYCLES:
        if not domain:
            header_errors.append("缺少必填头部字段 `Domain: <领域标识>`")
        elif not SLUG_RE.match(domain):
            header_errors.append(f"`Domain:` 必须为小写字母、数字与连字符组成的标识（当前值: {domain!r}）")

    components_raw = raw_headers.get("Components", "").strip()
    components: List[str] = []
    if lifecycle in ACTIVE_LIFECYCLES:
        if not components_raw:
            header_errors.append("缺少必填头部字段 `Components: <组件1, 组件2>`")
        else:
            for item in components_raw.split(","):
                comp = item.strip()
                if not comp or not SLUG_RE.match(comp):
                    header_errors.append(
                        f"`Components:` 中的组件名 {comp!r} 非法，必须为小写字母、数字与连字符组成的标识"
                    )
                else:
                    components.append(comp)
    elif components_raw:
        components = [c.strip() for c in components_raw.split(",") if c.strip()]

    supersedes = _parse_link_list(raw_headers.get("Supersedes", ""), "Supersedes", header_errors)
    depends_on = _parse_link_list(raw_headers.get("Depends-On", ""), "Depends-On", header_errors)
    reintroduction = raw_headers.get("Reintroduction", "").strip() or None

    body_start_idx = idx + 1 if idx < len(lines) else len(lines)
    prose_lines, h2_headings = extract_prose_and_h2s(lines, body_start_idx)

    metadata = NoteMetadata(
        title=title,
        status_raw=status_raw,
        status_kind=status_kind,
        status_reason=status_reason,
        archived_date=archived_date,
        domain=domain,
        components=components,
        supersedes=supersedes,
        depends_on=depends_on,
        reintroduction=reintroduction,
        raw_headers=raw_headers,
        header_errors=header_errors,
        body_start_line=body_start_idx + 1,
    )

    return AgentNote(
        lifecycle=lifecycle,
        note_class=note_class,
        rel_path=rel_path,
        abs_path=abs_path,
        date=date,
        topic=topic,
        lines=lines,
        prose_lines=prose_lines,
        h2_headings=h2_headings,
        metadata=metadata,
    )


def walk_note_tree(
    notes_root: Path = NOTES_ROOT,
    include_archived: bool = False,
) -> Tuple[List[AgentNote], List[str]]:
    """
    扫描 .agents/notes/ 目录树，校验顶层生命周期目录、封闭分类目录与文件命名规则。
    返回 (解析后的 AgentNote 列表, 结构错误列表)。
    """
    notes: List[AgentNote] = []
    errors: List[str] = []

    if not notes_root.exists():
        errors.append(f"structure: [TREE-GATE] 找不到 Agent Notes 根目录 {notes_root}")
        return notes, errors

    allowed_lifecycles = set(ACTIVE_LIFECYCLES) | {ARCHIVE_LIFECYCLE}

    for entry in sorted(notes_root.iterdir(), key=lambda p: p.name):
        if entry.name in FORBIDDEN_ROOT_FILES:
            errors.append(
                f"structure: [TREE-GATE] .agents/notes/{entry.name} — 严禁建立集中式索引文件，请直接浏览生命周期目录树或使用 scripts/note_cli.py"
            )
            continue
        if entry.is_file():
            if entry.name not in NOTES_ROOT_ALLOWLIST:
                errors.append(
                    f"structure: [TREE-GATE] .agents/notes/{entry.name} — 根目录仅允许 {', '.join(sorted(NOTES_ROOT_ALLOWLIST))}"
                )
            continue
        if entry.is_dir() and entry.name not in allowed_lifecycles:
            errors.append(
                f"structure: [TREE-GATE] .agents/notes/{entry.name}/ — 未知的生命周期文件夹（允许: {', '.join(ACTIVE_LIFECYCLES)} 及 {ARCHIVE_LIFECYCLE}/）"
            )

    target_lifecycles = list(ACTIVE_LIFECYCLES) + ([ARCHIVE_LIFECYCLE] if include_archived else [])

    for lifecycle in target_lifecycles:
        lc_dir = notes_root / lifecycle
        if not lc_dir.exists():
            errors.append(f"structure: [TREE-GATE] 缺少生命周期目录 .agents/notes/{lifecycle}/")
            continue

        for child in sorted(lc_dir.rglob("*")):
            if child.is_dir():
                rel_dir = child.relative_to(notes_root).as_posix()
                segs = rel_dir.split("/")
                if len(segs) == 2 and segs[1] not in NOTE_CLASSES:
                    errors.append(
                        f"structure: [TREE-GATE] {rel_dir}/ — 未知的分类文件夹 {segs[1]!r}（允许封闭集合: {', '.join(NOTE_CLASSES)}）"
                    )
                elif len(segs) > 2:
                    errors.append(
                        f"structure: [TREE-GATE] {rel_dir}/ — 目录层级过深，期望格式为 {{lifecycle}}/{{class}}/yyyy-mm-dd-topic.md"
                    )
                continue

            rel_file = child.relative_to(notes_root).as_posix()
            segs = rel_file.split("/")

            # 允许生命周期根目录下的 AGENTS.md（以及 archived/manifest.json）
            if len(segs) == 2:
                allowed_at_lc_root = set(LIFECYCLE_ROOT_ALLOWLIST)
                if lifecycle == ARCHIVE_LIFECYCLE:
                    allowed_at_lc_root.add("manifest.json")
                if segs[1] in allowed_at_lc_root:
                    continue
                errors.append(
                    f"structure: [TREE-GATE] {rel_file} — 文件必须放入具体分类子目录 {{lifecycle}}/{{class}}/yyyy-mm-dd-topic.md"
                )
                continue

            if len(segs) != 3:
                errors.append(
                    f"structure: [TREE-GATE] {rel_file} — 路径层级错误（期望 {{lifecycle}}/{{class}}/yyyy-mm-dd-topic.md）"
                )
                continue

            _, cls_name, filename = segs
            if cls_name not in NOTE_CLASSES:
                continue  # 目录级已报错

            m = FILENAME_RE.match(filename)
            if not m:
                errors.append(
                    f"structure: [TREE-GATE] {rel_file} — 文件名必须符合 yyyy-mm-dd-topic.md 格式（小写字母/数字/连字符）"
                )
                continue

            date_str, topic = m.group(1), m.group(2)
            if not SLUG_RE.match(topic):
                errors.append(
                    f"structure: [TREE-GATE] {rel_file} — 文件名主题部分 {topic!r} 必须仅使用小写字母、数字和连字符"
                )
                continue

            note = parse_note_file(child, lifecycle, cls_name, rel_file, date_str, topic)
            notes.append(note)

    return notes, errors
