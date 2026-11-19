"""Screenshot import (Issue #2 P1): candidates only, mandatory confirmation, unsupported lines blocked."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from orion.ocr import engine
from orion.ocr.parse import OcrLine, extract
from tests.test_api import REQ

FIX = Path(__file__).parent / "fixtures"


def line(text, y, x=0, score=0.99):
    return OcrLine(text, (x, y, x + 100, y + 30), score)


class ParserTests(unittest.TestCase):
    """Deterministic: parser fed with OCR output as RapidOCR returned it for the fixtures."""

    def test_merged_cells_are_split(self):
        c = extract([line("大2.50.90", 0), line("0/0.50.84小3", 50), line("0.91半/一", 100)])
        got = [(x.kind, x.value, x.supported) for x in c]
        self.assertEqual(got, [
            ("total", "over 2.5", False), ("odds", "0.90", True),
            ("handicap", "0.25", False), ("odds", "0.84", True), ("total", "under 3", False),
            ("odds", "0.91", True), ("handicap", "0.75", False),
        ])

    def test_quarter_and_whole_lines_never_supported(self):
        for text, val in [("平/半", "0.25"), ("半/一", "0.75"), ("0/0.5", "0.25"), ("0.5/1", "0.75"),
                          ("平手", "0"), ("一球", "1"), ("-0.25", "-0.25"), ("+1", "+1"), ("一/球半", "1.25")]:
            with self.subTest(text=text):
                (c,) = [x for x in extract([line(text, 0)]) if x.kind == "handicap"]
                self.assertEqual(c.value, val)
                self.assertFalse(c.supported)
                self.assertIn("not supported", c.reason)

    def test_half_ball_lines_supported_with_sign(self):
        cases = [("受半球", "+0.5", True), ("半球", "0.5", False), ("-0.5", "-0.5", True), ("+1.5", "+1.5", True),
                 ("球半", "1.5", False), ("受两球半", "+2.5", True)]
        for text, val, sign_known in cases:
            with self.subTest(text=text):
                (c,) = [x for x in extract([line(text, 0)]) if x.kind == "handicap"]
                self.assertEqual((c.value, c.supported, c.sign_known), (val, True, sign_known))

    def test_odds_format_guess_and_jc_labels(self):
        c = extract([line("胜1.80", 0), line("平3.40", 0, 120), line("负4.10", 0, 240), line("0.95", 50)])
        self.assertEqual([(x.value, x.label, x.format_guess) for x in c], [
            ("1.80", "home win", None), ("3.40", "draw", "decimal"), ("4.10", "away win", "decimal"),
            ("0.95", None, "hk")])

    def test_rows_give_context(self):
        c = extract([line("主队甲Vs客队乙", 10, 0), line("受半球0.95", 12, 400)])
        self.assertTrue(all("主队甲" in x.context for x in c))


@unittest.skipUnless(engine.available() and (FIX / "crown_synthetic.png").exists(), "RapidOCR not installed")
class EngineOnSyntheticScreenshots(unittest.TestCase):
    """Real OCR run on SYNTHETIC screenshots (tests/fixtures; test odds only)."""

    def test_crown_fixture(self):
        c = extract(engine.recognise((FIX / "crown_synthetic.png").read_bytes()))
        odds = [x.value for x in c if x.kind == "odds"]
        self.assertEqual(odds, ["0.95", "0.88", "0.90", "1.02", "0.84", "0.97", "0.91", "0.99"])
        hc = {(x.value, x.supported) for x in c if x.kind == "handicap"}
        self.assertEqual(hc, {("+0.5", True), ("0.25", False), ("-0.5", True), ("+1.5", True), ("0.75", False)})

    def test_jc_fixture(self):
        c = extract(engine.recognise((FIX / "jc_synthetic.png").read_bytes()))
        self.assertEqual([(x.value, x.label) for x in c], [
            ("1.80", "home win"), ("3.40", "draw"), ("4.10", "away win"),
            ("3.35", "home win"), ("3.20", "draw"), ("2.05", "away win")])


class OcrApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._env = mock.patch.dict(os.environ, {"ORION_HOME": cls.tmp})
        cls._env.start()
        from orion.api.main import app
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @unittest.skipUnless(engine.available() and (FIX / "crown_synthetic.png").exists(), "RapidOCR not installed")
    def test_upload_returns_candidates_only(self):
        r = self.c.post("/api/ocr", files={"image": ("c.png", (FIX / "crown_synthetic.png").read_bytes(), "image/png")})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertTrue(j["candidates"])
        self.assertTrue(any("CANDIDATES" in w for w in j["warnings"]))
        self.assertNotIn("plans", j)

    def test_non_image_rejected(self):
        r = self.c.post("/api/ocr", files={"image": ("x.png", b"not an image", "image/png")})
        self.assertIn(r.status_code, (422, 501))

    def test_unavailable_engine_is_501(self):
        with mock.patch.object(engine, "_get", side_effect=engine.OcrUnavailable("not installed")), \
                mock.patch.object(engine, "load_image", return_value=None):
            r = self.c.post("/api/ocr", files={"image": ("c.png", b"x", "image/png")})
        self.assertEqual(r.status_code, 501)

    # ---- mandatory confirmation, enforced by the server
    def test_unconfirmed_ocr_crown_odds_rejected(self):
        body = dict(REQ, crown_against_leg1=dict(REQ["crown_against_leg1"], source="ocr"))
        r = self.c.post("/api/plan", json=body)
        self.assertEqual(r.status_code, 422)
        self.assertIn("confirmed", r.json()["detail"])
        body["crown_against_leg1"]["confirmed"] = True
        self.assertEqual(self.c.post("/api/plan", json=body).status_code, 200)

    def test_unconfirmed_ocr_jc_odds_rejected(self):
        legs = [dict(REQ["legs"][0], odds_source="ocr"), REQ["legs"][1]]
        r = self.c.post("/api/plan", json=dict(REQ, legs=legs))
        self.assertEqual(r.status_code, 422)
        legs[0]["odds_confirmed"] = True
        self.assertEqual(self.c.post("/api/plan", json=dict(REQ, legs=legs)).status_code, 200)

    def test_unconfirmed_ocr_rejected_in_restage_and_settlement(self):
        ocr = dict(REQ["crown_against_leg2"], value="1.00", source="ocr")
        r = self.c.post("/api/restage", json=dict(REQ, h1_stake="854", leg1_result="W", actual_crown_against_leg2=ocr))
        self.assertEqual(r.status_code, 422)
        settle = {"date": "2026-11-19", "legs": REQ["legs"], "jc_stake": "1000", "leg1_result": "L",
                  "leg2_result": "unsettled", "confirm_actual": True,
                  "crown_bets": [{"kind": "against_leg1", "stake": "854", "odds": dict(REQ["crown_against_leg1"], source="ocr")}]}
        self.assertEqual(self.c.post("/api/settle/preview", json=settle).status_code, 422)

    def test_ocr_quarter_line_still_blocked_even_if_confirmed(self):
        q = dict(REQ["crown_against_leg1"], market="handicap", line="0.25", source="ocr", confirmed=True)
        r = self.c.post("/api/plan", json=dict(REQ, crown_against_leg1=q))
        self.assertEqual(r.status_code, 422)
        self.assertIn("not supported", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
