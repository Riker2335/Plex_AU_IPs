#!/usr/bin/env python3
"""Build the allow list used by the UniFi "Carbonek - Plex" port forward.

Output (plex-allow.txt): plain text, one IPv4 CIDR per line, no comments.

It is the union of:
  1. Australian IPv4 ranges from APNIC's delegation file (authoritative, daily).
  2. Plex's published "worker" IPs (the servers that run the remote access check).
  3. Anything you add by hand to extra-cidrs.txt.

Safety: an allow list that is accidentally too wide opens the port to the world, so
the script refuses to write anything that fails the sanity checks below. When it
refuses it exits non-zero, the GitHub Action fails, nothing is committed, and the
last good plex-allow.txt stays online.

Standard library only (Python 3.9+).
"""

import argparse
import datetime
import ipaddress
import json
import re
import sys
import urllib.request
from pathlib import Path

APNIC_URL = "https://ftp.apnic.net/stats/apnic/delegated-apnic-latest"
PLEX_URL = "https://s3-eu-west-1.amazonaws.com/plex-sidekiq-servers-list/sidekiqIPs.txt"

HERE = Path(__file__).resolve().parent
OUT_FILE = HERE / "plex-allow.txt"
PLEX_CACHE = HERE / "plex-ips.txt"      # last good copy of Plex's list
EXTRA_FILE = HERE / "extra-cidrs.txt"   # your own additions (optional)
STATUS_FILE = HERE / "status.json"

IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?\b")


def fetch(url, timeout=90):
    req = urllib.request.Request(url, headers={"User-Agent": "plex-allowlist-builder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_apnic(text, country="AU"):
    """APNIC lines look like: apnic|AU|ipv4|1.0.0.0|256|20110811|assigned
    The 5th field is a COUNT of addresses (not always a power of two)."""
    nets = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        f = line.split("|")
        if len(f) < 7 or f[0] != "apnic" or f[1] != country or f[2] != "ipv4":
            continue
        if f[6] not in ("allocated", "assigned"):
            continue
        try:
            first = ipaddress.IPv4Address(f[3])
            count = int(f[4])
        except ValueError:
            continue
        if count <= 0:
            continue
        last = ipaddress.IPv4Address(int(first) + count - 1)
        nets.extend(ipaddress.summarize_address_range(first, last))
    return nets


def parse_ipv4_tokens(text):
    """Pull every IPv4 address / CIDR out of free-form text. Ignores IPv6 and junk."""
    nets = []
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        for tok in IPV4_RE.findall(line):
            try:
                nets.append(ipaddress.ip_network(tok, strict=False))
            except ValueError:
                continue
    return [n for n in nets if n.version == 4]


def read_text(path):
    return Path(path).read_text(encoding="utf-8") if Path(path).exists() else ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apnic-file", help="read APNIC data from this file instead of downloading (testing)")
    ap.add_argument("--plex-file", help="read Plex IP list from this file instead of downloading (testing)")
    ap.add_argument("--out-dir", default=str(HERE), help="where to write output files")
    ap.add_argument("--max-entries", type=int, default=9900, help="UniFi's limit is 10,000; stay under it")
    ap.add_argument("--min-entries", type=int, default=1500, help="AU should never be smaller than this")
    ap.add_argument("--min-addresses", type=int, default=30_000_000)
    ap.add_argument("--max-addresses", type=int, default=120_000_000)
    ap.add_argument("--min-prefix", type=int, default=8, help="refuse any block larger than this (e.g. /7)")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_file = out_dir / OUT_FILE.name
    plex_cache = out_dir / PLEX_CACHE.name
    status_file = out_dir / STATUS_FILE.name
    extra_file = Path(EXTRA_FILE) if out_dir == HERE else out_dir / EXTRA_FILE.name
    warnings = []

    # 1. Australia (APNIC). Failure here is fatal: keep the last good list online.
    try:
        apnic_text = read_text(args.apnic_file) if args.apnic_file else fetch(APNIC_URL)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"ERROR: could not get APNIC data: {e}")
    au = parse_apnic(apnic_text)
    if not au:
        sys.exit("ERROR: APNIC data contained no AU IPv4 ranges; refusing to continue.")

    # 2. Plex worker IPs. Soft-fail: fall back to the last cached copy.
    plex_text = ""
    try:
        plex_text = read_text(args.plex_file) if args.plex_file else fetch(PLEX_URL)
        plex = parse_ipv4_tokens(plex_text)
        if not plex:
            raise ValueError("no IPv4 addresses found in Plex list")
        plex = [n for n in plex if n.is_global]
        if not plex:
            raise ValueError("no public IPv4 addresses found in Plex list")
        plex_cache.write_text("\n".join(str(n) for n in sorted(set(plex))) + "\n", encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        cached = parse_ipv4_tokens(read_text(plex_cache))
        if not cached:
            sys.exit(f"ERROR: Plex list unavailable ({e}) and there is no cached copy.")
        warnings.append(f"Plex list unavailable ({e}); used cached copy of {len(cached)} entries")
        plex = cached

    # 3. Your own additions.
    extras = parse_ipv4_tokens(read_text(extra_file))

    # Only globally routable space is allowed in; drop anything private/reserved.
    def public_only(nets, label):
        keep = [n for n in nets if n.is_global]
        dropped = len(nets) - len(keep)
        if dropped:
            warnings.append(f"dropped {dropped} non-public {label} entries")
        return keep

    merged = list(ipaddress.collapse_addresses(
        public_only(au, "AU") + public_only(plex, "Plex") + public_only(extras, "extra")
    ))

    # ---- guardrails ---------------------------------------------------------
    problems = []
    if len(merged) > args.max_entries:
        problems.append(f"{len(merged)} entries exceeds the limit of {args.max_entries}")
    if len(merged) < args.min_entries:
        problems.append(f"only {len(merged)} entries (expected at least {args.min_entries})")
    total = sum(n.num_addresses for n in merged)
    if not args.min_addresses <= total <= args.max_addresses:
        problems.append(f"{total:,} addresses is outside {args.min_addresses:,}-{args.max_addresses:,}")
    too_big = [str(n) for n in merged if n.prefixlen < args.min_prefix]
    if too_big:
        problems.append(f"block(s) larger than /{args.min_prefix}: {too_big[:5]}")
    if problems:
        sys.exit("REFUSING TO WRITE LIST:\n  - " + "\n  - ".join(problems))
    # -------------------------------------------------------------------------

    out_file.write_text("\n".join(str(n) for n in merged) + "\n", encoding="utf-8")
    status = {
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
        "entries": len(merged),
        "addresses": total,
        "au_ranges_before_merge": len(au),
        "plex_entries": len(plex),
        "extra_entries": len(extras),
        "warnings": warnings,
    }
    status_file.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(status, indent=2))


if __name__ == "__main__":
    main()
