# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# A task hangs: soft lockup, a stalled CPU, then systemd's service watchdog fires, and the hardware watchdog is what finally resets the board.
0.0 u6:systemd:1 Using hardware watchdog 'Broadcom BCM2835 Watchdog timer', version 0, device /dev/watchdog0
0.1 u6:systemd:1 Watchdog running with a hardware timeout of 15s.
10.0 k0 watchdog: BUG: soft lockup - CPU#2 stuck for 26s! [kworker/2:1:4521]
10.1 k4 Modules linked in: brcmfmac brcmutil cfg80211 rfkill bcm2835_codec(C) bcm2835_isp(C) v4l2_mem2mem
10.2 k4 CPU: 2 PID: 4521 Comm: kworker/2:1 Tainted: G         C         6.6.51+rpt-rpi-v8 #1 Debian 1:6.6.51-1+rpt3
14.0 k3 rcu: INFO: rcu_sched self-detected stall on CPU
14.1 k3 rcu: 	2-....: (2099 ticks this GP) idle=a4fc/1/0x4000000000000000 softirq=203112/203112 fqs=1048
30.0 u3:systemd:1 pg-app.service: Watchdog timeout (limit 1min)!
30.1 u3:systemd:1 pg-app.service: Killing process 712 (pg-app) with signal SIGABRT.
30.5 u3:systemd:1 pg-app.service: Main process exited, code=dumped, status=6/ABRT
30.6 u3:systemd:1 pg-app.service: Failed with result 'watchdog'.
33.0 u6:systemd:1 pg-app.service: Scheduled restart job, restart counter is at 1.
33.2 u6:systemd:1 Stopped pg-app.service - Example application.
33.4 u6:systemd:1 Started pg-app.service - Example application.
50.0 k0 watchdog: BUG: soft lockup - CPU#2 stuck for 52s! [kworker/2:1:4521]
70.0 k6 bcm2835-wdt 3f100000.watchdog: Broadcom BCM2835 watchdog timer
70.2 k6 EXT4-fs (mmcblk0p2): recovery complete
70.3 u6:systemd-fsck:151 root: recovering journal
70.4 u4:systemd-journald:211 File /var/log/journal/0123456789abcdef0123456789abcdef/system.journal corrupted or uncleanly shut down, renaming and replacing.
