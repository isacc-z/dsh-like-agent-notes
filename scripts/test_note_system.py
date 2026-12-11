#!/usr/bin/env python3
"""
Agent Notes 研发知识治理体系端到端自动化测试套件（test_note_system.py）。

验证范围：
1. 当前工作区通过全部门禁（verify_notes + verify_archived_notes + note_cli audit）。
2. 临时目录中的全流程：
   - new 生成的草稿可通过冲突检测，但未填写的 [待填写] 占位被 [SLOP-GATE] 拦截
   - transition -> rejected 记录 Reintroduction，pitfalls 与 check-conflicts 召回
   - check-conflicts 报告同组件并发草稿
   - transition -> implemented 成功移动并列出待完成项；残留"待实现"被 [SLOP-GATE] 拦截
   - [ORPHAN-GATE]、[DEADPATH-GATE]、[BUDGET-GATE] 拦截
   - archive 封存、逐条列出入站链接，篡改被 [ARCHIVE-GATE] 拦截
3. 独立安装（init）：只复制 doc 技能目录即可安装，并保留宿主已有文件。
4. Git 基线：归档文件与清单同时被改时，仍拦截已封存条目的哈希变更。
5. 安装包 bundle/ 与源文件逐字节一致。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import re
from pathlib import Path

from note_cli import BUNDLE_REL_FILES
from note_tree import NOTE_CLASSES

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
PLACEHOLDER_LINE_RE = re.compile(r"\[待填写: [^\]]*\]")


def fill_template(path: Path) -> None:
    """把 new 生成的 [待填写: …] 占位替换为实际内容。"""
    text = path.read_text(encoding="utf-8")
    path.write_text(PLACEHOLDER_LINE_RE.sub("已与用户确认的内容。", text), encoding="utf-8")


class TestAgentNoteGovernanceSystem(unittest.TestCase):
    def test_01_live_workspace_gates_and_audit_pass(self) -> None:
        """验证当前真实工作区通过 verify_notes、verify_archived_notes 与 note_cli audit 全景巡检。"""
        res_notes = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "verify_notes.py")],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_notes.returncode, 0, f"verify_notes 失败:\n{res_notes.stderr}")

        res_arch = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "verify_archived_notes.py")],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_arch.returncode, 0, f"verify_archived_notes 失败:\n{res_arch.stderr}")

        res_audit = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "note_cli.py"), "audit"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_audit.returncode, 0, f"audit 失败:\n{res_audit.stderr}")
        self.assertIn("全部门禁通过", res_audit.stdout)

    def test_02_end_to_end_gates_and_lifecycle_in_sandbox(self) -> None:
        """在临时目录中演练完整生命周期与各门禁拦截。"""
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = Path(tmp)
            shutil.copytree(REPO_ROOT / "scripts", sandbox / "scripts")
            shutil.copytree(REPO_ROOT / ".agents", sandbox / ".agents")
            shutil.copytree(REPO_ROOT / "docs", sandbox / "docs")
            shutil.copy2(REPO_ROOT / "AGENTS.md", sandbox / "AGENTS.md")
            shutil.copy2(REPO_ROOT / ".rgignore", sandbox / ".rgignore")

            def run_script(script_name: str, *args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(sandbox / "scripts" / script_name), *args],
                    cwd=sandbox,
                    capture_output=True,
                    text=True,
                )

            # 1. 创建一个最终被否决的提案，沉淀带翻转条件（Reintroduction）的避坑项
            r1 = run_script(
                "note_cli.py",
                "new",
                "--class",
                "architecture",
                "--title",
                "引入重型外部向量数据库存储提案",
                "--slug",
                "vector-db-for-notes",
                "--domain",
                "agent-governance",
                "--components",
                "ci-gates,docs-specs",
                "--date",
                "2026-12-01",
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            rej_prop_path = ".agents/notes/proposed/architecture/2026-12-01-vector-db-for-notes.md"

            # 未填写的模板占位不能提交
            r_unfilled = run_script("verify_notes.py")
            self.assertNotEqual(r_unfilled.returncode, 0, "未填写的 [待填写] 占位必须被拦截")
            self.assertIn("[SLOP-GATE]", r_unfilled.stderr)
            self.assertIn("待填写/待确认", r_unfilled.stderr)
            fill_template(sandbox / rej_prop_path)

            r_reject = run_script(
                "note_cli.py",
                "transition",
                rej_prop_path,
                "rejected",
                "--reason",
                "单仓库决策规模无需常驻向量库进程，纯文件与确定性过滤已足够且零运维成本。",
                "--reintroduction",
                "当活跃未归档决策超过 1000 篇且跨多仓库联邦检索时可重新评估。",
            )
            self.assertEqual(r_reject.returncode, 0, r_reject.stderr)

            # 验证 pitfalls 子命令能同时提取否决原因与翻转条件
            r_pit = run_script("note_cli.py", "pitfalls", "--component", "ci-gates")
            self.assertEqual(r_pit.returncode, 0)
            self.assertIn("单仓库决策规模无需常驻向量库进程", r_pit.stdout)
            self.assertIn("当活跃未归档决策超过 1000 篇", r_pit.stdout)

            # 2. 创建两篇修改同一组件 ci-gates 的并发提案，测试并发竞争预警与避坑召回
            r_p1 = run_script(
                "note_cli.py",
                "new",
                "--class",
                "feature",
                "--title",
                "支持门禁增量缓存加速机制",
                "--slug",
                "gate-incremental-cache",
                "--domain",
                "agent-governance",
                "--components",
                "ci-gates",
                "--date",
                "2026-12-05",
            )
            self.assertEqual(r_p1.returncode, 0, r_p1.stderr)

            r_p2 = run_script(
                "note_cli.py",
                "new",
                "--class",
                "feature",
                "--title",
                "支持门禁并行多进程扫描",
                "--slug",
                "gate-parallel-runner",
                "--domain",
                "agent-governance",
                "--components",
                "ci-gates",
                "--date",
                "2026-12-06",
            )
            self.assertEqual(r_p2.returncode, 0, r_p2.stderr)
            fill_template(sandbox / ".agents/notes/proposed/feature/2026-12-05-gate-incremental-cache.md")
            fill_template(sandbox / ".agents/notes/proposed/feature/2026-12-06-gate-parallel-runner.md")
            self.assertIn("2026-12-05-gate-incremental-cache.md", r_p2.stdout)
            self.assertIn("2026-12-01-vector-db-for-notes.md", r_p2.stdout)
            self.assertIn("翻转条件 (Reintroduction)", r_p2.stdout)

            # 3. 测试 [SLOP-GATE]：流转至 implemented 时包含规格残留词汇“待实现”被阻断
            p1_rel = ".agents/notes/proposed/feature/2026-12-05-gate-incremental-cache.md"
            p1_abs = sandbox / p1_rel
            p1_abs.write_text(
                p1_abs.read_text(encoding="utf-8") + "\n补充说明：缓存失效策略待实现。\n",
                encoding="utf-8",
            )
            r_trans = run_script("note_cli.py", "transition", p1_rel, "implemented")
            self.assertEqual(r_trans.returncode, 0, "transition 是机械流转，移动成功即返回 0")
            self.assertFalse(p1_abs.exists())
            self.assertIn("[SLOP-GATE]", r_trans.stdout, "流转后应列出待完成的门禁项")
            r_slop = run_script("verify_notes.py")
            self.assertNotEqual(r_slop.returncode, 0, "包含'待实现'的 implemented 记录应当被 [SLOP-GATE] 拦截")
            self.assertIn("[SLOP-GATE]", r_slop.stderr)

            # 修复“待实现”为现在时态，但故意不在 docs/specs/agent-governance.md 中添加反向链接 -> 触发 [ORPHAN-GATE] 阻断！
            imp1_rel = ".agents/notes/implemented/feature/2026-12-05-gate-incremental-cache.md"
            imp1_abs = sandbox / imp1_rel
            imp1_text = imp1_abs.read_text(encoding="utf-8")
            for heading in ("## 决策", "## 验证", "## 后果"):
                self.assertIn(heading, imp1_text)
            self.assertNotIn("## 提案", imp1_text)
            imp1_abs.write_text(
                imp1_abs.read_text(encoding="utf-8").replace(
                    "补充说明：缓存失效策略待实现。", "补充说明：缓存失效策略按文件哈希实时校验。"
                ),
                encoding="utf-8",
            )
            r_orphan_fail = run_script("verify_notes.py")
            self.assertNotEqual(r_orphan_fail.returncode, 0, "未被 specs 或 AGENTS.md 链接的孤儿 implemented 记录必须被拦截")
            self.assertIn("[ORPHAN-GATE]", r_orphan_fail.stderr)

            # 完成知识压缩（在 docs/specs/agent-governance.md 中添加指向该 implemented Note 的反向链接），验证通过
            spec_gov = sandbox / "docs" / "specs" / "agent-governance.md"
            orig_spec_gov = spec_gov.read_text(encoding="utf-8")
            spec_gov.write_text(
                orig_spec_gov
                + "\n- 增量缓存加速契约详见 [缓存决策](../../.agents/notes/implemented/feature/2026-12-05-gate-incremental-cache.md)。\n",
                encoding="utf-8",
            )
            r_verify_ok = run_script("verify_notes.py")
            self.assertEqual(r_verify_ok.returncode, 0, r_verify_ok.stderr)

            # 4. 测试 [DEADPATH-GATE]：在 docs/specs/agent-governance.md 反引号中写入不存在的代码路径 `scripts/non_existent_bot.py`
            spec_gov.write_text(
                spec_gov.read_text(encoding="utf-8") + "\n由 `scripts/non_existent_bot.py` 执行额外扫描。\n",
                encoding="utf-8",
            )
            r_deadpath_fail = run_script("verify_notes.py")
            self.assertNotEqual(r_deadpath_fail.returncode, 0, "引用不存在的仓库路径必须被 [DEADPATH-GATE] 拦截")
            self.assertIn("[DEADPATH-GATE]", r_deadpath_fail.stderr)
            self.assertIn("scripts/non_existent_bot.py", r_deadpath_fail.stderr)

            # 恢复 spec_gov 为合法内容
            spec_gov.write_text(
                orig_spec_gov
                + "\n- 增量缓存加速契约详见 [缓存决策](../../.agents/notes/implemented/feature/2026-12-05-gate-incremental-cache.md)。\n",
                encoding="utf-8",
            )
            self.assertEqual(run_script("verify_notes.py").returncode, 0)

            # 5. 测试 [BUDGET-GATE]：让 docs/specs/agent-governance.md 超过 200 行分形拆分上限
            spec_gov.write_text(
                spec_gov.read_text(encoding="utf-8") + ("\n新增未拆分组件细节行" * 210),
                encoding="utf-8",
            )
            r_spinout_fail = run_script("verify_notes.py")
            self.assertNotEqual(r_spinout_fail.returncode, 0, "超出 200 行的领域规格必须触发 [BUDGET-GATE] 阻断")
            self.assertIn("[BUDGET-GATE]", r_spinout_fail.stderr)

            # 恢复 spec_gov
            spec_gov.write_text(
                orig_spec_gov
                + "\n- 增量缓存加速契约详见 [缓存决策](../../.agents/notes/implemented/feature/2026-12-05-gate-incremental-cache.md)。\n",
                encoding="utf-8",
            )

            # 6. 测试 [ARCHIVE-GATE]：归档封存（archive）与防篡改拦截
            r_arch = run_script("note_cli.py", "archive", imp1_rel, "--date", "2026-12-09")
            self.assertEqual(r_arch.returncode, 0, r_arch.stderr)
            archived_abs = sandbox / ".agents/notes/archived/feature/2026-12-05-gate-incremental-cache.md"
            self.assertTrue(archived_abs.exists())
            # 入站链接被机械改指归档路径，并逐条列出供人工三选一处理
            self.assertIn("archived/feature/2026-12-05-gate-incremental-cache.md", spec_gov.read_text(encoding="utf-8"))
            self.assertIn("docs/specs/agent-governance.md:", r_arch.stdout)
            self.assertIn("改指现行权威", r_arch.stdout)
            self.assertEqual(run_script("verify_archived_notes.py").returncode, 0)

            orig_archived = archived_abs.read_text(encoding="utf-8")
            archived_abs.write_text(orig_archived + "\n<!-- 偷偷篡改历史 -->\n", encoding="utf-8")
            r_tamper = run_script("verify_archived_notes.py")
            self.assertNotEqual(r_tamper.returncode, 0, "篡改已归档文件必须被 SHA-256 清单门禁拦截")
            self.assertIn("已被篡改", r_tamper.stderr)

            archived_abs.write_text(orig_archived, encoding="utf-8")
            self.assertEqual(run_script("verify_archived_notes.py").returncode, 0)

    def test_03_portable_init_and_standalone_skill_bundle(self) -> None:
        """只复制 doc 技能目录，也能安装全部工作流技能与门禁。"""
        with tempfile.TemporaryDirectory() as tmp:
            standalone_skill = Path(tmp) / "copied-doc-skill"
            shutil.copytree(REPO_ROOT / ".agents" / "skills" / "doc", standalone_skill, ignore=shutil.ignore_patterns("__pycache__"))

            ext_repo = Path(tmp) / "my-existing-app"
            ext_repo.mkdir(parents=True)
            (ext_repo / "AGENTS.md").write_text(
                "# AGENTS.md — 外部业务项目\n\n## 业务构建命令\n- `npm test`\n",
                encoding="utf-8",
            )
            (ext_repo / ".rgignore").write_text("dist/\n", encoding="utf-8")

            # 直接使用单独拷出的 skill 目录内部的 bundle/scripts/note_cli.py 初始化外部项目
            res_init = subprocess.run(
                [
                    sys.executable,
                    str(standalone_skill / "bundle" / "scripts" / "note_cli.py"),
                    "init",
                    "--target",
                    str(ext_repo),
                ],
                cwd=ext_repo,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_init.returncode, 0, f"自包含 bundle init 失败:\n{res_init.stderr}")

            skills = ext_repo / ".agents" / "skills"
            for name in ("design", "doc", "review", "simplify", "grilling", "tdd", "diagnose", "retro", "writing-for-agents"):
                with self.subTest(skill=name):
                    self.assertIn(f"name: {name}\n", (skills / name / "SKILL.md").read_text(encoding="utf-8"))
            self.assertTrue((skills / "doc" / "bundle" / "scripts" / "note_cli.py").is_file())
            self.assertIn("`npm test`", (ext_repo / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertTrue((ext_repo / ".rgignore").read_text(encoding="utf-8").startswith("dist/\n"))
            self.assertFalse((ext_repo / "docs" / "specs" / "agent-governance.md").exists())

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                result = subprocess.run([sys.executable, "-B", *args], cwd=ext_repo, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result

            run("scripts/note_cli.py", "audit")
            host_doc = ext_repo / "docs" / "architecture.md"
            host_doc.write_text("# 业务项目架构\n", encoding="utf-8")
            host_rules = (ext_repo / "AGENTS.md").read_bytes()
            run("scripts/note_cli.py", "init", "--target", ".")
            self.assertEqual(host_doc.read_text(encoding="utf-8"), "# 业务项目架构\n")
            self.assertEqual((ext_repo / "AGENTS.md").read_bytes(), host_rules)

            clean_repo = Path(tmp) / "empty-app"
            run(str(skills / "doc" / "bundle" / "scripts" / "note_cli.py"), "init", "--target", str(clean_repo))
            self.assertNotIn("npm test", (clean_repo / "AGENTS.md").read_text(encoding="utf-8"))
            run(str(clean_repo / "scripts" / "note_cli.py"), "audit")

    @unittest.skipUnless(shutil.which("git"), "归档历史基线测试需要 Git")
    def test_04_archive_rejects_resealed_note_against_git_baseline(self) -> None:
        """归档文件与当前清单一致时，仍必须与已提交的清单一致。"""
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = Path(tmp)
            scripts = sandbox / "scripts"
            scripts.mkdir()
            for script in ("note_tree.py", "verify_archived_notes.py"):
                shutil.copy2(SCRIPTS_DIR / script, scripts / script)

            archive = sandbox / ".agents" / "notes" / "archived"
            for note_class in NOTE_CLASSES:
                (archive / note_class).mkdir(parents=True)
            shutil.copy2(REPO_ROOT / ".agents" / "notes" / "archived" / "AGENTS.md", archive / "AGENTS.md")
            note_rel = "testing/2026-12-09-archive-baseline.md"
            note = archive / note_rel
            note.write_bytes(
                b"# Agent Note: Archive baseline\n\nStatus: implemented\nArchived: 2026-12-09\n"
                b"Domain: agent-governance\nComponents: ci-gates\n\nOriginal decision.\n"
            )

            env = {
                key: value for key, value in os.environ.items()
                if not key.startswith("GIT_") and key != "NOTE_ARCHIVE_BASE_REF"
            }
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(args, cwd=sandbox, env=env, capture_output=True, text=True)

            def check_archive(*args: str) -> subprocess.CompletedProcess[str]:
                return run(sys.executable, str(scripts / "verify_archived_notes.py"), *args)

            sealed = check_archive("--write")
            self.assertEqual(sealed.returncode, 0, sealed.stderr)
            for git_args in (
                ("init", "--quiet", "--template="),
                ("add", "--", str(archive.relative_to(sandbox))),
                ("-c", "user.name=Agent Note Test", "-c", "user.email=note-test@example.invalid",
                 "commit", "--quiet", "-m", "Seal archive baseline"),
            ):
                result = run("git", *git_args)
                self.assertEqual(result.returncode, 0, result.stderr)

            baseline = check_archive()
            self.assertEqual(baseline.returncode, 0, baseline.stderr)

            changed_note = note.read_bytes() + b"Changed after sealing.\n"
            note.write_bytes(changed_note)
            manifest = archive / "manifest.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            data["files"][note_rel] = hashlib.sha256(changed_note).hexdigest()
            manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            result = check_archive()
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(f"严禁篡改已封存归档条目 `{note_rel}` 的哈希值", result.stderr)
            self.assertNotIn("归档文件内容已被篡改", result.stderr)

    def test_05_bundle_matches_sources(self) -> None:
        """doc/bundle/ 中的每个文件与仓库同路径源文件逐字节一致。"""
        bundle_root = REPO_ROOT / ".agents" / "skills" / "doc" / "bundle"
        for rel in BUNDLE_REL_FILES:
            with self.subTest(file=rel):
                self.assertEqual(
                    (bundle_root / rel).read_bytes(),
                    (REPO_ROOT / rel).read_bytes(),
                    f"{rel} 与安装包副本不一致；运行 python3 scripts/note_cli.py init --target . 刷新",
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
