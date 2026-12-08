import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
STRATEGY = ROOT.parent / "custom_components" / "wix_lexware" / "frontend" / "wix-lexware-strategy.js"


@unittest.skipUnless(shutil.which("node"), "node fehlt")
class Strategy(unittest.TestCase):
    def test_builds_dashboard_from_entities_of_the_integration(self):
        done = subprocess.run(["node", str(ROOT / "strategy_check.mjs"), str(STRATEGY)], capture_output=True, text=True, check=True)
        result = json.loads(done.stdout)
        self.assertEqual(result["views"], ["uebersicht", "funktionen"])
        self.assertEqual(result["sections"], 4)
        self.assertTrue(result["usesOverview"] and result["usesPayments"])
        self.assertEqual(result["tags"], ["ll-strategy-dashboard-wix-lexware", "ll-strategy-wix-lexware"])
        self.assertTrue(result["emptyHint"])
