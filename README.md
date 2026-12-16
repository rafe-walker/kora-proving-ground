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

## Status

Design stage. No scenarios run yet.
