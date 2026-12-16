# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# USB controller trouble: dwc_otg resets (Pi 3 and older) followed by xhci failures (Pi 4).
0.0 k4 usb 1-1.1: reset high-speed USB device number 3 using dwc_otg
0.9 k3 smsc95xx 1-1.1:1.0 eth0: Failed to read reg index 0x00000114: -71
1.0 k3 smsc95xx 1-1.1:1.0 eth0: Error reading MII_ACCESS
1.1 k3 smsc95xx 1-1.1:1.0 eth0: __smsc95xx_mdio_read: MII is busy
1.5 k6 smsc95xx 1-1.1:1.0 eth0: Link is Down
8.0 k4 usb 1-1.1: reset high-speed USB device number 3 using dwc_otg
8.4 k6 smsc95xx 1-1.1:1.0 eth0: Link is Up - 100Mbps/Full - flow control off
20.0 k4 xhci_hcd 0000:01:00.0: xHCI host not responding to stop endpoint command
20.2 k3 xhci_hcd 0000:01:00.0: xHCI host controller not responding, assume dead
20.3 k3 xhci_hcd 0000:01:00.0: HC died; cleaning up
20.4 k4 usb 2-1: USB disconnect, device number 2
20.5 k4 usb 1-1: USB disconnect, device number 2
20.6 k4 usb 1-1.2: USB disconnect, device number 3
28.0 k3 xhci_hcd 0000:01:00.0: Timeout while waiting for setup device command
33.0 k4 usb 1-1.2: reset high-speed USB device number 4 using xhci_hcd
36.0 k3 usb 1-1.2: device descriptor read/64, error -110
