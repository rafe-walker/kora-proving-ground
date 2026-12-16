# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# The card stops responding and the host drops it.
0.0 k3 mmc0: error -110 whilst initialising SD card
1.8 k3 mmcblk0: recovery failed!
1.9 k3 mmcblk0: error -110 sending status command, aborting
2.5 k6 mmc0: card 59b4 removed
2.6 k3 blk_update_request: I/O error, dev mmcblk0, sector 4195584 op 0x1:(WRITE) flags 0x800 phys_seg 1 prio class 0
2.7 k3 Buffer I/O error on dev mmcblk0p2, logical block 524288, lost async page write
2.8 k3 JBD2: Error -5 detected when updating journal superblock for mmcblk0p2-8.
3.0 k2 EXT4-fs error (device mmcblk0p2): ext4_journal_check_start:83: comm kworker/u8:3: Detected aborted journal
3.1 k2 EXT4-fs (mmcblk0p2): Remounting filesystem read-only
9.0 u3:systemd-journald:211 Failed to write entry to /var/log/journal/0123456789abcdef0123456789abcdef/system.journal (3 items, 640 bytes), ignoring: Read-only file system
