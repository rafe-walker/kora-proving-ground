# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# CRC errors while moving data (-84), the sign of a worn card or a flaky bus.
0.0 k3 mmcblk0: error -84 transferring data, sector 2381824, nr 8, cmd response 0x900, card status 0x0
0.1 k4 mmcblk0: retrying using single block read
1.2 k3 mmc0: Card stuck in programming state! mmc_do_erase
7.0 k3 mmcblk0: error -84 transferring data, sector 2382080, nr 8, cmd response 0x900, card status 0x0
7.1 k4 mmcblk0: retrying using single block read
15.0 k3 mmcblk0: error -84 transferring data, sector 2382336, nr 8, cmd response 0x900, card status 0x0
15.1 k4 mmcblk0: retrying using single block read
16.2 k3 mmc0: Card stuck in programming state! mmc_do_erase
22.0 k3 mmcblk0: error -84 transferring data, sector 2382592, nr 8, cmd response 0x900, card status 0x0
22.1 k4 mmcblk0: retrying using single block read
23.5 k3 blk_update_request: I/O error, dev mmcblk0, sector 2382592 op 0x0:(READ) flags 0x0 phys_seg 1 prio class 0
36.0 k3 mmcblk0: error -84 transferring data, sector 2382848, nr 8, cmd response 0x900, card status 0x0
36.1 k4 mmcblk0: retrying using single block read
37.2 k3 mmc0: Card stuck in programming state! mmc_do_erase
37.5 k3 blk_update_request: I/O error, dev mmcblk0, sector 2382848 op 0x0:(READ) flags 0x0 phys_seg 1 prio class 0
40.0 k3 mmc0: tuning execution failed: -5
