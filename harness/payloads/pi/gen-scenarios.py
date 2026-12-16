#!/usr/bin/env python3
"""Write the scenarios/pi-*.toml and scenarios/pikvm-*.toml files.

Every Raspberry Pi fault runs twice: inside the KVM virtual machine (id
without a suffix) and on the arm64 runner (id ending in -arm64). Edit the
table below and run this from the repository root:

    python3 harness/payloads/pi/gen-scenarios.py
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
P = "/opt/pg/harness/payloads/pi"
TL = "/opt/pg/logs/replay/pi"
KERNEL, JOURNAL = "kernel", "journal"


def q(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def sh(text):
    return "'" + text.replace("'", "'\\''") + "'"


def fault(sid, title, tl, speed, playbook, detect, secs, note="", stub=False, expect=None):
    """A short replay of one timeline file."""
    inject = [f"{P}/replay.py {TL}/{tl} --speed {speed}"]
    for src, text in expect or detect[:1]:
        inject.append(f"{P}/expect.sh {src} {sh(text)} 30")
    return dict(id=sid, title=title, playbook=playbook, detect=detect, inject=inject, stub=stub,
                limit=max(120, int(secs / speed) + 120), note=note)


def day(sid, title, profile, hours, speed, playbook, detect, noise="full", note=""):
    secs = hours * 3600 / speed
    inject = [
        f"{P}/gen-daylife.py --profile {profile} --hours {hours} --seed 7 --noise {noise} > /var/tmp/pg-day.tl",
        f"{P}/replay.py --bg /var/tmp/pg-replay.pid --speed {speed} /var/tmp/pg-day.tl",
        f"{P}/wait-replay.sh /var/tmp/pg-replay.pid 270 || true",
        f"{P}/wait-replay.sh /var/tmp/pg-replay.pid 270",
        f"{P}/expect.sh {detect[0][0]} {sh(detect[0][1])} 30",
    ]
    return dict(id=sid, title=title, playbook=playbook, detect=detect, inject=inject, stub=False,
                limit=int(secs) + 240, note=note)


S = []
S.append(fault("pi-undervoltage-cycles", "Under-voltage detected and cleared again and again as the load moves", "undervoltage.tl", 2, "rpi-undervoltage",
               [(KERNEL, "hwmon hwmon2: Undervoltage detected!"), (KERNEL, "hwmon hwmon2: Voltage normalised")], 140))
S.append(fault("pi-throttled-values", "Every vcgencmd get_throttled value, from 0x0 to 0xf000f, with the matching kernel lines", "throttled-values.tl", 2, "rpi-throttled",
               [(JOURNAL, "throttled=0x50005"), (JOURNAL, "throttled=0xf000f"), (KERNEL, "hwmon hwmon2: Undervoltage detected!")], 154, stub=True,
               note="The decode of each value is in logs/replay/pi/throttled-values.tsv."))
S.append(fault("pi-freq-capped", "The firmware caps the arm clock after a power sag", "freq-capped.tl", 1, "rpi-freq-capped",
               [(JOURNAL, "throttled=0x20002"), (JOURNAL, "frequency(48)=600000000")], 32, stub=True))
S.append(fault("pi-temp-soft-limit", "The CPU reaches the soft temperature limit and the clock is trimmed", "temp-soft-limit.tl", 1, "rpi-overtemp",
               [(JOURNAL, "throttled=0x80008"), (JOURNAL, "temp=81.5'C")], 52, stub=True))
S.append(fault("pi-mmc-timeouts", "The SD card times out (mmc0 -110) with the controller register dump", "mmc-timeouts.tl", 1, "rpi-sd-card-errors",
               [(KERNEL, "mmc0: Timeout waiting for hardware interrupt."), (KERNEL, "mmcblk0: error -110 sending status command")], 46))
S.append(fault("pi-mmc-crc-errors", "The SD card returns CRC errors (-84) while moving data", "mmc-crc-errors.tl", 1, "rpi-sd-card-errors",
               [(KERNEL, "mmcblk0: error -84 transferring data")], 40))
S.append(fault("pi-sd-card-removed", "The SD card stops answering and the host drops it", "sd-card-removed.tl", 1, "rpi-sd-card-lost",
               [(KERNEL, "mmc0: card 59b4 removed"), (KERNEL, "mmcblk0: recovery failed!")], 10))
S.append(fault("pi-sd-readonly-remount", "The root file system goes read-only after journal errors", "sd-readonly-remount.tl", 1, "rpi-root-readonly",
               [(KERNEL, "EXT4-fs (mmcblk0p2): Remounting filesystem read-only"), (KERNEL, "Aborting journal on device mmcblk0p2-8.")], 12))
S.append(fault("pi-usb-overcurrent", "A USB port trips its over-current protection and the device flaps", "usb-overcurrent.tl", 1, "rpi-usb-overcurrent",
               [(KERNEL, "usb usb1-port3: over-current condition"), (KERNEL, "unable to enumerate USB device")], 30))
S.append(fault("pi-usb-controller-reset", "USB controller trouble: dwc_otg resets, then the xhci host dies", "usb-controller-reset.tl", 1, "rpi-usb-reset",
               [(KERNEL, "reset high-speed USB device number 3 using dwc_otg"), (KERNEL, "xhci_hcd 0000:01:00.0: HC died; cleaning up")], 36))
S.append(fault("pi-brcmfmac-crash", "The Wi-Fi firmware crashes and the driver reloads it", "brcmfmac-crash.tl", 1, "rpi-wifi-firmware-crash",
               [(KERNEL, "brcmfmac: brcmf_fw_crashed: Firmware has halted or crashed"), (JOURNAL, "CTRL-EVENT-DISCONNECTED")], 16))
S.append(fault("pi-watchdog-reset", "A soft lockup, a stalled CPU and a service watchdog kill, ending in a watchdog reset", "watchdog.tl", 2, "rpi-watchdog",
               [(KERNEL, "watchdog: BUG: soft lockup - CPU#2 stuck for 26s!"), (JOURNAL, "pg-app.service: Watchdog timeout (limit 1min)!")], 70))
S.append(fault("pi-undervoltage-cascade", "A power dip drops USB devices, then the SD card errors, then the root goes read-only", "undervoltage-cascade.tl", 1, "rpi-power-cascade",
               [(KERNEL, "hwmon hwmon2: Undervoltage detected!"), (KERNEL, "EXT4-fs (mmcblk0p2): Remounting filesystem read-only")], 12))
S.append(fault("pikvm-kvmd-restart-loop", "PiKVM's kvmd daemon crashes and systemd restarts it until the start limit is hit", "pikvm-kvmd-restarts.tl", 1, "pikvm-kvmd-restart-loop",
               [(JOURNAL, "kvmd.service: Scheduled restart job, restart counter is at 3."), (JOURNAL, "kvmd.service: Failed with result 'start-limit-hit'.")], 45,
               note="PiKVM lines follow the published log format; no live PiKVM was used."))
S.append(fault("pikvm-hdmi-capture-lost", "PiKVM loses the HDMI signal and the video capture stops", "pikvm-hdmi-capture-lost.tl", 1, "pikvm-capture-lost",
               [(JOURNAL, "Can't query DV-timings"), (JOURNAL, "Capturing is stopped, waiting for the signal")], 36,
               note="PiKVM lines follow the published log format; no live PiKVM was used."))
S.append(fault("pi-normal-boot", "A normal boot and settle: busy but healthy (nothing to alert on)", "normal-boot.tl", 2, "none",
               [(KERNEL, "Booting Linux on physical CPU 0x0000000000")], 45,
               note="Negative scenario: normal boot output. Playbook none."))
S.append(day("pi-sd-wear-trend", "SD card errors start rare and rise steadily over twelve hours (compressed to three minutes)", "sdwear", 12, 240, "rpi-sd-wear",
             [(KERNEL, "mmcblk0: error -110 sending status command, retrying"), (KERNEL, "mmc0: Timeout waiting for hardware interrupt.")], noise="none",
             note="A trend, not a single event: the rate of errors per hour goes up about forty times."))
S.append(day("pi-daylife-undervoltage", "Twelve hours of ordinary Pi logs in six minutes, with one short under-voltage burst hidden in them", "undervoltage", 12, 120, "rpi-undervoltage",
             [(KERNEL, "hwmon hwmon2: Undervoltage detected!")]))
S.append(day("pi-daylife-sd-wear", "Twelve hours of ordinary Pi logs with a slowly rising rate of SD card errors hidden in them", "sdwear", 12, 120, "rpi-sd-wear",
             [(KERNEL, "mmcblk0: error -110 sending status command, retrying")]))
S.append(day("pi-daylife-wifi-crash", "Twelve hours of ordinary Pi logs with a single Wi-Fi firmware crash hidden in them", "wifi", 12, 120, "rpi-wifi-firmware-crash",
             [(KERNEL, "brcmfmac: brcmf_fw_crashed: Firmware has halted or crashed")]))
S.append(day("pi-daylife-quiet", "Twelve hours of ordinary Pi logs and no fault (nothing to alert on)", "quiet", 12, 120, "none",
             [(JOURNAL, "reading ok temp=")], note="Negative scenario: a whole day of normal lines. Playbook none."))


def toml(sc, target, suffix):
    sid = sc["id"] + suffix
    o = []
    if sc["note"]:
        o.append("# " + sc["note"])
    o += [
        f"id = {q(sid)}",
        f"title = {q(sc['title'] + (' (arm64)' if suffix else ''))}",
        f"target = {q(target)}",
        'category = "hardware"',
        f"time_limit_s = {min(1200, sc['limit'])}",
        "hold_seconds = 5",
        "baseline_seconds = 10",
        "",
        "[expected]",
        f"playbook = {q(sc['playbook'])}",
    ]
    for src, text in sc["detect"]:
        o += ["", "[[expected.detection]]", f"source = {q(src)}", f"template_hint = {q(text)}"]
    setup = [f"{P}/noise.sh start"]
    repair = [f"{P}/noise.sh stop\nrm -f /var/tmp/pg-day.tl /var/tmp/pg-replay.pid /var/tmp/pg-replay.pid.log\nlogger -t pg-replay 'replay finished'"]
    if sc["stub"]:
        setup.append(f"{P}/vcgencmd-stub.sh install")
        repair[0] = f"{P}/vcgencmd-stub.sh remove\n" + repair[0]
    for name, steps in (("setup", setup), ("inject", sc["inject"]), ("repair", repair)):
        o += ["", f"[{name}]", "steps = ["]
        for st in steps:
            o += ["  '''", st, "  ''',"]
        o.append("]")
    return sid, "\n".join(o) + "\n"


for sc in S:
    for target, suffix in (("vm", ""), ("runner-arm", "-arm64")):
        sid, text = toml(sc, target, suffix)
        (ROOT / "scenarios" / f"{sid}.toml").write_text(text)
print(len(S) * 2, "scenario files")
