# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# A USB device pulls too much current and the hub trips its over-current protection.
0.0 k3 usb usb1-port3: over-current condition
0.2 k4 usb 1-1.3: USB disconnect, device number 5
0.3 k3 usb 1-1-port3: disabled by hub (EMI?), re-enabling...
3.0 k6 usb 1-1.3: new high-speed USB device number 6 using xhci_hcd
3.2 k3 usb 1-1.3: device descriptor read/64, error -71
4.5 k3 usb 1-1.3: Device not responding to setup address.
6.0 k3 usb 1-1.3: device not accepting address 7, error -71
6.5 k3 usb 1-1-port3: unable to enumerate USB device
24.0 k3 usb usb1-port3: over-current condition
24.2 k4 usb 1-1.3: USB disconnect, device number 5
24.3 k3 usb 1-1-port3: disabled by hub (EMI?), re-enabling...
27.0 k6 usb 1-1.3: new high-speed USB device number 6 using xhci_hcd
27.2 k3 usb 1-1.3: device descriptor read/64, error -71
28.5 k3 usb 1-1.3: Device not responding to setup address.
30.0 k3 usb 1-1.3: device not accepting address 7, error -71
30.0 k3 usb usb1-port3: over-current condition
30.1 k3 hub 1-0:1.0: hub_ext_port_status failed (err = -71)
30.5 k3 usb 1-1-port3: unable to enumerate USB device
