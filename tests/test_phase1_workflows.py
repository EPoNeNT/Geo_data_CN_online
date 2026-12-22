import base64
import hashlib
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class WorkflowSafetyTests(unittest.TestCase):
    def test_notify_passes_request_id_through_environment(self):
        workflow = (ROOT / ".github/workflows/notify.yml").read_text(encoding="utf-8")
        run = workflow.split("      - name: Notify", 1)[1]
        env = run.split("        run: |", 1)[0]
        script = run.split("        run: |", 1)[1]
        self.assertRegex(env, r"REQUEST_ID:\s*\$\{\{\s*inputs\.request_id\s*\}\}")
        self.assertNotRegex(script, r"\$\{\{")
        self.assertIn('"$REQUEST_ID"', script)
        self.assertIn('python notify_series_requests.py --decision-request-id "$REQUEST_ID"', script)

    @unittest.skipUnless(shutil.which("bash"), "bash is unavailable")
    def test_notify_request_id_inputs_are_shell_safe(self):
        workflow = (ROOT / ".github/workflows/notify.yml").read_text(encoding="utf-8")
        run = workflow.split("        run: |", 1)[1]
        script = "\n".join(line[10:] if line.startswith("          ") else line for line in run.splitlines())
        # A shell function intercepts every invocation without sending mail.
        script = """python() { printf '%s\\n' "$@"; }
""" + script
        for value in ("", "123", "001", "0", "-4", "a b", "abc", "1\n2"):
            with self.subTest(value=value):
                result = subprocess.run(
                    ["bash", "-c", script], env=dict(os.environ, REQUEST_ID=value),
                    capture_output=True, text=True, timeout=10,
                )
                if value in ("", "123", "001"):
                    self.assertEqual(result.returncode, 0, result.stderr)
                    args = ["notify_series_requests.py"]
                    if value:
                        args.extend(["--decision-request-id", value])
                    self.assertEqual(result.stdout.splitlines(), args)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")

    def test_crawl_pins_github_host_key_and_requires_strict_checking(self):
        workflow = (ROOT / ".github/workflows/crawl.yml").read_text(encoding="utf-8")
        self.assertRegex(workflow, r"(?im)^\s*StrictHostKeyChecking\s+yes\s*$")
        key = re.search(r"(?m)^ +github\.com ssh-ed25519 (\S+)$", workflow)
        self.assertIsNotNone(key)
        digest = hashlib.sha256(base64.b64decode(key.group(1), validate=True)).digest()
        self.assertEqual(base64.b64encode(digest).decode().rstrip("="),
                         "+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU")
        self.assertIn("UserKnownHostsFile ~/.ssh/geodataing_hosts", workflow)
        self.assertIn('GIT_SSH_COMMAND="ssh -F $HOME/.ssh/geodataing_config"', workflow)


if __name__ == "__main__":
    unittest.main()
