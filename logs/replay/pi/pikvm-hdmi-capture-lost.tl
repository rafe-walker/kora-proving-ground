# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# PiKVM: the HDMI signal from the target machine goes away; the video streamer loses its capture. Written from the published uStreamer format; no live PiKVM was used.
0.0 u6:kvmd:812 -- INFO  [812.455       main] -- Using internal blank placeholder
5.0 u4:kvmd:812 -- ERROR [817.022     stream] -- Device select() error: Resource temporarily unavailable
5.1 u4:kvmd:812 -- ERROR [817.023     stream] -- Can't query DV-timings: Input/output error
5.2 u4:kvmd:812 -- INFO  [817.024     stream] -- No signal on the HDMI input
5.4 u4:kvmd:812 -- ERROR [817.025     stream] -- Mainloop select() timeout: Capture is lost
10.0 u4:kvmd:812 -- ERROR [822.021     stream] -- Device select() timeout
15.0 u4:kvmd:812 -- ERROR [827.020     stream] -- Device select() timeout
20.0 u4:kvmd:812 -- ERROR [832.019     stream] -- Device select() timeout
24.0 u4:kvmd:812 -- INFO  [836.402     stream] -- Capturing is stopped, waiting for the signal
35.0 u6:kvmd:812 -- INFO  [847.001     stream] -- DV-timings changed: 1920x1080p60
36.0 u6:kvmd:812 -- INFO  [848.011     stream] -- Capturing started
