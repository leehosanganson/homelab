"""Open a GitHub issue for each credential in the inventory that is close to expiry.

Usage: credential-expiry-check.py [--dry-run] [--today YYYY-MM-DD] [inventory.toml]

Exit status is 1 when the inventory is invalid or, outside --dry-run, when a
credential has already expired, so the scheduled run fails loudly.
"""

import argparse
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tomllib

DEFAULT_INVENTORY = Path(__file__).resolve().parents[1] / ".github/expiring-credentials.toml"
REQUIRED = ("name", "id", "expires", "used_by", "renew")


def load(path):
    data = tomllib.loads(Path(path).read_text())
    creds = data.get("credential", [])
    names = set()
    for c in creds:
        missing = [k for k in REQUIRED if not c.get(k)]
        if missing:
            raise ValueError(f"{c.get('name', '<unnamed>')}: missing {', '.join(missing)}")
        if type(c["expires"]) is not dt.date:
            raise ValueError(f"{c['name']}: expires must be a bare date like 2027-01-31")
        if c["name"] in names:
            raise ValueError(f"{c['name']}: duplicate name")
        names.add(c["name"])
    return int(data.get("warn_days", 30)), creds


def due(creds, today, warn_days):
    """Credentials expiring within warn_days, soonest first, with days left."""
    out = [(c, (c["expires"] - today).days) for c in creds]
    return sorted([(c, d) for c, d in out if d <= warn_days], key=lambda x: x[1])


def title(cred):
    # Stable per credential so a daily run finds the issue it already opened.
    return f"Credential expiring: {cred['name']}"


def body(cred, days_left):
    when = f"expired {-days_left} day(s) ago" if days_left < 0 else f"expires in {days_left} day(s)"
    return (
        f"**{cred['id']}** {when} ({cred['expires']}).\n\n"
        f"- Used by: {cred['used_by']}\n"
        f"- Renew: {cred['renew']}\n\n"
        "After renewing, update `expires` in `.github/expiring-credentials.toml` and close this issue."
    )


def open_issue_titles():
    out = subprocess.run(
        ["gh", "issue", "list", "--state", "open", "--limit", "200", "--json", "title"],
        check=True, capture_output=True, text=True,
    ).stdout
    return {i["title"] for i in json.loads(out)}


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("inventory", nargs="?", default=DEFAULT_INVENTORY)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--today", type=dt.date.fromisoformat, default=dt.date.today())
    args = p.parse_args(argv)

    try:
        warn_days, creds = load(args.inventory)
    except (ValueError, tomllib.TOMLDecodeError) as err:
        print(f"Invalid inventory: {err}", file=sys.stderr)
        return 1

    pending = due(creds, args.today, warn_days)
    print(f"{len(creds)} credential(s) tracked; {len(pending)} within {warn_days} days.")
    existing = set() if args.dry_run or not pending else open_issue_titles()
    for cred, days_left in pending:
        t = title(cred)
        if args.dry_run or t in existing:
            print(f"{'would open' if args.dry_run else 'already open'}: {t} ({days_left} days)")
            continue
        subprocess.run(["gh", "issue", "create", "--title", t, "--body", body(cred, days_left)], check=True)
        print(f"opened: {t}")

    expired = [c["name"] for c, d in pending if d < 0]
    if expired and not args.dry_run:
        print(f"Expired: {', '.join(expired)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
