"""
The sample space: correlation-aware corner enumeration and Monte Carlo.

The single most consequential modelling error in tolerance analysis is
treating correlated parts as independent.  Two resistors from the same reel,
a matched divider pair, a resistor network, an array sharing a temperature
coefficient - these do NOT wander independently.  Treating them as
independent makes RSS and Monte Carlo optimistic (the errors partly cancel
in the maths but not in the hardware) and makes worst-case pessimistic
(corners are enumerated that physically cannot occur).

NOMINAL therefore models every input as belonging to a *correlation group*.
Members of a group share one normalised deviation z in [-1, 1]:

    value_i = nominal_i + z * half_width_i

An input with no declared group is its own singleton group, which recovers
the fully independent case exactly.  Declaring `{lot: reelA}` on two
resistors makes them move together, which is what a matched pair does.

Everything downstream - corners, sampling, RSS attribution - iterates over
groups rather than over raw inputs, so the correlation model is enforced in
one place and cannot be forgotten by an individual analysis.
"""

import math

# Normalised deviation z lives in [-1, 1]; sigma_z depends on the shape.
SIGMA_Z = {
    "uniform": 1.0 / math.sqrt(3.0),
    "normal": 1.0 / 3.0,          # declared half-width treated as 3 sigma
    "triangular": 1.0 / math.sqrt(6.0),
}


def sigma_of(half_width, dist):
    return abs(half_width) * SIGMA_Z.get(dist, SIGMA_Z["uniform"])


def _draw_z(rng, dist):
    if dist == "normal":
        for _ in range(8):
            z = rng.gauss(0.0, SIGMA_Z["normal"])
            if -1.0 <= z <= 1.0:
                return z
        return max(-1.0, min(1.0, z))
    if dist == "triangular":
        return rng.triangular(-1.0, 1.0, 0.0)
    return rng.uniform(-1.0, 1.0)


class SampleSpace:
    """Owns the toleranced inputs and the correlation structure over them."""

    def __init__(self, input_spec):
        self.specs = input_spec
        self.names = list(input_spec.keys())
        self.group_of = {}
        self.groups = {}
        for n in self.names:
            g = input_spec[n].get("group") or ("=" + n)
            self.group_of[n] = g
            self.groups.setdefault(g, []).append(n)
        # deterministic order: declaration order of each group's first member
        self.group_names = sorted(self.groups, key=lambda g: self.names.index(self.groups[g][0]))

    # ------------------------------------------------------------- basics
    def __len__(self):
        return len(self.group_names)

    def is_correlated(self):
        return any(len(v) > 1 for v in self.groups.values())

    def nominal(self):
        return {n: s["nominal"] for n, s in self.specs.items()}

    def half(self, name):
        s = self.specs[name]
        return 0.5 * (s["hi"] - s["lo"])

    def sigma(self, name):
        s = self.specs[name]
        return sigma_of(self.half(name), s["dist"])

    def groups_for(self, input_names):
        """Ordered subset of groups touched by the given inputs."""
        want = {self.group_of[n] for n in input_names if n in self.group_of}
        return [g for g in self.group_names if g in want]

    # -------------------------------------------------------- assignments
    def _apply(self, vals, group, z):
        for n in self.groups[group]:
            vals[n] = self.specs[n]["nominal"] + z * self.half(n)

    def corner(self, bits, groups=None):
        """Assignment placing the listed groups at +/- their extremes."""
        groups = self.group_names if groups is None else groups
        vals = self.nominal()
        for i, g in enumerate(groups):
            self._apply(vals, g, 1.0 if bits[i] else -1.0)
        return vals

    def sample(self, rng, groups=None, overrides=None):
        """One Monte Carlo draw: a shared z per correlation group."""
        groups = self.group_names if groups is None else groups
        vals = self.nominal()
        for g in groups:
            members = self.groups[g]
            dist = self.specs[members[0]]["dist"]
            z = _draw_z(rng, dist)
            if overrides and g in overrides:
                for n in members:
                    vals[n] = self.specs[n]["nominal"] + z * overrides[g] * self.half(n)
            else:
                self._apply(vals, g, z)
        return vals

    def perturbed(self, name, h):
        vals = self.nominal()
        vals[name] = vals[name] + h
        return vals

    def step(self, name):
        """Finite-difference step for the sensitivity of one input."""
        s = self.specs[name]
        span = s["hi"] - s["lo"]
        if span:
            return span * 1e-3
        base = abs(s["nominal"])
        return base * 1e-6 if base else 1e-9

    # ------------------------------------------------------- descriptions
    def describe_group(self, g):
        members = self.groups[g]
        if len(members) == 1:
            return members[0]
        return "%s {%s}" % (g.lstrip("="), " + ".join(members))
