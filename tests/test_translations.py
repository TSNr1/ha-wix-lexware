import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "wix_lexware"
T = ROOT / "translations"


def keys(node, prefix=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from keys(v, f"{prefix}.{k}" if prefix else k)
    else:
        yield prefix


class Translations(unittest.TestCase):
    def test_german_and_english_have_the_same_keys(self):
        de = json.loads((T / "de.json").read_text(encoding="utf-8"))
        en = json.loads((T / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(set(keys(de)), set(keys(en)))

    def test_every_service_and_sensor_is_translated(self):
        de = json.loads((T / "de.json").read_text(encoding="utf-8"))
        services = {line.split(":")[0] for line in (ROOT / "services.yaml").read_text().splitlines()
                    if line and not line.startswith(" ")}
        self.assertEqual(services, set(de["services"]))
        self.assertEqual(set(de["entity"]["sensor"]), {"pending_orders", "waiting_mails", "waiting_payments", "error_orders", "last_invoice", "last_fetch", "orders_overview"})

    def test_webhook_texts_carry_both_placeholders(self):
        for lang in ("de", "en"):
            data = json.loads((T / f"{lang}.json").read_text(encoding="utf-8"))
            for text in (data["config"]["step"]["webhook"]["description"], data["options"]["step"]["webhook"]["description"]):
                self.assertIn("{url}", text)
                self.assertIn("{secret}", text)

    def test_manifest_version_matches_changelog(self):
        version = json.loads((ROOT / "manifest.json").read_text())["version"]
        changelog = (ROOT.parents[1] / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn(f"## [{version}]", changelog)


if __name__ == "__main__":
    unittest.main()
