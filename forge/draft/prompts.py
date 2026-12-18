"""The prompt for job E and the reading of a reply. A reply is only ever text."""
import re

SYSTEM = ("You write playbooks for a small home-server watchdog called Kora. "
          "Reply with one TOML table and nothing else.")


def messages(scn, example, verbs, checks):
    lines = "\n".join(f'- source "{ln["source"]}": {ln["message"]}' for ln in scn["lines"])
    user = (f"Problem: {scn['title']}.\nLog lines it produces:\n{lines}\n\n"
            "Write one playbook that matches those lines. Rules:\n"
            "- one table named [playbook.<new_id>], lowercase letters, digits and underscores\n"
            '- match = { source = "...", template = "..." }; the template is a glob with * for the parts that vary; '
            "it must match the lines above and nothing broader than this problem\n"
            f"- remedy and escalate steps are verb:arg:arg; allowed remedy verbs: {', '.join(verbs)}\n"
            f"- confirm checks may only be: {', '.join(checks)}\n"
            '- use only what the problem needs; if no allowed verb fixes it, make the remedy only "verify" or empty and escalate with "ticket:fingerprint"\n'
            '- set mode = "warn"\n\nAn example of the format:\n\n' + example.strip() + "\n")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def extract(raw):
    """Pull the TOML text out of a reply: a code fence if there is one, else from the first [playbook."""
    raw = raw or ""
    m = re.search(r"```(?:toml)?\s*\n(.*?)```", raw, re.S)
    text = m.group(1) if m else raw[raw.find("[playbook."):] if "[playbook." in raw else ""
    return text.strip()[:4000]
