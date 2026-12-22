"""协议 2 的离线验收。仅在临时目录内创建和修改测试任务。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from experiment.campaign import verify
from experiment.judge import evaluate, statistics
from experiment.protocol import validate
from experiment.workspace import changes
from task_api import ROOT, checksums, config, dump, read, sha


class Protocol(unittest.TestCase):
    def test_reject_invalid_contracts(self):
        cfg = config("project-check")
        for key, value in [
            ("protocol", 3), ("project", {"git": ".", "commit": "HEAD"}),
            ("editable", ["../src/"]), ("files", ["C:/x"]), ("files", ["x/../../a"]),
            ("checks", {"case": True}), ("profiles", {"cpu": {"check": "echo", "timeout_s": 2}}),
            ("candidates", cfg["candidates"] * 2),
            ("negative", {"patch": "x", "fails": "missing"}),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(dict(cfg, **{key: value}))
        bad = config("project-batch")
        bad["profiles"]["cpu"]["metrics"]["buffer_size"]["direction"] = "whatever"
        with self.assertRaises(ValueError):
            validate(bad)

    def test_only_declared_edits(self):
        self.assertEqual(changes({"src/a": "1"}, {"src/b": "2"}, ["src/"]), ["src/a", "src/b"])
        with self.assertRaises(ValueError):
            changes({}, {"src-private/a": "1"}, ["src/"])

    def test_baseline_and_fault_checks(self):
        cfg = config("project-check")
        valid = {k: True for k in cfg["checks"]}
        orig = {k: v == "pass" for k, v in cfg["checks"].items()}
        def fake(step, phase, side):
            return {"checks": orig if side == "baseline" else valid}
        spec = cfg["candidates"][0]
        self.assertEqual(evaluate(cfg, "cpu", spec, fake)["action"], "DIAGNOSTIC_ONLY")
        neg = dict(cfg["negative"], id="negative", hypothesis="检查")
        self.assertEqual(evaluate(cfg, "cpu", neg, fake)["action"], "STOP_BAD_JUDGE")
        orig.update(valid)
        self.assertEqual(evaluate(cfg, "cpu", spec, fake)["action"], "STOP_BASELINE")
        for wrong in [{}, {"checks": {"zero": True}}, {"checks": dict(valid, zero=1)}]:
            with self.assertRaises(ValueError):
                evaluate(cfg, "cpu", spec, lambda *args: wrong)

    def test_metric_rules_and_pair_order(self):
        cfg = config("project-batch")
        profile = cfg["profiles"]["cpu"]
        profile["warmups"] = 0
        del profile["build"]
        order = []
        def fake(step, phase, side):
            if phase == "check":
                return {"checks": {"sum": True, "tail": True}}
            order.append(side)
            return {"metrics": {"items_per_batch": 2 if side == "baseline" else 4, "buffer_size": 32}}
        row = evaluate(cfg, "cpu", cfg["candidates"][0], fake)
        self.assertEqual(order, ["baseline", "candidate", "candidate", "baseline"] * 3)
        self.assertEqual(row["action"], "DIAGNOSTIC_ONLY")
        self.assertTrue(row["metrics"]["items_per_batch"]["passed"])
        for direction, changed, ok in [("minimize", 80, True), ("maximize", 80, False),
                                       ("maximize", 120, True), ("minimize", 120, False)]:
            rule = dict(direction=direction, unit="x", min_improvement_pct=5)
            self.assertEqual(statistics(rule, [100]*6, [changed]*6, None)["passed"], ok)
        for invalid in [0, -1, float("inf"), True, "5"]:
            def malformed(step, phase, side):
                if phase == "check":
                    return fake(step, phase, side)
                return {"metrics": {"items_per_batch": invalid, "buffer_size": 1}}
            with self.assertRaises(ValueError):
                evaluate(cfg, "cpu", cfg["candidates"][0], malformed)


class ProjectCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "实验 workspace"
        self.root.mkdir()
        for f in ROOT.glob("*.py"):
            shutil.copy2(f, self.root)
        for f in ["vendor", "experiment", "skills/ascend-infra-rsi", "tasks/project-check",
                  "tasks/project-batch", "tasks/self-check"]:
            shutil.copytree(ROOT / f, self.root / f)
        shutil.copy2(ROOT / "README.md", self.root)
        self.env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
                        CUDA_VISIBLE_DEVICES="-1", ASCEND_RT_VISIBLE_DEVICES="")
        for k in list(self.env):
            if k.upper().startswith(("ASCEND_RSI_", "GIT_")):
                self.env.pop(k)
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def cli(self, *args, fail=False, root=None):
        proc = subprocess.run([sys.executable, "-B", *args], cwd=root or self.root, env=self.env,
                              encoding="utf-8", capture_output=True, timeout=150)
        self.assertEqual(proc.returncode == 0, not fail, proc.stdout + proc.stderr)
        return proc.stderr if fail else proc.stdout

    def latest(self):
        return sorted((self.root / "runs").glob("*-cpu"))[-1]

    def test_scaffold_skill_review_and_evidence(self):
        self.cli("rsi.py", "init", "--task", "custom")
        self.cli("rsi.py", "init", "--task", "custom", fail=True)
        entry = "skills/ascend-infra-rsi/scripts/ascend.py"
        self.cli(entry, "replay", "--task", "custom")
        run = self.latest()
        rows = verify(run)["rounds"]
        self.assertEqual([x["action"] for x in rows],
                         ["REJECTED_AS_EXPECTED", "ROLLBACK_QUALITY", "DIAGNOSTIC_ONLY"])
        self.assertEqual(len(read(run / "complete/plan.json")["changes"]), 2)
        self.assertEqual(len(json.loads(self.cli(entry, "find", "--task", "custom"))), 3)
        self.cli("rsi.py", "verify", "--task", "self-check", "--run", str(run), fail=True)
        self.cli("review.py", "--task", "self-check", "--run", str(run), fail=True)
        result = run / "complete/check-candidate.json"
        dump(result, {"checks": {}})
        with self.assertRaises(ValueError):
            verify(run)
        dump(run / "SHA256.json", checksums(run))
        with self.assertRaises(ValueError):
            verify(run)

    def test_portable_bundle(self):
        self.cli("package.py", "--task", "project-check")
        with zipfile.ZipFile(self.root / "dist/ascend-rsi-project-check.zip") as z:
            self.assertFalse(any("self-check" in s or "local_tasks/" in s for s in z.namelist()))
            z.extractall(self.root / "unpacked")
        base = self.root / "unpacked/ascend-infra-rsi"
        self.cli("rsi.py", "replay", "--task", "project-check", root=base)
        self.cli("rsi.py", "verify", "--task", "project-check", root=base)

    def test_command_failures_are_not_expected_case_failures(self):
        task = self.root / "tasks/project-check/task.json"
        data = read(task)
        for body, timeout, expected in [
            ("raise SystemExit(1)", 10, "退出码"),
            ("pass", 10, "RSI_RESULT"),
            ("import time; time.sleep(5)", 0.2, "超时"),
        ]:
            data["profiles"]["cpu"] = dict(check=["{python}", "-c", body], timeout_s=timeout)
            dump(task, data)
            msg = self.cli("rsi.py", "replay", "--task", "project-check", fail=True)
            self.assertIn(expected, msg)
            self.assertEqual(read(self.latest() / "summary.json")["status"], "STOP_ERROR")
            with self.assertRaises(ValueError):
                verify(self.latest())

    def test_frozen_git_checkout_and_policy(self):
        task = self.root / "tasks/project-check"
        repo = self.root.parent / "external"
        shutil.copytree(task / "project", repo)
        def git(*argv):
            return subprocess.check_output(["git", *argv], cwd=repo, env=self.env).decode().strip()
        git("init", "-q", "--template=")
        git("add", "allocation.py", "defaults.json")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "frozen")
        obj = read(task / "task.json")
        obj["project"] = {"git": str(repo), "commit": git("rev-parse", "HEAD")}
        dump(task / "task.json", obj)
        (repo / "allocation.py").write_bytes(b"dirty working tree")
        git("add", "allocation.py")
        original = git("diff", "--cached")
        self.cli("rsi.py", "replay", "--task", "project-check")
        self.assertEqual(verify(self.latest())["rounds"][-1]["action"], "DIAGNOSTIC_ONLY")
        self.assertEqual(original, git("diff", "--cached"))
        self.assertEqual((repo / "allocation.py").read_bytes(), b"dirty working tree")
        self.cli("package.py", "--task", "project-check", fail=True)
        obj["editable"] = ["allocation.py"]
        dump(task / "task.json", obj)
        self.assertIn("editable", self.cli("rsi.py", "doctor", "--task", "project-check", fail=True))

    @unittest.skipUnless(shutil.which("gcc"), "可选的 GCC 集成测试")
    def test_native_project(self):
        files = sorted((self.root / "experiment").glob("*.py"))
        before = [sha(p.read_bytes()) for p in files]
        self.cli("rsi.py", "replay", "--task", "project-batch")
        summary = verify(self.latest())
        self.assertFalse(summary["task_accepted"])
        self.assertEqual([r["action"] for r in summary["rounds"]],
                         ["AA_OK", "REJECTED_AS_EXPECTED", "NO_SELECTION", "DIAGNOSTIC_ONLY"])
        self.assertEqual(before, [sha(p.read_bytes()) for p in files])
        self.assertFalse((self.root / "tasks/project-batch/project/batch.exe").exists())


if __name__ == "__main__":
    unittest.main()
