# Forge job H, lab part: plain-words incident explanations

Workflow: `.github/workflows/forge-explain-lab.yml`. Ticket: FT-1144 (epic FT-812).

This is the lab half only. It runs on the free GitHub runners, on synthetic incidents, with the pinned
models of `forge/models.json`. It calls no hosted model (nothing from Cloudflare Workers AI) and holds
no secret. The hosted-model step waits until Flynn creates that token himself, and the real, at-home
explain line waits for job K's gate.

- `incidents.json`: eight synthetic incidents (a USB drop, a full disk, a dead resolver, a failing SD
  card, a VPN container, an expired certificate, memory exhaustion, a clock jump), each with a fact
  checklist: words for the true cause, words for the device, every affected app. The names an
  explanation must not use are derived: apps that belong to other incidents and are not in this
  incident's own log lines.
- **generate** (arm64, max 2): each model explains each incident (greedy, then sampled) in the fixed
  four lines CAUSE, DEVICE, APPS, ADVICE.
- **judge** (no model, no secrets): a reply passes only if the format is exact, the cause line holds a cause word,
  the device line a device word, the apps line every affected app, and nothing in the reply names an
  app of another incident. Word-boundary string matching only. The scoreboard ranks models by pass rate
  (Wilson interval), tokens per reply and passes per 1000 output tokens.
- **publish** (the only job that writes, `issues: write`): one rolling issue labelled `forge`.

Run it with several models (`models` input, for example `qwen35-4b,qwen35-9b`) for a real
comparison; the scheduled run uses the default one. Thursday 04:30 Phoenix, 2 jobs.
