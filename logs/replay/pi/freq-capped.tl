# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# Power sag, then the firmware caps the arm clock; the cap sticks for a while after the voltage is back.
0.0 v throttled=0x0
0.1 v arm_clock=1500398464
5.0 k2 hwmon hwmon2: Undervoltage detected!
5.4 v throttled=0x50005
5.5 v arm_clock=600000000
9.0 k6 hwmon hwmon2: Voltage normalised
9.4 v throttled=0x50000
14.0 k2 hwmon hwmon2: Undervoltage detected!
14.4 v throttled=0x50005
20.0 k6 hwmon hwmon2: Voltage normalised
20.4 v throttled=0x20002
20.5 v arm_clock=600000000
32.0 v throttled=0x20000
32.1 v arm_clock=1500398464
