import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

import yaml


class Deployment(TestCase):
    def test_credentials_created_once(self):
        with TemporaryDirectory() as tmp:
            command = [sys.executable, str(Path("deploy/bootstrap.py").resolve())]
            subprocess.run(command, check=True, cwd=tmp)
            path = Path(tmp, ".env")
            keys = path.read_bytes()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            entries = [line for line in keys.splitlines() if line and not line.startswith(b"#")]
            values = [line.split(b"=", 1)[1] for line in entries]
            self.assertEqual(len(values), 4)
            self.assertEqual(len(set(values)), 4)
            token_entry = next(line for line in entries if line.startswith(b"HARNESS_TOKENS="))
            user, token = token_entry.split(b"=", 1)[1].split(b":", 1)
            self.assertEqual(user, b"local")
            self.assertEqual(len(token), 64)
            self.assertNotEqual(subprocess.run(command, cwd=tmp, capture_output=True).returncode, 0)
            self.assertEqual(path.read_bytes(), keys)

    def test_private_paths_ignored(self):
        for path in (".env", ".env.prod", "data/a.json", "models/test.pt",
                     "profiles/private.example.json", "secrets/cvat", "gold/labels.json",
                     "frames/1.png", "runs/receipt.json", "weights/model", "guidelines/sop.md"):
            with self.subTest(path=path):
                subprocess.run(["git", "check-ignore", "-q", "--", path], check=True,
                               env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})

    def test_isolated_stack(self):
        stack = yaml.safe_load(Path("compose.yaml").read_text())
        self.assertEqual(set(stack["networks"]), {"control", "sandbox", "ingress"})
        for network in ("control", "sandbox"):
            self.assertTrue(stack["networks"][network]["internal"])
        self.assertEqual(stack["networks"]["ingress"]["driver_opts"][
            "com.docker.network.bridge.host_binding_ipv4"], "127.0.0.1")
        services = stack["services"]
        for name, service in services.items():
            self.assertEqual("ingress" in service["networks"], name == "local")
            self.assertEqual(bool(service.get("ports")), name == "local")
            if name != "local":
                self.assertTrue(set(service["networks"]) <= {"control", "sandbox"})
            self.assertFalse(service.get("privileged"))
            for port in service.get("ports", []):
                self.assertTrue(port.startswith("127.0.0.1:"))
            for volume in service.get("volumes", []):
                self.assertNotIn("docker.sock", volume)
        harness = services["harness"]
        self.assertTrue(harness["read_only"])
        self.assertTrue(all(v.endswith(":ro") for v in harness["volumes"]))
        self.assertFalse(set(harness["networks"]) & set(services["cvat_db"]["networks"]))
        self.assertEqual(set(harness["environment"]), {"PROFILE_PATH", "PLANNER_PASSWORD", "HARNESS_TOKENS"})

    def test_verification_workflow_parses(self):
        workflow = yaml.safe_load(Path(".github/workflows/phase0.yml").read_text())
        steps = workflow["jobs"]["cpu"]["steps"]
        self.assertTrue(any("deploy/model-requirements.txt" in s.get("run", "") for s in steps))
        self.assertEqual(workflow["jobs"]["sandbox"]["needs"], "cpu")

    def test_cvat_supervisor_configuration(self):
        services = yaml.safe_load(Path("compose.yaml").read_text())["services"]
        for name in ("cvat-server", "cvat-worker"):
            env = services[name]["environment"]
            self.assertEqual(env["CVAT_REDIS_INMEM_PORT"], "6379")
            self.assertEqual(env["CVAT_REDIS_ONDISK_PORT"], "6666")
            self.assertIn("CVAT_REDIS_INMEM_PASSWORD", env)
            self.assertIn("SMOKESCREEN_OPTS", env)
            self.assertIn("opa", env["no_proxy"].split(","))
