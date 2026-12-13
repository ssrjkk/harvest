"""Offline Chromium checks for the actual Portal and Telegram Mini App clients.

All HTTP responses are fixtures; no Telegram calls, exports or live transactions.
Run with the same Playwright installation as tools/shoot_site.py.
"""

from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

STATIC = Path(__file__).resolve().parents[1] / "portal" / "static"
BASE = "http://harvest.test"


def fixture(context, flags, writes):
    def route_request(route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        if url.hostname == "telegram.org":
            route.fulfill(body="", content_type="application/javascript")
        elif url.hostname != "harvest.test":
            route.abort()
        elif path in ("/", "/app/"):
            name = "index.html" if path == "/" else "miniapp/app.html"
            route.fulfill(path=STATIC / name, content_type="text/html")
        elif path.startswith("/static/"):
            file = STATIC / path.removeprefix("/static/")
            if file.is_file():
                route.fulfill(path=file)
            else:
                route.fulfill(status=404, body="")
        elif path.startswith("/api/"):
            if request.method == "POST":
                writes.append(path)
            if path == "/api/me":
                route.fulfill(json={"name": "Fixture", "authed": True, "secret_export": flags["allowed"]})
            elif path == "/api/miniapp/state":
                if flags.get("expired"):
                    route.fulfill(status=401, json={"error": "unauthorized"})
                else:
                    route.fulfill(json={
                        "cells": "iwoer", "cells_total": 5, "wallet_count": 5,
                        "lang": "ru", "mode": "novice", "secret_export": flags["allowed"],
                        "running": False,
                    })
            elif path == "/api/qa/runs":
                flags["qa_query"] = url.query
                if flags.get("qa_error"):
                    route.fulfill(status=503, json={"error": "unavailable"})
                else:
                    route.fulfill(json={"enabled": True, "runs": [{
                        "run_id": "fixture-run", "scenario": "rpc-smoke-v1", "status": "pass",
                        "expected_chain_id": 46630, "duration_ms": 12,
                        "steps": [{"step": "chain_identity", "status": "pass", "reason": "chain_identity",
                                   "duration_ms": 3, "evidence": {"observed_chain_id": 46630}}],
                    }, {"run_id": "fixture-soak", "scenario": "rpc-soak-v1", "status": "inconclusive",
                        "reason": "no_height_progress_observed", "steps": []},
                        {"run_id": "fixture-chaos", "scenario": "rpc-chaos-offline-v1", "status": "pass",
                         "execution_mode": "synthetic", "expected_chain_id": 46630, "steps": []},
                        {"run_id": "fixture-load", "scenario": "rpc-load-offline-v1", "status": "pass",
                         "execution_mode": "synthetic", "metrics": {"p50_sample_ms": 1, "p95_sample_ms": 2,
                                                                      "peak_fixture_calls": 3}, "steps": []}]})
            elif path in ("/api/miniapp/history", "/api/cycle-history"):
                statuses = ("no_observed_errors", "issues_observed", "insufficient_data")
                route.fulfill(json={"history": [
                    {"id": i, "actions_ok": 2, "errors": int(i == 2), "wallets": 1,
                     "assessment": {"status": status}, "duration_s": 1.5}
                    for i, status in enumerate(statuses, 1)
                ]})
            elif path == "/api/miniapp/networks":
                if flags.get("nets_fail"):
                    route.fulfill(status=503, json={"error": "fixture unavailable"})
                else:
                    route.fulfill(json={
                        "networks": [{"slug": "arc", "name": "Arc"}, {"slug": "robinhood", "name": "Robinhood"}],
                        "presets": {"wallets": [10, 50, 200], "cycles": [0, 2, 5],
                                    "profiles": ["quiet", "normal", "fast"]},
                    })
            elif path == "/api/miniapp/command":
                payload = request.post_data_json
                route.fulfill(json={"cmd": f"fixture {payload['net']} {payload['wallets']} {payload['cycles']}"})
            elif path == "/api/wallets/export":
                assert not url.query
                assert request.post_data_json == {"format": "csv", "password": "fixture-password"}
                if flags.get("reauth_fail"):
                    route.fulfill(status=403, json={"error": "Неверный пароль", "code": "reauth_failed"})
                else:
                    route.fulfill(status=403, json={"error": "disabled"})
            elif "/export" in path:
                route.fulfill(status=403, json={"error": "disabled"})
            elif path == "/api/ws/token":
                route.fulfill(status=503, json={"error": "fixture"})
            else:
                route.fulfill(json={})
        else:
            route.fulfill(status=404, body="")

    context.route("**/*", route_request)
    context.add_init_script("window.WebSocket = class { constructor() { throw Error('fixture'); } };")
    context.add_init_script("""
        window.Telegram = { WebApp: {
            initData: 'offline-fixture',
            colorScheme: matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark',
            ready() {}, expand() {}, onEvent() {}
        } };
    """)


def check_portal(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, service_workers="block")
    flags, writes = {"allowed": False}, []
    fixture(context, flags, writes)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(BASE)
    page.locator('[data-nav="history"]').click()
    expect(page.locator("#tHistory tr")).to_have_count(3)
    expect(page.locator("#tQaRuns")).to_contain_text("PASS")
    expect(page.locator("#qaSummary")).to_have_text("PASS 3 · FAIL 0 · INCONCLUSIVE 1 · BLOCKED 0")
    page.locator("#qaLimit").select_option("50")
    expect(page.locator("#tQaRuns")).to_contain_text("PASS")
    assert flags["qa_query"] == "limit=50"
    with page.expect_download() as info:
        page.locator("#tQaRuns [data-qa-report]").first.click()
    import json

    downloaded = json.loads(info.value.path().read_text(encoding="utf-8"))
    assert downloaded["run_id"] == "fixture-run"
    assert downloaded["steps"][0]["evidence"]["observed_chain_id"] == 46630
    page.locator("#tQaRuns summary").first.click()
    expect(page.locator("#tQaRuns pre")).to_contain_text("observed_chain_id")
    page.locator("#qaScenarioFilter").select_option("rpc-soak-v1")
    expect(page.locator("#tQaRuns")).to_contain_text("no_height_progress_observed")
    expect(page.locator("#qaFilterCount")).to_have_text("Показано 1 из 4")
    expect(page.locator("#qaSummary")).to_have_text("PASS 0 · FAIL 0 · INCONCLUSIVE 1 · BLOCKED 0")
    page.locator("#qaVerdictFilter").select_option("pass")
    expect(page.locator("#qaFilterCount")).to_have_text("Показано 0 из 4")
    page.locator("#qaScenarioFilter").select_option("rpc-chaos-offline-v1")
    expect(page.locator("#tQaRuns")).to_contain_text("Симуляция")
    expect(page.locator("#tQaRuns")).not_to_contain_text("46630")
    page.locator("#qaScenarioFilter").select_option("rpc-load-offline-v1")
    expect(page.locator("#tQaRuns")).to_contain_text("Локально: p50 1 ms · p95 2 ms")
    expect(page.locator("#tQaRuns")).to_contain_text("Пик вызовов: 3")
    page.locator("#qaScenarioFilter").select_option("")
    page.locator("#qaVerdictFilter").select_option("")
    flags["qa_error"] = True
    page.locator("#btnQaRefresh").click()
    expect(page.locator("#qaArchiveHint")).to_contain_text("Архив недоступен")
    expect(page.locator("#tQaRuns tr")).to_have_count(0)
    expect(page.locator("#qaScenarioFilter")).to_be_disabled()
    flags["qa_error"] = False
    page.locator("#btnQaRefresh").click()
    expect(page.locator("#tQaRuns")).to_contain_text("PASS")
    for label in ("Без наблюдаемых ошибок", "Ошибки", "Недостаточно данных"):
        expect(page.locator("#tHistory")).to_contain_text(label)
    page.locator('[data-nav="wallets"]').click()
    expect(page.locator("#exportHint")).to_contain_text("недоступен")
    expect(page.locator("#btnExportCsv")).to_be_disabled()
    flags["allowed"] = True
    page.reload()
    page.locator('[data-nav="wallets"]').click()
    expect(page.locator("#btnExportCsv")).to_be_enabled()
    page.locator("#btnExportCsv").click()
    expect(page.locator("#uiModal")).to_be_visible()
    expect(page.locator("#uiModalField")).to_be_visible()
    expect(page.locator("#uiModalInput")).to_have_attribute("type", "password")
    page.locator("#uiModalInput").fill("fixture-password")
    page.locator("#uiModalCancel").click()
    expect(page.locator("#uiModalInput")).to_have_value("")
    expect(page.locator("#btnExportCsv")).to_be_enabled()
    assert "/api/wallets/export" not in writes
    flags["reauth_fail"] = True
    page.locator("#btnExportCsv").click()
    page.locator("#uiModalInput").fill("fixture-password")
    page.locator("#uiModalOk").click()
    expect(page.locator(".toast")).to_contain_text("Неверный пароль")
    expect(page.locator("#btnExportCsv")).to_be_enabled()
    flags["reauth_fail"] = False
    page.locator("#btnExportCsv").click()
    page.locator("#uiModalInput").fill("fixture-password")
    page.locator("#uiModalOk").click()
    expect(page.locator("#uiModalInput")).to_have_value("")
    expect(page.locator("#exportHint")).to_contain_text("недоступен")
    expect(page.locator("#btnExportCsv")).to_be_disabled()
    assert writes.count("/api/wallets/export") == 2
    assert not errors, errors
    context.close()


def check_miniapp(browser, scheme):
    context = browser.new_context(viewport={"width": 375, "height": 812}, service_workers="block", color_scheme=scheme)
    flags, writes = {"allowed": False, "nets_fail": True}, []
    fixture(context, flags, writes)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(BASE + "/app/")
    expect(page.locator(".tma-grid")).to_be_visible()
    expect(page.locator("#gate")).to_be_hidden()
    expect(page.locator("#toast")).to_be_hidden()
    expect(page.locator(".tma")).to_have_attribute("data-tma-theme", scheme)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Check actual rendered colors, not just token declarations.
    ratios = page.locator(".tma-grid .c, .tma-tabs button").evaluate_all("""
        elements => elements.map(el => {
            const lum = color => {
                const rgb = color.match(/[0-9.]+/g).slice(0, 3).map(Number).map(n => n / 255)
                    .map(n => n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4);
                return rgb[0] * .2126 + rgb[1] * .7152 + rgb[2] * .0722;
            };
            const s = getComputedStyle(el);
            const a = lum(s.color), b = lum(s.backgroundColor);
            return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
        })
    """)
    assert ratios and min(ratios) >= 4.5, (scheme, ratios)
    page.locator('[data-tab="nets"]').click()
    expect(page.locator('[data-act="retry-nets"]')).to_be_visible()
    expect(page.locator('[data-act="next-step"]')).to_have_count(0)
    flags["nets_fail"] = False
    page.locator('[data-act="retry-nets"]').click()
    expect(page.locator('[data-net="arc"]')).to_be_visible()
    page.locator('[data-net="arc"]').click()
    expect(page.locator('[data-net="arc"]')).to_have_attribute("aria-pressed", "true")
    page.locator('[data-act="next-step"]').click()
    page.locator('[data-w="200"]').click()
    page.locator('[data-c="0"]').click()
    expect(page.locator('[data-c="0"]')).to_have_attribute("aria-pressed", "true")
    page.locator('[data-act="next-step"]').click()
    page.locator('[data-p="quiet"]').click()
    page.locator('[data-f="0"]').click()
    expect(page.locator('[data-f="0"]')).to_have_attribute("aria-pressed", "true")
    page.locator('[data-act="build-cmd"]').click()
    expect(page.locator("#cmdPre")).to_have_text("fixture arc 200 0")
    page.locator('[data-tab="history"]').click()
    for label in ("Без наблюдаемых ошибок", "Ошибки", "Недостаточно данных"):
        expect(page.locator("#screen table")).to_contain_text(label)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator('[data-tab="danger"]').click()
    expect(page.locator("#screen")).to_contain_text("Экспорт отключён")
    expect(page.locator("[data-exp]")).to_have_count(0)
    flags["allowed"] = True
    page.locator('[data-tab="field"]').click()
    page.locator('[data-tab="danger"]').click()
    expect(page.locator('[data-exp="enc-csv"]')).to_be_visible()
    page.locator('[data-exp="enc-csv"]').click()
    expect(page.locator("#dlg")).to_be_visible()
    expect(page.locator("#dlgIn")).to_be_hidden()
    page.locator("#dlgOk").click()
    expect(page.locator("#dlgV")).to_have_attribute("type", "password")
    page.locator("#dlgV").fill("fixture-only")
    page.locator("#dlgNo").click()
    expect(page.locator("#dlgV")).to_have_value("")
    assert not any("/export/" in path for path in writes)
    flags["expired"] = True
    page.locator('[data-tab="field"]').click()
    expect(page.locator("#gate")).to_contain_text("Сессия устарела")
    expect(page.locator("#screen")).to_be_empty()
    expect(page.locator("#tabs")).to_be_hidden()
    assert not errors, errors
    context.close()


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        check_portal(browser)
        for scheme in ("dark", "light"):
            check_miniapp(browser, scheme)
        browser.close()
    print("ok: Portal/Mini App offline browser export checks")


if __name__ == "__main__":
    main()
