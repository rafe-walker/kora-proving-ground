# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# PiKVM: the main daemon (kvmd) crashes and systemd restarts it, over and over. Format after the PiKVM logs, written from the published format; no live PiKVM was used.
0.0 u3:kvmd:737 -- ERROR [737 MainThread] -- Unhandled exception: Traceback (most recent call last):
0.1 u3:kvmd:737 -- ERROR [737 MainThread] --   File "/usr/lib/python3.12/site-packages/kvmd/apps/kvmd/server.py", line 431, in run
0.2 u3:kvmd:737 -- ERROR [737 MainThread] -- kvmd.plugins.hid.otg.UsbGadgetError: Can't open /dev/kvmd-hid-keyboard: Resource temporarily unavailable
0.8 u3:systemd:1 kvmd.service: Main process exited, code=exited, status=1/FAILURE
0.9 u3:systemd:1 kvmd.service: Failed with result 'exit-code'.
3.9 u6:systemd:1 kvmd.service: Scheduled restart job, restart counter is at 1.
4.0 u6:systemd:1 Stopped PiKVM - Main Daemon.
4.2 u6:systemd:1 Started PiKVM - Main Daemon.
5.5 u6:kvmd:757 -- INFO  [757 MainThread] -- Starting KVMD ...
9.0 u3:kvmd:774 -- ERROR [774 MainThread] -- Unhandled exception: Traceback (most recent call last):
9.1 u3:kvmd:774 -- ERROR [774 MainThread] --   File "/usr/lib/python3.12/site-packages/kvmd/apps/kvmd/server.py", line 431, in run
9.2 u3:kvmd:774 -- ERROR [774 MainThread] -- kvmd.plugins.hid.otg.UsbGadgetError: Can't open /dev/kvmd-hid-keyboard: Resource temporarily unavailable
9.8 u3:systemd:1 kvmd.service: Main process exited, code=exited, status=1/FAILURE
9.9 u3:systemd:1 kvmd.service: Failed with result 'exit-code'.
12.9 u6:systemd:1 kvmd.service: Scheduled restart job, restart counter is at 2.
13.0 u6:systemd:1 Stopped PiKVM - Main Daemon.
13.2 u6:systemd:1 Started PiKVM - Main Daemon.
14.5 u6:kvmd:794 -- INFO  [794 MainThread] -- Starting KVMD ...
18.0 u3:kvmd:811 -- ERROR [811 MainThread] -- Unhandled exception: Traceback (most recent call last):
18.1 u3:kvmd:811 -- ERROR [811 MainThread] --   File "/usr/lib/python3.12/site-packages/kvmd/apps/kvmd/server.py", line 431, in run
18.2 u3:kvmd:811 -- ERROR [811 MainThread] -- kvmd.plugins.hid.otg.UsbGadgetError: Can't open /dev/kvmd-hid-keyboard: Resource temporarily unavailable
18.8 u3:systemd:1 kvmd.service: Main process exited, code=exited, status=1/FAILURE
18.9 u3:systemd:1 kvmd.service: Failed with result 'exit-code'.
21.9 u6:systemd:1 kvmd.service: Scheduled restart job, restart counter is at 3.
22.0 u6:systemd:1 Stopped PiKVM - Main Daemon.
22.2 u6:systemd:1 Started PiKVM - Main Daemon.
23.5 u6:kvmd:831 -- INFO  [831 MainThread] -- Starting KVMD ...
27.0 u3:kvmd:848 -- ERROR [848 MainThread] -- Unhandled exception: Traceback (most recent call last):
27.1 u3:kvmd:848 -- ERROR [848 MainThread] --   File "/usr/lib/python3.12/site-packages/kvmd/apps/kvmd/server.py", line 431, in run
27.2 u3:kvmd:848 -- ERROR [848 MainThread] -- kvmd.plugins.hid.otg.UsbGadgetError: Can't open /dev/kvmd-hid-keyboard: Resource temporarily unavailable
27.8 u3:systemd:1 kvmd.service: Main process exited, code=exited, status=1/FAILURE
27.9 u3:systemd:1 kvmd.service: Failed with result 'exit-code'.
30.9 u6:systemd:1 kvmd.service: Scheduled restart job, restart counter is at 4.
31.0 u6:systemd:1 Stopped PiKVM - Main Daemon.
31.2 u6:systemd:1 Started PiKVM - Main Daemon.
32.5 u6:kvmd:868 -- INFO  [868 MainThread] -- Starting KVMD ...
36.0 u3:kvmd:885 -- ERROR [885 MainThread] -- Unhandled exception: Traceback (most recent call last):
36.1 u3:kvmd:885 -- ERROR [885 MainThread] --   File "/usr/lib/python3.12/site-packages/kvmd/apps/kvmd/server.py", line 431, in run
36.2 u3:kvmd:885 -- ERROR [885 MainThread] -- kvmd.plugins.hid.otg.UsbGadgetError: Can't open /dev/kvmd-hid-keyboard: Resource temporarily unavailable
36.8 u3:systemd:1 kvmd.service: Main process exited, code=exited, status=1/FAILURE
36.9 u3:systemd:1 kvmd.service: Failed with result 'exit-code'.
39.9 u6:systemd:1 kvmd.service: Scheduled restart job, restart counter is at 5.
40.0 u6:systemd:1 Stopped PiKVM - Main Daemon.
40.2 u6:systemd:1 Started PiKVM - Main Daemon.
41.5 u6:kvmd:905 -- INFO  [905 MainThread] -- Starting KVMD ...
45.0 u3:systemd:1 kvmd.service: Start request repeated too quickly.
45.1 u3:systemd:1 kvmd.service: Failed with result 'start-limit-hit'.
45.2 u3:systemd:1 Failed to start PiKVM - Main Daemon.
