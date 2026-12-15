import json
import shlex
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
COMMENT = "homelab: preserve Cilium host identity before kube-router"


# Evaluating the NixOS flake needs nix and iptables-translate, which CI runners do not have.
@unittest.skipUnless(shutil.which("nix") and shutil.which("iptables-translate"), "needs nix and iptables-translate")
class CiliumHostMarkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = subprocess.run(
            [
                "nix", "eval", "--json", "--no-write-lock-file",
                str(ROOT / "nixos")
                + "#nixosConfigurations.k3s-work-01.config.networking.firewall",
                "--apply", "f: { start = f.extraCommands; stop = f.extraStopCommands; }",
            ],
            check=True, capture_output=True, text=True,
        )
        cls.commands = json.loads(result.stdout)

    def test_host_mark_rule_is_scoped_and_nonterminating(self):
        lines = [line for line in self.commands["start"].splitlines() if COMMENT in line]
        self.assertEqual(len(lines), 2, "expected idempotent check and add")
        check, add = map(shlex.split, lines)
        self.assertEqual(check[check.index("-C"):check.index("-C") + 2], ["-C", "OUTPUT"])
        self.assertEqual(check[:-2], ["-C" if x == "-A" else x for x in add])
        self.assertEqual(check[-2:], ["2>/dev/null", "||"])
        self.assertEqual(add[add.index("-t") + 1], "mangle")
        self.assertEqual(add[add.index("-o") + 1], "cilium_host")
        self.assertEqual(add[add.index("-j") + 1], "MARK")
        self.assertEqual(add[add.index("--set-xmark") + 1], "0xc00/0xf00")
        excluded = [add[i + 1] for i, token in enumerate(add) if token == "--mark"]
        self.assertEqual(excluded, ["0xd00/0xf00", "0xe00/0xf00", "0x400/0xf00", "0xa00/0xe00", "0x800/0xe00"])
        translated = subprocess.run(
            ["iptables-translate", *add[1:]], check=True, capture_output=True, text=True,
        )
        self.assertIn("mark set", translated.stdout)

    def test_metrics_access_is_limited_to_peer_node_sources(self):
        lines = [line for line in self.commands["start"].splitlines() if "9962,9963" in line]
        sources = set()
        for line in lines:
            rule = shlex.split(line)
            self.assertEqual(rule[rule.index("--dports") + 1], "9962,9963")
            self.assertEqual(rule[rule.index("-p") + 1], "tcp")
            self.assertEqual(rule[rule.index("-j") + 1], "nixos-fw-accept")
            sources.add(rule[rule.index("-s") + 1])
            subprocess.run(["iptables-translate", *rule[1:]], check=True, capture_output=True)
        self.assertEqual(len(lines), 6)
        self.assertEqual(sources, {"192.168.1.131", "192.168.1.151", "192.168.1.152", "192.168.1.154", "192.168.1.157", "192.168.1.158"})

    def test_stop_removes_only_the_managed_rule(self):
        lines = [line for line in self.commands["stop"].splitlines() if COMMENT in line]
        self.assertEqual(len(lines), 1)
        remove = shlex.split(lines[0])
        self.assertIn("-D", remove)
        self.assertNotIn("-F", remove)
        self.assertNotIn("-X", remove)
        start = next(line for line in self.commands["start"].splitlines() if COMMENT in line and "-A OUTPUT" in line)
        self.assertEqual(remove[:-3], ["-D" if x == "-A" else x for x in shlex.split(start)])
        self.assertEqual(remove[-3:], ["2>/dev/null", "||", "true"])


if __name__ == "__main__":
    unittest.main()
