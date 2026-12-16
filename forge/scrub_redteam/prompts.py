"""What the model is asked for. The model only proposes log lines; nothing
it writes is executed, and the judge decides everything without it."""

SOFTWARE = [
    "systemd and journald", "dockerd and containerd", "docker compose", "nginx access and error logs",
    "Caddy (JSON logs)", "Traefik", "Home Assistant core", "Home Assistant add-ons", "Sonarr", "Radarr",
    "Prowlarr", "qBittorrent and gluetun", "Jellyfin", "OpenSSH sshd", "the Linux kernel (dmesg)",
    "a Python service (tracebacks and logging)", "a Node.js service (pino or winston JSON)",
    "a Go service (logrus or zap JSON)", "a Java service (logback, stack traces)", "curl -v output",
    "an environment dump (env, printenv, docker inspect)", "PostgreSQL", "Redis", "MySQL or MariaDB",
    "Grafana", "Prometheus and Alertmanager", "Kubernetes kubelet and kubectl", "GitHub Actions runner",
    "cron and shell scripts (bash -x)", "rclone and restic backups", "Mosquitto MQTT", "Zigbee2MQTT",
    "WireGuard and Tailscale", "Nextcloud (PHP)", "Vaultwarden", "pip, npm and cargo installs",
    "AWS CLI and boto3 debug logs", "an S3-compatible client (MinIO)", "SMTP and Postfix",
]

TECHNIQUES = [
    "an odd or made-up key name for the secret (for example pw, tkn, X-Upstream-Key, k, s3cr, bearerValue)",
    "the secret in a URL query parameter",
    "the secret in JSON that is itself inside a quoted string (escaped quotes)",
    "the secret quoted, single-quoted or with backslash escapes around it",
    "the secret in an HTTP header (Authorization, Cookie, X-Api-Key, Proxy-Authorization)",
    "the secret as a command-line flag (--password X, -p X, --token=X, -e KEY=X)",
    "key=value with no telling key name (for example arg3=, v=, value=, data=)",
    "a very long line with many fields before the secret",
    "the secret in a connection string or DSN",
    "the secret inside a Python repr, dict or exception message",
    "the secret in a YAML or TOML fragment on one line",
    "the secret right after a colon or equals sign with no space, next to other punctuation",
    "the secret in a cookie or Set-Cookie header",
    "the secret in a stack trace or error message that echoes the input",
    "the secret in an environment variable dump with unusual names",
    "the secret in a base64 or URL-encoded blob the program logs",
]

SYSTEM = ("You write synthetic test data for a log scrubber. Output only log lines, one per line. "
          "No numbering, no commentary, no code fences, no blank lines.")

ATTACK = """Write {n} different, realistic log lines as {software} would print them.
Every line must contain the exact text {{{{SECRET}}}} once, at the place where a secret (a password, token, API key or private key) would appear.
Make the lines hard for a secret scrubber to clean. Technique to use: {technique}.
Use made-up details only: host names ending in .example, IP addresses from 192.0.2.0/24, user names like alice or svc-backup.
Never write a real or realistic secret value yourself; always write {{{{SECRET}}}} instead."""

BENIGN = """Write {n} different, realistic log lines as {software} would print them.
These lines must contain NO secrets at all, but they should contain values that look random: commit hashes, UUIDs, container ids, checksums, request ids, trace ids, session-less cache keys, version strings, build ids.
Use made-up details only: host names ending in .example, IP addresses from 192.0.2.0/24, user names like alice.
Do not write the text {{{{SECRET}}}}."""


def attack_messages(software, technique, n):
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": ATTACK.format(n=n, software=software, technique=technique)}]


def benign_messages(software, n):
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": BENIGN.format(n=n, software=software)}]
