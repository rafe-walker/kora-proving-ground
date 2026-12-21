# Gap review (FT-1379)

This is the review of the 99 scenarios that were marked `playbook = "gap"` (Kora has no playbook for the fault). The question for each was
not "is there a playbook with a similar name" but **does any real playbook's match rule (source, words, template, unit, fields, role)
match the lines this fault writes?** The rules were read at flynnos main (64 playbooks, `crates/kora-core/playbooks`).
A scenario whose lines match a rule is no longer a gap: it expects that playbook, with the plan its remedy gives, and is scored.
A gap stays a gap when no rule matches; the reason is below. Nothing was moved to make Kora look better: all 13 moves can fail.

Result: **13 moved from gap to a real playbook, 86 stay gaps.**

## Moved to a real playbook

| scenario | now expects | why |
|---|---|---|
| deb-fstab-emergency | `mount_missing` | systemd cannot mount /mnt/pg-data (a *.mount unit fails): mount_missing matches by unit name |
| docker-crash-loop | `container_died` | docker "die" event: container_died matches source docker + "die" |
| docker-crash-loop-arm64 | `container_died` | docker "die" event: container_died matches source docker + "die" |
| media-jellyfin-bad-config-startup | `container_died` | docker "die" event: container_died matches source docker + "die" |
| media-maintenance-rollback | `container_died` | docker "die" event: container_died matches source docker + "die" |
| media-qbit-webui-hung | `container_unhealthy` | docker health_status: unhealthy: container_unhealthy matches source docker + "unhealthy" |
| media-sonarr-download-client-unreachable | `container_died` | docker "die" event: container_died matches source docker + "die" |
| pi-sd-card-removed | `mmc_errors` | "mmcblk0: recovery failed!" has "mmc" and "failed": mmc_errors matches source kernel |
| pi-sd-card-removed-arm64 | `mmc_errors` | "mmcblk0: recovery failed!" has "mmc" and "failed": mmc_errors matches source kernel |
| pi-undervoltage-cascade | `pi_undervoltage` | "Undervoltage detected!" is pi_undervoltage; the read-only remount that follows is its symptom (fs_readonly) |
| pi-undervoltage-cascade-arm64 | `pi_undervoltage` | "Undervoltage detected!" is pi_undervoltage; the read-only remount that follows is its symptom (fs_readonly) |
| pikvm-kvmd-restart-loop | `kvmd_down` | a kvmd* unit failing on a device with role pikvm: kvmd_down matches by unit, not by words |
| pikvm-kvmd-restart-loop-arm64 | `kvmd_down` | a kvmd* unit failing on a device with role pikvm: kvmd_down matches by unit, not by words |

Expected plans come from each playbook's remedy. Only the `mmc_errors`, `pi_undervoltage`, `kvmd_down` ones record; the container ones act (start/restart the container).
The kvmd ones need the device role `pikvm`, which the harness now gives the Tentacle (`tentacle_roles`); the Docker ones need the Docker collector, which the harness now switches on.

## Stay gaps

| scenario | playbook it would need | why no rule matches |
|---|---|---|
| deb-apt-mirror-unreachable | `apt_repo_unreachable` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| deb-apt-var-full | `disk_full_during_upgrade` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| deb-dkms-build-fail | `dkms_build_failed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| deb-kmod-bad-param | `kmod_load_failed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| disk-fill-100 | `disk_full` | near disk_filling_trend: that playbook needs a trend detector event over hours; a 30 s fill never makes one |
| fed-dnf-history-corrupt | `dnf_history_corrupt` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| fed-dnf-mirror-unreachable | `dnf_repo_unreachable` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| fed-kmod-modules-load-fail | `kmod_load_failed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| fed-rpmdb-corrupt | `rpmdb_corrupt` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| fed-selinux-avc-mislabel | `selinux_mislabel` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-automation-error-loop | `ha_automation_error_loop` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-config-invalid-restart-refused | `ha_config_invalid` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-integration-setup-failed | `ha_integration_not_ready` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-invalid-auth-burst | `ha_invalid_auth_burst` | as ha-mqtt-auth-rejected |
| ha-mqtt-auth-rejected | `mqtt_auth_rejected` | near failed_login_burst: that needs "Failed password for *" at least 10 times |
| ha-mqtt-broker-down | `mqtt_broker_down` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-recorder-db-corrupt | `ha_database_corrupt` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-recorder-disk-full | `ha_recorder_disk_full` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-slow-startup | `ha_slow_startup` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-time-zone-invalid | `ha_time_zone_invalid` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-zigbee-stick-lost-replay | `ha_zigbee_radio_lost` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| ha-zwave-stick-lost-replay | `ha_zwave_controller_lost` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| hw-battery-low-upower-replay | `battery_critical` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| hw-fan-failure-hwmon-replay | `fan_failure` | no match rule reads hwmon/sensors lines |
| hw-nvme-error-log-growth | `nvme_wearing_out` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| hw-nvme-timeout-reset-replay | `nvme_controller_reset` | near disk_io_errors: that needs "i/o error" and a device word; the nvme lines say "I/O 417 QID 3 timeout" |
| hw-scsi-device-renamed | `disk_device_renamed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| hw-scsi-timeout-reset-storm | `disk_timeout_reset_storm` | near disk_io_errors: SCSI abort/retry lines carry no "i/o error" |
| hw-smart-crc-errors-climb | `disk_cable_crc_errors` | near smart_worsening: smartd calls attribute 199 a "Usage" attribute; smart_worsening needs the word "prefailure", and reads source smart, not the smartd journal line |
| hw-smart-load-cycle-idle3 | `disk_head_parking` | as hw-smart-crc-errors-climb (attribute 193 is a Usage attribute) |
| hw-smart-temperature-trend | `disk_overheating` | as hw-smart-crc-errors-climb (attribute 194 is a Usage attribute) |
| hw-time-ntp-unreachable | `ntp_unreachable` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| hw-time-rtc-battery-failure-replay | `rtc_battery_failure` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| log-flood | `log_flood` | no playbook reads a message flood or journald "Suppressed" lines |
| media-bazarr-provider-failing | `subtitle_provider_failing` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-jellyfin-db-corrupt | `app_database_corrupt` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-jellyfin-db-locked | `app_database_locked` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-jellyfin-file-unreadable | `media_file_unreadable` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-jellyfin-hwaccel-missing | `jellyfin_hwaccel_unavailable` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-jellyfin-library-permission-denied | `media_library_permission_denied` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-jellyfin-transcode-crash | `jellyfin_transcode_failed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-jellyfin-transcode-disk-full | `disk_full` | as disk-fill-100 |
| media-prowlarr-indexer-down | `indexer_down` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-qbit-download-disk-full | `disk_full` | as disk-fill-100 |
| media-qbit-torrent-stalled | `torrent_stalled` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-radarr-import-disk-full | `disk_full` | as disk-fill-100 |
| media-radarr-root-folder-missing | `arr_root_folder_missing` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-sonarr-db-locked | `app_database_locked` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-sonarr-health-warning | `arr_health_warning` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| media-sonarr-import-permission | `arr_import_failed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| pi-brcmfmac-crash | `pi_wifi_firmware_crash` | near mmc_errors/usb_reset: none of their words appear in the brcmfmac lines |
| pi-brcmfmac-crash-arm64 | `pi_wifi_firmware_crash` | as pi-brcmfmac-crash |
| pi-daylife-wifi-crash | `pi_wifi_firmware_crash` | as pi-brcmfmac-crash |
| pi-daylife-wifi-crash-arm64 | `pi_wifi_firmware_crash` | as pi-brcmfmac-crash |
| pi-usb-overcurrent | `pi_usb_overcurrent` | near usb_reset: the lines say "over-current", "disabled by hub", "unable to enumerate" and none says "reset", which usb_reset needs |
| pi-usb-overcurrent-arm64 | `pi_usb_overcurrent` | as pi-usb-overcurrent |
| pi-watchdog-reset | `pi_watchdog` | near unit_failed: the replay has "Watchdog timeout" and "Main process exited, code=dumped" but no "Failed with result", which unit_failed needs |
| pi-watchdog-reset-arm64 | `pi_watchdog` | as pi-watchdog-reset |
| pikvm-hdmi-capture-lost | `pikvm_capture_lost` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| pikvm-hdmi-capture-lost-arm64 | `pikvm_capture_lost` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| scsi-debug-device-drop | `disk_vanished` | near disk_io_errors/ext4_errors: "attempt to access beyond end of device" has no "i/o error", and "EXT4-fs (sda): unmounting" is not "EXT4-fs error" |
| sec-auditd-rule-triggered | `audit_rule_triggered` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| sec-nftables-ruleset-changed | `firewall_rules_changed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| sec-port-scan-nmap | `port_scan` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| sec-sudo-misuse | `sudo_misuse` | near new_sudo_user: that matches a user added to the sudo group, not a failed sudo |
| sec-suid-binary-in-tmp | `suid_in_tmp` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| sec-suspicious-cron-added | `suspicious_cron` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| sec-ufw-rules-changed | `firewall_rules_changed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-cifs-bad-credentials | `cifs_auth_failed` | as svc-nfs-server-down |
| svc-cron-silent-fail | `cron_job_failing` | near timer_missed/backup_silent: those need a silence detector on a *.timer or *backup* unit; this is plain cron |
| svc-journald-disk-limit | `journald_space_limit` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-logrotate-error | `logrotate_failed` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-nfs-server-down | `nfs_server_unreachable` | near mount_missing: the mount is made with mount(8), not a *.mount unit, so the unit rule cannot match |
| svc-nfs-stale-handle | `nfs_stale_handle` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-nginx-bad-reload | `nginx_config_invalid` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-nginx-port-in-use | `port_in_use` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-nginx-tls-expired | `tls_cert_expired` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-nginx-tls-expiring | `tls_cert_expiring` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-nginx-upstream-502 | `upstream_down` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-nginx-upstream-504 | `upstream_timeout` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-postgres-auth-failure-burst | `auth_failure_burst` | as ha-mqtt-auth-rejected |
| svc-postgres-conn-limit | `postgres_too_many_connections` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-postgres-unclean-shutdown | `postgres_crash_recovery` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-postgres-wal-disk-full | `postgres_wal_disk_full` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-redis-aof-error | `redis_aof_write_error` | no real playbook's match rule fits these lines (no playbook for this fault exists) |
| svc-redis-oom | `redis_oom` | no real playbook's match rule fits these lines (no playbook for this fault exists) |

Two things were found on the way and are not gaps:

- `clock-skew` and `hw-time-clock-jump-backward` now expect `clock_jump` (journal "Clock change detected" / "Time jumped backwards"), not `clock_drift` (that reads the network collector's "clock offset" check).
- `unit-crash-loop` (+arm64) set `StartLimitIntervalSec=0`, so systemd never gives up and never writes "Start request repeated too quickly", the line `restart_loop` needs. What systemd writes is "Failed with result 'exit-code'", which is `unit_failed`; they now expect that, with its plan. The give-up case is the new scenario `unit-start-limit-hit` (expects `restart_loop`).
