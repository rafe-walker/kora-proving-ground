# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# A normal boot and the first minutes after it. Nothing here is a fault.
0.0 k6 Booting Linux on physical CPU 0x0000000000 [0x410fd083]
0.1 k6 Linux version 6.6.51+rpt-rpi-v8 (serge@raspberrypi.com) (aarch64-linux-gnu-gcc-12 (Debian 12.2.0-14) 12.2.0, GNU ld (GNU Binutils for Debian) 2.40) #1 SMP PREEMPT Debian 1:6.6.51-1+rpt3 (2024-10-08)
0.2 k6 KASLR enabled
0.3 k6 random: crng init done
0.5 k6 Machine model: Raspberry Pi 4 Model B Rev 1.4
0.9 k6 Kernel command line: coherent_pool=1M 8250.nr_uarts=1 snd_bcm2835.enable_headphones=0 video=HDMI-A-1:1920x1080M@60 root=PARTUUID=00000000-02 rootfstype=ext4 fsck.repair=yes rootwait
1.5 k6 mmc0: SDHCI controller on fe340000.mmc [fe340000.mmc] using ADMA 64-bit
1.9 k6 mmc1: new high speed SDIO card at address 0001
2.2 k6 mmc0: new ultra high speed DDR50 SDHC card at address aaaa
2.3 k6 mmcblk0: mmc0:aaaa SD32G 29.7 GiB
2.4 k6 mmcblk0: p1 p2
3.0 k6 EXT4-fs (mmcblk0p2): mounted filesystem 00000000-0000-0000-0000-000000000000 r/w with ordered data mode. Quota mode: none.
3.1 k6 VFS: Mounted root (ext4 filesystem) on device 179:2.
4.0 k6 usb 1-1: new high-speed USB device number 2 using xhci_hcd
4.4 k6 hub 1-1:1.0: USB hub found
4.5 k6 hub 1-1:1.0: 4 ports detected
6.0 k6 bcm2835-wdt bcm2835-wdt: Broadcom BCM2835 watchdog timer
6.5 k6 brcmfmac: brcmf_fw_alloc_request: using brcm/brcmfmac43455-sdio for chip BCM4345/6
7.2 k6 brcmfmac: brcmf_c_preinit_dcmds: Firmware: BCM4345/6 wl0: Nov  1 2021 00:37:34 version 7.45.206 (g2b8ab5b CY) FWID 01-bb5a2b2a
9.0 k6 bcmgenet fd580000.ethernet eth0: Link is Up - 1Gbps/Full - flow control rx/tx
9.1 k6 IPv6: ADDRCONF(NETDEV_CHANGE): eth0: link becomes ready
10.0 u6:systemd:1 Reached target multi-user.target - Multi-User System.
10.5 u6:dhcpcd:480 eth0: leased 192.0.2.57 for 86400 seconds
10.6 u6:dhcpcd:480 eth0: adding route to 192.0.2.0/24
11.0 u6:systemd-timesyncd:330 Initial synchronization to time server 192.0.2.123:123 (2.debian.pool.ntp.org).
13.0 u6:sshd:710 Server listening on 0.0.0.0 port 22.
30.0 k6 usb 1-1.3: new full-speed USB device number 3 using xhci_hcd
45.0 u6:systemd:1 Started session-c1.scope - Session c1 of User pi.
