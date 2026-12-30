"""Hermetic DOM stub for status formatting; never loads the application or a network."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_unknown_status_metrics_stay_unknown_in_browser():
    source = Path(__file__).resolve().parents[1] / "portal" / "static" / "app.js"
    script = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";
const code = readFileSync(process.argv.at(-1), "utf8");
const fn = name => {
  const start = code.indexOf("function " + name + "(");
  assert.notEqual(start, -1);
  return code.slice(start, code.indexOf("\n}", start) + 2);
};
const dom = new Map();
const $ = id => {
  if (!dom.has(id)) dom.set(id, {style: {}, textContent: "", className: ""});
  return dom.get(id);
};
const series = [[], [], []];
const sandbox = vm.createContext({
  $, stoppingRequested: false, actionsSeries: series[0],
  errorsSeries: series[1], procSeries: series[2], drawCharts() {},
});
vm.runInContext([
  fn("metricNumber"), fn("fmt"), fn("renderState"), fn("renderPnl"), fn("pushSample"),
].join("\n"), sandbox);
vm.runInContext(`
  renderState({running: true, health_factor: null, pool: {actions: null, errors: 3},
    pnl: {farm_delta: null, actions_ok: null, actions_fail: 1}});
  pushSample({actions: null, errors: 3, processed: 4});
`, sandbox);
assert.equal(dom.get("healthText").textContent, "—");
assert.equal(dom.get("pnlFarm").textContent, "—");
assert.equal(dom.get("sRate").textContent, "—");
assert.equal(dom.get("pnlRate").textContent, "—");
assert.deepEqual(series, [[], [], []]);
vm.runInContext(`
  renderState({running: true, health_factor: 0.5,
    pool: {actions: 3, errors: 1, cycles: 2},
    pnl: {farm_delta: 0, actions_ok: 0, actions_fail: 1}});
  pushSample({actions: 3, errors: 1, processed: 4});
`, sandbox);
assert.equal(dom.get("healthText").textContent, "0.50");
assert.equal(dom.get("pnlFarm").textContent, "0.000000");
assert.equal(dom.get("sRate").textContent, "75.0%");
assert.equal(dom.get("pnlRate").textContent, "0.0%");
assert.deepEqual(series, [[3], [1], [4]]);
"""
    subprocess.run(
        ["node", "--input-type=module", "-", str(source)],
        input=script, text=True, encoding="utf-8", check=True, timeout=15,
    )
