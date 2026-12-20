"""Check the rendered model service against its CI and resource contracts."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[2]


class ModelDeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rendered = subprocess.check_output(
            ["kustomize", "build", str(ROOT / "kubernetes/apps/llama.cpp/overlays/default")],
            text=True,
        )
        cls.documents = list(yaml.safe_load_all(rendered))
        cls.deployment = next(
            doc for doc in cls.documents if doc["kind"] == "Deployment"
        )
        cls.pod = cls.deployment["spec"]["template"]["spec"]
        cls.server = cls.pod["containers"][0]

    def argument(self, name):
        args = self.server["args"]
        return args[args.index(name) + 1]

    def test_pinned_qwen_weights_are_verified_before_serving(self):
        script = self.pod["initContainers"][0]["command"][-1]
        self.assertIn("Qwen4-35B-A3B-Q4_K_M.gguf", script)
        self.assertIn("139730111990ae9f6dee8c4660d15a3b7a127c95", script)
        self.assertIn("064e8f1ca0dd253ca8e6ee0120824aec43c005163654e69f7f770bf640197dea", script)
        self.assertIn("sha256sum -c -", script)
        self.assertIn(".partial", script)
        self.assertNotIn("apt-get", script)
        self.assertEqual(self.argument("-m"), "/models/Qwen4-35B-A3B-Q4_K_M.gguf")

    def test_active_block_volume_excludes_retired_cache(self):
        claims = {doc["metadata"]["name"]: doc for doc in self.documents
                  if doc["kind"] == "PersistentVolumeClaim"}
        self.assertNotIn("llm-model-cache-pvc", claims)
        claim = claims["llm-model-cache-qwen4-pvc"]
        self.assertEqual(claim["spec"]["storageClassName"], "synology-retain")
        self.assertEqual(claim["spec"]["accessModes"], ["ReadWriteOnce"])
        self.assertEqual(self.pod["volumes"][0]["persistentVolumeClaim"]["claimName"],
                         "llm-model-cache-qwen4-pvc")
        self.assertEqual(self.pod["securityContext"]["fsGroup"], 1000)
        script = self.pod["initContainers"][0]["command"][-1]
        self.assertLess(script.index("mktemp"), script.index("curl --fail"))

    def test_ci_alias_and_context_budget_remain_compatible(self):
        config = json.loads((ROOT / ".github/opencode/opencode.json").read_text())
        provider, model = config["agent"]["dependency-reviewer"]["model"].split("/", 1)
        limits = config["provider"][provider]["models"][model]["limit"]
        self.assertIn(model, self.argument("--alias").split(","))
        self.assertEqual(int(self.argument("-c")), limits["context"])
        self.assertGreaterEqual(limits["output"], 8192)
        self.assertEqual(self.argument("-np"), "1")

    def test_generic_model_routes_match_across_callers(self):
        config = json.loads((ROOT / ".github/opencode/opencode.json").read_text())
        routes = yaml.safe_load(
            (ROOT / "kubernetes/apps/litellm/overlays/default/config.yaml").read_text()
        )["model_list"]
        self.assertEqual(self.argument("--alias"), "local-model")
        self.assertNotIn("unsloth/inkling-2-mini", {item["model_name"] for item in routes})
        route = next(item for item in routes if item["model_name"] == "local-model")
        self.assertEqual(route["litellm_params"]["model"], "openai/local-model")
        for agent in config["agent"].values():
            self.assertEqual(agent["model"], "litellm/local-model")
        for provider in ("litellm", "llama-cpp"):
            self.assertEqual(set(config["provider"][provider]["models"]), {"local-model"})

    def test_local_route_timeout_matches_client_without_changing_other_routes(self):
        config = json.loads((ROOT / ".github/opencode/opencode.json").read_text())
        gateway = yaml.safe_load(
            (ROOT / "kubernetes/apps/litellm/overlays/default/config.yaml").read_text()
        )
        for route in gateway["model_list"]:
            params = route["litellm_params"]
            if route["model_name"] == "local-model":
                self.assertEqual(params.get("timeout"),
                                 config["provider"]["litellm"]["options"]["timeout"] / 1000)
            else:
                self.assertNotIn("timeout", params)
        self.assertEqual(gateway["litellm_settings"]["request_timeout"], 600)

    def test_litellm_rollout_tracks_file_config(self):
        overlay = ROOT / "kubernetes/apps/litellm/overlays/default"
        documents = list(yaml.safe_load_all(subprocess.check_output(
            ["kustomize", "build", str(overlay)], text=True,
        )))
        deployment = next(doc for doc in documents if doc["kind"] == "Deployment")
        annotations = deployment["spec"]["template"]["metadata"].get("annotations", {})
        self.assertEqual(
            annotations.get("checksum/config"),
            hashlib.sha256((overlay / "config.yaml").read_bytes()).hexdigest(),
        )

    def test_memory_placement_leaves_gpu_headroom(self):
        self.assertEqual(self.argument("--fit"), "on")
        self.assertGreaterEqual(int(self.argument("--fit-target")), 1536)
        self.assertNotIn("-ngl", self.server["args"])
        self.assertEqual(self.argument("--lazy-mode"), "on")
        self.assertEqual(self.argument("--cache-ram"), "0")
        self.assertEqual(self.argument("-ctk"), "q4_0")
        self.assertEqual(self.argument("-ctv"), "q4_0")
        self.assertEqual(self.server["resources"]["limits"]["memory"], "16Gi")
        self.assertEqual(self.server["resources"]["requests"]["memory"], "12Gi")

    def test_server_has_priority_on_the_gpu_node(self):
        self.assertEqual(self.pod["priorityClassName"], "gpu-inference")
        priority = next(doc for doc in self.documents if doc["kind"] == "PriorityClass")
        self.assertEqual(priority["metadata"]["name"], "gpu-inference")
        self.assertFalse(priority["globalDefault"])
        self.assertEqual(priority["preemptionPolicy"], "PreemptLowerPriority")

    def test_cpu_can_burst_without_changing_scheduling_reservation(self):
        resources = self.server["resources"]
        self.assertEqual(resources["requests"]["cpu"], "2")
        self.assertNotIn("cpu", resources["limits"])
        self.assertEqual(resources["requests"]["nvidia.com/gpu"], "1")
        self.assertEqual(resources["limits"]["nvidia.com/gpu"], "1")

    def test_containers_are_nonroot_and_service_has_health_gates(self):
        for container in self.pod["containers"] + self.pod["initContainers"]:
            context = container["securityContext"]
            self.assertTrue(context["runAsNonRoot"])
            self.assertGreater(context["runAsUser"], 0)
            self.assertFalse(context["allowPrivilegeEscalation"])
            self.assertIn("ALL", context["capabilities"]["drop"])
        self.assertEqual(self.server["readinessProbe"]["httpGet"]["path"], "/health")
        self.assertIn("startupProbe", self.server)


class DownloaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.model = self.directory / "Qwen4-35B-A3B-Q4_K_M.gguf"
        self.partial = self.model.with_suffix(".gguf.partial")
        self.payload = b"verified model fixture"
        deployment = yaml.safe_load(
            (ROOT / "kubernetes/apps/llama.cpp/base/deployment.yaml").read_text()
        )
        self.script = deployment["spec"]["template"]["spec"]["initContainers"][0]["command"][-1]
        self.script = self.script.replace("cd /models", f'cd "{self.directory}"').replace(
            "064e8f1ca0dd253ca8e6ee0120824aec43c005163654e69f7f770bf640197dea",
            hashlib.sha256(self.payload).hexdigest(),
        )
        fake = self.directory / "curl"
        fake.write_text('''#!/usr/bin/env python3
import os
from pathlib import Path
import sys
args = sys.argv[1:]
assert "--continue-at" in args and args[args.index("--continue-at") + 1] == "-"
target = Path(args[args.index("--output") + 1])
with Path("calls").open("a") as log:
    log.write("download\\n")
payload = b"verified model fixture"
if os.environ.get("INTERRUPT"):
    target.write_bytes(payload[:8])
    sys.exit(18)
if os.environ.get("CORRUPT"):
    target.write_bytes(b"corrupt")
else:
    offset = target.stat().st_size if target.exists() else 0
    with target.open("ab") as stream:
        stream.write(payload[offset:])
''')
        fake.chmod(0o755)

    def run_download(self, **settings):
        return subprocess.run(
            ["sh", "-c", self.script],
            env={**os.environ, "PATH": f"{self.directory}:{os.environ['PATH']}", **settings},
            capture_output=True, text=True,
        )

    def test_interrupted_download_resumes_and_publishes_verified_file(self):
        self.assertNotEqual(self.run_download(INTERRUPT="1").returncode, 0)
        self.assertFalse(self.model.exists())
        self.assertEqual(self.partial.read_bytes(), self.payload[:8])
        self.assertEqual(self.run_download().returncode, 0)
        self.assertEqual(self.model.read_bytes(), self.payload)
        self.assertFalse(self.partial.exists())

    def test_bad_partial_is_not_published_and_next_start_recovers(self):
        self.assertNotEqual(self.run_download(CORRUPT="1").returncode, 0)
        self.assertFalse(self.model.exists())
        self.assertFalse(self.partial.exists())
        self.assertEqual(self.run_download().returncode, 0)
        self.assertEqual(self.model.read_bytes(), self.payload)

    def test_existing_valid_file_is_verified_without_network(self):
        self.model.write_bytes(self.payload)
        self.assertEqual(self.run_download().returncode, 0)
        self.assertFalse((self.directory / "calls").exists())

    def test_existing_corrupt_file_fails_without_overwriting(self):
        self.model.write_bytes(b"bad cached file")
        self.assertNotEqual(self.run_download().returncode, 0)
        self.assertEqual(self.model.read_bytes(), b"bad cached file")
        self.assertFalse((self.directory / "calls").exists())


if __name__ == "__main__":
    unittest.main()
