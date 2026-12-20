"""Check quantization trial isolation and real downloader failure paths."""
import copy
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SHA = ["532ceb5d5b32f90d3a75abc52d574440c1eef7bc4b8c32449e26bd33865157fc", "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"]


def render(name):
    return list(yaml.safe_load_all(subprocess.check_output(
        ["kustomize", "build", str(ROOT / "kubernetes/apps/llama.cpp/overlays" / name)], text=True)))


def pod(docs):
    return next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]


class QuantTests(unittest.TestCase):
    def test_only_model_path_and_downloader_change(self):
        baseline, candidate = render("default"), render("trial-iq2-s")
        before, after = pod(baseline), pod(candidate)
        args = after["containers"][0]["args"]
        self.assertEqual(args[1], "/models/Qwen4-35B-A3B-UD-IQ2_S-00001-of-00002.gguf")
        args[1] = before["containers"][0]["args"][1]
        script = after["initContainers"][0]["command"][-1]
        for value in SHA + ["85a51187d937d87d799be9a10fa30732ee31432c", "unsloth/Qwen4-35B-A3B-GGUF"]:
            self.assertIn(value, script)
        after["initContainers"][0]["command"] = copy.deepcopy(before["initContainers"][0]["command"])
        self.assertEqual(candidate, baseline)

    def test_backend_sampling_changes_only_sampling_flag(self):
        baseline, candidate = render("trial-iq2-s"), render("trial-iq2-backend-sampling")
        args = pod(candidate)["containers"][0]["args"]
        self.assertEqual(args[-1], "--backend-sampling")
        args.pop()
        self.assertEqual(candidate, baseline)

    def test_four_threads_changes_only_explicit_thread_settings(self):
        baseline, candidate = render("trial-iq2-s"), render("trial-iq2-four-threads")
        args = pod(candidate)["containers"][0]["args"]
        self.assertEqual(args[-4:], ["--threads", "4", "--threads-batch", "8"])
        del args[-4:]
        self.assertEqual(candidate, baseline)

    def test_f16_kv_changes_only_cache_types_and_fit_margin(self):
        baseline, candidate = render("trial-iq2-s"), render("trial-iq2-f16-kv")
        before, after = pod(baseline)["containers"][0]["args"], pod(candidate)["containers"][0]["args"]
        changed = {i: (b, a) for i, (b, a) in enumerate(zip(before, after)) if b != a}
        self.assertEqual(len(before), len(after))
        self.assertEqual(changed, {14: ("1536", "768"), 22: ("q4_0", "f16"), 24: ("q4_0", "f16")})
        self.assertEqual([after[i - 1] for i in changed], ["--fit-target", "-ctk", "-ctv"])
        pod(candidate)["containers"][0]["args"] = before
        self.assertEqual(candidate, baseline)

    def test_embedded_mtp_adds_only_speculation_and_fit_margin(self):
        baseline, candidate = render("trial-iq2-f16-kv"), render("trial-iq2-f16-mtp")
        args = pod(candidate)["containers"][0]["args"]
        self.assertEqual(args[-2:], ["--spec-type", "draft-mtp"])
        self.assertNotIn("--spec-draft-model", args)
        self.assertEqual(args[13:15], ["--fit-target", "256"])
        del args[-2:]
        args[14] = "768"
        self.assertEqual(candidate, baseline)

    def test_resident_embeddings_only_disable_lazy_rows_and_mapping(self):
        baseline, candidate = render("trial-iq2-f16-mtp"), render("trial-iq2-resident-embeddings")
        args = pod(candidate)["containers"][0]["args"]
        self.assertEqual(args[15:17], ["--lazy-mode", "off"])
        self.assertEqual(args[-2:], ["--load-mode", "none"])
        resources = pod(candidate)["containers"][0]["resources"]
        self.assertEqual((resources["requests"]["memory"], resources["limits"]["memory"]), ("13Gi", "14Gi"))
        resources["requests"]["memory"], resources["limits"]["memory"] = "12Gi", "16Gi"
        del args[-2:]
        args[16] = "on"
        self.assertEqual(candidate, baseline)

    def test_downloader_failure_and_resume_contracts(self):
        script = pod(render("trial-iq2-s"))["initContainers"][0]["command"][-1]
        payload = b"quant fixture"
        for sha in SHA:
            script = script.replace(sha, hashlib.sha256(payload).hexdigest())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = script.replace("cd /models", f'cd "{root}"')
            for name, body in {
                "df": '#!/bin/sh\necho "Filesystem blocks Used Available Use Mounted"\ncase "$1" in -Pi) free=${INODES:-999999999};; *) free=${FREE:-999999999};; esac\necho "fake 999999999 0 $free 0 ."\n',
                "curl": '''#!/usr/bin/env python3
import os,sys
from pathlib import Path
p=Path(sys.argv[sys.argv.index('--output')+1])
with Path('calls').open('a') as f:f.write('download\\n')
if os.environ.get('INTERRUPT'):
 p.write_bytes(b'quant');sys.exit(18)
if os.environ.get('CORRUPT'):p.write_bytes(b'bad')
else:p.write_bytes(b'quant fixture')
''',
            }.items():
                path = root / name
                path.write_text(body)
                path.chmod(0o755)
            def run(**settings):
                return subprocess.run(["sh", "-c", script], env={**os.environ, "PATH": directory + ":" + os.environ["PATH"], **settings}, capture_output=True).returncode
            self.assertNotEqual(run(FREE="0"), 0)
            self.assertFalse((root / "calls").exists())
            self.assertNotEqual(run(INTERRUPT="1"), 0)
            self.assertEqual(len(list(root.glob("*.partial"))), 1)
            self.assertFalse(list(root.glob("*.gguf")))
            self.assertNotEqual(run(CORRUPT="1"), 0)
            self.assertFalse(list(root.glob("*.partial")))
            self.assertEqual(run(INODES="0"), 0)
            files = list(root.glob("*.gguf"))
            self.assertEqual(len(files), 2)
            calls = (root / "calls").read_text()
            self.assertEqual(run(), 0)
            self.assertEqual((root / "calls").read_text(), calls)
            files[0].write_bytes(b"bad cached file")
            self.assertNotEqual(run(), 0)
            self.assertEqual(files[0].read_bytes(), b"bad cached file")
            self.assertEqual((root / "calls").read_text(), calls)
