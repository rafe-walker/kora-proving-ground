# Forge job L: source mining

Workflow: `.github/workflows/forge-source-mining.yml`. Ticket: FT-1147 (epic FT-812).

Kora has a 24-hour warm-up for log lines it has never seen. The messages most software prints are
written in its source code, which is public. A model reads the code and lists what it can print; a
plain program keeps only what is really there.

- `sources.json`: open-source files pinned by commit (Linux USB hub driver, systemd mount unit,
  Home Assistant core, a Sonarr service), each with its git blob id.
- **fetch** downloads them from `raw.githubusercontent.com` at the pinned commit and refuses any file
  whose git blob hash differs from the pin (1 MiB cap each).
- **generate** (arm64, max 2): the files are cut into 50-line windows that hold log calls
  (`windows.py`), evenly sampled; the model lists the log strings in each window with their line numbers.
- **judge** (no model, no secrets): a format is kept only if it appears literally on the cited line of
  the pinned file, inside a quoted string (a quote comes before it), in the window shown, with at least 8
  characters and two words, and is new. Rejections are named: `wrong line` (the text is elsewhere in the
  file), `invented` (it is nowhere), `outside the window`, and so on. Kept formats become
  `catalogue.jsonl` with a template where each placeholder is `*`.
- **publish** (the only job that writes, `issues: write`): one rolling issue labelled `forge`; the catalogue
  is in the `forge-board-mine` artifact.

Limits: it checks the string is in the code, not what the message means, and not that Flynn's version
prints it. Public code only; no real logs. Wednesday 04:30 Phoenix, 2 jobs.
