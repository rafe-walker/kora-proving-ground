#!/usr/bin/env python3
"""Sample PSI, disk and memory every PG_METRICS_INTERVAL seconds (default 5).

Writes one JSON object per line to the file given as argv[1]. Runs on the target.
"""

import json
import os
import sys
import time
from datetime import datetime, timezone

INTERVAL = float(os.environ.get("PG_METRICS_INTERVAL", "5"))
REAL_FS = {"ext4", "ext3", "ext2", "xfs", "btrfs", "vfat", "f2fs"}


def psi():
    out = {}
    for name in ("cpu", "memory", "io"):
        try:
            with open(f"/proc/pressure/{name}", encoding="utf-8") as fh:
                for line in fh:
                    kind, *pairs = line.split()
                    out[f"{name}_{kind}"] = {k: float(v) for k, v in (p.split("=") for p in pairs)}
        except OSError:
            pass
    return out


def memory():
    want = {"MemTotal", "MemAvailable", "MemFree", "SwapTotal", "SwapFree", "Dirty"}
    out = {}
    with open("/proc/meminfo", encoding="utf-8") as fh:
        for line in fh:
            key, _, rest = line.partition(":")
            if key in want:
                out[key + "_kb"] = int(rest.split()[0])
    return out


def disks():
    out = []
    seen = set()
    with open("/proc/mounts", encoding="utf-8") as fh:
        for line in fh:
            dev, mnt, fstype = line.split()[:3]
            if fstype not in REAL_FS or mnt in seen:
                continue
            seen.add(mnt)
            try:
                st = os.statvfs(mnt)
            except OSError:
                continue
            total = st.f_blocks * st.f_frsize
            free = st.f_bavail * st.f_frsize
            out.append(
                {
                    "mount": mnt,
                    "fstype": fstype,
                    "total_bytes": total,
                    "free_bytes": free,
                    "used_pct": round(100.0 * (total - free) / total, 2) if total else 0,
                    "inodes_free": st.f_favail,
                }
            )
    return out


def main():
    path = sys.argv[1]
    with open(path, "a", encoding="utf-8") as fh:
        while True:
            row = {
                "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                "loadavg": os.getloadavg(),
                "psi": psi(),
                "memory": memory(),
                "disks": disks(),
            }
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
