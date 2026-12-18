"""Prompts for Forge job C: ask a model for ONE new Proving Ground scenario.

The model sees three existing scenarios of the same target and a topic from
the long tail, and answers with a single TOML file in a code fence. Its answer
is untrusted text: forge.factory.static and the harness decide.
"""
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ["alp-apk-world-broken", "alp-openrc-service-crashed", "alp-apk-repo-unreachable"]

# The long tail the catalogue does not cover well yet. Every topic must be
# doable inside a small Alpine container (BusyBox, OpenRC, syslog, no network).
TOPICS = [
    "a print queue that stops (a CUPS-like spooler daemon writes errors, a stuck job file)",
    "a Bluetooth-style adapter that keeps resetting (a daemon logs adapter reset lines)",
    "a DNS resolver oddity: /etc/resolv.conf points at a dead documentation-range server and lookups time out",
    "a time-zone bug: /etc/localtime missing or wrong, a job logs the wrong hour",
    "a ZFS-like pool that degrades (a fake zpool tool logs DEGRADED and a vdev error)",
    "a log file that fills a small tmpfs and the daemon cannot write",
    "a cron job that fails every minute with a permission error",
    "a service that cannot bind its port because another process holds it",
    "a certificate file that has expired (a daemon logs the expiry)",
    "a daemon that leaks file descriptors until 'too many open files'",
    "a mount that goes read-only after an error",
    "a lock file left behind by a crashed package manager",
    "a configuration file with a syntax error, so a service refuses to start",
    "a user account whose home directory has the wrong owner",
    "an NTP-like client that logs a clock step larger than its limit",
    "a backup job that logs 'no space left on device' on its destination",
]

SYSTEM = ("You write test scenarios for a log-reading tool. A scenario breaks something on purpose inside a "
          "small Alpine Linux container and writes the log lines a real fault would write.\n"
          "Reply with one fenced toml code block and nothing else.")

RULES = """Rules:
- target = "container-alpine". The id must start with "fg-" and use only lowercase letters, digits and dashes.
- The container has BusyBox, OpenRC, bash, syslogd and `logger`. It has NO network: never use curl, wget, apk add without --no-network, ssh or docker.
- The inject steps cause the fault and make it write log lines (use `logger -t NAME` for lines a daemon would write). The repair steps must undo everything the inject steps did, so the container is clean again.
- Use only documentation IP addresses (192.0.2.x, 198.51.100.x, 203.0.113.x) and made-up names. No real hostnames, no real people, no secrets.
- [[expected.detection]] needs source = "file" (the container's syslog) and a template_hint: a substring (at least 8 characters) of a line the inject steps really cause to be logged.
- expected.playbook: use "none" if the fault does not match one of these playbooks, otherwise one of: {playbooks}.
- Keep each step short and finish within 60 seconds."""


def playbooks():
    import re
    names = set()
    for p in (ROOT / "scenarios").glob("*.toml"):
        m = re.search(r'^playbook = "([a-z0-9_]+)"', p.read_text(encoding="utf-8"), re.M)
        if m:
            names.add(m.group(1))
    return sorted(names)


def messages(topic, seed_note=""):
    ex = "\n\n".join(f"```toml\n{(ROOT / 'scenarios' / (n + '.toml')).read_text(encoding='utf-8').strip()}\n```"
                     for n in EXAMPLES)
    user = (f"Here are existing scenarios for this container:\n\n{ex}\n\n"
            f"Write ONE new scenario about: {topic}.\n\n"
            + RULES.format(playbooks=", ".join(playbooks())) + (f"\n{seed_note}" if seed_note else ""))
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def pick_topics(count, rng=None):
    rng = rng or random.Random()
    pool = TOPICS * (count // len(TOPICS) + 1)
    rng.shuffle(pool)
    return pool[:count]
