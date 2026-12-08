"""Capacity benchmark: a fixed, realistic browser workload (signed out, no secrets).

Visits six pages and asks AMI six questions, timing each. Run 1, 2 and 3 copies at once to find how many Baseball
browser jobs bb-browser-1 handles before they slow down (owner 2026-12-08: benchmark before running heavy jobs in
parallel). Writes $BB_OUT/bench.json.
"""
import json
import os
import sys
import time

from playwright.sync_api import sync_playwright

url = sys.argv[1].rstrip("/")
out = os.environ.get("BB_OUT", ".")
PAGES = ["Trend Value", "Valuation", "Compare Players", "Leaderboards", "Career Totals", "Historical Explorer"]
QS = ["What min filters should I use?", "Should I increase the trend weight?", "Compare Juan Soto and Aaron Judge",
      "Who led in stolen bases?", "What settings would you recommend?", "How has Mookie Betts's power changed?"]
res = {"steps": [], "commit": os.environ.get("BB_COMMIT", "")}


def idle(pg, timeout=180):
    end = time.time() + timeout
    time.sleep(0.8)
    while time.time() < end:
        if pg.locator('[data-testid="stStatusWidget"]').count() == 0:
            time.sleep(0.8)
            if pg.locator('[data-testid="stStatusWidget"]').count() == 0:
                return
        time.sleep(0.4)


t_all = time.time()
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1366, "height": 900}).new_page()
    t = time.time()
    pg.goto(url, wait_until="domcontentloaded")
    pg.wait_for_function("() => document.body.innerText.length > 500", timeout=240000)
    idle(pg)
    res["steps"].append({"step": "first load", "s": round(time.time() - t, 1)})
    for page, q in zip(PAGES, QS):
        t = time.time()
        pg.locator('[data-testid="stSidebar"]').locator("label").filter(has_text=page).first.click()
        idle(pg)
        nav_s = round(time.time() - t, 1)
        t = time.time()
        panel = pg.locator('[data-testid="stSidebar"] .st-key-ami_sidebar_panel').first
        panel.locator(".st-key-ami_assistant_form textarea").first.fill(q)
        panel.locator(".st-key-ami_ask_btn button").first.click()
        idle(pg, 240)
        ok = "You asked:" in panel.inner_text()
        res["steps"].append({"step": page, "nav_s": nav_s, "ask_s": round(time.time() - t, 1), "answered": ok})
    b.close()
res["total_s"] = round(time.time() - t_all, 1)
json.dump(res, open(os.path.join(out, "bench.json"), "w"), indent=1)
print("BENCH", json.dumps({"total_s": res["total_s"], "answered": sum(s.get("answered", True) for s in res["steps"])}))
