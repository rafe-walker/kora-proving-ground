# Forge job G: the tiny classifier

Run 50717716277. 404 lines, 113 held out. The teacher's two asks agreed on 41; reliable classes (precision on truth lines): security, service; lesson of 20 rows.

tinyclass (pure Rust, std only) scored **30 of 113** held-out lines (27%, interval 19% to 35%). Always guessing the commonest class: 28%. The teacher itself: 2 right of 6 it agreed on twice.

Accepted (interval floor above the commonest-class baseline): **no**.

| class | right | held out |
| --- | --- | --- |
| disk | 0 | 21 |
| hardware | 0 | 30 |
| memory | 0 | 3 |
| network | 0 | 7 |
| noise | 0 | 6 |
| security | 6 | 14 |
| service | 24 | 32 |

Teacher precision by class on truth lines (right, named):
- disk: 0 of 4
- hardware: 0 of 1
- memory: 2 of 2
- network: 0 of 1
- noise: 0 of 2
- security: 3 of 4
- service: 3 of 4
