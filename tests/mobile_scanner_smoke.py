"""Offline mobile browser smoke test for the built scanner.

Build web/dist, install Playwright and Chromium, then run:
    python -m unittest tests.mobile_scanner_smoke
Set ORION_CHROMIUM to test with an existing Chromium executable.
"""
import json
import mimetypes
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from orion.api.workstation import RankRequest, WsSettings, rank
from orion.sources.jc import parse

ROOT = Path(__file__).resolve().parents[1]


class MobileScanner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver = sync_playwright().start()
        cls.addClassCleanup(cls.driver.stop)
        cls.browser = cls.driver.chromium.launch(executable_path=os.getenv("ORION_CHROMIUM"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        self.addCleanup(self.page.context.close)
        self.page.clock.install(time=datetime(2026, 11, 19, 7, 30, tzinfo=timezone.utc))
        self.page.clock.pause_at(datetime(2026, 11, 19, 7, 31, tzinfo=timezone.utc))
        self.feeds = {}
        for sport in ("football", "basketball"):
            fixture = ROOT / "tests" / "fixtures" / f"jc_{sport}_recorded_20261119.json"
            self.feeds[sport] = dict(parse(sport, json.loads(fixture.read_text(encoding="utf-8"))),
                                     status="ok", error=None, source="recorded fixture")
        self.page.route("**/*", self.serve)
        self.page.goto("http://orion.test/")
        for i in range(2):
            self.page.locator("table.fixtures tbody tr").nth(i).locator("button.odd").first.click()
            editor = self.page.locator(".crown-editor").nth(i)
            editor.locator("select").first.select_option("double_chance")
            away = self.feeds["football"]["fixtures"][i]["away"]
            editor.locator("select").nth(1).select_option("tod:" + away)
            editor.locator("input.w-price").fill("0.95")  # Test quote
        self.cards = self.page.locator(".plan-card")
        self.page.clock.run_for(400)
        expect(self.cards).to_have_count(1)

    def serve(self, route):
        path = urlsplit(route.request.url).path
        if path == "/api/workstation/rank":
            body = route.request.post_data_json
            body["now"] = self.page.evaluate("new Date().toISOString()")
            route.fulfill(json=rank(RankRequest(**body)))
        elif path == "/api/workstation/settings":
            route.fulfill(json=WsSettings(auto_refresh_sec=0, crown_quote_max_age_min=1).model_dump())
        elif path.startswith("/api/jc/"):
            route.fulfill(json=self.feeds[path.rsplit("/", 1)[1]])
        elif path.startswith("/api/"):
            route.fulfill(json=[] if path == "/api/ledger" else {})
        elif path == "/" or path.startswith("/assets/"):
            file = ROOT / "web" / "dist" / (path.lstrip("/") or "index.html")
            route.fulfill(body=file.read_bytes(), content_type=mimetypes.guess_type(file)[0])
        else:
            route.fulfill(status=404)

    def refresh(self):
        with self.page.expect_response(lambda response: "/api/jc/football?" in response.url):
            self.page.get_by_role("button", name="Refresh now").click()
        self.page.clock.run_for(500)
        expect(self.cards).to_have_count(0)

    def test_expiry_without_refresh_and_repricing(self):
        self.page.clock.run_for(59_599)
        expect(self.cards).to_have_count(1)
        self.page.clock.run_for(1)
        expect(self.cards).to_have_count(0)
        expect(self.page.get_by_text("皇冠报价已过期", exact=False)).to_have_count(2)
        for price in self.page.locator(".crown-editor input.w-price").all():
            price.fill("0.96")
        self.page.clock.run_for(400)
        expect(self.cards).to_have_count(1)

    def test_withdrawn_fixture(self):
        self.feeds["football"]["fixtures"].pop(0)
        self.refresh()
        expect(self.page.locator(".slip-row")).to_have_count(1)

    def test_failed_feed_retains_editable_picks_without_a_plan(self):
        self.feeds["football"]["status"] = "stale"
        self.refresh()
        expect(self.page.get_by_text("竞彩数据待刷新", exact=False)).to_have_count(2)
