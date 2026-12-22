"""Check which jobs and steps can see business credentials."""
from pathlib import Path
import unittest

try:
    import yaml
except ImportError:
    yaml = None


@unittest.skipIf(yaml is None, "Requires PyYAML")
class WorkflowPermissions(unittest.TestCase):
    def test_only_required_steps_receive_secrets(self):
        database = {"DATABASE_URL"}
        cookies = {"GEOCOOKIE_PREMIUM", "GEOCOOKIE_NONPREMIUM"}
        auth = cookies | {"GEOCACHING_COOKIE_STATE_KEY"}
        expected = {
            "crawl_caches.py": database | auth,
            "crawl_logs.py": database | auth,
            "crawl_archived_logs.py": database | auth,
            "audit_certitude_usage.py": database | auth,
            "diagnose_auth.py": auth,
            "assign_cities.py": database,
            "crawl_certitude.py": database,
            "generate_certitude.py": database,
            "generate_data.py": database | cookies,
            "crawl_user_regdates.py": database | cookies | {"REG_COOKIE"},
            "notify_series_requests.py": database | {"NOTIFY_RECEIVER", "NOTIFY_PASSWORD", "NOTIFY_SENDER"},
            "Setup SSH deploy key": {"DEPLOY_KEY"},
        }
        found = set()
        for filename in ("crawl.yml", "crawl-archived-logs.yml", "notify.yml"):
            workflow = yaml.safe_load((Path(".github/workflows") / filename).read_text(encoding="utf8"))
            self.assertEqual(workflow["permissions"], {"contents": "read"})
            self.assertNotIn("secrets.", str(workflow.get("env")))
            for job in workflow["jobs"].values():
                for key, value in job.get("env", {}).items():
                    if "secrets." in str(value):
                        self.assertEqual(key, "HAS_COOKIE_STATE")
                        self.assertIn("GEOCACHING_COOKIE_STATE_KEY != ''", value)
                for step in job["steps"]:
                    if "actions/checkout" in step.get("uses", ""):
                        self.assertFalse(step["with"]["persist-credentials"])
                    label = step.get("name", "") + " " + step.get("run", "")
                    match = next((name for name in expected if name in label), None)
                    actual = {k for k, v in step.get("env", {}).items() if "secrets." in str(v)}
                    self.assertEqual(actual, expected.get(match, set()), label)
                    if match:
                        found.add(match)
        self.assertEqual(found, set(expected))
