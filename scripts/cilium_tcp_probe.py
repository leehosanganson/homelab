#!/usr/bin/env python3
"""Make one TCP connection without sending application data."""

import argparse
import ipaddress
import socket


def probe(host: str, port: int) -> str:
    address = ipaddress.ip_address(host)
    if not 1 <= port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    with socket.socket(family, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        try:
            client.connect((str(address), port))
        except TimeoutError:
            return "timeout"
        except ConnectionRefusedError:
            return "refused"
        except OSError:
            return "error"
    return "connected"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="numeric IPv4 or IPv6 address")
    parser.add_argument("port", type=int)
    args = parser.parse_args()
    try:
        print(probe(args.host, args.port))
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Probe error: {exc}\n")


if __name__ == "__main__":
    main()
