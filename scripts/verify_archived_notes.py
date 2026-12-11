#!/usr/bin/env python3
"""
归档 Agent Note 防篡改与仅追加封存门禁（verify_archived_notes.py）。

职责：
1. 校验 .agents/notes/archived/ 目录树封闭性（仅允许 AGENTS.md、manifest.json 与 6 个标准分类目录）
2. 校验每份归档记录的头部格式（第 3 行 Status: implemented，第 4 行 Archived: YYYY-MM-DD）
3. 对照 Git 历史基线（HEAD 或 NOTE_ARCHIVE_BASE_REF）强制执行 manifest.json 仅追加（Append-Only）规则，严禁修改或删除已封存记录
4. 校验磁盘上每份归档文件的 SHA-256 哈希与 manifest.json 完全一致
5. 支持 `--write` 模式：在证明既有封存记录零篡改的前提下，将新增归档文件写入 manifest.json
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from note_tree import FILENAME_RE, NOTE_CLASSES, NOTES_ROOT, REPO_ROOT, SLUG_RE

ARCHIVE_ROOT = NOTES_ROOT / "archived"
MANIFEST_PATH = ARCHIVE_ROOT / "manifest.json"
MANIFEST_REPO_REL = ".agents/notes/archived/manifest.json"
ALLOWED_ROOT_FILES = {"AGENTS.md", "manifest.json"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_manifest(raw_text: str) -> Dict[str, str]:
    data = json.loads(raw_text)
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("files"), dict):
        raise ValueError("manifest.json 必须为包含 `version: 1` 与 `files: {...}` 的 JSON 对象")
    files: Dict[str, str] = {}
    for k, v in data["files"].items():
        if not isinstance(k, str) or not isinstance(v, str) or not re.match(r"^[0-9a-f]{64}$", v):
            raise ValueError(f"manifest.json 包含非法条目: {k!r}: {v!r}")
        files[k] = v
    return files


def render_manifest(files: Dict[str, str]) -> str:
    ordered = {k: files[k] for k in sorted(files.keys())}
    return json.dumps({"version": 1, "files": ordered}, indent=2, ensure_ascii=False) + "\n"


def read_git_baseline_manifest(ref: str) -> Optional[Dict[str, str]]:
    """如果当前工作区处于 Git 仓库且存在对应 commit，读取基线 manifest.json；否则返回 None。"""
    try:
        chk = subprocess.run(
            ["git", "rev-parse", "--verify", f"{ref}^{{commit}}"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if chk.returncode != 0:
            return None
        ls_res = subprocess.run(
            ["git", "ls-tree", "--name-only", ref, "--", MANIFEST_REPO_REL],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if ls_res.returncode != 0 or not ls_res.stdout.strip():
            return {}
        show_res = subprocess.run(
            ["git", "show", f"{ref}:{MANIFEST_REPO_REL}"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return parse_manifest(show_res.stdout)
    except Exception:
        return None


def validate_archive_artifact(rel_path: str, raw_bytes: bytes) -> List[str]:
    errs: List[str] = []
    segs = rel_path.split("/")
    if len(segs) != 2:
        errs.append(f"{rel_path}: 归档文件路径必须为 archived/<class>/yyyy-mm-dd-topic.md")
        return errs
    _, filename = segs
    m = FILENAME_RE.match(filename)
    if not m or not SLUG_RE.match(m.group(2)):
        errs.append(f"{rel_path}: 归档文件名必须符合 yyyy-mm-dd-topic.md 格式")

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        errs.append(f"{rel_path}: 文件不是合法的 UTF-8 编码文本")
        return errs

    lines = text.splitlines()
    if len(lines) < 5:
        errs.append(f"{rel_path}: 归档文件内容过短，缺少必要的头部块")
        return errs
    if not re.match(r"^# Agent Note: \S+", lines[0]):
        errs.append(f"{rel_path}: 第 1 行必须为 `# Agent Note: <标题>`")
    if lines[1] != "":
        errs.append(f"{rel_path}: 第 2 行必须为空行")
    if lines[2] != "Status: implemented":
        errs.append(f"{rel_path}: 归档记录第 3 行必须保持 `Status: implemented`（当前为 {lines[2]!r}）")
    if not lines[3].startswith("Archived: ") or not DATE_RE.match(lines[3][len("Archived: ") :].strip()):
        errs.append(f"{rel_path}: 归档记录第 4 行必须为 `Archived: YYYY-MM-DD`（当前为 {lines[3]!r}）")

    return errs


def verify_or_seal_archive(write_mode: bool = False) -> Tuple[bool, List[str], List[str]]:
    """
    执行归档校验或追加封存。
    返回 (是否通过, 错误列表, 新增封存文件列表)。
    """
    errors: List[str] = []
    added: List[str] = []

    if not ARCHIVE_ROOT.exists():
        return False, ["[ARCHIVE-GATE] 缺少归档目录 `.agents/notes/archived/`"], added

    if not (ARCHIVE_ROOT / "AGENTS.md").exists():
        errors.append("缺少 `.agents/notes/archived/AGENTS.md`")

    found_classes = set()
    artifacts: Dict[str, bytes] = {}

    for entry in sorted(ARCHIVE_ROOT.iterdir(), key=lambda p: p.name):
        if entry.is_file():
            if entry.name not in ALLOWED_ROOT_FILES:
                errors.append(f"archived/{entry.name}: 归档根目录存在未授权文件")
            continue
        if not entry.is_dir():
            errors.append(f"archived/{entry.name}: 仅允许普通文件与标准分类目录")
            continue
        if entry.name not in NOTE_CLASSES:
            errors.append(f"archived/{entry.name}/: 未知的 Agent Note 分类目录")
            continue
        found_classes.add(entry.name)
        for child in sorted(entry.iterdir(), key=lambda p: p.name):
            rel = f"{entry.name}/{child.name}"
            if not child.is_file():
                errors.append(f"archived/{rel}: 归档分类目录下仅允许存放普通文件")
                continue
            raw = child.read_bytes()
            artifacts[rel] = raw
            errors.extend(validate_archive_artifact(rel, raw))

    for required_cls in NOTE_CLASSES:
        if required_cls not in found_classes:
            errors.append(f"archived/{required_cls}/: 缺少必需的归档分类目录")

    manifest_files: Dict[str, str] = {}
    if MANIFEST_PATH.exists():
        try:
            manifest_files = parse_manifest(MANIFEST_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"archived/manifest.json: {exc}")
    elif not write_mode:
        errors.append(
            "缺少 `archived/manifest.json`；请运行 `python3 scripts/verify_archived_notes.py --write` 初始化或封存归档产物"
        )

    # 对照 Git 基线检查 Append-Only 不变性
    base_ref = os.environ.get("NOTE_ARCHIVE_BASE_REF", "HEAD")
    baseline = read_git_baseline_manifest(base_ref)
    if baseline is not None:
        for old_path, old_hash in baseline.items():
            cur_hash = manifest_files.get(old_path)
            if cur_hash is None:
                errors.append(
                    f"archived/manifest.json: 严禁删除已封存的历史归档条目 `{old_path}`（对照 Git 基线 {base_ref}）"
                )
            elif cur_hash != old_hash:
                errors.append(
                    f"archived/manifest.json: 严禁篡改已封存归档条目 `{old_path}` 的哈希值（基线 {old_hash[:12]}… vs 当前 {cur_hash[:12]}…）"
                )

    # 对照当前 manifest.json 与磁盘实际文件
    new_manifest_files = dict(manifest_files)
    for sealed_path, sealed_hash in manifest_files.items():
        if sealed_path not in artifacts:
            errors.append(f"archived/{sealed_path}: 已封存的归档文件从磁盘丢失，严禁删除或移动已归档文件")
        else:
            actual_hash = sha256_bytes(artifacts[sealed_path])
            if actual_hash != sealed_hash:
                errors.append(
                    f"archived/{sealed_path}: 归档文件内容已被篡改！（期望 SHA-256 {sealed_hash[:12]}…，实际 {actual_hash[:12]}…）"
                )

    for disk_path, raw in sorted(artifacts.items()):
        if disk_path not in manifest_files:
            added.append(disk_path)
            new_manifest_files[disk_path] = sha256_bytes(raw)
            if not write_mode:
                errors.append(
                    f"archived/{disk_path}: 新增归档文件尚未在 `archived/manifest.json` 中封存，请运行 `python3 scripts/verify_archived_notes.py --write`"
                )

    if errors:
        return False, [f"[ARCHIVE-GATE] {err}" for err in errors], added

    if write_mode:
        rendered = render_manifest(new_manifest_files)
        if not MANIFEST_PATH.exists() or MANIFEST_PATH.read_text(encoding="utf-8") != rendered:
            MANIFEST_PATH.write_text(rendered, encoding="utf-8")

    return True, [], added


def main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    write_mode = len(args) == 1 and args[0] == "--write"
    if len(args) > 0 and not write_mode:
        print("用法: python3 scripts/verify_archived_notes.py [--write]", file=sys.stderr)
        return 1

    ok, errors, added = verify_or_seal_archive(write_mode=write_mode)
    if not ok:
        print("verify_archived_notes: 归档防篡改门禁发现违规：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    manifest_files = parse_manifest(MANIFEST_PATH.read_text(encoding="utf-8"))
    if write_mode:
        print(
            f"verify_archived_notes: 成功封存 {len(added)} 份新增归档记录（总计封存 {len(manifest_files)} 份，既有封存零篡改）。"
        )
    else:
        print(
            f"verify_archived_notes: [ARCHIVE-GATE] 已校验 {len(manifest_files)} 份归档记录，清单与磁盘一致。"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
