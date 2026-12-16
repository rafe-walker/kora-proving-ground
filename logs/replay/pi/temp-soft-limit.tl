# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# The CPU heats up under a sealed lid and the firmware's soft temperature limit (60 C by default on some models, 80 C on others) trims the clock.
0.0 v temp=62.3
0.1 v throttled=0x0
0.2 v arm_clock=1500398464
6.0 v temp=68.9
6.1 v throttled=0x0
6.2 v arm_clock=1500398464
12.0 v temp=74.2
12.1 v throttled=0x0
12.2 v arm_clock=1500398464
18.0 v temp=79.1
18.1 v throttled=0x0
18.2 v arm_clock=1500398464
24.0 v temp=80.6
24.1 v throttled=0x80008
24.2 v arm_clock=1200000000
30.0 v temp=81.5
30.1 v throttled=0x80008
30.2 v arm_clock=1000000000
36.0 v temp=80.2
36.1 v throttled=0x80008
36.2 v arm_clock=1200000000
44.0 v temp=77.8
44.1 v throttled=0x80000
44.2 v arm_clock=1500398464
52.0 v temp=71.0
52.1 v throttled=0x80000
52.2 v arm_clock=1500398464
