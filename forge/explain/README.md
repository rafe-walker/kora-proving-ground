# Forge job H, lab part: plain-words incident explanations

Workflow: `.github/workflows/forge-explain-lab.yml`. Ticket: FT-1144 (epic FT-812).

This is the lab half only. It runs on the free GitHub runners, on synthetic incidents, with the pinned
models of `forge/models.json`. It calls no hosted model (nothing from Cloudflare Workers AI) and holds
no secret. The hosted-model step waits until Flynn creates that token himself, and the real, at-home
explain line waits for job K's gate.

- `pins.json`: the flynnos commit whose `kora` crate builds the prompt and checks the answer. Repin it
  to the merge commit of each Kora explain change (it points at flynnos PR 801 until that lands).
- `incidents.json`: eight synthetic incidents (a USB drop, a full disk, a dead resolver, a failing SD
  card, a VPN container, an expired certificate, memory exhaustion, a clock jump), each with a fact
  checklist: words for the true cause, words for the device, every affected app, and what Kora's
  dependency map would say (`kora`: the machine id, the part that failed first, the parts it reached).
  The names an explanation must not use are derived: apps that belong to other incidents and are not
  in this incident's own log lines.
- `filter/` (Rust, built by **prep**): `kora::explain::prepare` and the answer check as a stdin filter.
  The lab holds no prompt text of its own: it asks Kora, so a change to Kora's prompt is tested here
  at the next repin. The machine is a placeholder (`DEVICE_1`), the failing part is in plain words
  ("media drive"), and the log lines follow.
- **prep** (x86): builds the filter, proves it (a good answer is taken, a bad one refused, a real name
  never reaches a prompt) and writes `prompts.json`.
- **generate** (arm64, max 2): each model answers Kora's prompt for each incident (greedy, then sampled).
  Default models: `qwen35-4b` and `qwen35-9b`.
- **judge** (no model, no secrets): Kora's own check comes first (exactly the three lines WHAT, CAUSE,
  CHECK, plain text, nothing instruction-like, nothing echoed, no unknown placeholder). A reply passes
  only if Kora accepts it, WHAT or CAUSE holds a cause word, **WHAT holds a device word** (FT-1177: the
  explanation names the failing device), and nothing names an app of another incident. Kora's format
  has no apps line, so apps are not scored. Word-boundary string matching only. The scoreboard ranks
  models by pass rate (Wilson interval), tokens per reply and passes per 1000 output tokens.
- **publish** (the only job that writes, `issues: write`): one rolling issue labelled `forge`.

Run it with several models (`models` input, for example `qwen35-4b,qwen35-9b`) for a real
comparison; the scheduled run uses the default one. Thursday 04:30 Phoenix, 2 jobs.
