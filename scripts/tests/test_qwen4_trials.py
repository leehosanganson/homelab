"""Check opt-in performance trials without touching the live service."""

import hashlib
import importlib.util
from pathlib import Path
import subprocess
import unittest

import yaml

import test_qwen4_deployment

ROOT = Path(__file__).resolve().parents[2]


class TrialTests(unittest.TestCase):
    def test_batch_trials_preserve_every_other_server_setting(self):
        def render(name):
            return list(yaml.safe_load_all(subprocess.check_output(
                ["kustomize", "build", str(ROOT / "kubernetes/apps/llama.cpp/overlays" / name)],
                text=True,
            )))

        baseline = render("default")
        server = next(d for d in baseline if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(server["args"][server["args"].index("-ub") + 1], "128")
        for batch in (64, 128):
            with self.subTest(batch=batch):
                candidate = render(f"trial-batch-{batch}")
                expected = next(d for d in baseline if d["kind"] == "Deployment")
                actual = next(d for d in candidate if d["kind"] == "Deployment")
                args = actual["spec"]["template"]["spec"]["containers"][0]["args"]
                self.assertEqual(args[args.index("-ub") + 1], str(batch))
                args[args.index("-ub") + 1] = "128"
                self.assertEqual(candidate, baseline)
                self.assertEqual(actual, expected)

    def test_ram_loading_trial_changes_only_regular_weight_loading(self):
        def render(name):
            return list(yaml.safe_load_all(subprocess.check_output(
                ["kustomize", "build", str(ROOT / "kubernetes/apps/llama.cpp/overlays" / name)],
                text=True,
            )))
        baseline = render("default")
        candidate = render("trial-ram-loading")
        server = next(d for d in candidate if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(server["args"][-2:], ["--load-mode", "none"])
        self.assertEqual(server["args"][server["args"].index("--lazy-mode") + 1], "on")
        del server["args"][-2:]
        self.assertEqual(candidate, baseline)

    def test_mtp_preparation_preserves_target_and_verifies_sidecar(self):
        documents = list(yaml.safe_load_all(subprocess.check_output(
            ["kustomize", "build", str(ROOT / "kubernetes/apps/llama.cpp/overlays/trial-mtp-prepare")],
            text=True,
        )))
        pod = next(d for d in documents if d["kind"] == "Deployment")["spec"]["template"]["spec"]
        baseline = yaml.safe_load((ROOT / "kubernetes/apps/llama.cpp/base/deployment.yaml").read_text())
        self.assertEqual(pod["containers"], baseline["spec"]["template"]["spec"]["containers"])
        downloader = next(c for c in pod["initContainers"] if c["name"] == "download-mtp")
        script = downloader["command"][-1]
        self.assertIn("06c1bf24df22f0045948928730f4ac8169a81f30", script)
        self.assertIn("8dd9648352fd1f95c83998acac8850aa993dc24ced00209708212c1aa08a35a1", script)
        self.assertIn("mtp-Qwen4-35B-A3B-Q4_0.gguf", script)
        self.assertIn("sha256sum -c -", script)
        self.assertTrue(downloader["securityContext"]["runAsNonRoot"])
        self.assertNotIn("--spec-type", pod["containers"][0]["args"])

    def test_mtp_trial_enables_only_verified_sidecar_arguments(self):
        def render(name):
            return list(yaml.safe_load_all(subprocess.check_output(
                ["kustomize", "build", str(ROOT / "kubernetes/apps/llama.cpp/overlays" / name)],
                text=True,
            )))
        baseline = render("trial-mtp-prepare")
        candidate = render("trial-mtp")
        server = next(d for d in candidate if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(server["args"][-4:], [
            "--spec-type", "draft-mtp", "--spec-draft-model",
            "/models/mtp-Qwen4-35B-A3B-Q4_0.gguf",
        ])
        del server["args"][-4:]
        self.assertEqual(candidate, baseline)

    def test_cpu_preflight_reports_missing_guest_flags(self):
        spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts/qwen4-cpu-preflight.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        host = "flags : sse avx avx2 fma f16c\n"
        guest = "flags : sse\n"
        result = module.compare(host, guest)
        self.assertEqual(result["host_missing"], [])
        self.assertEqual(result["guest_missing"], ["avx", "avx2", "f16c", "fma"])
        self.assertEqual(module.compare(host, host)["guest_missing"], [])

    def test_cpu_preflight_checks_all_cpu_flag_sets(self):
        spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts/qwen4-cpu-preflight.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        flags = "flags : avx avx2 f16c fma\n\nflags : avx f16c fma\n"
        self.assertEqual(module.compare(flags, flags)["host_missing"], ["avx2"])
        with self.assertRaises(ValueError):
            module.compare("", flags)


class MtpDownloaderTests(test_qwen4_deployment.DownloaderTests):
    def setUp(self):
        super().setUp()
        deployment = yaml.safe_load((ROOT / "kubernetes/apps/llama.cpp/overlays/trial-mtp-prepare/patch-mtp-download.yaml").read_text())
        self.model = self.directory / "mtp-Qwen4-35B-A3B-Q4_0.gguf"
        self.partial = self.model.with_suffix(".gguf.partial")
        self.script = deployment["spec"]["template"]["spec"]["initContainers"][0]["command"][-1]
        self.script = self.script.replace("cd /models", f'cd "{self.directory}"').replace(
            "8dd9648352fd1f95c83998acac8850aa993dc24ced00209708212c1aa08a35a1",
            hashlib.sha256(self.payload).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
