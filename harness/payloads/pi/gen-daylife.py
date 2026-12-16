#!/usr/bin/env python3
"""Make a "day in the life" timeline for a Raspberry Pi, for replay.py.

  gen-daylife.py --profile PROFILE [--hours H] [--seed N] [--noise full|none]

Hours of ordinary log traffic (cron, timers, DHCP, NTP, ssh logins, an
application's heartbeat, now and then a kernel line) with one fault hidden in
it. Play it with replay.py --speed N to squeeze the day into minutes. The
output is deterministic for a given seed.

Profiles:
  quiet         no fault at all (a negative scenario)
  undervoltage  a short burst of under-voltage warnings, about 60% into the day
  sdwear        SD card errors that start rare and get steadily more frequent
  wifi          one Wi-Fi firmware crash, about 55% into the day
"""

import argparse
import math
import random


def build(profile, hours, seed, noise):
    rng = random.Random(seed)
    total = hours * 3600.0
    ev = []  # (offset seconds, channel, message)

    def add(t, chan, msg):
        if 0 <= t <= total:
            ev.append((t, chan, msg))

    pid = [1000]

    def next_pid():
        pid[0] += rng.randint(3, 40)
        return pid[0]

    if noise == "full":
        # Application heartbeat, every 30 s with a little jitter.
        t = 5.0
        while t < total:
            temp = 38 + rng.random() * 6
            add(t, "u6:pi-sensor:801", f"reading ok temp={temp:.1f}C humidity={35 + rng.randint(0, 9)}% queue=0")
            t += 30 + rng.uniform(-2, 2)
        # sysstat and cron every 10 minutes, hourly and daily runs.
        t = 300.0
        while t < total:
            p = next_pid()
            add(t, f"u6:CRON:{p}", "pam_unix(cron:session): session opened for user root(uid=0) by (uid=0)")
            add(t + 0.01, f"u6:CRON:{p}", "(root) CMD (command -v debian-sa1 > /dev/null && debian-sa1 1 1)")
            add(t + 0.2, f"u6:CRON:{p}", "pam_unix(cron:session): session closed for user root")
            t += 600
        t = 1020.0
        while t < total:
            p = next_pid()
            add(t, f"u6:CRON:{p}", "pam_unix(cron:session): session opened for user root(uid=0) by (uid=0)")
            add(t + 0.01, f"u6:CRON:{p}", "(root) CMD (   cd / && run-parts --report /etc/cron.hourly)")
            add(t + 0.3, f"u6:CRON:{p}", "pam_unix(cron:session): session closed for user root")
            t += 3600
        # apt timers twice a day.
        for t in (2400.0, 2400.0 + 12 * 3600):
            add(t, "u6:systemd:1", "Starting apt-daily.service - Daily apt download activities...")
            add(t + 14, "u6:systemd:1", "apt-daily.service: Deactivated successfully.")
            add(t + 14.1, "u6:systemd:1", "Finished apt-daily.service - Daily apt download activities.")
            add(t + 600, "u6:systemd:1", "Starting apt-daily-upgrade.service - Daily apt upgrade and clean activities...")
            add(t + 660, "u6:systemd:1", "apt-daily-upgrade.service: Deactivated successfully.")
            add(t + 660.1, "u6:systemd:1", "Finished apt-daily-upgrade.service - Daily apt upgrade and clean activities.")
        # NTP every 17 minutes, a timeout once in a while.
        t = 60.0
        while t < total:
            if rng.random() < 0.04:
                add(t, "u4:systemd-timesyncd:330", "Timed out waiting for reply from 192.0.2.123:123 (2.debian.pool.ntp.org).")
            else:
                add(t, "u6:systemd-timesyncd:330", "Contacted time server 192.0.2.123:123 (2.debian.pool.ntp.org).")
            t += 1024
        # DHCP lease renewal every 12 hours of lease time (half of 86400).
        t = 1800.0
        while t < total:
            add(t, "u6:dhcpcd:480", "eth0: rebinding lease of 192.0.2.57")
            add(t + 0.1, "u6:dhcpcd:480", "eth0: leased 192.0.2.57 for 86400 seconds")
            t += 43200
        # ssh logins: a handful of sessions, plus bots that fail now and then.
        for _ in range(max(2, hours // 2)):
            t = rng.uniform(300, total - 600)
            p = next_pid()
            sess = rng.randint(2, 90)
            add(t, f"u6:sshd:{p}", "Accepted publickey for pi from 192.0.2.44 port %d ssh2: ED25519 SHA256:EXAMPLE0example0example0example0example0exa" % rng.randint(40000, 60000))
            add(t + 0.1, f"u6:sshd:{p}", "pam_unix(sshd:session): session opened for user pi(uid=1000) by (uid=0)")
            add(t + 0.2, f"u6:systemd-logind:340", f"New session {sess} of user pi.")
            dur = rng.uniform(40, 900)
            add(t + dur, f"u6:sshd:{p}", "Received disconnect from 192.0.2.44 port 51234:11: disconnected by user")
            add(t + dur + 0.1, f"u6:sshd:{p}", "pam_unix(sshd:session): session closed for user pi")
            add(t + dur + 0.2, "u6:systemd-logind:340", f"Session {sess} logged out. Waiting for processes to exit.")
            add(t + dur + 0.3, "u6:systemd-logind:340", f"Removed session {sess}.")
        for _ in range(max(1, hours // 3)):
            t = rng.uniform(300, total - 60)
            p = next_pid()
            add(t, f"u5:sshd:{p}", "Invalid user admin from 198.51.100.%d port %d" % (rng.randint(2, 250), rng.randint(30000, 60000)))
            add(t + 2, f"u5:sshd:{p}", "Connection closed by invalid user admin 198.51.100.7 port 40022 [preauth]")
        # A little ordinary kernel chatter and MARK lines.
        for _ in range(max(2, hours)):
            add(rng.uniform(100, total - 100), "k6", "usb 1-1.3: new full-speed USB device number %d using xhci_hcd" % rng.randint(4, 9))
        t = 1200.0
        while t < total:
            add(t, "u6:rsyslogd:290", "-- MARK --")
            t += 1200

    # The fault.
    if profile == "undervoltage":
        t0 = total * 0.60
        for i in range(5):
            start = t0 + i * rng.uniform(25, 45)
            add(start, "k2", "hwmon hwmon2: Undervoltage detected!")
            add(start + rng.uniform(1.5, 6), "k6", "hwmon hwmon2: Voltage normalised")
    elif profile == "sdwear":
        # Error rate grows exponentially: about one an hour at first, tens an hour at the end.
        t = 0.0
        r0 = 1.0 / 3600.0
        growth = math.log(40) / total
        lines = [
            ("k3", "mmc0: Timeout waiting for hardware interrupt."),
            ("k3", "mmcblk0: error -110 sending status command, retrying"),
            ("k3", "mmcblk0: error -84 transferring data, sector %d, nr 8, cmd response 0x900, card status 0x0"),
            ("k4", "mmcblk0: retrying using single block read"),
            ("k3", "blk_update_request: I/O error, dev mmcblk0, sector %d op 0x0:(READ) flags 0x0 phys_seg 1 prio class 0"),
        ]
        while True:
            rate = r0 * math.exp(growth * t)
            t += rng.expovariate(rate)
            if t >= total:
                break
            chan, text = rng.choice(lines)
            if "%d" in text:
                text = text % (2381824 + rng.randint(0, 40) * 8)
            add(t, chan, text)
            if rng.random() < 0.3 and t + 1.5 < total:
                add(t + 1.5, "k3", "mmcblk0: error -110 sending status command, retrying")
    elif profile == "wifi":
        t0 = total * 0.55
        add(t0, "k3", "brcmfmac: brcmf_sdio_bus_rxctl: resumed on timeout")
        add(t0 + 0.1, "k3", "ieee80211 phy0: brcmf_proto_bcdc_query_dcmd: brcmf_proto_bcdc_msg failed w/status -110")
        add(t0 + 3, "k3", "brcmfmac: brcmf_sdio_checkdied: firmware trap in dongle")
        add(t0 + 3.1, "k3", "brcmfmac: brcmf_fw_crashed: Firmware has halted or crashed")
        add(t0 + 3.3, "u4:wpa_supplicant:588", "wlan0: CTRL-EVENT-DISCONNECTED bssid=00:00:5e:00:53:21 reason=3 locally_generated=1")
        add(t0 + 6, "k6", "brcmfmac: brcmf_fw_alloc_request: using brcm/brcmfmac43455-sdio for chip BCM4345/6")
        add(t0 + 9, "u6:wpa_supplicant:588", "wlan0: CTRL-EVENT-CONNECTED - Connection to 00:00:5e:00:53:21 completed [id=0 id_str=]")
    elif profile != "quiet":
        raise SystemExit(f"unknown profile {profile}")

    ev.sort(key=lambda e: e[0])
    return ev


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--hours", type=int, default=8)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--noise", choices=["full", "none"], default="full")
    a = ap.parse_args()
    events = build(a.profile, a.hours, a.seed, a.noise)
    print(f"# day in the life: profile={a.profile} hours={a.hours} seed={a.seed} noise={a.noise}")
    for t, chan, msg in events:
        print(f"{t:.2f} {chan} {msg}")


if __name__ == "__main__":
    main()
