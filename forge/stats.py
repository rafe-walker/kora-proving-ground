"""Counts, Wilson intervals and the two comparisons Forge uses to tell a real change from chance (FT-1327).

A Forge score is a rate: k successes in n trials. One round is one draw of those trials, so a bare
rate hides how much it can move by luck. This module is the only place the arithmetic lives:

* `wilson(k, n)`: the 95% Wilson score interval of k out of n (sound for small n and for rates
  near 0 or 1, unlike the plain normal interval).
* `pool(pairs)`: several rounds measured on the same trials, added together (k and n are summed),
  which is how a rolling baseline is made.
* `clearly_below(new, base)` / `clearly_above(new, base)`: true only when the two intervals do not
  overlap, so the new rate is clearly on one side of the baseline and not merely lower.
* `separated(pairs)`: true when at least two of several rounds on the same code have intervals that
  do not overlap, which is the measure being unstable beyond its own stated uncertainty.

Standard library only.
"""
import math

Z = 1.96  # 95%


def wilson(k, n, z=Z):
    """(lo, hi) of k successes out of n trials; (0.0, 1.0) when n is 0 (nothing is known)."""
    if n <= 0:
        return (0.0, 1.0)
    k = max(0, min(k, n))
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (c - m) / d), min(1.0, (c + m) / d))


def pool(pairs):
    """[(k, n), ...] -> (sum k, sum n)."""
    return (sum(k for k, _ in pairs), sum(n for _, n in pairs))


def rate(kn):
    k, n = kn
    return k / n if n else None


def clearly_below(new, base, z=Z):
    """The new (k, n) is clearly below the baseline (k, n): its whole interval is under the baseline's."""
    if not new[1] or not base[1]:
        return False
    return wilson(*new, z)[1] < wilson(*base, z)[0]


def clearly_above(new, base, z=Z):
    if not new[1] or not base[1]:
        return False
    return wilson(*new, z)[0] > wilson(*base, z)[1]


def separated(pairs, z=Z):
    """Two or more (k, n) draws of one measurement: any two whose intervals do not overlap?"""
    ivs = [wilson(k, n, z) for k, n in pairs if n]
    return len(ivs) >= 2 and max(lo for lo, _ in ivs) > min(hi for _, hi in ivs)


def text(kn, z=Z):
    """'0.83 (0.78 to 0.88, n=217)'"""
    k, n = kn
    if not n:
        return "no trials"
    lo, hi = wilson(k, n, z)
    return f"{k / n:.2f} ({lo:.2f} to {hi:.2f}, n={n})"
