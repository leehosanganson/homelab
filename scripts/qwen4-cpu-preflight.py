#!/usr/bin/env python3
"""Compare saved host and guest cpuinfo without changing either machine."""

import argparse
import json
from pathlib import Path

REQUIRED = {"avx", "avx2", "f16c", "fma"}


def flags(cpuinfo):
    sets = [set(line.split(":", 1)[1].split())
            for line in cpuinfo.splitlines()
            if line.split(":", 1)[0].strip() == "flags" and ":" in line]
    if not sets:
        raise ValueError("cpuinfo has no CPU flags")
    return set.intersection(*sets)


def compare(host, guest):
    return {"host_missing": sorted(REQUIRED - flags(host)),
            "guest_missing": sorted(REQUIRED - flags(guest))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host-cpuinfo", type=Path, required=True)
    parser.add_argument("--guest-cpuinfo", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = compare(args.host_cpuinfo.read_text(), args.guest_cpuinfo.read_text())
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return int(bool(result["host_missing"] or result["guest_missing"]))


if __name__ == "__main__":
    raise SystemExit(main())
