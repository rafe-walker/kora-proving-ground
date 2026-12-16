# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# A power dip knocks USB devices off, then the SD card throws errors, then the root file system goes read-only.
0.0 k2 hwmon hwmon2: Undervoltage detected!
1.5 k4 usb 1-1.2: USB disconnect, device number 4
2.0 k3 usb 1-1.2: device descriptor read/64, error -71
3.0 k6 hwmon hwmon2: Voltage normalised
6.0 k2 hwmon hwmon2: Undervoltage detected!
7.0 k3 mmc0: Timeout waiting for hardware interrupt.
7.2 k3 mmcblk0: error -110 sending status command, retrying
8.5 k3 mmcblk0: error -84 transferring data, sector 2381824, nr 8, cmd response 0x900, card status 0x0
9.0 k3 blk_update_request: I/O error, dev mmcblk0, sector 2381824 op 0x0:(READ) flags 0x0 phys_seg 1 prio class 0
10.5 k6 hwmon hwmon2: Voltage normalised
12.0 k3 Aborting journal on device mmcblk0p2-8.
12.2 k2 EXT4-fs error (device mmcblk0p2): ext4_journal_check_start:83: comm kworker/u8:2: Detected aborted journal
12.3 k2 EXT4-fs (mmcblk0p2): Remounting filesystem read-only
