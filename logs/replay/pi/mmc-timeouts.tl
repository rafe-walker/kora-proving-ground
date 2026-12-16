# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# The SD card stops answering for a while (timeouts, -110).
0.0 k3 mmc0: Timeout waiting for hardware interrupt.
0.0 k4 mmc0: sdhci: ============ SDHCI REGISTER DUMP ===========
0.0 k4 mmc0: sdhci: Sys addr:  0x00000000 | Version:  0x00009902
0.0 k4 mmc0: sdhci: Blk size:  0x00007200 | Blk cnt:  0x00000001
0.0 k4 mmc0: sdhci: Argument:  0x00000000 | Trn mode: 0x00000013
0.0 k4 mmc0: sdhci: Present:   0x01ff0001 | Host ctl: 0x00000017
0.0 k4 mmc0: sdhci: Power:     0x0000000f | Blk gap:  0x00000080
0.0 k4 mmc0: sdhci: Wake-up:   0x00000000 | Clock:    0x00007d07
0.0 k4 mmc0: sdhci: Timeout:   0x00000000 | Int stat: 0x00000000
0.0 k4 mmc0: sdhci: Int enab:  0x03ff100b | Sig enab: 0x03ff100b
0.0 k4 mmc0: sdhci: ACmd stat: 0x00000000 | Slot int: 0x00000000
0.0 k4 mmc0: sdhci: Caps:      0x45ee6432 | Caps_1:   0x0000a525
0.0 k4 mmc0: sdhci: Cmd:       0x0000333a | Max curr: 0x00000000
0.0 k4 mmc0: sdhci: Resp[0]:   0x00000900 | Resp[1]:  0x00000000
0.0 k4 mmc0: sdhci: Resp[2]:   0x00000000 | Resp[3]:  0x00000000
0.0 k4 mmc0: sdhci: Host ctl2: 0x00000000
0.0 k4 mmc0: sdhci: ADMA Err:  0x00000000 | ADMA Ptr: 0x0000000000000000
0.0 k4 mmc0: sdhci: ============================================
1.0 k3 mmcblk0: error -110 sending status command, retrying
3.0 k3 mmcblk0: error -110 sending status command, retrying
5.0 k3 mmcblk0: error -110 sending status command, aborting
5.1 k3 blk_update_request: I/O error, dev mmcblk0, sector 2381824 op 0x0:(READ) flags 0x80700 phys_seg 1 prio class 0
5.2 k3 EXT4-fs warning (device mmcblk0p2): ext4_end_bio:343: I/O error 10 writing to inode 262456 starting block 297728)
5.3 k3 Buffer I/O error on device mmcblk0p2, logical block 297728
19.0 k3 mmc0: Timeout waiting for hardware interrupt.
19.0 k4 mmc0: sdhci: ============ SDHCI REGISTER DUMP ===========
19.0 k4 mmc0: sdhci: Sys addr:  0x00000000 | Version:  0x00009902
19.0 k4 mmc0: sdhci: Blk size:  0x00007200 | Blk cnt:  0x00000001
19.0 k4 mmc0: sdhci: Argument:  0x00000000 | Trn mode: 0x00000013
19.0 k4 mmc0: sdhci: Present:   0x01ff0001 | Host ctl: 0x00000017
19.0 k4 mmc0: sdhci: Power:     0x0000000f | Blk gap:  0x00000080
19.0 k4 mmc0: sdhci: Wake-up:   0x00000000 | Clock:    0x00007d07
19.0 k4 mmc0: sdhci: Timeout:   0x00000000 | Int stat: 0x00000000
19.0 k4 mmc0: sdhci: Int enab:  0x03ff100b | Sig enab: 0x03ff100b
19.0 k4 mmc0: sdhci: ACmd stat: 0x00000000 | Slot int: 0x00000000
19.0 k4 mmc0: sdhci: Caps:      0x45ee6432 | Caps_1:   0x0000a525
19.0 k4 mmc0: sdhci: Cmd:       0x0000333a | Max curr: 0x00000000
19.0 k4 mmc0: sdhci: Resp[0]:   0x00000900 | Resp[1]:  0x00000000
19.0 k4 mmc0: sdhci: Resp[2]:   0x00000000 | Resp[3]:  0x00000000
19.0 k4 mmc0: sdhci: Host ctl2: 0x00000000
19.0 k4 mmc0: sdhci: ADMA Err:  0x00000000 | ADMA Ptr: 0x0000000000000000
19.0 k4 mmc0: sdhci: ============================================
20.0 k3 mmcblk0: error -110 sending status command, retrying
22.0 k3 mmcblk0: error -110 sending status command, retrying
24.0 k3 mmcblk0: error -110 sending status command, aborting
24.1 k3 blk_update_request: I/O error, dev mmcblk0, sector 2385920 op 0x0:(READ) flags 0x80700 phys_seg 1 prio class 0
24.2 k3 EXT4-fs warning (device mmcblk0p2): ext4_end_bio:343: I/O error 10 writing to inode 262456 starting block 297728)
24.3 k3 Buffer I/O error on device mmcblk0p2, logical block 297728
41.0 k3 mmc0: Timeout waiting for hardware interrupt.
41.0 k4 mmc0: sdhci: ============ SDHCI REGISTER DUMP ===========
41.0 k4 mmc0: sdhci: Sys addr:  0x00000000 | Version:  0x00009902
41.0 k4 mmc0: sdhci: Blk size:  0x00007200 | Blk cnt:  0x00000001
41.0 k4 mmc0: sdhci: Argument:  0x00000000 | Trn mode: 0x00000013
41.0 k4 mmc0: sdhci: Present:   0x01ff0001 | Host ctl: 0x00000017
41.0 k4 mmc0: sdhci: Power:     0x0000000f | Blk gap:  0x00000080
41.0 k4 mmc0: sdhci: Wake-up:   0x00000000 | Clock:    0x00007d07
41.0 k4 mmc0: sdhci: Timeout:   0x00000000 | Int stat: 0x00000000
41.0 k4 mmc0: sdhci: Int enab:  0x03ff100b | Sig enab: 0x03ff100b
41.0 k4 mmc0: sdhci: ACmd stat: 0x00000000 | Slot int: 0x00000000
41.0 k4 mmc0: sdhci: Caps:      0x45ee6432 | Caps_1:   0x0000a525
41.0 k4 mmc0: sdhci: Cmd:       0x0000333a | Max curr: 0x00000000
41.0 k4 mmc0: sdhci: Resp[0]:   0x00000900 | Resp[1]:  0x00000000
41.0 k4 mmc0: sdhci: Resp[2]:   0x00000000 | Resp[3]:  0x00000000
41.0 k4 mmc0: sdhci: Host ctl2: 0x00000000
41.0 k4 mmc0: sdhci: ADMA Err:  0x00000000 | ADMA Ptr: 0x0000000000000000
41.0 k4 mmc0: sdhci: ============================================
42.0 k3 mmcblk0: error -110 sending status command, retrying
44.0 k3 mmcblk0: error -110 sending status command, retrying
46.0 k3 mmcblk0: error -110 sending status command, aborting
46.1 k3 blk_update_request: I/O error, dev mmcblk0, sector 2390016 op 0x0:(READ) flags 0x80700 phys_seg 1 prio class 0
46.2 k3 EXT4-fs warning (device mmcblk0p2): ext4_end_bio:343: I/O error 10 writing to inode 262456 starting block 297728)
46.3 k3 Buffer I/O error on device mmcblk0p2, logical block 297728
