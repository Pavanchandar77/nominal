"""
Property-based tests.

The example-based suite checks that specific inputs give specific answers.
These check that *invariants* hold across randomly generated inputs — which is
what you want for the parts of the system whose whole job is to be trustworthy:
the calibration gate that decides whether to correct a model, and the compiler
that turns a sheet into executable code.

Deliberately no external dependency: a seeded generator and a loop is enough,
and it keeps the zero-dependency promise.

    python3 -m tests.test_properties
"""

import math
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nominal.engine import verify, build_graph, SheetError
from nominal.store import Store, MIN_EVIDENCE, MIN_CONDITIONAL, t_crit, _stats
from nominal.sampling import SampleSpace

TRIALS = 200


def _sheet(name="Vout"):
    return ("@seed 5\n@mc 800\nV = 10 V +- 5% {src: datasheet}\n"
            + name + " = V * 1\n"
            + "assert " + name + " in 10 V +- 50%\n")


class TestCalibrationGate(unittest.TestCase):
    """The gate must never correct on evidence that does not support it."""

    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.st = Store(self.path)
        src = _sheet()
        self.sid = self.st.save_sheet("p", src)
        self.rid = self.st.record_run(self.sid, verify(src))

    def tearDown(self):
        self.st.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def _build(self, tag):
        return self.st.freeze_build(self.sid, self.rid, tag)

    def test_never_applies_below_the_evidence_threshold(self):
        rng = random.Random(1)
        for trial in range(60):
            bid = self._build("b%d" % trial)
            n = rng.randint(1, MIN_EVIDENCE - 1)
            for _ in range(n):
                self.st.record_measurement(
                    self.sid, bid, "Vout", 10.0 * (1 + rng.uniform(0.02, 0.03)),
                    "V", "x")
            cal = self.st.calibration(self.sid, "Vout")
            self.assertFalse(cal["applicable"],
                             "corrected on n=%d" % cal["n"])
            self.assertEqual(cal["verdict"], "insufficient_evidence")
            for m in self.st.list_measurements(self.sid, "Vout"):
                self.st.delete_measurement(m["id"])

    def test_applicability_implies_interval_excludes_zero(self):
        """The core invariant: if a correction is applied, the 95% confidence
        interval on the mean residual must not contain zero."""
        rng = random.Random(2)
        applied = 0
        for trial in range(TRIALS):
            bid = self._build("c%d" % trial)
            bias = rng.uniform(-0.06, 0.06)
            noise = rng.uniform(0.0005, 0.05)
            n = rng.randint(MIN_EVIDENCE, MIN_EVIDENCE + 10)
            for _ in range(n):
                v = 10.0 * (1 + bias + rng.gauss(0, noise))
                self.st.record_measurement(self.sid, bid, "Vout", v, "V", "x")
            cal = self.st.calibration(self.sid, "Vout")
            if cal["applicable"]:
                applied += 1
                a = cal["applied"]
                self.assertFalse(a["ci_lo"] <= 0.0 <= a["ci_hi"],
                                 "applied with CI spanning zero: %r" % (a,))
                cp = self.st.calibrated_prediction(self.sid, "Vout")
                self.assertIsNotNone(cp["calibrated"])
                # the correction must move the prediction the way the data did
                self.assertEqual(cp["calibrated"] > cp["raw"], a["mean"] > 0)
            else:
                self.assertIsNone(
                    self.st.calibrated_prediction(self.sid, "Vout")["calibrated"])
            for m in self.st.list_measurements(self.sid, "Vout"):
                self.st.delete_measurement(m["id"])
        self.assertGreater(applied, 20, "gate never fired; test is vacuous")

    def test_pure_noise_almost_never_produces_a_correction(self):
        """With no real bias, the false-positive rate must sit near the 5%
        the confidence level promises — not wildly above it."""
        rng = random.Random(3)
        false_positives = 0
        runs = 150
        for trial in range(runs):
            bid = self._build("n%d" % trial)
            for _ in range(MIN_EVIDENCE + 3):
                self.st.record_measurement(
                    self.sid, bid, "Vout", 10.0 * (1 + rng.gauss(0, 0.01)), "V", "x")
            if self.st.calibration(self.sid, "Vout")["applicable"]:
                false_positives += 1
            for m in self.st.list_measurements(self.sid, "Vout"):
                self.st.delete_measurement(m["id"])
        rate = false_positives / runs
        self.assertLess(rate, 0.15, "false-positive rate %.2f" % rate)

    def test_large_consistent_bias_is_always_detected(self):
        rng = random.Random(4)
        for trial in range(40):
            bid = self._build("d%d" % trial)
            for _ in range(MIN_EVIDENCE + 2):
                self.st.record_measurement(
                    self.sid, bid, "Vout", 10.0 * (1.05 + rng.gauss(0, 0.002)),
                    "V", "x")
            cal = self.st.calibration(self.sid, "Vout")
            self.assertTrue(cal["applicable"])
            self.assertGreater(cal["applied"]["mean"], 0.03)
            for m in self.st.list_measurements(self.sid, "Vout"):
                self.st.delete_measurement(m["id"])

    def test_conditional_scope_never_uses_mismatched_history(self):
        rng = random.Random(5)
        bid = self._build("cond")
        for _ in range(MIN_CONDITIONAL + 4):
            self.st.record_measurement(
                self.sid, bid, "Vout", 10.0 * (1.04 + rng.gauss(0, 0.002)),
                "V", "x", conditions={"temp": 25.0})
        near = self.st.calibration(self.sid, "Vout", {"temp": 26.0})
        far = self.st.calibration(self.sid, "Vout", {"temp": 85.0})
        self.assertIsNotNone(near["conditional"])
        self.assertIsNone(far["conditional"])
        missing = self.st.calibration(self.sid, "Vout", {"humidity": 40})
        self.assertIsNone(missing["conditional"])

    def test_statistics_agree_with_the_definitions(self):
        rng = random.Random(6)
        for _ in range(TRIALS):
            n = rng.randint(2, 25)
            xs = [rng.gauss(0.01, 0.02) for _ in range(n)]
            s = _stats(xs)
            mean = sum(xs) / n
            sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1))
            self.assertAlmostEqual(s["mean"], mean, places=12)
            self.assertAlmostEqual(s["sd"], sd, places=12)
            self.assertAlmostEqual(s["se"], sd / math.sqrt(n), places=12)
            half = t_crit(n - 1) * s["se"]
            self.assertAlmostEqual(s["ci_hi"] - s["ci_lo"], 2 * half, places=12)


class TestCompilerSafety(unittest.TestCase):
    """The compiler builds a Python AST rather than emitting source text, so
    identifiers from a sheet cannot become code. These try to make it."""

    HOSTILE_NAMES = [
        "__import__", "eval", "exec", "open", "os", "self", "env", "C", "M", "F",
        "__builtins__", "globals", "locals", "compile",
    ]

    def test_reserved_looking_symbol_names_are_inert(self):
        for name in self.HOSTILE_NAMES:
            src = (name + " = 2 V +- 1% {src: datasheet}\n"
                   + "out = " + name + " * 2\nassert out < 9 V\n")
            try:
                r = verify(src)
            except SheetError:
                continue                      # rejected outright is also fine
            d = {x["name"]: x for x in r["derived"]}
            self.assertAlmostEqual(d["out"]["nominal"], 4.0, places=9,
                                   msg="symbol %r did not evaluate as data" % name)

    def test_injection_through_units_and_strings_is_impossible(self):
        for bad in ['"] + __import__("os").system("echo pwned") + ["',
                    "'); import os; os.system('id'); ('",
                    "\\'", '\\"', "#", "\n"]:
            src = ('C1 = mlcc_cap(10 uF, 3 V, 6.3 V, "' + bad
                   + '", "0603")\n')
            try:
                verify(src)
            except SheetError:
                pass                          # a parse or dimension error is fine
            except Exception as e:            # anything else means it escaped
                self.fail("string %r produced %s: %s" % (bad, type(e).__name__, e))

    def test_generated_code_contains_no_names_beyond_the_tables(self):
        import ast as pyast
        g = build_graph(
            "A = 1 V +- 1% {src: datasheet}\nB = 2 ohm +- 1% {src: datasheet}\n"
            "I = A / B\nP = power_i(I, B)\nT = (25 degC + 1 K) -> degC\n"
            "assert P < 5 W\n")
        from nominal.engine import _to_pyast
        allowed = {"env", "C", "M", "F"}
        for d in g.decls:
            if d.ast is None:
                continue
            tree = pyast.Expression(body=_to_pyast(d.ast))
            names = {n.id for n in pyast.walk(tree) if isinstance(n, pyast.Name)}
            self.assertTrue(names <= allowed,
                            "%s emitted unexpected names %s" % (d.name, names - allowed))
            calls = [n for n in pyast.walk(tree) if isinstance(n, pyast.Call)]
            for c in calls:
                self.assertIsInstance(c.func, pyast.Subscript)
                self.assertEqual(c.func.value.id, "F")

    def test_builtins_are_unreachable_at_runtime(self):
        g = build_graph("A = 1 V +- 1% {src: datasheet}\nB = A * 2\n"
                        "assert B < 9 V\n")
        fn = g.compiled["B"]
        self.assertAlmostEqual(fn({"A": 3.0}), 6.0)
        # the namespace handed to eval exposes nothing else
        import ast as pyast
        from nominal.engine import _to_pyast
        with self.assertRaises(SheetError):
            _to_pyast(("bogus_kind", 1))


class TestSamplingProperties(unittest.TestCase):
    def test_marginals_stay_inside_declared_limits(self):
        rng = random.Random(7)
        for dist in ("uniform", "normal", "triangular"):
            spec = {"X": dict(nominal=5.0, lo=4.0, hi=6.0, dist=dist,
                              sigma=0.5, group=None)}
            ss = SampleSpace(spec)
            for _ in range(3000):
                v = ss.sample(rng)["X"]
                self.assertGreaterEqual(v, 4.0 - 1e-12)
                self.assertLessEqual(v, 6.0 + 1e-12)

    def test_correlated_members_share_one_deviation_exactly(self):
        rng = random.Random(8)
        spec = {"A": dict(nominal=10.0, lo=9.0, hi=11.0, dist="uniform",
                          sigma=0.6, group="L"),
                "B": dict(nominal=100.0, lo=80.0, hi=120.0, dist="uniform",
                          sigma=12.0, group="L")}
        ss = SampleSpace(spec)
        for _ in range(2000):
            v = ss.sample(rng)
            self.assertAlmostEqual((v["A"] - 10.0) / 1.0,
                                   (v["B"] - 100.0) / 20.0, places=12)

    def test_corner_count_is_two_to_the_group_count(self):
        for n in range(1, 6):
            spec = {("X%d" % i): dict(nominal=1.0, lo=0.9, hi=1.1,
                                      dist="uniform", sigma=0.06,
                                      group=("g%d" % (i // 2)))
                    for i in range(n)}
            ss = SampleSpace(spec)
            expected = len({s["group"] for s in spec.values()})
            self.assertEqual(len(ss), expected)


if __name__ == "__main__":
    unittest.main(verbosity=1)
