"""Cloud smoke probe: the Baseball app answers on the VM, Chromium renders it at desktop and phone width.

Called by run_job.sh as: python smoke_probe.py <app url> <code dir> --width <w>. Writes to $BB_OUT.
Signed-out only (no secrets needed). Prints PASS/FAIL lines.
"""
import json
import os
import platform
import socket
import sys
import time

from playwright.sync_api import sync_playwright

url, code = sys.argv[1], sys.argv[2]
out = os.environ.get("BB_OUT", ".")
os.makedirs(out, exist_ok=True)
info = {"commit": os.environ.get("BB_COMMIT", ""), "host": socket.gethostname(), "platform": platform.platform(), "python": platform.python_version(),
        "url": url, "checks": []}


def check(name, ok, **kw):
    info["checks"].append({"name": name, "ok": bool(ok), **kw})
    print(("PASS " if ok else "FAIL ") + name + (f" {kw}" if kw else ""), flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch()
    info["chromium"] = browser.version
    for label, w, h, mobile in (("desktop", 1280, 900, False), ("phone", 390, 844, True)):
        ctx = browser.new_context(viewport={"width": w, "height": h}, is_mobile=mobile, has_touch=mobile)
        page = ctx.new_page()
        t0 = time.time()
        page.goto(url, wait_until="domcontentloaded", timeout=120_000)
        try:
            page.wait_for_selector("[data-testid='stSidebar'], [data-testid='stAppViewContainer']", timeout=120_000)
            page.wait_for_function("() => document.body.innerText.length > 200", timeout=180_000)
            time.sleep(4)
            body = page.inner_text("body")
            ok = "Traceback" not in body and len(body) > 200
            check(f"app renders ({label} {w}px)", ok, seconds=round(time.time() - t0, 1), chars=len(body))
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check(f"no horizontal overflow ({label})", overflow <= 2, overflow_px=overflow)
        except Exception as exc:  # noqa: BLE001
            check(f"app renders ({label} {w}px)", False, error=str(exc)[:200])
        page.screenshot(path=os.path.join(out, f"smoke_{label}.png"), full_page=False)
        ctx.close()
    browser.close()

json.dump(info, open(os.path.join(out, "smoke.json"), "w"), indent=1)
sys.exit(0 if all(c["ok"] for c in info["checks"]) else 1)
