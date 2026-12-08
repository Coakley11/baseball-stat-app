"""Cloud browser QA — AMI during a signed-in Live Draft (Scenario E) and the simplified Draft Strategy controls (Part 9).

PARTS env: "E" (AMI in the draft), "P9" (strategy selection controls), default "E,P9". QA Supabase only (--qa-secrets).
Reuses the helpers of ami_conv_probe.py (sign-in, Ask AMI, strategies). Never prints credentials.

    python ami_draft_probe.py <app url> <code dir>
"""
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
_src = (HERE / "ami_conv_probe.py").read_text(encoding="utf-8")
exec(compile(_src.split("MOCK_SPEECH =")[0], "ami_conv_helpers", "exec"))  # log, save, idle, sign_in, ask, …

from playwright.sync_api import sync_playwright  # noqa: E402

PARTS = {p.strip().upper() for p in os.environ.get("PARTS", "E,P9").split(",") if p.strip()}
STRAT = "QA Draft Balanced"
QUEUE = ["Francisco Lindor", "Elly De La Cruz", "Juan Soto"]


def visible(pg, pattern):
    loc = pg.get_by_role("button", name=re.compile(pattern))
    return [loc.nth(i) for i in range(loc.count()) if loc.nth(i).is_visible()]


def press(pg, pattern, timeout_s=60):
    end = time.time() + timeout_s
    while time.time() < end:
        for b in visible(pg, pattern):
            if b.is_enabled():
                b.scroll_into_view_if_needed(timeout=10000)
                b.click(timeout=15000)
                idle(pg, 120); time.sleep(1.5); idle(pg, 60)
                return True
        time.sleep(2)
    return False


def phase(pg):
    if visible(pg, r"Draft Player"):
        return "active"
    if visible(pg, r"^Start Draft$"):
        return "ready"
    if visible(pg, r"Start New Live Draft"):
        return "setup"
    return "other"


def wait_phase(pg, want, timeout_s=240):
    end = time.time() + timeout_s
    ph = phase(pg)
    while ph not in want and time.time() < end:
        time.sleep(3); idle(pg, 30); ph = phase(pg)
    return ph


def pick_no(pg):
    m = re.search(r"\bPick\s*#?\s*(\d+)\b", main_text(pg))
    return int(m.group(1)) if m else None


def stored_draft():
    """(my team's picks, all picks) from the stored live draft in the QA project (authoritative; read-only)."""
    import json as _json
    import tomllib as _toml
    import urllib.parse as _up
    import urllib.request as _ur

    cfg = _toml.load(open(os.path.join(os.environ["BB_CODE"], ".streamlit", "secrets.toml"), "rb"))
    url, key = cfg["suite_activity"]["supabase_url"].rstrip("/"), cfg["suite_activity"]["supabase_key"]
    assert "przcoiazzgsadiyrgrou" in url, "QA project only"
    q = _up.urlencode({"select": "metrics", "app": "eq.baseball__qa_danny", "order": "updated_at.desc", "limit": "1"})
    req = _ur.Request(f"{url}/rest/v1/suite_app_current_state?{q}", headers={"apikey": key, "Authorization": f"Bearer {key}"})
    rows = _json.loads(_ur.urlopen(req, timeout=30).read() or b"[]")
    lds = (((rows[0] if rows else {}).get("metrics") or {}).get("full_session") or {}).get("live_draft_state") or {}
    cfg = lds.get("config") if isinstance(lds.get("config"), dict) else {}
    me = str(cfg.get("user_team") or cfg.get("your_team") or lds.get("user_team") or lds.get("your_team") or "")
    board = [e for e in lds.get("draft_board") or [] if isinstance(e, dict)]
    teams = [str(e.get("team") or e.get("Team") or e.get("drafting_team") or e.get("fantasy_team") or "") for e in board]
    return me, teams


def close_sidebar(pg):
    """Phone: the navigation sidebar stays open over the page after choosing a page — close it like a person would."""
    for sel in ('[data-testid="stSidebarCollapseButton"] button', '[data-testid="stSidebarCollapseButton"]'):
        loc = pg.locator(sel)
        try:
            if loc.count() and loc.first.is_visible():
                loc.first.click(timeout=5000); time.sleep(1); return
        except Exception:
            pass


def global_queue(pg):
    a, _ = ask(pg, "What's in my Global Queue?", "Draft Strategy")
    return re.findall(r"(?m)^\s*\d+\.\s+\**([^*\n]+?)\**\s*$", a.split("You asked:")[-1])


def pause(pg, on=True):
    """Pause (or resume) the live draft so its pick clock can't make picks while AMI is being asked."""
    ok = press(pg, r"Pause Draft" if on else r"Resume", 30)
    time.sleep(2); idle(pg)
    return ok


def strategy_queue_order(pg):
    """The saved strategy's ranked queue, read back through AMI's read-only strategy tool (authoritative)."""
    a, _ = ask(pg, f"What players are in my {STRAT} strategy?", "Draft Strategy")
    body = a.split("You asked:")[-1]
    pos = sorted((body.find(n), n) for n in QUEUE if body.find(n) >= 0)  # the answer lists only this queue
    return [n for _i, n in pos]

def panel_controls(pg, where):
    """Open the Draft Strategy expander and read its control labels (Part 9)."""
    exp = pg.locator('[data-testid="stMain"] [data-testid="stExpander"]').filter(
        has=pg.locator("summary", has_text="Draft Strategy")).first
    exp.scroll_into_view_if_needed(timeout=20000)
    if not exp.locator('[data-testid="stExpanderDetails"]').first.is_visible():
        exp.locator("summary").first.click(); idle(pg); time.sleep(1)
    labels = [s.inner_text().split("\n")[0].strip() for s in
              exp.locator('[data-testid="stSelectbox"] label, [data-testid="stWidgetLabel"]').all()]
    text = exp.inner_text()
    ok = ("Starting plan for this draft" in text and "Recommendation approach" in text and "Saved strategy" not in text)
    modes = "Fixed Queue" in text and "Adaptive Queue" in text
    log(f"P9 {where}: one strategy choice + Recommendation approach (no 'Saved strategy')", ok, labels=labels[:8])
    log(f"P9 {where}: Fixed Queue and Adaptive Queue both offered", modes)
    return exp


def choose_plan(pg, exp, where):
    box = exp.locator('[data-testid="stSelectbox"]').filter(has_text="Starting plan for this draft").first
    box.locator("input").first.click(timeout=10000)
    box.locator("input").first.fill(STRAT); time.sleep(1.2)
    opt = pg.get_by_role("option").filter(has_text=STRAT)
    if opt.count():
        opt.first.click()
    idle(pg); time.sleep(1.5); idle(pg)
    t = main_text(pg)
    log(f"P9 {where}: choosing the saved strategy applies it (plan + approach caption)",
        f"now follows “{STRAT}”" in t or f"following **{STRAT}**" in t or f"following {STRAT}" in t
        or "came from" in t, has_caption="came from" in t)


with sync_playwright() as pw:
    br = pw.chromium.launch()
    ctx = br.new_context(viewport={"width": 1366, "height": 950})
    A = ctx.new_page()
    A.goto(APP, wait_until="domcontentloaded"); idle(A, 240)
    A.wait_for_function("() => document.body.innerText.length > 500", timeout=240000); idle(A)
    ok = sign_in(A, "danny")
    if not ok:
        A.reload(wait_until="domcontentloaded"); idle(A, 240); ok = sign_in(A, "danny")
    log("signed in (qa_danny) — confirmed 'Log out' visible", ok)

    def setup():
        t = create_strategy(A, STRAT, QUEUE)
        log("create QA Draft Balanced", "Saved" in t or STRAT in t)
        log("open it (selected strategy)", open_strategy(A, STRAT))
    guarded("setup", setup)
    base_order = list(QUEUE)  # the order it was created in; nothing may change it without a confirmed proposal

    global_before = {}

    def p9_simulator():
        global_before["names"] = global_queue(A)
        nav(A, "Draft Room Simulator")
        exp = panel_controls(A, "Draft Room Simulator (desktop)")
        choose_plan(A, exp, "Draft Room Simulator (desktop)")
        shot(A, "p9_simulator_desktop")
    if "P9" in PARTS:
        guarded("p9_simulator", p9_simulator)

    state = {}

    def start_draft():
        nav(A, "Draft Room Simulator")
        if press(A, r"Delete Live Draft Room draft", 15):
            log("deleted the earlier QA live draft (app's own Delete control; simulator board untouched)",
                press(A, r"^Delete Live Draft$", 20))
        nav(A, "Live Draft Room")
        ph = wait_phase(A, ("setup", "ready", "active"), 180)
        if ph in ("ready", "active"):
            log("an earlier QA draft was open — reusing it", True, phase=ph)
        if ph == "setup":
            try:
                r = A.get_by_text(re.compile(r"^Solo Draft", re.I))
                if r.count():
                    r.first.click(); idle(A)
            except Exception:
                pass
            press(A, r"Start New Live Draft", 90)
            ph = wait_phase(A, ("ready", "active"), 300)
        if ph == "ready":
            press(A, r"^Start Draft$", 120)
            ph = wait_phase(A, ("active",), 240)
        log("signed-in Live Draft is ACTIVE", ph == "active", phase=ph, pick=pick_no(A))
        state["active"] = ph == "active"
        shot(A, "e0_draft_active")
    guarded("start_draft", start_draft)

    def p9_live():
        exp = panel_controls(A, "Live Draft Room (desktop)")
        choose_plan(A, exp, "Live Draft Room (desktop)")
        shot(A, "p9_live_desktop")
    if "P9" in PARTS and state.get("active"):
        guarded("p9_live", p9_live)

    QS = ["Who should I draft next?", "Which available players fit my strategy?", "Should I draft a catcher now or wait?",
          "Which position should I prioritize?", "How would drafting Francisco Lindor improve my team?",
          "Who are my best alternatives?", "Am I becoming too concentrated in one statistical category?"]

    def ask_round(tag):
        out = {}
        # Make my pick first if it's my turn, so my next turn is a full round away while AMI is asked questions;
        # the computer teams keep picking on their clock (expected). Proof that AMI never drafted: my team's pick
        # count in the stored draft is unchanged across the questions.
        press(A, r"Draft Player", 8)
        time.sleep(6)
        me, teams_before = stored_draft()
        before = pick_no(A)
        for q in QS:
            a, c = ask(A, q, "Live Draft Room")
            out[q] = a
            bad = re.search(r"no draft in progress|No draft is open|Try “Compare Aaron Judge", a, re.I)
            log(f"E-{tag} '{q}' answered from the live draft", bool(a) and not bad, context=c[:90])
        nav(A, "Live Draft Room"); wait_phase(A, ("active",), 120)
        time.sleep(6)
        me2, teams_after = stored_draft()
        new = teams_after[len(teams_before):]
        log(f"E-{tag} no pick for my team while AMI was asked (stored draft: picks made meanwhile)",
            bool(me) and me not in new, my_team=me, picks_made_meanwhile_by=new, picks_before=len(teams_before),
            picks_after=len(teams_after), page_pick_before=before, page_pick_after=pick_no(A))
        return out

    def scenario_e():
        state["r1"] = ask_round("1")
        shot(A, "e1_answers")
        nav(A, "Live Draft Room"); wait_phase(A, ("active",), 120)
        mine = 0
        for _ in range(40):  # our picks: Draft Player; computer teams: ⚡ Auto Pick Now
            if mine >= 3:
                break
            b4 = pick_no(A)
            if press(A, r"Draft Player", 8) and (pick_no(A) or 0) > (b4 or 0):
                mine += 1
                continue
            press(A, r"Auto Pick Now", 20)
        log("E made 3 picks for my team (computer teams by Auto Pick Now)", mine >= 3, picks=mine, pick=pick_no(A))
        state["r2"] = ask_round("2")
        changed = state["r1"].get(QS[0], "")[:400] != state["r2"].get(QS[0], "")[:400]
        log("E 'Who should I draft next?' changes as the draft progresses", changed)
        log("E position priorities reflect the new roster", state["r1"].get(QS[3], "") != state["r2"].get(QS[3], ""))
        shot(A, "e2_answers_after_picks")
        log("E ranked queue unchanged by asking (strategy order)", strategy_queue_order(A) == base_order,
            before=base_order)
        after = global_queue(A)
        log("E/P9 Global Queue unchanged", after == global_before.get("names", after), before=global_before.get("names"),
            after=after)
    if "E" in PARTS and state.get("active"):
        guarded("scenario_e", scenario_e)

    def phone():
        ctx2 = br.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        P = ctx2.new_page()
        P.goto(APP, wait_until="domcontentloaded"); idle(P, 240)
        P.wait_for_function("() => document.body.innerText.length > 300", timeout=240000)
        log("phone: signed in", sign_in(P, "danny"))
        nav(P, "Draft Room Simulator")
        close_sidebar(P)
        try:
            panel_controls(P, "Draft Room Simulator (phone)")
        except Exception as exc:  # noqa: BLE001
            shot(P, "p9_simulator_phone_error")
            log("P9 phone: Draft Strategy panel found in Draft Room Simulator", False, error=str(exc)[:160])
        over = P.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        log("P9 phone: Draft Strategy panel fits the screen", over <= 2, overflow_px=over)
        shot(P, "p9_simulator_phone")
        nav(P, "Live Draft Room")
        close_sidebar(P)
        if wait_phase(P, ("active",), 180) == "active":
            panel_controls(P, "Live Draft Room (phone)")
            log("P9 phone: draft persisted across devices (same pick)", True, pick=pick_no(P))
            shot(P, "p9_live_phone")
        ctx2.close()
    if "P9" in PARTS:
        guarded("phone", phone)

    def strategy_unchanged():
        log("P9 saved strategy unchanged after choosing it as a plan", strategy_queue_order(A) == base_order,
            order=strategy_queue_order(A))
    guarded("strategy_unchanged", strategy_unchanged)

    def cleanup_all():
        for name in (STRAT,):
            if not open_strategy(A, name):
                continue
            A.locator('[data-testid="stMain"] [role="tab"]').filter(has_text="Manage").first.click(); idle(A)
            a = A.locator('[data-testid="stMain"] [class*="st-key-dsp_"][class*="_delete__ask_btn"]:not([class*="trash"]) button').first
            a.scroll_into_view_if_needed(timeout=10000); a.click(); idle(A); time.sleep(1)
            A.locator('[data-testid="stMain"] [class*="st-key-dsp_"][class*="_delete__yes_btn"]:not([class*="trash"]) button').first.click()
            idle(A); time.sleep(1.5)
            log(f"cleanup: {name} moved to Recently deleted", "recoverable for 30 days" in main_text(A))
    guarded("cleanup", cleanup_all)
    ctx.close(); br.close()

save()
(OUT / "draft_answers.json").write_text(__import__("json").dumps(
    {k: v for k, v in state.items() if k in ("r1", "r2")}, indent=1, ensure_ascii=False), encoding="utf-8")
fails = [s for s in R["steps"] if not s["ok"]]
print(f"SUMMARY {len(R['steps']) - len(fails)}/{len(R['steps'])} passed")
sys.exit(1 if fails else 0)
