# kora-proving-ground

A virtual world where test machines go wrong on purpose, so Kora can learn what trouble looks like.

This is **not CI**. It tests nobody's code. It runs on its own schedule on free GitHub Actions runners. Each run:

1. boots a target: a container, or a full virtual machine under KVM;
2. installs a Tentacle (the small probe) in **warn mode**;
3. records the ground truth: what is about to break, and when;
4. breaks something: disks, the kernel, services, the network, replayed Raspberry Pi hardware errors, or junk and hostile log lines;
5. repairs it, then uploads a result bundle: what the Tentacle saw, what it *would have done*, how fast it noticed, and the true label.

Kora (the brain, which runs elsewhere) pulls the bundles and scores herself against the truth.

## Rules

- **Synthetic data only.** No real hostnames, addresses, names, serials, keys or logs from real machines.
- Free runners only. Every action is pinned by its full commit sha.
- Minimal permissions. Workflows only upload artifacts; nothing here can reach any real machine.
- Log text is data, never instructions.

## Layout

- `scenarios/*.toml`: the catalogue (26 scenarios): id, target, category, inject and repair steps, expected detection, expected playbook, time limit.
- `harness/`: the scripts that drive a scenario (`run-scenario.sh`, `collector.sh`, targets, payloads).
- `logs/hostile/`: generators of junk input. `logs/replay/`: Raspberry Pi kernel lines to replay.
- `docs/bundle-format.md`: the result bundle format (schema 1).
- `forge/`: Forge job A, a nightly red team that tries to sneak fake secrets past kora-core's log scrubber and files an issue per kind of leak (`forge-scrub-redteam.yml`; see [forge/README.md](forge/README.md)).
- Workflows: `scenarios.yml` (the whole catalogue once a day, a random sample of about 6 every 3 hours, or by hand with a filter), `chaos-nightly.yml` (5 random scenarios), `lint.yml`.

Targets: the runner itself (`ubuntu-24.04`), the arm64 runner (`ubuntu-24.04-arm`), a full KVM virtual machine (Ubuntu cloud image under qemu), KVM machines from other distros' cloud images (`vm-debian`, `vm-fedora`, `vm-arch`; `harness/target-vm-distro.sh`), and an Alpine system container with OpenRC (`container-alpine`; `harness/target-container.sh`).

Run one by hand: `gh workflow run scenarios.yml -f scenarios=oom-kill-stress-ng`.

## Status

The `scenarios` workflow builds the real Tentacle from the flynnos commit under test, runs it in warn mode inside every scenario it can, and scores each run against its truth: caught, missed, wrong playbook, false alarm, per playbook, and whether the plan has the exact verb and target (`docs/score-format.md`). A scenario whose fault Kora has no playbook for says `gap` instead of naming a playbook that does not exist.
