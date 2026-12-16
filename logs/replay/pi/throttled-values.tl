# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# Each value vcgencmd get_throttled can show, one by one, with the kernel's own lines where the kernel prints any.
# The decode table is in throttled-values.tsv.
0.5 v throttled=0x0
0.6 v arm_clock=1500398464
9.0 k2 hwmon hwmon2: Undervoltage detected!
9.5 v throttled=0x1
9.6 v arm_clock=1500398464
18.5 v throttled=0x5
18.6 v arm_clock=1500398464
27.5 v throttled=0x50005
27.6 v arm_clock=1500398464
36.0 k6 hwmon hwmon2: Voltage normalised
36.5 v throttled=0x50000
36.6 v arm_clock=1500398464
45.5 v throttled=0x2
45.6 v arm_clock=600000000
54.5 v throttled=0x20002
54.6 v arm_clock=600000000
63.0 k2 hwmon hwmon2: Undervoltage detected!
63.5 v throttled=0x70007
63.6 v arm_clock=600000000
72.0 k6 hwmon hwmon2: Voltage normalised
72.5 v throttled=0x4
72.6 v arm_clock=1500398464
81.5 v throttled=0x8
81.6 v arm_clock=1500398464
90.5 v throttled=0x80008
90.6 v arm_clock=1500398464
99.5 v throttled=0x80000
99.6 v arm_clock=1500398464
108.5 v throttled=0x10000
108.6 v arm_clock=1500398464
117.5 v throttled=0x20000
117.6 v arm_clock=1500398464
126.5 v throttled=0x40000
126.6 v arm_clock=1500398464
135.5 v throttled=0xe0000
135.6 v arm_clock=1500398464
144.0 k2 hwmon hwmon2: Undervoltage detected!
144.5 v throttled=0xf000f
144.6 v arm_clock=600000000
153.0 k6 hwmon hwmon2: Voltage normalised
153.5 v throttled=0x0
153.6 v arm_clock=1500398464
