"""无需 GPU、NPU、torch 或网络。在临时目录内生成自检回执并验证。"""
from pathlib import Path
import os
import shutil
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

from bridge import assess, project, check_vendor
from rsi import flags, grade, next_variants, campaign
from task_api import ROOT, DEFAULT, read, dump, adapter, config, task_dir, sha, variant
from review import validate


class Project(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg=config(DEFAULT)
        cls.tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.base=Path(cls.tmp.name)
        for path in ROOT.glob("*.py"):
            shutil.copy2(path,cls.base/path.name)
        for folder in ("vendor","tasks/self-check"):
            shutil.copytree(ROOT/folder,cls.base/folder)
        for command in (["rsi.py","replay"],["rsi.py","verify"],["review.py"]):
            subprocess.run([sys.executable,"-B",*command],cwd=cls.base,check=True,capture_output=True)
        cls.receipts=next((cls.base/"runs").glob("*T*Z-cpu"))

    def test_pins(self):
        check_vendor()
        self.assertTrue(adapter(DEFAULT).doctor()["checks"])

    def test_replay(self):
        s=validate(self.receipts)
        self.assertEqual(s["parent"],s["initial"])
        self.assertFalse(s["task_accepted"])
        rejected=s["rounds"][1]
        self.assertEqual((rejected["action"],rejected["first_failure"]),("REJECTED_AS_EXPECTED","exact"))

    def test_abbas(self):
        steps=project.project_steps(flags(self.cfg,"cpu"))
        self.assertEqual([x["side"] for x in steps[2:6]],["baseline","candidate","candidate","baseline"])

    def test_noise_and_gates(self):
        for ratio,verdict in [(0.90,"above_gate"),(1.05,"below_gate")]:
            stats=project.paired_statistics([1]*10,[ratio]*10,direction="minimize",
                       min_improvement_pct=3,point_gate_passed=ratio<1,decides=True)
            self.assertEqual(stats["gate_relation"],verdict)
        small=project.paired_statistics([1]*5,[0.7]*5,direction="minimize",
                       min_improvement_pct=3,point_gate_passed=True,decides=True)
        self.assertEqual(small["status"],"insufficient_pairs")

    def test_cpu_never_promoted(self):
        d=dict(status="completed",verdict="PASS",guards={"small":{"safe":True}})
        self.assertEqual(grade("trial","cpu",d,self.cfg),"DIAGNOSTIC_ONLY")
        self.assertEqual(grade("trial","npu",d,self.cfg),"SCREEN_PASS")
        d["guards"]["small"]["safe"]=False
        self.assertNotEqual(grade("trial","npu",d,self.cfg),"SCREEN_PASS")

    def test_noise_blocks_device_search(self):
        d=dict(status="completed",verdict="INCONCLUSIVE",paired_statistics={"interval":[0.8,1.3]})
        self.assertEqual(grade("aa","npu",d,self.cfg),"STOP_DRIFT")

    def test_no_lease(self):
        with patch.dict(os.environ,{},clear=True), self.assertRaisesRegex(ValueError, "租约"):
            campaign("npu",None)

    def test_knowledge_changes_order(self):
        base=adapter(DEFAULT).source()
        items=self.cfg["variants"]
        second=dict(items[0],id="alt",new=items[0]["new"].replace("budget -= length","budget = budget - length"))
        cfg=dict(self.cfg,variants=[items[0],second])
        previous=[dict(base=sha(base.encode()),source=sha(variant(base,items[0]).encode()),
                       action="ROLLBACK_QUALITY")]
        self.assertEqual(next_variants(cfg,previous,base)[0]["id"],"alt")

    def test_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/"trial"
            shutil.copytree(self.receipts/"remaining",folder)
            plan=read(folder/"plan.json")
            result=folder/"execution/measurement-001-candidate/result.json"
            doc=read(result)
            doc["latency_us"]=0.00001
            dump(result,doc)
            with self.assertRaises(ValueError):
                assess(folder,plan)
            (folder/"candidate.py").write_text("pass",encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"候选版本"):
                assess(folder,plan)

    def test_task_boundaries(self):
        with self.assertRaises(ValueError):
            task_dir("../invalid")
        with patch.dict(os.environ, {"ASCEND_RSI_LEASE":"isolated-test"}), patch.object(sys,"platform","linux"):
            with self.assertRaisesRegex(ValueError,"不支持"):
                campaign("npu","isolated-test",DEFAULT)

    def test_review_evidence(self):
        out=self.base/"knowledge"/DEFAULT/self.receipts.name
        records=read(out/"records.json")
        self.assertEqual([row["id"] for row in records],["aa","negative","remaining"])
        self.assertTrue(all(not row["approved_for_release"] for row in records))
        report=(out/"复盘.md").read_text(encoding="utf-8")
        self.assertIn(f"# {DEFAULT} 实验复盘",report)
        self.assertIn("4 / 4",report)

    def test_incomplete_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            verdict=project.assess_project(Path(tmp),flags(self.cfg,"cpu"),{})
        self.assertEqual(verdict["verdict"],"INCONCLUSIVE")


if __name__=="__main__":
    unittest.main()
