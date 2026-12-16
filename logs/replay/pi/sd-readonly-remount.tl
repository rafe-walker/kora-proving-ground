# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# Filesystem errors on the root partition end with the kernel remounting it read-only.
0.0 k3 EXT4-fs error (device mmcblk0p2): ext4_lookup:1855: inode #262145: comm pg-worker: iget: checksum invalid
2.0 k3 EXT4-fs error (device mmcblk0p2): ext4_find_extent:938: inode #262150: comm pg-worker: pblk 0 bad header/extent: invalid magic - magic 0, entries 0, max 0(0), depth 0(0)
4.0 k3 Buffer I/O error on dev mmcblk0p2, logical block 131072, lost sync page write
4.1 k3 JBD2: Error -5 detected when updating journal superblock for mmcblk0p2-8.
4.2 k3 Aborting journal on device mmcblk0p2-8.
4.3 k2 EXT4-fs error (device mmcblk0p2): ext4_journal_check_start:83: comm kworker/u8:2: Detected aborted journal
4.4 k2 EXT4-fs (mmcblk0p2): Remounting filesystem read-only
7.0 u4:cron:612 (CRON) error (grandchild #1234 failed with exit status 1)
12.0 u3:systemd-journald:211 Failed to write entry to /var/log/journal/0123456789abcdef0123456789abcdef/system.journal (2 items, 410 bytes), ignoring: Read-only file system
