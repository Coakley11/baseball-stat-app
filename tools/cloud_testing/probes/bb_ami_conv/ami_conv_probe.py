"""Cloud browser QA — AMI conversational intelligence (owner assignment 2026-12-07).

Runs on bb-browser-1 against the app started by run_job.sh (QA Supabase only, --qa-secrets). Signed in as the
synthetic QA accounts; creates two QA strategies, runs the owner's research conversation, confirms saves, checks
persistence after reload + sign-in, account isolation, phone layout and the (mocked) microphone, then deletes its
QA strategies. Records every question/answer with latency in $BB_OUT/transcript.json. Never prints credentials.

    python ami_conv_probe.py <app url> <code dir> [--width 1280]
"""
import json
import os
import re
import sys
import time
import tomllib
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = sys.argv[1].rstrip("/")
OUT = Path(os.environ.get("BB_OUT", "out")); OUT.mkdir(parents=True, exist_ok=True)
ACC = tomllib.load(open(os.environ["BB_QA_ACCOUNTS"], "rb"))
BAL, POW = "QA Conv Balanced", "QA Conv Power"
R = {"commit": os.environ.get("BB_COMMIT", ""), "steps": [], "transcript": []}


def log(step, ok, **extra):
    row = {"step": step, "ok": bool(ok), **extra}
    R["steps"].append(row)
    print(("PASS " if ok else "FAIL ") + json.dumps(row, ensure_ascii=True)[:400], flush=True)


def save():
    (OUT / "results.json").write_text(json.dumps(R, indent=1, ensure_ascii=False), encoding="utf-8")


def idle(pg, timeout=180):
    end = time.time() + timeout
    time.sleep(1)
    while time.time() < end:
        if pg.locator('[data-testid="stStatusWidget"]').count() == 0:
            time.sleep(1.2)
            if pg.locator('[data-testid="stStatusWidget"]').count() == 0:
                return
        time.sleep(0.5)


def main_text(pg):
    try:
        return pg.locator('[data-testid="stMain"]').inner_text(timeout=20000)
    except Exception:
        return ""


def shot(pg, name):
    try:
        pg.screenshot(path=str(OUT / f"{name}.png"), full_page=False)
    except Exception:
        pass


def open_sidebar(pg):
    b = pg.locator('[data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapsedControl"] button')
    try:
        if b.count() and b.first.is_visible():
            b.first.click(timeout=8000); time.sleep(1.5)
    except Exception:
        pass


def nav(pg, label):
    open_sidebar(pg)
    pg.locator('[data-testid="stSidebar"]').locator("label").filter(has_text=label).first.click()
    idle(pg); time.sleep(1.5); idle(pg)


def sign_in(pg, who):
    open_sidebar(pg)
    email = pg.get_by_label("Email", exact=True)
    if not (email.count() and email.first.is_visible()):
        pg.locator('[data-testid="stSidebar"] [data-testid="stExpander"] summary').filter(
            has_text="Account & Workspace").first.click()
        idle(pg)
    pg.get_by_label("Email", exact=True).first.fill(ACC[who]["email"])
    pg.get_by_label("Password", exact=True).first.fill(ACC[who]["password"])
    pg.locator('[data-testid="stSidebar"]').get_by_role("button", name=re.compile(r"Log in$")).first.click()
    idle(pg, 180)
    for _ in range(40):  # a cold start restores the workspace after sign-in: wait for it, don't just look once
        if "Log out" in pg.locator('[data-testid="stApp"]').inner_text(timeout=20000):
            idle(pg); return True
        time.sleep(3)
    shot(pg, f"signin_failed_{who}")
    return False


def btn(pg, name):
    return pg.locator('[data-testid="stMain"] button').filter(has_text=name)


def click(pg, name, nth=0):
    b = btn(pg, name)
    b.nth(nth).scroll_into_view_if_needed(timeout=10000)
    b.nth(nth).click(timeout=15000)
    idle(pg); time.sleep(1); idle(pg)


def choose(pg, label, value):
    box = pg.locator('[data-testid="stMain"] [data-testid="stSelectbox"]').filter(has_text=label).first
    box.scroll_into_view_if_needed(timeout=10000)
    box.locator("input").first.click(timeout=10000)
    box.locator("input").first.fill(value)
    time.sleep(1.2)
    opt = pg.get_by_role("option").filter(has_text=value)
    if opt.count():
        opt.first.click()
    else:
        pg.keyboard.press("Enter")
    idle(pg); time.sleep(1)


def panel(pg):
    return pg.locator('[data-testid="stSidebar"] .st-key-ami_sidebar_panel').first


def ask(pg, question, page=""):
    open_sidebar(pg)
    p = panel(pg)
    p.scroll_into_view_if_needed(timeout=20000)
    p.locator('.st-key-ami_assistant_form textarea').first.fill(question)
    t0 = time.time()
    p.locator('.st-key-ami_ask_btn button').first.click()
    idle(pg, 240); time.sleep(1.2); idle(pg)
    secs = round(time.time() - t0, 1)
    text = panel(pg).inner_text(timeout=20000)
    ctx = next((l.strip() for l in text.splitlines() if l.strip().startswith("Looking at:")), "")
    k = text.find("You asked:")
    ans = text[k:] if k >= 0 else text
    R["transcript"].append({"page": page, "q": question, "context": ctx, "answer": ans[:3000], "seconds": secs})
    save()
    return ans, ctx


def answer_box_buttons(pg, label_re):
    return panel(pg).locator("button").filter(has_text=re.compile(label_re))


def create_strategy(pg, name, players):
    nav(pg, "Draft Strategy")
    box = pg.locator('[data-testid="stMain"]').get_by_label("Strategy name", exact=True).first
    box.scroll_into_view_if_needed(timeout=15000)
    box.fill(name); box.press("Tab"); idle(pg)
    click(pg, "Create strategy")
    for p in players:
        choose(pg, "Player", p)
        click(pg, "Add to this strategy")
    click(pg, "Save strategy")
    return main_text(pg)


def open_strategy(pg, name):
    nav(pg, "Draft Strategy")
    choose(pg, "Open strategy", name)
    box = pg.locator('[data-testid="stMain"] [data-testid="stSelectbox"]').filter(has_text="Open strategy").first
    try:
        return box.locator("input").first.input_value(timeout=10000).strip() == name
    except Exception:
        return False


def cleanup(pg):
    for name in (BAL, POW):
        try:
            if not open_strategy(pg, name):
                log(f"cleanup: {name} not present", True); continue
            pg.locator('[data-testid="stMain"] [role="tab"]').filter(has_text="Manage").first.click(); idle(pg)
            a = pg.locator('[data-testid="stMain"] [class*="st-key-dsp_"][class*="_delete__ask_btn"]:not([class*="trash"]) button').first
            a.scroll_into_view_if_needed(timeout=10000); a.click(); idle(pg); time.sleep(1)
            pg.locator('[data-testid="stMain"] [class*="st-key-dsp_"][class*="_delete__yes_btn"]:not([class*="trash"]) button').first.click()
            idle(pg); time.sleep(1.5); idle(pg)
            log(f"cleanup: {name} moved to Recently deleted", "recoverable for 30 days" in main_text(pg))
        except Exception as exc:  # noqa: BLE001
            log(f"cleanup: delete {name}", False, error=f"{type(exc).__name__}: {str(exc)[:160]}")
    for _ in range(6):
        try:
            nav(pg, "Draft Strategy")
            exp = pg.locator('[data-testid="stMain"] [data-testid="stExpander"]').filter(
                has=pg.locator("summary", has_text="Recently deleted")).first
            if not exp.count():
                break
            if not exp.locator('[data-testid="stExpanderDetails"]').first.is_visible():
                exp.locator("summary").first.click(); idle(pg)
            md = exp.locator('[data-testid="stMarkdown"]').filter(has_text=re.compile(r"^(QA Conv Balanced|QA Conv Power) · "))
            if not md.count():
                break
            row = md.first.locator('xpath=ancestor::div[@data-testid="stElementContainer"][1]/following-sibling::*[1]')
            row.locator('[class*="_purge__ask_btn"] button').first.click(); idle(pg); time.sleep(1)
            exp = pg.locator('[data-testid="stMain"] [data-testid="stExpander"]').filter(
                has=pg.locator("summary", has_text="Recently deleted")).first
            if not exp.locator('[data-testid="stExpanderDetails"]').first.is_visible():
                exp.locator("summary").first.click(); idle(pg)
            pg.locator('[data-testid="stMain"] [class*="_purge__yes_btn"] button').first.click(); idle(pg); time.sleep(1.5)
            log("cleanup: deleted permanently", "Deleted permanently" in main_text(pg))
        except Exception as exc:  # noqa: BLE001
            log("cleanup: permanent delete", False, error=f"{type(exc).__name__}: {str(exc)[:160]}")
            break


def guarded(name, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        log(f"{name} (script error)", False, error=f"{type(exc).__name__}: {str(exc)[:200]}")
    save()


MOCK_SPEECH = """
(() => {
  class FakeRec {
    constructor() { this.lang = 'en-US'; this.continuous = true; this.interimResults = true; }
    start() { setTimeout(() => { this.onstart && this.onstart(); }, 50);
      setTimeout(() => { const r = [{transcript: 'compare francisco with elly on o p s and batting average'}];
        r.isFinal = true; this.onresult && this.onresult({resultIndex: 0, results: [r]}); }, 400); }
    stop() { setTimeout(() => { this.onend && this.onend(); }, 50); }
    abort() { setTimeout(() => { this.onend && this.onend(); }, 10); }
  }
  window.SpeechRecognition = FakeRec; window.webkitSpeechRecognition = FakeRec;
})();
"""

with sync_playwright() as pw:
    br = pw.chromium.launch()
    # ---------------- desktop, account A ----------------
    ctx = br.new_context(viewport={"width": 1366, "height": 900})
    ctx.add_init_script(MOCK_SPEECH)  # every frame, incl. the voice component iframe (mocked speech, not real)
    A = ctx.new_page()
    A.goto(APP, wait_until="domcontentloaded"); idle(A, 240)
    A.wait_for_function("() => document.body.innerText.length > 500", timeout=240000); idle(A)
    ok = sign_in(A, "danny")
    if not ok:
        A.reload(wait_until="domcontentloaded"); idle(A, 240); ok = sign_in(A, "danny")
    log("A signs in (qa_danny)", ok)

    def setup():
        t = create_strategy(A, BAL, ["Francisco Lindor", "Elly De La Cruz", "Juan Soto"])
        log("create QA Conv Balanced", "Saved" in t or BAL in t)
        t = create_strategy(A, POW, ["Aaron Judge", "Kyle Schwarber"])
        log("create QA Conv Power", "Saved" in t or POW in t)
        log("open QA Conv Balanced (selected strategy)", open_strategy(A, BAL))
    guarded("setup", setup)

    state = {}

    def conversation():
        page = "Draft Strategy"
        a, c = ask(A, "I want to develop a balanced fantasy lineup without sacrificing batting average.", page)
        log("S-A1 balanced goal recognised", "Balanced production" in a and BAL in a, context=c)
        a, _ = ask(A, "Let's look at Francisco Lindor.", page)
        log("S-A2 Lindor researched", "Francisco Lindor" in a)
        a, _ = ask(A, "How does he compare with Elly?", page)
        log("S-A3 he=Lindor, Elly=Elly De La Cruz, compared", "Francisco Lindor vs Elly De La Cruz" in a and "I took" in a)
        a, _ = ask(A, "Which one should I rank higher?", page)
        m = re.search(r"rank (Francisco Lindor|Elly De La Cruz) higher|lean (Francisco Lindor|Elly De La Cruz)", a)
        state["winner"] = (m.group(1) or m.group(2)) if m else ""
        log("S-A4 recommends one player, strategy-weighted", bool(m) and BAL in a, winner=state["winner"])
        shot(A, "a4_rank_between")
        a, _ = ask(A, "Save that finding.", page)
        log("S-A5 save proposal targets the selected strategy", f"save to **{BAL}**" in a or BAL in a)
        b = answer_box_buttons(A, rf"^Save to {re.escape(BAL)}$")
        b.first.click(); idle(A); time.sleep(1)
        log("S-A5b finding saved after confirm", "Saved to" in panel(A).inner_text())
        a, _ = ask(A, "Move him higher in my queue.", page)
        log("S-A6 queue change proposed for the selected strategy", "ranking change" in a and state["winner"] in a)
        shot(A, "a6_queue_proposal")
        answer_box_buttons(A, rf"^Save to {re.escape(BAL)}$").first.click(); idle(A); time.sleep(1)
        log("S-A6b queue change saved after confirm", "Saved to" in panel(A).inner_text())
    guarded("conversation", conversation)

    def trends():
        nav(A, "Trend")
        a, c = ask(A, "What min filters should I use?", "Trend Value")
        log("S-A7 min filters answered from the page's controls", "Minimum Games Played" in a and "Recommendation" in a
            and "Compare Aaron Judge and Juan Soto" not in a, context=c)
        shot(A, "a7_min_filters")
        a, _ = ask(A, "Should I use three or four seasons?", "Trend Value")
        log("S-A8 window question answered", "seasons" in a and ("use 4 seasons" in a or "use 3 seasons" in a))
        chips = panel(A).locator('[class*="st-key-ami_followup_"] button')
        n = chips.count()
        style = chips.first.evaluate("e => { const s = getComputedStyle(e); return [s.borderTopStyle, s.borderTopColor, "
                                     "e.getBoundingClientRect().height] }") if n else None
        log("S-G1 follow-ups drawn as outlined chips (≥44px)", bool(n) and style and style[0] != "none" and style[2] >= 43,
            chips=n, style=style)
        if n:
            label = chips.first.inner_text().strip()
            chips.first.click(); idle(A, 240); time.sleep(1); idle(A)
            txt = panel(A).inner_text()
            log("S-G2 tapping a follow-up asks it", f"You asked: {label}" in txt, chip=label)
            R["transcript"].append({"page": "Trend Value", "q": label + " (chip)", "answer": txt[txt.find("You asked:"):][:2000]})
    guarded("trends", trends)

    def voice():
        nav(A, "Compare")
        p = panel(A)
        frame = None
        ifr = A.locator('[data-testid="stSidebar"] iframe[title*="suite_voice_input"]').first
        if ifr.count():
            ifr.scroll_into_view_if_needed(timeout=15000)
            frame = ifr.element_handle().content_frame()
        log("S-F1 microphone control present", frame is not None)
        if frame is None:
            return
        frame.locator("#mic").click(); time.sleep(1.2)
        state_attr = frame.locator("body").get_attribute("data-state")
        frame.locator("#mic").click(); time.sleep(2); idle(A)
        val = panel(A).locator('.st-key-ami_assistant_form textarea').first.input_value()
        log("S-F2 (mocked speech) transcript inserted, tidied, not submitted",
            "OPS" in val and "elly" in val.lower() and "You asked: Compare francisco" not in panel(A).inner_text(),
            listening_state=state_attr, text=val[:120])
        shot(A, "f2_voice_inserted")
        panel(A).locator('.st-key-ami_ask_btn button').first.click()
        idle(A, 240); time.sleep(1)
        txt = panel(A).inner_text()
        log("S-F3 edited voice question asked with Ask AMI", "You asked:" in txt and "Elly De La Cruz" in txt)
        R["transcript"].append({"page": "Compare Players", "q": val + " (voice, mocked)",
                                "answer": txt[txt.find("You asked:"):][:2000]})
    guarded("voice", voice)

    def persistence():
        A.reload(wait_until="domcontentloaded"); idle(A, 240)
        if "Log out" not in A.locator('[data-testid="stApp"]').inner_text(timeout=20000):
            sign_in(A, "danny")
        ok = open_strategy(A, BAL)
        t = main_text(A)
        w = state.get("winner") or "Francisco Lindor"
        order = [m.start() for m in (re.search(re.escape(n), t) for n in ("Francisco Lindor", "Elly De La Cruz")) if m]
        log("S-A9 after reload + sign-in the strategy reopens", ok)
        A.locator('[data-testid="stMain"] [role="tab"]').filter(has_text="Notes & research").first.click(); idle(A)
        log("S-A10 saved finding persisted in the right strategy", f"Rank {w} above" in main_text(A))
        shot(A, "a10_findings")
        a, _ = ask(A, "What findings did I save?", "Draft Strategy")
        log("S-D1 AMI reads the finding back", f"Rank {w} above" in a or w in a)
        open_strategy(A, POW)
        A.locator('[data-testid="stMain"] [role="tab"]').filter(has_text="Notes & research").first.click(); idle(A)
        log("S-B1 other strategy has no finding", "Rank " not in main_text(A))
    guarded("persistence", persistence)

    def scenario_b():
        # Scenario B — strategy switching: findings go to the strategy selected *now*; the other is untouched.
        log("S-B2 switch to QA Conv Power", open_strategy(A, POW))
        a, c = ask(A, "Which players should I prioritize?", "Draft Strategy")
        log("S-B3 answers for the newly selected strategy", POW in a and "Next targets" in a, context=c)
        a, _ = ask(A, "Does Kyle Schwarber fit my strategy?", "Draft Strategy")
        log("S-B4 fit judged against the power strategy", "Kyle Schwarber" in a and POW in a and "fit" in a)
        log("S-B5 switch back to QA Conv Balanced", open_strategy(A, BAL))
        a, _ = ask(A, "Who should I add next?", "Draft Strategy")
        log("S-B6 next targets for the balanced strategy", BAL in a and "Next targets" in a)
        a, _ = ask(A, "Save that finding.", "Draft Strategy")
        log("S-B7 save targets the balanced strategy", BAL in a)
        answer_box_buttons(A, rf"^Save to {re.escape(BAL)}$").first.click(); idle(A); time.sleep(1)
        log("S-B7b saved after confirm", "Saved to" in panel(A).inner_text())
        open_strategy(A, POW)
        A.locator('[data-testid="stMain"] [role="tab"]').filter(has_text="Notes & research").first.click(); idle(A)
        log("S-B8 power strategy did not receive the balanced finding", "Next targets" not in main_text(A))
        open_strategy(A, BAL)
        for q, want in (("What weaknesses does my strategy have?", "Biggest gap"),
                        ("Am I focusing too much on power?", "over-weighted"),
                        ("Who should I move higher?", "Fit rank")):
            a, _ = ask(A, q, "Draft Strategy")
            log(f"S-6 '{q}' answered from the strategy", want in a and "Try “Compare" not in a)
        a, _ = ask(A, "What filters should I use?", "Draft Strategy")
        log("S-6 filters on a page without filters → Trends setup", "no stat filters" in a)
        nav(A, "Valuation")
        a, _ = ask(A, "Should I increase the trend weight?", "Valuation")
        log("S-C1 Valuation weights advice", "Current" in a and "Trend" in a and "Recommendation" in a)
        a, _ = ask(A, "Who are the best values right now?", "Valuation")
        log("S-C2 'right now' on Valuation = the page's list", "Valuation Score" in a and "current MLB" not in a)
    guarded("scenario_b", scenario_b)

    # ---------------- account isolation (qa_other) ----------------
    def isolation():
        ctx2 = br.new_context(viewport={"width": 1366, "height": 900})
        B = ctx2.new_page()
        B.goto(APP, wait_until="domcontentloaded"); idle(B, 240)
        log("B signs in (qa_other)", sign_in(B, "other"))
        a, _ = ask(B, "What findings did I save about Francisco Lindor?", "Home")
        log("S-H1 other account never sees A's finding", "Rank " not in a and BAL not in a)
        a, _ = ask(B, "Which one should I rank higher?", "Home")
        log("S-H2 other account has no conversation from A", "Elly De La Cruz" not in a)
        ctx2.close()
    guarded("isolation", isolation)

    # ---------------- phone ----------------
    def phone():
        ctx3 = br.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        P = ctx3.new_page()
        P.goto(APP, wait_until="domcontentloaded"); idle(P, 240)
        exp = P.locator('.st-key-ami_phone_entry [data-testid="stExpander"] summary').first
        exp.click(); idle(P)
        P.locator('.st-key-m_ami_assistant_form textarea').first.fill("Compare Francisco Lindor and Elly De La Cruz")
        P.locator('.st-key-m_ami_ask_btn button').first.click()
        idle(P, 240); time.sleep(1)
        over = P.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        log("S-G3 phone: answer with table, no horizontal overflow", over <= 2, overflow_px=over)
        chips = P.locator('.st-key-ami_phone_entry [class*="st-key-m_ami_followup_"] button')
        log("S-G4 phone: follow-up chips visible", chips.count() > 0, chips=chips.count())
        shot(P, "g3_phone_answer")
        ctx3.close()
    guarded("phone", phone)

    guarded("cleanup", lambda: cleanup(A))
    ctx.close(); br.close()

save()
fails = [s for s in R["steps"] if not s["ok"]]
print(f"SUMMARY {len(R['steps']) - len(fails)}/{len(R['steps'])} passed")
sys.exit(1 if fails else 0)
