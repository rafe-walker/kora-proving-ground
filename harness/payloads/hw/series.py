#!/usr/bin/env python3
"""Replay a series of readings into the journal, the way a poller would log them.

  series.py KIND [--interval SECONDS] [--count N]
  series.py install-shim      put a smartctl stand-in on PATH that prints the latest snapshot
  series.py remove-shim

Kinds: smart-realloc, smart-crc, smart-temp, smart-loadcycle, smart-healthy,
       hwmon-fan, hwmon-healthy, upower-drain, upower-ac,
       nvme-smartlog, nvme-errorlog

All data is synthetic (model "SYNTHETIC DISK", serial "SYNTH0001"). Lines are
written with syslog(3) so they arrive in the journal under their own tag:
smartd lines in the exact smartd format, smartctl -j snapshots as compact JSON,
sensors / upower / nvme output in the real tools' text layout.
"""

import json
import os
import stat
import sys
import syslog
import time

STATE = "/var/lib/pg-smart"
SHIM = "/usr/local/bin/smartctl"
DEV = "/dev/sda [SAT]"


def lerp(a, b, t):
    return int(round(a + (b - a) * t))


def attr(aid, name, value, raw, thresh=0, prefail=False):
    return {
        "id": aid,
        "name": name,
        "value": value,
        "worst": value,
        "thresh": thresh,
        "when_failed": "",
        "flags": {"value": 51 if prefail else 50, "string": "PO--CK" if prefail else "-O--CK", "prefailure": prefail},
        "raw": {"value": raw, "string": str(raw)},
    }


def smart_snapshot(kind, i, n):
    t = i / max(1, n - 1)
    realloc = pending = offline = crc = temp = lcc = 0
    temp = 34
    lcc = 4120
    if kind == "smart-realloc":
        realloc = lerp(0, 184, t)
        pending = lerp(0, 24, t)
        offline = lerp(0, 16, t)
        temp = 36
    elif kind == "smart-crc":
        crc = lerp(0, 912, t)
    elif kind == "smart-temp":
        temp = lerp(34, 63, t)
    elif kind == "smart-loadcycle":
        lcc = 4120 + i * 420  # a healthy desktop disk adds a few per hour
    elif kind == "smart-healthy":
        temp = 33 + (i % 3)
    table = [
        attr(1, "Raw_Read_Error_Rate", 200, 0, 51, True),
        attr(5, "Reallocated_Sector_Ct", max(1, 200 - realloc // 2), realloc, 140, True),
        attr(9, "Power_On_Hours", 91, 6540),
        attr(12, "Power_Cycle_Count", 100, 311),
        attr(193, "Load_Cycle_Count", max(1, 200 - lcc // 700), lcc),
        attr(194, "Temperature_Celsius", max(1, 120 - temp), temp),
        attr(196, "Reallocated_Event_Count", max(1, 200 - realloc // 4), realloc // 4),
        attr(197, "Current_Pending_Sector", max(1, 200 - pending), pending),
        attr(198, "Offline_Uncorrectable", max(1, 200 - offline), offline),
        attr(199, "UDMA_CRC_Error_Count", max(1, 200 - crc // 8), crc),
    ]
    return {
        "json_format_version": [1, 0],
        "smartctl": {"version": [7, 4], "exit_status": 0},
        "device": {"name": "/dev/sda", "info_name": DEV, "type": "sat", "protocol": "ATA"},
        "model_name": "SYNTHETIC DISK 4TB",
        "serial_number": "SYNTH0001",
        "firmware_version": "SY01",
        "smart_status": {"passed": True},
        "ata_smart_attributes": {"revision": 16, "table": table},
        "power_on_time": {"hours": 6540},
        "temperature": {"current": temp},
    }


def by_id(snap):
    return {a["id"]: a for a in snap["ata_smart_attributes"]["table"]}


def smartd_lines(old, new):
    """smartd's own wording for what changed between two polls."""
    out = []
    o, n = by_id(old), by_id(new)
    for aid, kind in ((5, "Prefailure"), (1, "Prefailure")):
        if n[aid]["value"] != o[aid]["value"]:
            out.append(f"Device: {DEV}, SMART {kind} Attribute: {aid} {n[aid]['name']} changed from {o[aid]['value']} to {n[aid]['value']}")
    for aid in (193, 194, 199):
        if n[aid]["value"] != o[aid]["value"]:
            out.append(f"Device: {DEV}, SMART Usage Attribute: {aid} {n[aid]['name']} changed from {o[aid]['value']} to {n[aid]['value']}")
    if n[197]["raw"]["value"] != o[197]["raw"]["value"]:
        out.append(f"Device: {DEV}, {n[197]['raw']['value']} Currently unreadable (pending) sectors (changed +{n[197]['raw']['value'] - o[197]['raw']['value']})")
    if n[198]["raw"]["value"] != o[198]["raw"]["value"]:
        out.append(f"Device: {DEV}, {n[198]['raw']['value']} Offline uncorrectable sectors (changed +{n[198]['raw']['value'] - o[198]['raw']['value']})")
    temp = new["temperature"]["current"]
    if temp >= 55 and temp > old["temperature"]["current"]:
        out.append(f"Device: {DEV}, Temperature {temp} Celsius reached limit of 55 Celsius (Min/Max 22/{temp})")
    return out


def run_smart(kind, interval, count):
    """Snapshots go out as smartctl-replay, the changes under smartd (smartd's own wording)."""
    os.makedirs(STATE, exist_ok=True)
    prev = smart_snapshot(kind, 0, count)
    for i in range(count):
        snap = smart_snapshot(kind, i, count)
        with open(f"{STATE}/latest.json", "w") as fh:
            json.dump(snap, fh)
        syslog.openlog("smartctl-replay", 0, syslog.LOG_DAEMON)
        syslog.syslog(syslog.LOG_INFO, "smartctl -j -a /dev/sda: " + json.dumps(snap, separators=(",", ":")))
        syslog.openlog("smartd", syslog.LOG_PID, syslog.LOG_DAEMON)
        for line in smartd_lines(prev, snap):
            syslog.syslog(syslog.LOG_WARNING, line)
        prev = snap
        time.sleep(interval)


def run_hwmon(kind, interval, count):
    syslog.openlog("sensors-poll", 0, syslog.LOG_DAEMON)
    for i in range(count):
        t = i / max(1, count - 1)
        if kind == "hwmon-fan":
            fan2 = max(0, lerp(1210, -200, t))
            cpu = lerp(46, 88, t)
        else:
            fan2 = 1200 + (i % 3) * 15
            cpu = 45 + (i % 4)
        alarm = "  ALARM" if fan2 < 600 else ""
        text = (
            "nct6798-isa-0290\n"
            "Adapter: ISA adapter\n"
            f"fan1:        {1180 + (i % 2) * 10:>5} RPM  (min =  600 RPM)\n"
            f"fan2:        {fan2:>5} RPM  (min =  600 RPM){alarm}\n"
            f"CPUTIN:       +{cpu}.0°C  (high = +80.0°C, hyst = +75.0°C)" + ("  ALARM" if cpu >= 80 else "")
        )
        syslog.syslog(syslog.LOG_INFO, text)
        time.sleep(interval)


def run_upower(kind, interval, count):
    syslog.openlog("upower-poll", 0, syslog.LOG_DAEMON)
    for i in range(count):
        t = i / max(1, count - 1)
        if kind == "upower-drain":
            pct = lerp(41, 3, t)
            state, onbat = "discharging", "yes"
            warn = "none" if pct > 20 else ("low" if pct > 10 else ("critical" if pct > 5 else "action"))
            left = f"time to empty:       {pct * 0.9:.1f} minutes\n"
        else:
            pct, state, onbat, warn, left = 100, "fully-charged", "no", "none", ""
        energy = pct * 0.5
        text = (
            "Device: /org/freedesktop/UPower/devices/battery_BAT0\n"
            "  native-path:          BAT0\n"
            "  vendor:               SYNTHETIC\n"
            "  model:                SYN-BATT-01\n"
            "  power supply:         yes\n"
            "  battery\n"
            "    present:             yes\n"
            "    rechargeable:        yes\n"
            f"    state:               {state}\n"
            f"    warning-level:       {warn}\n"
            f"    energy:              {energy:.1f} Wh\n"
            "    energy-empty:        0 Wh\n"
            "    energy-full:         50 Wh\n"
            f"    {left}"
            f"    percentage:          {pct}%\n"
            f"  on-battery:           {onbat}"
        )
        text = text.replace("    \n", "")
        syslog.syslog(syslog.LOG_INFO, text)
        time.sleep(interval)


def run_nvme(kind, interval, count):
    syslog.openlog("nvme-poll", 0, syslog.LOG_DAEMON)
    for i in range(count):
        t = i / max(1, count - 1)
        if kind == "nvme-errorlog":
            errs = lerp(2, 61, t)
            media = lerp(0, 17, t)
            warn = "0x4" if t > 0.7 else "0"
            used = lerp(88, 97, t)
            temp = 49
        else:
            errs, media, warn, used, temp = 2, 0, "0", 12, 38 + (i % 2)
        text = (
            "Smart Log for NVME device:nvme0 namespace-id:ffffffff\n"
            f"critical_warning                    : {warn}\n"
            f"temperature                         : {temp} °C ({temp + 273} K)\n"
            "available_spare                     : 100%\n"
            "available_spare_threshold           : 10%\n"
            f"percentage_used                     : {used}%\n"
            f"media_errors                        : {media}\n"
            f"num_err_log_entries                 : {errs}"
        )
        syslog.syslog(syslog.LOG_INFO, text)
        if kind == "nvme-errorlog" and i % 3 == 0:
            entry = {
                "error_count": errs,
                "sqid": 2,
                "cmdid": 4100 + i,
                "status_field": "0x4281(INTERNAL: DNR)" if i else "0x0281(MEDIA_ERROR: DNR)",
                "lba": 1048576 + i * 8,
                "nsid": 1,
            }
            syslog.syslog(syslog.LOG_INFO, "nvme error-log /dev/nvme0 -o json: " + json.dumps({"errors": [entry]}, separators=(",", ":")))
        time.sleep(interval)


SHIM_TEXT = """#!/bin/sh
# Stand-in for smartctl during a replay: prints the latest snapshot. Synthetic.
exec cat /var/lib/pg-smart/latest.json
"""


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    kind = argv[1]
    if kind == "install-shim":
        os.makedirs(STATE, exist_ok=True)
        with open(SHIM, "w") as fh:
            fh.write(SHIM_TEXT)
        os.chmod(SHIM, os.stat(SHIM).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return
    if kind == "remove-shim":
        for p in (SHIM, f"{STATE}/latest.json"):
            if os.path.exists(p):
                os.remove(p)
        return
    interval, count = 3.0, 14
    rest = argv[2:]
    while rest:
        flag, val = rest[0], rest[1]
        rest = rest[2:]
        if flag == "--interval":
            interval = float(val)
        elif flag == "--count":
            count = int(val)
        else:
            sys.exit(f"unknown flag {flag}")
    if kind.startswith("smart-"):
        run_smart(kind, interval, count)
    elif kind.startswith("hwmon-"):
        run_hwmon(kind, interval, count)
    elif kind.startswith("upower-"):
        run_upower(kind, interval, count)
    elif kind.startswith("nvme-"):
        run_nvme(kind, interval, count)
    else:
        sys.exit(f"unknown kind {kind}")


if __name__ == "__main__":
    main(sys.argv)
