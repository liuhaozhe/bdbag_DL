#!/usr/bin/env python3
from __future__ import annotations
import argparse
import os
import sys
import tarfile
from pathlib import Path
from urllib.parse import urlparse


try:
    import requests
except ImportError:
    requests = None
    import urllib.request


def download(url: str, dst: Path, resume: bool = True, timeout: int = 60) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".part")
    have = tmp.stat().st_size if tmp.exists() else 0

    if not resume:
        have = 0
        if tmp.exists():
            tmp.unlink()

    headers = {}
    if have > 0:
        headers["Range"] = f"bytes={have}-"

    if requests is not None:
        with requests.get(url, stream=True, headers=headers, timeout=timeout, allow_redirects=True) as r:
            if have > 0 and r.status_code == 200:
                have = 0
                headers.pop("Range", None)
                tmp.unlink(missing_ok=True)
                return download(url, dst, resume=False, timeout=timeout)

            r.raise_for_status()
            mode = "ab" if have > 0 else "wb"
            with open(tmp, mode) as f:
                for ch in r.iter_content(chunk_size=1024 * 1024):
                    if ch:
                        f.write(ch)
    else:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            mode = "ab" if have > 0 else "wb"
            with open(tmp, mode) as f:
                while True:
                    ch = resp.read(1024 * 1024)
                    if not ch:
                        break
                    f.write(ch)

    tmp.rename(dst)


def find_member(tf: tarfile.TarFile, endswith_name: str) -> tarfile.TarInfo | None:
    for m in tf.getmembers():
        if m.name == endswith_name or m.name.endswith("/" + endswith_name):
            return m
    return None


def read_fetch_from_tgz(tgz: Path) -> list[dict]:
    with tarfile.open(tgz, "r:gz") as tf:
        m = find_member(tf, "fetch.txt")
        if m is None:
            raise FileNotFoundError("fetch.txt not found")
        raw = tf.extractfile(m).read().decode("utf-8", errors="replace").splitlines()

    entries = []
    for line in raw:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        url = parts[0]
        length = None
        path = None
        if len(parts) >= 3:
            if parts[1].isdigit():
                length = int(parts[1])
            path = parts[2]
        elif len(parts) == 2:
            path = parts[1]
        else:
            path = Path(urlparse(url).path).name

        entries.append({"url": url, "length": length, "path": path})
    return entries


def human_gb(n_bytes: int) -> float:
    return n_bytes / (1024 ** 3)


def human_mb(n_bytes: int) -> float:
    return n_bytes / (1024 ** 2)


def estimate_uncompressed_size(tgz: Path) -> int:
    """如果不是 BDBag（没 fetch.txt），估算 tar 内成员解压后的总大小（bytes）。"""
    total = 0
    with tarfile.open(tgz, "r:gz") as tf:
        for m in tf.getmembers():
            if m.isfile():
                total += m.size
    return total


def main():
    ap = argparse.ArgumentParser(description="Enumerate bag-of-bags: estimate payload size per child bag without downloading payload.")
    ap.add_argument(
    "--top-url",
    type=str,
    default="https://data.nemoarchive.org/bdbags/Zhang_Fan_DBiTseq_2025-bag-2025-12-08.tgz",
    help="Top bag .tgz URL"
    )
    ap.add_argument("--top-tgz", type=str, default=None, help="Local top bag .tgz path (if already downloaded)")
    ap.add_argument("--out", type=str, default="./nemo_meta", help="Where to store downloaded top/child tgz files")
    ap.add_argument("--pattern", type=str, default=r".*\.tgz$", help="Regex to select child tgz paths (default: all *.tgz)")
    ap.add_argument("--timeout", type=int, default=60)
    args = ap.parse_args()

    import re
    pat = re.compile(args.pattern, re.IGNORECASE)

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    # 1) 准备顶层 tgz
    if args.top_tgz:
        top_tgz = Path(args.top_tgz).resolve()
        if not top_tgz.exists():
            print(f"[ERR] top tgz not found: {top_tgz}", file=sys.stderr)
            sys.exit(1)
    else:
        if not args.top_url:
            print("[ERR] Provide --top-url or --top-tgz", file=sys.stderr)
            sys.exit(1)
        top_tgz = out / Path(urlparse(args.top_url).path).name
        if not top_tgz.exists():
            print(f"[DL] top tgz: {args.top_url}")
            download(args.top_url, top_tgz, resume=True, timeout=args.timeout)

    # 2) 读顶层 fetch，找子 tgz
    top_entries = read_fetch_from_tgz(top_tgz)
    child_entries = [e for e in top_entries if e["path"] and pat.match(e["path"])]

    if not child_entries:
        print("[WARN] No child .tgz found in top fetch.txt (or pattern filtered all out).")
        sys.exit(0)

    print(f"\nTop bag: {top_tgz}")
    print(f"Found {len(child_entries)} child tgz entries matching pattern: {args.pattern}\n")

    # 3) 下载子 tgz（小），读子 fetch，估算 payload
    rows = []
    total_known_payload = 0
    total_unknown_lines = 0

    for e in child_entries:
        url = e["url"]
        rel = e["path"]
        local_child = out / rel

        # 只下载子 tgz（通常 KB/MB）
        if not local_child.exists():
            print(f"[DL] child tgz: {rel}")
            download(url, local_child, resume=True, timeout=args.timeout)

        child_tgz_bytes = local_child.stat().st_size

        # 读子 fetch 估算 payload
        note = ""
        payload_known = 0
        payload_files = 0
        unknown_lines = 0
        payload_gb = None
        uncompressed_gb = None

        try:
            child_fetch = read_fetch_from_tgz(local_child)
            payload_files = len(child_fetch)
            for x in child_fetch:
                if isinstance(x["length"], int):
                    payload_known += x["length"]
                else:
                    unknown_lines += 1
            payload_gb = human_gb(payload_known)
            total_known_payload += payload_known
            total_unknown_lines += unknown_lines
            if unknown_lines > 0:
                note = f"unknown_lengths={unknown_lines}"
        except FileNotFoundError:
            # 不是 BDBag（没有 fetch.txt）：估算解压后的内容大小
            unc = estimate_uncompressed_size(local_child)
            uncompressed_gb = human_gb(unc)
            note = "no fetch.txt (maybe plain tarball)"

        rows.append({
            "child_path": rel,
            "child_tgz_MB": human_mb(child_tgz_bytes),
            "payload_GB_known": payload_gb,
            "payload_files": payload_files if payload_gb is not None else None,
            "uncompressed_GB": uncompressed_gb,
            "note": note
        })

    # 4) 打印结果（简单表格）
    print("\n=== Child bag summary (NO payload downloaded) ===")
    header = f"{'child_path':60}  {'tgz(MB)':>10}  {'payload_GB(known)':>16}  {'files':>7}  {'uncompressed_GB':>15}  note"
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['child_path'][:60]:60}  "
            f"{r['child_tgz_MB']:10.2f}  "
            f"{(r['payload_GB_known'] if r['payload_GB_known'] is not None else float('nan')):16.2f}  "
            f"{(r['payload_files'] if r['payload_files'] is not None else 0):7d}  "
            f"{(r['uncompressed_GB'] if r['uncompressed_GB'] is not None else float('nan')):15.2f}  "
            f"{r['note']}"
        )

    print("\nTotals (known only):")
    print(f"  known payload: {human_gb(total_known_payload):.2f} GB")
    print(f"  unknown length lines: {total_unknown_lines}")
    print(f"  child tgz saved under: {out}\n")


if __name__ == "__main__":
    main()