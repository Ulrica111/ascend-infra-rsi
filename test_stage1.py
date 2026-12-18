"""无需 GPU、NPU、torch 或网络。使用真实留存回执与隔离的临时测试副本。"""
from pathlib import Path
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from bridge import assess, project, check_vendor
from rsi import RUNS, flags, grade, next_variants, campaign
from task14157 import read, dump, source, input_root, verify, POLICY, sha, variant
from review import validate


class Project(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg=read(POLICY)
        cls.root=input_root()
        cls.receipts=next((x for x in sorted(RUNS.glob("*T*Z-cpu"),reverse=True)
                      if read(x/"summary.json")["status"]=="CPU_REPLAY_COMPLETE"),None)

    def test_pins(self):
        check_vendor()
        if not self.root.exists():
            self.skipTest("需要 #14157 任务目录")
        self.assertEqual(verify(self.root,self.cfg).COMMIT,self.cfg["commit"])

    def test_replay(self):
        if self.receipts is None:
            self.skipTest("需要一次已完成的 CPU 回放")
        s=validate(self.receipts)
        self.assertEqual(s["parent"],s["initial"])
        self.assertFalse(s["task_accepted"])
        rejected=s["rounds"][1]
        self.assertEqual((rejected["action"],rejected["first_failure"]),("REJECTED_AS_EXPECTED","repeat-31"))

    def test_abbas(self):
        steps=project.project_steps(flags(self.cfg,"npu"))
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
        with patch("rsi.verify"), patch.dict(os.environ,{},clear=True), self.assertRaisesRegex(ValueError, "租约"):
            campaign("npu",None)

    def test_knowledge_changes_order(self):
        if not self.root.exists():
            self.skipTest("需要 #14157 任务目录")
        base=source(self.root)
        items=self.cfg["variants"]
        previous=[dict(base=sha(base.encode()),source=sha(variant(base,items[0]).encode()),
                       action="ROLLBACK_QUALITY")]
        self.assertEqual(next_variants(self.cfg,previous,base)[0]["id"],items[1]["id"])

    def test_tampering(self):
        if self.receipts is None:
            self.skipTest("需要一次已完成的 CPU 回放")
        with tempfile.TemporaryDirectory(dir=RUNS) as tmp:
            folder=Path(tmp)/"trial"
            shutil.copytree(self.receipts/"tile2048",folder)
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

    def test_incomplete_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            verdict=project.assess_project(Path(tmp),flags(self.cfg,"cpu"),{})
        self.assertEqual(verdict["verdict"],"INCONCLUSIVE")


if __name__=="__main__":
    unittest.main()
