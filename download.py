#!/usr/bin/env python3
from __future__ import annotations
from pathlib import Path
import subprocess
import sys

# ===== 顶层 bag URL =====
TOP_BAG_URL = "https://data.nemoarchive.org/bdbags/Zhang_Fan_DBiTseq_2025-bag-2025-12-08.tgz"

# ===== 输出目录 =====
OUTDIR = Path("./nemo_download").resolve()

# ===== 载哪些子包（按文件名前缀）=====
CHILD_PREFIX = "Analysis_bag_"   # 只下 Analysis_bag_*.tgz


def run(cmd: list[str]) -> None:
    print("\n$ " + " ".join(cmd))
    subprocess.run(cmd, check=True)


def strip_suffix(name: str) -> str:
    for suf in (".tar.gz", ".tgz", ".zip", ".tar"):
        if name.endswith(suf):
            return name[: -len(suf)]
    return name


def main():
    OUTDIR.mkdir(parents=True, exist_ok=True)

    # 1) 会下载顶层 tgz + 解包；并可能拉取子 tgz 到 data/
    run(["bdbag", "--materialize", TOP_BAG_URL, "--output-path", str(OUTDIR)])

    # 2) 定位顶层 bag 解包目录
    top_dir = OUTDIR / strip_suffix(Path(TOP_BAG_URL).name)
    data_dir = top_dir / "data"
    if not data_dir.exists():
        print(f"[ERR] Cannot find data/ directory: {data_dir}", file=sys.stderr)
        sys.exit(1)

    # 3) 只对匹配 Analysis_bag_*.tgz 的子包做 materialize
    candidates = sorted(data_dir.glob(f"{CHILD_PREFIX}*.tgz"))
    if not candidates:
        print(f"[WARN] No child tgz matched: {data_dir}/{CHILD_PREFIX}*.tgz")
        print("Done.")
        return

    print(f"\nFound {len(candidates)} Analysis child bags:")
    for tgz in candidates:
        print(" -", tgz.name)

    for tgz in candidates:
        run(["bdbag", "--materialize", str(tgz), "--output-path", str(data_dir)])

    print("\nDone (Analysis bags only).")


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError:
        print("[ERR] bdbag CLI not found. Install: pip install bdbag", file=sys.stderr)
        sys.exit(2)
    except subprocess.CalledProcessError as e:
        print(f"[ERR] command failed with exit code {e.returncode}", file=sys.stderr)
        sys.exit(e.returncode)
