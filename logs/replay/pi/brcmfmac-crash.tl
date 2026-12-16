# Raspberry Pi hardware faults in the formats the kernel and firmware really print.
# Synthetic: no serials, no real addresses. One event per line: offset-seconds channel message (see harness/payloads/pi/replay.py).
# The Wi-Fi chip's firmware stops answering; the driver gives up on it and reloads it.
0.0 u6:wpa_supplicant:588 wlan0: CTRL-EVENT-SIGNAL-CHANGE above=1 signal=-47 noise=9999 txrate=72200
4.0 k3 brcmfmac: brcmf_sdio_bus_rxctl: resumed on timeout
4.1 k3 ieee80211 phy0: brcmf_proto_bcdc_query_dcmd: brcmf_proto_bcdc_msg failed w/status -110
4.2 k3 ieee80211 phy0: brcmf_cfg80211_get_station: GET STA INFO failed, -110
7.0 k3 ieee80211 phy0: brcmf_run_escan: error (-110)
7.1 k3 brcmfmac: brcmf_cfg80211_scan: scan error (-110)
9.0 k3 brcmfmac: brcmf_sdio_checkdied: firmware trap in dongle
9.1 k3 brcmfmac: brcmf_fw_crashed: Firmware has halted or crashed
9.2 u4:wpa_supplicant:588 wlan0: CTRL-EVENT-DISCONNECTED bssid=00:00:5e:00:53:21 reason=3 locally_generated=1
9.5 u4:NetworkManager:623 <warn>  [1765850000.1234] device (wlan0): Activation: failed for connection 'pg-example-wifi'
12.0 k6 brcmfmac: brcmf_fw_alloc_request: using brcm/brcmfmac43455-sdio for chip BCM4345/6
12.8 k6 brcmfmac: brcmf_c_preinit_dcmds: Firmware: BCM4345/6 wl0: Nov  1 2021 00:37:34 version 7.45.206 (g2b8ab5b CY) FWID 01-bb5a2b2a
15.0 u6:wpa_supplicant:588 wlan0: SME: Trying to authenticate with 00:00:5e:00:53:21 (SSID='pg-example-wifi' freq=2437 MHz)
15.4 u6:wpa_supplicant:588 wlan0: Associated with 00:00:5e:00:53:21
16.0 u6:wpa_supplicant:588 wlan0: CTRL-EVENT-CONNECTED - Connection to 00:00:5e:00:53:21 completed [id=0 id_str=]
