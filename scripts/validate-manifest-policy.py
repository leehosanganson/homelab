#!/usr/bin/env python3
"""Reject new direct-manifest policy debt relative to a trusted checkout."""

import argparse
import pathlib
import subprocess
import sys

import yaml


GROUPS = ("apps", "infra", "monitoring")


def violations(root):
    found = set()
    for group in GROUPS:
        path = root / "kubernetes" / group / "overlays/production"
        rendered = subprocess.check_output(["kustomize", "build", str(path)], text=True)
        for doc in yaml.safe_load_all(rendered):
            if not doc:
                continue
            kind = doc.get("kind")
            spec = doc.get("spec", {})
            if kind == "Pod":
                pod = spec
            elif kind in ("Deployment", "StatefulSet", "DaemonSet", "Job"):
                pod = spec["template"]["spec"]
            elif kind == "CronJob":
                pod = spec["jobTemplate"]["spec"]["template"]["spec"]
            else:
                continue
            meta = doc["metadata"]
            identity = (group, kind, meta.get("namespace", ""), meta["name"])
            for container in pod.get("containers", []) + pod.get("initContainers", []):
                context = container.get("securityContext", {})
                inherited = pod.get("securityContext", {})
                checks = {
                    "nonroot": context.get("runAsNonRoot", inherited.get("runAsNonRoot")) is True
                    and context.get("runAsUser", inherited.get("runAsUser")) != 0,
                    "no-escalation": context.get("allowPrivilegeEscalation") is False,
                    "drop-all": "ALL" in context.get("capabilities", {}).get("drop", []),
                    "not-privileged": context.get("privileged") is not True,
                    "no-literal-env": all("value" not in env for env in container.get("env", [])),
                }
                if container in pod.get("containers", []):
                    checks["readiness"] = "readinessProbe" in container or kind in ("Job", "CronJob")
                for rule, passes in checks.items():
                    if not passes:
                        found.add(identity + (container["name"], rule))
    for group in GROUPS:
        for path in (root / "kubernetes" / group).rglob("*"):
            if path.suffix not in (".yaml", ".yml"):
                continue
            relative = path.relative_to(root)
            if "base" not in relative.parts or path.name == "kustomization.yaml":
                continue
            for doc in yaml.safe_load_all(path.read_text()):
                if isinstance(doc, dict) and doc.get("kind") in ("ConfigMap", "ExternalSecret", "Ingress", "IngressRoute"):
                    found.add((str(relative), doc["kind"], doc.get("metadata", {}).get("namespace", ""), doc.get("metadata", {}).get("name", ""), "overlay-only"))
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=pathlib.Path, required=True, help="Trusted base checkout")
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        before = violations(args.baseline.resolve())
        after = violations(args.root.resolve())
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError, subprocess.CalledProcessError) as error:
        print(f"Policy input/build failed: {error}", file=sys.stderr)
        return 2
    added = after - before
    for item in sorted(added):
        print("NEW: " + " / ".join(item))
    print(f"Policy debt: baseline={len(before)}, current={len(after)}, new={len(added)}")
    print("Scope: direct rendered workloads and base layout only; Helm Pods and schema completeness are not covered.")
    return 1 if added else 0


if __name__ == "__main__":
    sys.exit(main())
