"""
Tests for the NOMINAL verification engine.

    python3 -m tests.test_engine

Organised by the property under test rather than by module, because what
matters is not that a function returns something but that the engine's
promises hold: dimensions are enforced, uncertainty propagates correctly
under correlation, worst case really is the worst case, a claim never
resolves PASS on an unstated assumption, and a correction is never applied
without evidence.
"""

import io
import math
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nominal import units as U
from nominal import funcs as F
from nominal.engine import (verify, build_graph, SheetError,
                            predictions_from_results)
from nominal.parser import (parse_expression, ParseError, node_col,
                            strip_cols)
from nominal.sampling import SampleSpace
from nominal.analysis import corner_extremes, EvalCtx, monotonicity
from nominal.store import Store, t_crit, is_interval_scale
from nominal.report import render_text
from nominal.trace import build_trace, render_tree


def run(src):
    return verify(src)


def claims(r):
    return {c["cid"]: c for c in r["claims"]}


def derived(r):
    return {d["name"]: d for d in r["derived"]}


def rt_codes(r):
    return {f["code"] for f in r["redteam"]["findings"]}


# ==========================================================================
# Units and dimensional analysis
# ==========================================================================

class TestUnits(unittest.TestCase):
    def test_si_conversion(self):
        self.assertAlmostEqual(U.to_si(10, "kohm")[0], 10000.0)
        self.assertAlmostEqual(U.to_si(4.7, "uF")[0], 4.7e-6)
        self.assertAlmostEqual(U.to_si(25, "degC")[0], 298.15)
        self.assertAlmostEqual(U.to_si(77, "degF")[0], 298.15, places=6)
        self.assertAlmostEqual(U.to_si(1, "mil")[0], 2.54e-5)

    def test_compound_units_round_trip(self):
        for text, value in (("K/W", 150.0), ("m/s^2", 9.81), ("V/us", 2.0),
                            ("ohm*m", 1.72e-8)):
            scale, dim, off = U.parse_unit(text)
            si = value * scale
            self.assertIn(text.replace("ohm", "Ω"),
                          U.eng_format(si, dim, text).replace("ohm", "Ω"))

    def test_no_prefix_traps(self):
        self.assertEqual(U.lookup("min")[0], 60.0)          # minutes, not milli-inch
        self.assertEqual(U.lookup("cd")[1], U.D_LUM)        # candela, not centi-day
        self.assertAlmostEqual(U.lookup("mA")[0], 1e-3)

    def test_dimension_algebra(self):
        self.assertEqual(U.dim_div(U.D_VOLTAGE, U.D_CURRENT), U.D_RESISTANCE)
        self.assertEqual(U.dim_mul(U.D_VOLTAGE, U.D_CURRENT), U.D_POWER)
        self.assertEqual(U.dim_pow(U.D_VOLTAGE, 2),
                         U.dim_mul(U.D_VOLTAGE, U.D_VOLTAGE))

    def test_eng_format(self):
        self.assertEqual(U.eng_format(4.7e-6, U.D_CAPACITANCE), "4.7 uF")
        self.assertEqual(U.eng_format(10000.0, U.D_RESISTANCE), "10 kΩ")
        self.assertEqual(U.eng_format(10000.0, U.D_RESISTANCE, "kohm"), "10 kΩ")
        self.assertIn("degC", U.eng_format(298.15, U.D_TEMP, "degC"))

    def test_unknown_unit(self):
        with self.assertRaises(U.UnknownUnit):
            U.lookup("flurbs")

    def test_interval_scale_detection(self):
        self.assertTrue(is_interval_scale("degC"))
        self.assertTrue(is_interval_scale("degF"))
        self.assertFalse(is_interval_scale("K"))
        self.assertFalse(is_interval_scale("V"))


class TestParser(unittest.TestCase):
    def test_symbol_shadows_unit_in_denominator(self):
        node = parse_expression("100 W / R", symbols={"R"})
        self.assertEqual(strip_cols(node[3]), ("sym", "R"))

    def test_nodes_carry_source_columns(self):
        n = parse_expression("junction_temp(P, Rth, Ta)",
                             symbols={"P", "Rth", "Ta"})
        self.assertEqual([node_col(a) for a in n[2]], [14, 17, 22])

    def test_columns_do_not_affect_structural_identity(self):
        a = parse_expression("1 V + 2 V")
        b = parse_expression("   1 V + 2 V")
        self.assertNotEqual(a, b)
        self.assertEqual(strip_cols(a), strip_cols(b))

    def test_unit_wins_immediately_after_a_number(self):
        node = parse_expression("5 V", symbols={"V"})
        self.assertEqual(node[0], "num")

    def test_negative_affine_literal(self):
        node = parse_expression("-20 degC")
        self.assertAlmostEqual(node[1], 253.15)

    def test_percent(self):
        self.assertAlmostEqual(parse_expression("5%")[1], 0.05)

    def test_metadata_access(self):
        node = parse_expression("R1.pmax", symbols={"R1"})
        self.assertEqual(node[0], "attr")


class TestDimensionalSafety(unittest.TestCase):
    def test_add_volts_watts_rejected(self):
        with self.assertRaises(SheetError) as cm:
            run("x = 1 V + 1 W\n")
        self.assertIn("dimension mismatch", str(cm.exception))

    def test_compare_across_dimensions_rejected(self):
        with self.assertRaises(SheetError):
            run("F = 4 N\nassert F < 4 kg\n")

    def test_function_argument_dimension_named(self):
        with self.assertRaises(SheetError) as cm:
            run("x = buck_ripple_i(12 V, 3.3 V, 10 uF, 500 kHz)\n")
        self.assertIn("argument 3", str(cm.exception))

    def test_optional_arguments_do_not_fault(self):
        r = run("Vi = 12 V {src: spec}\nVo = 3.3 V {src: spec}\n"
                "D = buck_duty(Vi, Vo)\nassert D < 90%\n")
        self.assertAlmostEqual(derived(r)["D"]["nominal"], 3.3 / 12.0)

    def test_convert_wrong_dimension_rejected(self):
        with self.assertRaises(SheetError):
            run("x = (5 V) -> A\n")

    def test_sqrt_halves_dimensions(self):
        r = run("x = sqrt(4 V^2) {src: spec}\nassert x < 3 V\n")
        self.assertAlmostEqual(derived(r).get("x", {}).get("nominal", 2.0), 2.0)

    def test_exponent_must_be_dimensionless(self):
        with self.assertRaises(SheetError):
            run("x = (2 V) ^ (2 s)\n")

    def test_unknown_function_suggests_nearest(self):
        with self.assertRaises(SheetError) as cm:
            run("x = dividor(1 V, 1 ohm, 1 ohm)\n")
        self.assertIn("divider", str(cm.exception))

    def test_zero_crossing_divisor_explained(self):
        with self.assertRaises(SheetError) as cm:
            run("I = -1 A .. 1 A\nV = 5 V {src: spec}\nR = V / I\n")
        self.assertIn("spans zero", str(cm.exception))


# ==========================================================================
# Provenance and boundedness
# ==========================================================================

class TestProvenance(unittest.TestCase):
    def test_classification(self):
        g = build_graph("A = 1 V +- 1%\nB = 2 V {src: datasheet}\n"
                        "C = 3 V\nD = A + B\n")
        self.assertEqual(g.kind["A"], "input")
        self.assertEqual(g.kind["B"], "constant")
        self.assertEqual(g.kind["C"], "constant")
        self.assertEqual(g.kind["D"], "derived")

    def test_boundedness(self):
        g = build_graph("A = 1 V +- 1%\nB = 2 V {src: datasheet}\n"
                        "C = 3 V {src: spec}\nD = 4 V\n"
                        "E = 5 V {src: assumption}\nF = A+B+C+D+E\n")
        self.assertTrue(g.bounded["A"])   # has a tolerance
        self.assertTrue(g.bounded["B"])   # datasheet guarantee
        self.assertTrue(g.bounded["C"])   # imposed requirement
        self.assertFalse(g.bounded["D"])  # bare number
        self.assertFalse(g.bounded["E"])  # explicit assumption, no bound
        self.assertEqual(g.unbounded_leaves(["F"]), ["D", "E"])

    def test_unknown_src_rejected(self):
        with self.assertRaises(SheetError):
            run("A = 1 V {src: vibes}\n")

    def test_leaves_and_closure(self):
        g = build_graph("A = 1 V +- 1%\nB = 2 ohm +- 1%\nC = A / B\nD = C * 2\n")
        self.assertEqual(g.leaves_of(["D"]), {"A", "B"})
        self.assertEqual(g.closure_of(["D"]), {"A", "B", "C", "D"})


# ==========================================================================
# Correlation
# ==========================================================================

class TestCorrelation(unittest.TestCase):
    def test_shared_deviation(self):
        spec = {"R1": dict(nominal=10.0, lo=9.9, hi=10.1, dist="uniform",
                           sigma=0.0577, group="reel"),
                "R2": dict(nominal=20.0, lo=19.8, hi=20.2, dist="uniform",
                           sigma=0.115, group="reel")}
        ss = SampleSpace(spec)
        self.assertEqual(len(ss), 1)
        import random
        v = ss.sample(random.Random(3))
        self.assertAlmostEqual((v["R1"] - 10.0) / 0.1,
                               (v["R2"] - 20.0) / 0.2, places=12)

    def test_matched_divider_ratio_is_exact(self):
        """The whole point: matched parts do not spread the ratio."""
        src = ("@seed 1\n@mc 4000\nVin = 12 V +- 0%%\n"
               "R1 = 10 kohm +- 1%%%s\nR2 = 20 kohm +- 1%%%s\n"
               "Vout = divider(Vin, R1, R2)\nassert Vout in 8 V +- 0.5%%\n")
        indep = run(src % ("", ""))
        matched = run(src % (" {lot: net1}", " {lot: net1}"))
        self.assertEqual(indep["verdict"], "FAIL")
        self.assertEqual(matched["verdict"], "PASS")
        self.assertGreater(derived(indep)["Vout"]["rss_sigma"],
                           1000 * derived(matched)["Vout"]["rss_sigma"])

    def test_correlated_sum_adds_not_rsses(self):
        """Two correlated inputs feeding a sum must add linearly."""
        src = ("@seed 1\n@mc 3000\nA = 10 V +- 10%%%s\nB = 10 V +- 10%%%s\n"
               "S = A + B\nassert S < 30 V\n")
        indep = derived(run(src % ("", "")))["S"]
        corr = derived(run(src % (" {lot: L}", " {lot: L}")))["S"]
        # independent: sigma = sqrt(2)*s ; correlated: sigma = 2*s
        self.assertAlmostEqual(corr["rss_sigma"] / indep["rss_sigma"],
                               math.sqrt(2), places=3)
        self.assertAlmostEqual(corr["wc_hi"], 22.0, places=6)
        self.assertAlmostEqual(indep["wc_hi"], 22.0, places=6)

    def test_corner_count_shrinks_with_grouping(self):
        r = run("@seed 1\n@mc 500\nA = 1 V +- 1% {lot: L}\nB = 1 V +- 1% {lot: L}\n"
                "C = 1 V +- 1% {lot: L}\nS = A+B+C\nassert S < 4 V\n")
        self.assertEqual(r["correlation"]["n_groups"], 1)
        self.assertIn("2 corners", r["wc_method"])


# ==========================================================================
# Tolerance propagation and worst case
# ==========================================================================

class TestPropagation(unittest.TestCase):
    def test_worst_case_exact_for_monotone(self):
        r = run("@seed 1\n@mc 500\nVin = 10 V +- 10%\nR = 1 kohm {src: spec}\n"
                "I = Vin / R\nassert I < 20 mA\n")
        d = derived(r)["I"]
        self.assertAlmostEqual(d["wc_lo"], 0.009)
        self.assertAlmostEqual(d["wc_hi"], 0.011)

    def test_interior_extremum_found(self):
        """Pure corner enumeration misses an interior optimum; refinement
        must find it, and the claim must not then claim to be proven."""
        r = run("@seed 1\n@mc 1000\nVin = 2 V .. 20 V\nVo = 5 V {src: spec}\n"
                "Pd = Vin * (Vin - Vo) / (10 ohm)\nassert Pd < 40 W\n")
        d = derived(r)["Pd"]
        self.assertAlmostEqual(d["wc_lo"], -0.625, places=4)   # at Vin = 2.5 V
        self.assertTrue(d["wc_interior"])
        self.assertEqual(claims(r)["A1"]["status"], "UNKNOWN")

    def test_monotonicity_ignores_floating_point_noise(self):
        g = build_graph("@seed 1\nI = 1 A .. 5 A\nRs = 10 mohm {src: spec}\n"
                        "G = 50 {src: spec}\n"
                        "Irep = (I * Rs) * G / (10 mohm * 50)\n"
                        "err = Irep - I\nassert err < 1 mA\n")
        ctx = EvalCtx(g)
        bad = monotonicity(ctx, g.space, g.compiled["err"], ["I"], scale=1e-3)
        self.assertEqual(bad, [])

    def test_rss_matches_analytic_for_a_product(self):
        r = run("@seed 1\n@mc 200\nA = 10 V +- 1%\nB = 2 A +- 2%\n"
                "P = A * B\nassert P < 25 W\n")
        d = derived(r)["P"]
        sa, sb = 0.1 / math.sqrt(3), 0.04 / math.sqrt(3)
        expect = math.sqrt((2 * sa) ** 2 + (10 * sb) ** 2)
        self.assertAlmostEqual(d["rss_sigma"], expect, places=6)

    def test_monte_carlo_is_reproducible(self):
        src = "@seed 7\n@mc 2000\nV = 5 V +- 5%\nx = V*2\nassert x < 11 V\n"
        a, b = run(src), run(src)
        self.assertEqual(a["provenance"]["analysis_hash"],
                         b["provenance"]["analysis_hash"])
        self.assertEqual(derived(a)["x"]["mc_sigma"], derived(b)["x"]["mc_sigma"])

    def test_monte_carlo_reports_the_full_shape(self):
        r = run("@seed 3\n@mc 3000\nV = 5 V +- 5%\nx = V*2\nassert x < 11 V\n")
        d = derived(r)["x"]
        for k in ("mc_mean", "mc_sigma", "mc_p01_str", "mc_p1_str",
                  "mc_p50_str", "mc_p99_str", "mc_min_str", "mc_max_str"):
            self.assertIn(k, d)
        self.assertIsNotNone(r["failure_probability"])

    def test_envelope_versus_tolerance(self):
        g = build_graph("T = 0 degC .. 50 degC\nV = 5 V +- 1%\nx = V*1\n")
        self.assertTrue(g.input_spec["T"]["envelope"])
        self.assertFalse(g.input_spec["V"]["envelope"])

    def test_relative_vs_absolute_tolerance(self):
        r = run("P = 20 +- 1\nV = 10 V +- 0.1\nG = 50 +- 2%\n"
                "x = P + 0\ny = V/(1 V)\nz = G + 0\nassert x < 30\n")
        i = {row["name"]: row for row in r["inputs"]}
        self.assertAlmostEqual(i["P"]["lo"], 19.0)     # dimensionless: absolute
        self.assertAlmostEqual(i["V"]["lo"], 9.0)      # dimensioned: relative
        self.assertAlmostEqual(i["G"]["lo"], 49.0)     # explicit percent

    def test_percent_tolerance_on_affine_rejected(self):
        with self.assertRaises(SheetError) as cm:
            run("T = 25 degC +- 5%\nx = T + 0 K\n")
        self.assertIn("offset unit", str(cm.exception))


# ==========================================================================
# Tri-state claim resolution
# ==========================================================================

class TestClaimResolution(unittest.TestCase):
    def test_pass_when_everything_is_stated(self):
        r = run("@seed 1\n@mc 1000\nRth = 40 K/W {src: datasheet}\n"
                "Ta = 25 degC .. 40 degC\nP = 1.2 W +- 10%\n"
                "Tj = Ta + Rth*P\nassert Tj < 125 degC\n")
        self.assertEqual(claims(r)["A1"]["status"], "PASS")

    def test_unknown_on_unstated_assumption(self):
        r = run("@seed 1\n@mc 1000\nRth = 40 K/W\nTa = 25 degC\n"
                "P = 1.2 W +- 10%\nTj = Ta + Rth*P\nassert Tj < 125 degC\n")
        c = claims(r)["A1"]
        self.assertEqual(c["status"], "UNKNOWN")
        self.assertEqual({u["code"] for u in c["unknown_reasons"]}, {"unbounded"})
        self.assertEqual(sorted(c["unknown_reasons"][0]["symbols"]), ["Rth", "Ta"])

    def test_fail_beats_unknown_because_a_counterexample_is_proof(self):
        r = run("@seed 1\n@mc 1000\nRth = 400 K/W\nTa = 25 degC\n"
                "P = 1.2 W +- 10%\nTj = Ta + Rth*P\nassert Tj < 125 degC\n")
        self.assertEqual(claims(r)["A1"]["status"], "FAIL")

    def test_requirement_side_is_not_an_assumption(self):
        """A bare limit on the right-hand side is a specification, not an
        unstated model input, and must not force UNKNOWN."""
        r = run("@seed 1\n@mc 500\nV = 5 V +- 1%\nx = V*2\nLim = 12 V\n"
                "assert x < Lim\n")
        self.assertEqual(claims(r)["A1"]["status"], "PASS")

    def test_unknown_on_model_validity(self):
        r = run("@seed 1\n@mc 500\nVin = 3.3 V +- 5% {src: datasheet}\n"
                "Vo = 5 V {src: spec}\nD = buck_duty(Vin, Vo)\nassert D > 0\n")
        c = claims(r)["A1"]
        self.assertEqual(c["status"], "UNKNOWN")
        self.assertIn("validity", {u["code"] for u in c["unknown_reasons"]})

    def test_window_and_range_claims(self):
        r = run("@seed 1\n@mc 500\nx = 5 V +- 1% {src: datasheet}\n"
                "y = x*1\nassert y in 4.9 V .. 5.1 V\nassert y in 5 V +- 2%\n")
        self.assertEqual(r["verdict"], "PASS")

    def test_derating_utilisation(self):
        r = run("@seed 1\n@mc 200\nI = 1 A +- 0% {src: spec}\n"
                "R = 1 ohm +- 0% {src: datasheet, pmax: 4 W}\n"
                "P = power_i(I, R)\nderate P < 50% of R.pmax as p\n")
        c = claims(r)["D1"]
        self.assertAlmostEqual(c["utilization"], 0.5, places=6)
        self.assertEqual(c["status"], "PASS")
        self.assertEqual(len(r["derating"]), 1)

    def test_per_claim_contributor_attribution(self):
        r = run("@seed 1\n@mc 2000\nA = 10 V +- 10% {src: datasheet}\n"
                "B = 10 V +- 0.1% {src: datasheet}\nS = A + B\nassert S < 30 V\n")
        c = claims(r)["A1"]
        self.assertEqual(c["contributors"][0]["label"], "A")
        self.assertGreater(c["contributors"][0]["share"], 0.98)

    def test_actions_are_offered_for_unresolved_claims(self):
        r = run("@seed 1\n@mc 500\nRth = 40 K/W\nTa = 25 degC\n"
                "P = 1 W +- 10%\nTj = Ta + Rth*P\nassert Tj < 125 degC\n")
        texts = " ".join(a["text"] for a in claims(r)["A1"]["actions"])
        self.assertIn("src: datasheet", texts)


# ==========================================================================
# Red team
# ==========================================================================

class TestRedTeam(unittest.TestCase):
    def test_nominal_pass_worst_case_fail(self):
        r = run("@seed 1\n@mc 1000\nV = 10 V +- 20% {src: datasheet}\n"
                "x = V*1\nassert x < 11 V\n")
        self.assertIn("RT01", rt_codes(r))

    def test_unbounded_value_flagged(self):
        r = run("@seed 1\n@mc 500\nA = 5 V\nB = 1 V +- 1% {src: datasheet}\n"
                "x = A+B\nassert x < 10 V\n")
        self.assertIn("RT03", rt_codes(r))

    def test_unchecked_rating_flagged(self):
        r = run("@seed 1\n@mc 500\nR = 1 ohm +- 1% {src: datasheet, pmax: 1 W}\n"
                "x = R*1\nassert x > 0.5 ohm\n")
        self.assertIn("RT04", rt_codes(r))

    def test_checked_rating_not_flagged(self):
        r = run("@seed 1\n@mc 500\nI = 1 A +- 1% {src: spec}\n"
                "R = 1 ohm +- 1% {src: datasheet, pmax: 4 W}\n"
                "P = power_i(I,R)\nderate P < 50% of R.pmax as p\n")
        self.assertNotIn("RT04", rt_codes(r))

    def test_thermal_without_temperature(self):
        r = run("@seed 1\n@mc 500\nV = 5 V +- 1% {src: datasheet}\n"
                "R = 10 ohm +- 1% {src: datasheet}\nP = power_v(V,R)\n"
                "assert P < 5 W\n")
        self.assertIn("RT10", rt_codes(r))

    def test_contradictory_requirements(self):
        r = run("@seed 1\n@mc 500\nV = 5 V +- 1% {src: datasheet}\nx = V*1\n"
                "assert x > 8 V\nassert x < 3 V\n")
        self.assertIn("RT12", rt_codes(r))

    def test_catastrophic_cancellation(self):
        r = run("@seed 1\n@mc 500\nA = 1000 V +- 1% {src: datasheet}\n"
                "B = 1000 V +- 1% {src: datasheet}\nd = A - B\nassert d < 100 V\n")
        self.assertIn("RT14", rt_codes(r))

    def test_validity_violation_surfaced(self):
        r = run("@seed 1\n@mc 500\nVin = 3.3 V +- 5% {src: datasheet}\n"
                "Vo = 5 V {src: spec}\nD = buck_duty(Vin, Vo)\nassert D > 0\n")
        self.assertIn("RT15", rt_codes(r))

    def test_no_claims_flagged(self):
        r = run("V = 1 V +- 1% {src: datasheet}\nx = V*2\n")
        self.assertIn("RT16", rt_codes(r))

    def test_suspicious_independence(self):
        r = run("@seed 1\n@mc 500\nR1 = 10 kohm +- 1% {src: datasheet}\n"
                "R2 = 20 kohm +- 1% {src: datasheet}\nS = R1+R2\n"
                "assert S < 40 kohm\n")
        self.assertIn("RT09", rt_codes(r))

    def test_envelope_spread_is_not_a_warning(self):
        """A wide range because the design must work across a load envelope
        is not the same as being swamped by tolerance."""
        r = run("@seed 1\n@mc 500\nI = 0.1 A .. 5 A\nR = 1 ohm +- 1% "
                "{src: datasheet, pmax: 30 W}\nP = power_i(I,R)\n"
                "derate P < 50% of R.pmax as p\nT = 25 degC .. 40 degC\n")
        self.assertNotIn("RT13", rt_codes(r))

    def test_every_check_survives_a_hostile_sheet(self):
        r = run("@seed 1\n@mc 300\nA = 0 V +- 0%\nB = 1 V\nC = A + B\n"
                "assert C < 2 V\n")
        self.assertIsInstance(r["redteam"]["findings"], list)
        self.assertNotIn("RT00", rt_codes(r))


# ==========================================================================
# Trace
# ==========================================================================

class TestTrace(unittest.TestCase):
    def test_tree_structure_and_shares(self):
        g = build_graph("@seed 1\nA = 10 V +- 10% {src: datasheet}\n"
                        "B = 10 V +- 0.1% {src: datasheet}\nS = A + B\n"
                        "T = S * 2\nassert T < 100 V\n")
        t = build_trace(g, "T")
        self.assertEqual(t["symbol"], "T")
        self.assertAlmostEqual(t["share"], 1.0, places=6)
        s = t["children"][0]
        self.assertEqual(s["symbol"], "S")
        a = next(c for c in s["children"] if c["symbol"] == "A")
        self.assertGreater(a["share"], 0.98)

    def test_unbounded_marked_in_trace(self):
        g = build_graph("A = 5 V\nB = 1 V +- 1% {src: datasheet}\nx = A+B\n"
                        "assert x < 10 V\n")
        t = build_trace(g, "x")
        node = next(c for c in t["children"] if c["symbol"] == "A")
        self.assertFalse(node["bounded"])
        self.assertEqual(t["assumption_count"], 1)

    def test_dependents_listed(self):
        g = build_graph("A = 1 V +- 1% {src: datasheet}\nB = A*2\nC = B*3\n"
                        "assert C < 10 V\n")
        t = build_trace(g, "B")
        self.assertIn("C", [d["symbol"] for d in t["dependents"]])

    def test_render_is_stable(self):
        g = build_graph("A = 1 V +- 1% {src: datasheet}\nB = A*2\n"
                        "assert B < 10 V\n")
        lines = render_tree(build_trace(g, "B"))
        self.assertTrue(lines[0].startswith("B"))
        self.assertIn("└──", lines[1])


# ==========================================================================
# Known-value physics
# ==========================================================================

class TestPhysics(unittest.TestCase):
    def test_johnson_noise(self):
        self.assertAlmostEqual(
            F.NUMFUNCS["thermal_noise_density"](1000.0, 300.0) * 1e9, 4.07, places=1)

    def test_thermal_noise_floor(self):
        self.assertAlmostEqual(F.NUMFUNCS["noise_floor_dbm"](1.0, 290.0),
                               -173.98, places=1)

    def test_fspl(self):
        self.assertAlmostEqual(F.NUMFUNCS["fspl_db"](1000.0, 2.4e9), 100.05,
                               places=1)

    def test_e_series_uses_published_tables(self):
        self.assertAlmostEqual(F.NUMFUNCS["e96"](12345.0), 12400.0)
        self.assertAlmostEqual(F.NUMFUNCS["e24"](4.99e3), 5.1e3)
        self.assertAlmostEqual(F.NUMFUNCS["e12_down"](99.0), 82.0)
        self.assertIn(8.2, F.E24)      # the standard's irregular values,
        self.assertIn(9.09, F.E96)     # which 10^(k/n) does not reproduce

    def test_microstrip(self):
        z = F.NUMFUNCS["microstrip_z0"](0.3e-3, 0.165e-3, 4.3)
        self.assertTrue(48 < z < 56, z)

    def test_adc(self):
        self.assertAlmostEqual(F.NUMFUNCS["adc_lsb"](3.3, 12) * 1e6, 805.66,
                               places=1)
        self.assertAlmostEqual(F.NUMFUNCS["adc_snr_ideal"](16), 98.08, places=2)

    def test_rc_rise(self):
        self.assertAlmostEqual(F.NUMFUNCS["rc_rise_1090"](1000.0, 1e-6),
                               2.1972e-3, places=6)

    def test_mlcc_class1_flat_class2_derates(self):
        self.assertEqual(F.NUMFUNCS["mlcc_retention"](5.0, 6.3, "C0G", "0603"), 1.0)
        r = F.NUMFUNCS["mlcc_retention"](5.0, 6.3, "X5R", "0603")
        self.assertTrue(0.2 < r < 0.6, r)

    def test_battery_life(self):
        self.assertAlmostEqual(
            F.NUMFUNCS["battery_life"](2.0 * 3600, 0.05) / 3600, 40.0)

    def test_i2c_pullup_window(self):
        self.assertAlmostEqual(F.NUMFUNCS["i2c_rp_min"](3.3, 0.4, 3e-3),
                               966.67, places=1)

    def test_validity_predicates_fire(self):
        self.assertIsNotNone(F.validity_of("buck_duty")(3.3, 12.0))
        self.assertIsNone(F.validity_of("buck_duty")(12.0, 3.3))
        self.assertIsNotNone(F.validity_of("mlcc_cap")(1e-5, 20.0, 6.3, "X5R", "0603"))


# ==========================================================================
# Evidence store and the reality loop
# ==========================================================================

class TestStore(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        self.st = Store(self.path)
        self.src = ("@seed 3\n@mc 2000\nVin = 12 V +- 5% {src: datasheet}\n"
                    "R1 = 10 kohm +- 1% {src: datasheet}\n"
                    "R2 = 20 kohm +- 1% {src: datasheet}\n"
                    "Vout = divider(Vin, R1, R2)\nassert Vout in 8 V +- 10%\n")
        self.res = verify(self.src)
        self.sid = self.st.save_sheet("t", self.src)
        self.rid = self.st.record_run(self.sid, self.res)

    def tearDown(self):
        self.st.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def test_t_critical_table(self):
        self.assertAlmostEqual(t_crit(4), 2.776)
        self.assertAlmostEqual(t_crit(1000), 1.960)

    def test_freeze_captures_the_model(self):
        bid = self.st.freeze_build(self.sid, self.rid, "B1")
        b = self.st.get_build(bid)
        self.assertTrue(b["frozen"])
        self.assertEqual(b["model_hash"], self.res["provenance"]["model_hash"])
        self.assertIn("Vout", self.st.build_predictions(bid))

    def test_measurement_pairs_with_the_frozen_prediction(self):
        bid = self.st.freeze_build(self.sid, self.rid, "B1")
        self.st.record_measurement(self.sid, bid, "Vout", 8.05, "V", "8.05 V",
                                   conditions={"temp": 26.0})
        m = self.st.list_measurements(self.sid, "Vout")[0]
        self.assertAlmostEqual(m["predicted_nominal"], 8.0)
        self.assertAlmostEqual(m["residual"], 0.00625)
        self.assertEqual(m["within"], 1)

    def test_editing_the_sheet_does_not_rewrite_history(self):
        """The residual must stay anchored to what the model said when the
        hardware was built."""
        bid = self.st.freeze_build(self.sid, self.rid, "B1")
        self.st.record_measurement(self.sid, bid, "Vout", 8.05, "V", "8.05 V")
        before = self.st.list_measurements(self.sid, "Vout")[0]["residual"]
        newer = self.src.replace("R2 = 20 kohm", "R2 = 30 kohm")
        self.st.record_run(self.sid, verify(newer))
        after = self.st.list_measurements(self.sid, "Vout")[0]["residual"]
        self.assertEqual(before, after)

    def test_correction_refused_without_enough_evidence(self):
        bid = self.st.freeze_build(self.sid, self.rid, "B1")
        for v in (8.05, 8.06):
            self.st.record_measurement(self.sid, bid, "Vout", v, "V", str(v))
        cal = self.st.calibration(self.sid, "Vout")
        self.assertEqual(cal["verdict"], "insufficient_evidence")
        self.assertFalse(cal["applicable"])

    def test_correction_refused_when_bias_is_not_significant(self):
        bid = self.st.freeze_build(self.sid, self.rid, "B1")
        for v in (8.04, 7.96, 8.05, 7.95, 8.02, 7.98, 8.03, 7.97):
            self.st.record_measurement(self.sid, bid, "Vout", v, "V", str(v))
        cal = self.st.calibration(self.sid, "Vout")
        self.assertEqual(cal["verdict"], "not_significant")
        self.assertIsNone(
            self.st.calibrated_prediction(self.sid, "Vout")["calibrated"])

    def test_correction_applied_with_evidence(self):
        bid = self.st.freeze_build(self.sid, self.rid, "B1")
        for v in (8.10, 8.12, 8.09, 8.11, 8.10, 8.11):
            self.st.record_measurement(self.sid, bid, "Vout", v, "V", str(v),
                                       conditions={"temp": 25.0})
        cal = self.st.calibration(self.sid, "Vout")
        self.assertEqual(cal["verdict"], "applicable")
        cp = self.st.calibrated_prediction(self.sid, "Vout")
        self.assertAlmostEqual(cp["calibrated"], 8.105, places=2)
        self.assertLess(cp["ci"][0], cp["bias"])
        self.assertLess(cp["bias"], cp["ci"][1])
        self.assertGreater(cp["ci"][0], 0.0)   # interval excludes zero

    def test_conditional_scope_requires_matching_conditions(self):
        bid = self.st.freeze_build(self.sid, self.rid, "B1")
        for v in (8.10, 8.12, 8.09, 8.11, 8.10):
            self.st.record_measurement(self.sid, bid, "Vout", v, "V", str(v),
                                       conditions={"temp": 25.0})
        near = self.st.calibration(self.sid, "Vout", {"temp": 26.0})
        far = self.st.calibration(self.sid, "Vout", {"temp": 85.0})
        self.assertIsNotNone(near["conditional"])
        self.assertIsNone(far["conditional"])

    def test_interval_scale_residuals_stay_absolute(self):
        src = ("@seed 1\n@mc 500\nRth = 40 K/W {src: datasheet}\n"
               "Ta = 25 degC {src: spec}\nP = 1 W +- 5% {src: datasheet}\n"
               "Tj = (Ta + Rth*P) -> degC\nassert Tj < 125 degC\n")
        res = verify(src)
        sid = self.st.save_sheet("thermal", src)
        rid = self.st.record_run(sid, res)
        bid = self.st.freeze_build(sid, rid, "B1")
        for v in (341.0, 341.5, 341.2, 341.8, 341.4, 341.3):
            self.st.record_measurement(sid, bid, "Tj", v, "degC", "%.1f degC" % (v - 273.15))
        m = self.st.list_measurements(sid, "Tj")[0]
        self.assertIsNone(m["residual"])            # percentage is meaningless
        self.assertIsNotNone(m["residual_abs"])     # kelvin is not
        cal = self.st.calibration(sid, "Tj")
        self.assertEqual(cal["mode"], "absolute")
        self.assertIn("K", cal["reason"])

    def test_interval_coverage_is_reported(self):
        bid = self.st.freeze_build(self.sid, self.rid, "B1")
        for v in (8.05, 8.06, 99.0):
            self.st.record_measurement(self.sid, bid, "Vout", v, "V", str(v))
        cov = self.st.calibration(self.sid, "Vout")["coverage"]
        self.assertEqual(cov["n"], 3)
        self.assertEqual(cov["inside"], 2)


# ==========================================================================
# Reproducibility, record and predictions
# ==========================================================================

class TestRecord(unittest.TestCase):
    def test_hash_stability_and_sensitivity(self):
        s1 = "@seed 7\n@mc 500\nV = 5 V +- 5%\nx = V*1\nassert x < 6 V\n"
        s2 = s1.replace("5%", "4%")
        self.assertEqual(run(s1)["provenance"]["analysis_hash"],
                         run(s1)["provenance"]["analysis_hash"])
        self.assertNotEqual(run(s1)["provenance"]["model_hash"],
                            run(s2)["provenance"]["model_hash"])

    def test_provenance_carries_the_configuration(self):
        p = run("@seed 9\n@mc 700\nV = 1 V +- 1%\nx=V*1\nassert x<2 V\n")["provenance"]
        self.assertEqual(p["config"]["seed"], 9)
        self.assertEqual(p["config"]["mc_runs"], 700)
        self.assertIn("solver", p)
        self.assertIn("generated", p)

    def test_report_sections(self):
        txt = render_text(run("@title T\n@rev 2\n@seed 5\n@mc 800\n"
                              "V = 5 V +- 5% {src: datasheet}\nx = V*2\n"
                              "assert x < 11 V\n"))
        for token in ("DESIGN VERIFICATION RECORD", "REQUIREMENTS", "UNRESOLVED",
                      "RED TEAM", "PROVENANCE", "MODEL HASH", "ANALYSIS HASH"):
            self.assertIn(token, txt)

    def test_predictions_carry_the_interval(self):
        preds = predictions_from_results(
            run("@seed 1\n@mc 300\nV = 5 V +- 5% {src: datasheet}\nx = V*2\n"
                "assert x < 11 V\n"))
        p = preds[0]
        self.assertEqual(p["symbol"], "x")
        self.assertAlmostEqual(p["nominal"], 10.0)
        self.assertAlmostEqual(p["wc_lo"], 9.5)
        self.assertAlmostEqual(p["wc_hi"], 10.5)


class TestExamples(unittest.TestCase):
    """Every shipped example must parse, verify and be internally consistent."""

    def test_all_examples(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        d = os.path.join(here, "nominal", "examples")
        files = sorted(f for f in os.listdir(d) if f.endswith(".nom"))
        self.assertGreaterEqual(len(files), 6)
        for fn in files:
            with self.subTest(example=fn):
                with open(os.path.join(d, fn)) as fh:
                    r = verify(fh.read())
                self.assertIn(r["verdict"], ("PASS", "FAIL", "UNKNOWN"))
                self.assertEqual(
                    r["counts"]["total"],
                    r["counts"]["pass"] + r["counts"]["fail"] + r["counts"]["unknown"])
                for c in r["claims"]:
                    if c["status"] == "PASS":
                        self.assertEqual(c["unknown_reasons"], [], c["cid"])
                    if c["status"] == "UNKNOWN":
                        self.assertNotEqual(c["unknown_reasons"], [], c["cid"])
                txt = render_text(r)
                self.assertIn("PROVENANCE", txt)


class TestBOMImporter(unittest.TestCase):
    def test_import_kicad_csv(self):
        from nominal.bom import import_bom_csv
        csv_data = """Reference,Value,Footprint,Rating,Tolerance,MPN
R1,10k,Resistor_SMD:R_0603_1608Metric,100mW,1%,RC0603FR-0710KL
R2,4k7,Resistor_SMD:R_0603_1608Metric,100mW,1%,RC0603FR-074K7L
C1,100n,Capacitor_SMD:C_0402_1005Metric,16V,10%,CC0402KRX7R7BB104
C2,4.7uF,Capacitor_SMD:C_0805_2012Metric,25V,10%,CL21B475KAQNNNE
L1,10uH,Inductor_SMD:L_0805_2012Metric,1.5A,20%,LQH2MCN100K02L
"""
        nom_text = import_bom_csv(csv_data, title="Buck Regulator")
        self.assertIn("R1       = 10 kohm +- 1%", nom_text)
        self.assertIn("R2       = 4.7 kohm +- 1%", nom_text)
        self.assertIn("C1       = 100 nF +- 10%", nom_text)
        self.assertIn("C2       = 4.7 uF +- 10%", nom_text)
        self.assertIn("L1       = 10 uH +- 20%", nom_text)
        self.assertIn('pmax: 100 mW', nom_text)
        self.assertIn('vmax: 16 V', nom_text)
        self.assertIn('imax: 1.5 A', nom_text)

        # The generated sheet must parse and verify cleanly
        res = verify(nom_text + "assert R1 > 9 kohm\n")
        self.assertEqual(res["verdict"], "PASS")


class TestContracts(unittest.TestCase):
    def setUp(self):
        self.power_sheet = (
            "@title Power Subsystem\n"
            "@mc 1000\n"
            "@seed 1\n"
            "Vin = 12 V +- 1% {src: datasheet}\n"
            "R1 = 10 kohm +- 0.5% {src: datasheet}\n"
            "R2 = 3.793 kohm +- 0.5% {src: datasheet}\n"
            "Vout = divider(Vin, R1, R2)\n"
            "export Vout as worst_case : \"regulated 3.3V rail\"\n"
        )
        self.power_rss_sheet = (
            "@title Power Subsystem RSS\n"
            "@mc 1000\n"
            "@seed 1\n"
            "Vin = 12 V +- 1% {src: datasheet}\n"
            "R1 = 10 kohm +- 0.5% {src: datasheet}\n"
            "R2 = 3.793 kohm +- 0.5% {src: datasheet}\n"
            "Vout = divider(Vin, R1, R2)\n"
            "export Vout as rss_3sigma : \"regulated 3.3V rail\"\n"
        )

    def test_export_record_is_emitted(self):
        res = verify(self.power_sheet)
        self.assertIn("exports", res)
        self.assertIn("Vout", res["exports"])
        exp = res["exports"]["Vout"]
        self.assertEqual(exp["bound_kind"], "worst_case")
        self.assertEqual(exp["status"], "PASS")
        self.assertAlmostEqual(exp["nominal"], 3.3, places=2)

    def test_contract_import_matching_strength_passes(self):
        downstream_src = (
            "@title Downstream FPGA\n"
            "import Vout as Rail_3V3 from \"power.nom\" require worst_case\n"
            "assert Rail_3V3 in 3.3 V +- 5% : \"FPGA core VDD window\"\n"
        )
        loader = {"power.nom": self.power_sheet}
        res = verify(downstream_src, loader=loader)
        self.assertEqual(res["verdict"], "PASS")
        self.assertEqual(res["counts"]["pass"], 1)

    def test_contract_strength_mismatch_resolves_unknown(self):
        # Upstream guarantees only rss_3sigma, downstream requires worst_case
        downstream_src = (
            "@title Downstream FPGA\n"
            "import Vout as Rail_3V3 from \"power.nom\" require worst_case\n"
            "assert Rail_3V3 in 3.3 V +- 5% : \"FPGA core VDD window\"\n"
        )
        loader = {"power.nom": self.power_rss_sheet}
        res = verify(downstream_src, loader=loader)
        self.assertEqual(res["verdict"], "UNKNOWN")
        claim = res["claims"][0]
        self.assertEqual(claim["status"], "UNKNOWN")
        codes = [u["code"] for u in claim["unknown_reasons"]]
        self.assertIn("contract_mismatch", codes)

    def test_contract_hash_chaining(self):
        downstream_src = (
            "@title Downstream FPGA\n"
            "import Vout as Rail_3V3 from \"power.nom\"\n"
            "assert Rail_3V3 in 3.3 V +- 5%\n"
        )
        loader1 = {"power.nom": self.power_sheet}
        res1 = verify(downstream_src, loader=loader1)
        hash1 = res1["provenance"]["analysis_hash"]

        # Alter upstream sheet -> downstream analysis_hash MUST change
        power_sheet_mod = self.power_sheet.replace("12 V +- 1%", "12 V +- 2%")
        loader2 = {"power.nom": power_sheet_mod}
        res2 = verify(downstream_src, loader=loader2)
        hash2 = res2["provenance"]["analysis_hash"]

        self.assertNotEqual(hash1, hash2, "downstream hash did not change when upstream moved!")


class TestExcelImporter(unittest.TestCase):
    def _create_mock_xlsx(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            # sharedStrings.xml
            sst = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="8" uniqueCount="8">
    <si><t>Vin</t></si>
    <si><t>R1</t></si>
    <si><t>R2</t></si>
    <si><t>Vout</t></si>
    <si><t>V</t></si>
    <si><t>kohm</t></si>
    <si><t>1%</t></si>
</sst>"""
            zf.writestr("xl/sharedStrings.xml", sst)

            # sheet1.xml
            sheet = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
    <sheetData>
        <row r="1">
            <c r="A1" t="s"><v>0</v></c>
            <c r="B1"><v>12</v></c>
            <c r="C1" t="s"><v>4</v></c>
            <c r="D1" t="s"><v>6</v></c>
        </row>
        <row r="2">
            <c r="A2" t="s"><v>1</v></c>
            <c r="B2"><v>10</v></c>
            <c r="C2" t="s"><v>5</v></c>
            <c r="D2" t="s"><v>6</v></c>
        </row>
        <row r="3">
            <c r="A3" t="s"><v>2</v></c>
            <c r="B3"><v>20</v></c>
            <c r="C3" t="s"><v>5</v></c>
            <c r="D3" t="s"><v>6</v></c>
        </row>
        <row r="4">
            <c r="A4" t="s"><v>3</v></c>
            <c r="B4"><f>B1*B3/(B2+B3)</f><v>8.0</v></c>
            <c r="C4" t="s"><v>4</v></c>
        </row>
    </sheetData>
</worksheet>"""
            zf.writestr("xl/worksheets/sheet1.xml", sheet)
        buf.seek(0)
        return buf.read()

    def test_excel_formula_translation(self):
        from nominal.excel import convert_excel_to_nom
        xlsx_bytes = self._create_mock_xlsx()
        nom_text = convert_excel_to_nom(xlsx_bytes, title="Divider Calculation")

        self.assertIn("Vin        = 12 V +- 1%", nom_text)
        self.assertIn("R1         = 10 kohm +- 1%", nom_text)
        self.assertIn("R2         = 20 kohm +- 1%", nom_text)
        self.assertIn("Vout       = Vin*R2/(R1+R2)", nom_text)

        # Must verify cleanly
        res = verify(nom_text + "assert Vout in 8 V +- 5%\n")
        self.assertEqual(res["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main(verbosity=1)



