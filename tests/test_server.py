"""
HTTP API tests.

The server was the one module with no coverage: every other layer had tests,
but the boundary an actual client talks to did not. These exercise the real
socket - a thread running the real handler against a real temporary database -
rather than calling handler methods directly, because the bugs that matter at
this layer (routing, JSON shape, status codes, input rejection) only exist
once a request has been serialised.

    python3 -m tests.test_server
"""

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nominal.server import serve
from nominal.version import ENGINE_VERSION

PORT = 47701
BASE = "http://127.0.0.1:%d" % PORT

SHEET = """@title  API test sheet
@rev    1
@mc     2000
@seed   11
Vin  = 12 V +- 5%  {src: datasheet}
R1   = 10 kohm +- 1% {src: datasheet, pmax: 100 mW}
R2   = 20 kohm +- 1% {src: datasheet}
Vout = divider(Vin, R1, R2)
P_R1 = power_v(Vin - Vout, R1)
Tamb = 0 degC .. 50 degC {src: spec}
assert Vout in 8 V +- 10%
derate P_R1 < 50% of R1.pmax as r1_power
"""


def get(path):
    try:
        with urllib.request.urlopen(BASE + path, timeout=10) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, {"error": body}


def get_text(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return r.status, r.read().decode()


def post(path, body):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = tempfile.mktemp(suffix=".db")
        cls.httpd = serve(port=PORT, db_path=cls.db)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        if hasattr(cls.httpd, "store") and cls.httpd.store:
            cls.httpd.store.close()
        if os.path.exists(cls.db):
            try:
                os.unlink(cls.db)
            except OSError:
                pass

    # ---------------------------------------------------------- static ---
    def test_index_is_served(self):
        with urllib.request.urlopen(BASE + "/", timeout=10) as r:
            body = r.read().decode()
        self.assertEqual(r.status, 200)
        self.assertIn("<title>NOMINAL", body)

    def test_path_traversal_rejected(self):
        try:
            urllib.request.urlopen(BASE + "/web/../../etc/passwd", timeout=10)
            served = True
        except urllib.error.HTTPError as e:
            served = e.code == 200
        self.assertFalse(served)

    def test_unknown_route_404(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(BASE + "/api/nope", timeout=10)
        self.assertEqual(cm.exception.code, 404)

    # -------------------------------------------------------- verify -----
    def test_verify_returns_full_result(self):
        code, r = post("/api/verify", {"source": SHEET})
        self.assertEqual(code, 200)
        self.assertTrue(r["ok"])
        res = r["results"]
        for key in ("verdict", "counts", "claims", "inputs", "derived",
                    "redteam", "provenance", "requirements", "derating",
                    "correlation", "wc_method"):
            self.assertIn(key, res)
        self.assertEqual(res["provenance"]["engine"], ENGINE_VERSION)

    def test_verify_reports_errors_with_position(self):
        code, r = post("/api/verify", {"source": "a = 1 V\nb = 1 W\nc = a + b\n"})
        self.assertEqual(code, 200)
        self.assertFalse(r["ok"])
        self.assertEqual(r["lineno"], 3)
        self.assertIsNotNone(r["col"])
        self.assertIn("^", r["caret"])

    def test_verify_is_reproducible_over_http(self):
        _, a = post("/api/verify", {"source": SHEET})
        _, b = post("/api/verify", {"source": SHEET})
        self.assertEqual(a["results"]["provenance"]["analysis_hash"],
                         b["results"]["provenance"]["analysis_hash"])

    def test_empty_source_does_not_crash(self):
        code, r = post("/api/verify", {"source": ""})
        self.assertEqual(code, 200)
        self.assertIn("ok", r)

    # ---------------------------------------------------- run / sheets ---
    def test_run_records_and_lists(self):
        code, r = post("/api/run", {"source": SHEET})
        self.assertEqual(code, 200)
        self.assertTrue(r["ok"])
        self.__class__.sheet_id = r["sheet_id"]
        self.__class__.run_id = r["run_id"]
        _, sheets = get("/api/sheets")
        self.assertTrue(any(s["id"] == r["sheet_id"] for s in sheets))
        _, runs = get("/api/runs?sheet_id=%d" % r["sheet_id"])
        self.assertTrue(any(x["id"] == r["run_id"] for x in runs))

    def test_report_exports(self):
        _, r = post("/api/run", {"source": SHEET})
        code, txt = get_text("/api/report/%d.txt" % r["run_id"])
        self.assertEqual(code, 200)
        self.assertIn("DESIGN VERIFICATION RECORD", txt)
        self.assertIn("ANALYSIS HASH", txt)
        code, js = get_text("/api/report/%d.json" % r["run_id"])
        self.assertEqual(json.loads(js)["verdict"], r["results"]["verdict"])

    # ------------------------------------------------- freeze / measure --
    def test_measurement_requires_a_build(self):
        _, r = post("/api/run", {"source": SHEET})
        code, out = post("/api/measure", {
            "sheet_id": r["sheet_id"], "symbol": "Vout", "value": "8.05 V"})
        self.assertEqual(code, 422)
        self.assertIn("must belong to a build", out["error"])

    def test_freeze_then_measure_pairs(self):
        _, r = post("/api/run", {"source": SHEET})
        code, f = post("/api/freeze", {"sheet_id": r["sheet_id"],
                                       "run_id": r["run_id"], "label": "B-pair"})
        self.assertEqual(code, 200)
        bid = f["build_id"]
        self.assertTrue(f["build"]["frozen"])
        code, m = post("/api/measure", {
            "sheet_id": r["sheet_id"], "build_id": bid, "symbol": "Vout",
            "value": "8.05 V", "uncertainty": "1 mV",
            "instrument": "DMM6500", "cal_state": "valid",
            "conditions": {"temp": 25.0}})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(m["paired"]["predicted_nominal"], 8.0, places=6)
        self.assertEqual(m["paired"]["within"], 1)

    def test_measurement_dimension_is_checked(self):
        _, r = post("/api/run", {"source": SHEET})
        _, f = post("/api/freeze", {"sheet_id": r["sheet_id"],
                                    "run_id": r["run_id"], "label": "B-dim"})
        code, out = post("/api/measure", {
            "sheet_id": r["sheet_id"], "build_id": f["build_id"],
            "symbol": "Vout", "value": "8.05 A"})
        self.assertEqual(code, 422)
        self.assertIn("dimension mismatch", out["error"])

    def test_measurement_of_unpredicted_symbol_rejected(self):
        _, r = post("/api/run", {"source": SHEET})
        _, f = post("/api/freeze", {"sheet_id": r["sheet_id"],
                                    "run_id": r["run_id"], "label": "B-sym"})
        code, out = post("/api/measure", {
            "sheet_id": r["sheet_id"], "build_id": f["build_id"],
            "symbol": "NotAThing", "value": "1 V"})
        self.assertEqual(code, 422)
        self.assertIn("no frozen prediction", out["error"])

    def test_malformed_measurement_rejected(self):
        _, r = post("/api/run", {"source": SHEET})
        _, f = post("/api/freeze", {"sheet_id": r["sheet_id"],
                                    "run_id": r["run_id"], "label": "B-bad"})
        for bad in ("banana", "", "12 flurbs"):
            code, out = post("/api/measure", {
                "sheet_id": r["sheet_id"], "build_id": f["build_id"],
                "symbol": "Vout", "value": bad})
            self.assertEqual(code, 422, bad)
            self.assertIn("error", out)

    def test_measurements_are_unit_formatted(self):
        _, r = post("/api/run", {"source": SHEET})
        _, f = post("/api/freeze", {"sheet_id": r["sheet_id"],
                                    "run_id": r["run_id"], "label": "B-fmt"})
        post("/api/measure", {"sheet_id": r["sheet_id"], "build_id": f["build_id"],
                              "symbol": "Vout", "value": "8.05 V"})
        _, rows = get("/api/measurements?sheet_id=%d&build_id=%d"
                      % (r["sheet_id"], f["build_id"]))
        self.assertTrue(rows)
        m = rows[0]
        self.assertIn("V", m["value_str"])
        self.assertIn("V", m["predicted_str"])
        self.assertTrue(m["residual_str"].endswith("%"))

    def test_calibration_endpoint_gates_on_evidence(self):
        _, r = post("/api/run", {"source": SHEET})
        _, f = post("/api/freeze", {"sheet_id": r["sheet_id"],
                                    "run_id": r["run_id"], "label": "B-cal"})
        bid = f["build_id"]
        for v in ("8.30 V", "8.31 V"):
            post("/api/measure", {"sheet_id": r["sheet_id"], "build_id": bid,
                                  "symbol": "Vout", "value": v})
        _, cal = get("/api/calibration?sheet_id=%d&symbol=Vout&build_id=%d"
                     % (r["sheet_id"], bid))
        self.assertEqual(cal["verdict"], "insufficient_evidence")
        for v in ("8.32 V", "8.30 V", "8.31 V", "8.30 V"):
            post("/api/measure", {"sheet_id": r["sheet_id"], "build_id": bid,
                                  "symbol": "Vout", "value": v})
        _, cal = get("/api/calibration?sheet_id=%d&symbol=Vout&build_id=%d"
                     % (r["sheet_id"], bid))
        self.assertEqual(cal["verdict"], "applicable")
        self.assertIsNotNone(cal["prediction"]["calibrated"])
        self.assertNotIn("history", cal)     # not shipped in the payload

    # ------------------------------------------------------------ misc --
    def test_trace_endpoint(self):
        code, t = post("/api/trace-src", {"source": SHEET, "symbol": "Vout"})
        self.assertEqual(code, 200)
        self.assertEqual(t["symbol"], "Vout")
        self.assertTrue(t["children"])
        self.assertIn("ascii", t)

    def test_trace_of_bad_source_reports_error(self):
        code, t = post("/api/trace-src", {"source": "a = 1 V + 1 W\n", "symbol": "a"})
        self.assertEqual(code, 200)
        self.assertIn("error", t)

    def test_functions_catalog(self):
        code, d = get("/api/functions")
        self.assertEqual(code, 200)
        self.assertEqual(d["engine"], ENGINE_VERSION)
        total = sum(len(v) for v in d["catalog"].values())
        self.assertGreater(total, 100)

    def test_examples_listed_and_fetchable(self):
        code, ex = get("/api/examples")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(ex), 6)
        _, one = get("/api/examples?name=" + ex[0]["file"])
        self.assertIn("@title", one["source"])

    def test_example_path_traversal_rejected(self):
        code, out = get("/api/examples?name=../../run.py")
        self.assertEqual(code, 404)
        self.assertIn("error", out)
        self.assertNotIn("def main", json.dumps(out))

    def test_sheet_save_update_delete(self):
        _, s = post("/api/sheets", {"name": "temp sheet", "source": SHEET})
        sid = s["id"]
        _, s2 = post("/api/sheets", {"name": "temp sheet",
                                     "source": SHEET + "\n# edit\n", "id": sid})
        self.assertEqual(s2["id"], sid)
        _, got = get("/api/sheets/%d" % sid)
        self.assertIn("# edit", got["source"])
        post("/api/sheets/delete", {"id": sid})
        try:
            urllib.request.urlopen(BASE + "/api/sheets/%d" % sid, timeout=10)
            found = True
        except urllib.error.HTTPError as e:
            found = e.code != 404
        self.assertFalse(found)


if __name__ == "__main__":
    unittest.main(verbosity=1)
