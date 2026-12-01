# AMI A5: conversational Draft Strategy coach — design note (2026-11-28)

**Status:** implemented on `feature/ami-a5-strategy-coach` (stacked on A3 `586b5bd` and A4 `d88ea99`, from Dev
`45d2d2d`). Unit-tested; **not yet browser-verified**. Nothing deployed.

## 1. Can the existing quick-answer system handle strategic objectives?

The existing AMI is a deterministic pipeline: `Router` (intent + entity extraction with regexes and the player
index) → read-only tools in `ami_assistant/tools` → `DeterministicProvider` templates. It answers well-formed
factual questions (compare, trends, leaderboards, valuation, my-strategy lookups, fantasy team questions).

For goals such as "I want to draft power hitters", "a speed-focused team", "balanced production without
sacrificing batting average", "undervalued young players", "scarce positions early" or "around my league's
categories" it falls short:

- **Routing** picks *one* intent per question. A goal is not a question about one player or stat; it fell to the
  generic `draft_strategy` advice intent or to a stat leaderboard.
- **Composition** renders one tool result. A goal needs several sources merged (leaders over recent seasons,
  improving players, the valuation board), explained, and turned into next steps.
- **Memory** keeps only the last subject (players, stats, years). A goal has to persist while the user moves
  between pages and asks unrelated research questions.
- **No write path.** The tool registry is read-only by design, so "add them to my strategy" could not be done.

Adding keyword answers would not fix this, so A5 adds a small framework instead.

## 2. The framework (what was built)

`ami_assistant/strategy_coach.py`:

- **Objective catalogue (data, not code).** Each `Objective` lists concepts (scored phrases, multi-word phrases
  weigh more), recommended categories, the ranking approach, which leaderboard / trend stats and whether the
  valuation board apply, trade-offs, a page-by-page research recipe (exact page, stat, window, toggle) and
  follow-up questions. Six objectives today: power, speed, balanced/AVG-safe, young & undervalued, positional
  scarcity, league-categories. **A new objective is a new catalogue entry**; no router changes.
- **Recognition.** A goal statement ("I want…", "build…", "focus on…", "help me…", "target…") plus concept
  evidence; questions about an existing strategy ("what's in my Power strategy?") and season-specific stat
  questions are excluded. Up to two objectives combine (e.g. power + average).
- **Candidates from the app's own data.** Through the existing read-only registry tools: `get_leaderboard`
  (recent three seasons, ≥600 AB), `get_trend_leaders` (improving), `get_player_valuation`. Results are merged
  into one ranked list with the reasons shown (e.g. "HR 141 over 2023–2025; Valuation Score 88"). Sleepers come
  from the Sleepers page (its list needs the page opened once); AMI says so rather than inventing one.
- **Coaching context (temporary).** `COACH_KEY` in the user's session: objectives, the strategy being built,
  candidates and how many were shown; 6-hour TTL; "stop coaching" clears it. The panel shows "Coaching: Power
  hitting → Power-Hitting (temporary — only what you confirm is saved)". It is in no persistence allowlist.
- **Follow-ups:** "show me more candidates", "where are we?", "add the top five (to my X strategy)" → an A4
  ranking proposal; "create a strategy called Power Hitters" → a new-strategy proposal (name, approach, category
  priorities); "save this finding" → an A3 proposal that defaults to the strategy being built.
- **Cross-page:** the coaching context and the conversation stay in the session, so on Trends, Compare Players
  or Valuation the user keeps asking questions and saving findings to the same strategy without restating the goal.
- **During a draft:** the saved strategy then feeds the existing draft tools (A1 strategy context, Draft Assistant
  approach/category priorities). A dedicated "who fits my plan now" draft-room step is a follow-up (see §4).

## 3. Free vs Pro

One Ask AMI for everyone. Objectives, guidance, page recipes and candidate research are ordinary research
(Free). Creating, saving to or editing a saved strategy goes through `draft_strategy_store._require_access` —
the same shared Pro gate as the Draft Strategy page (enforcement still OFF). A Free user asking to save gets the
gate's plain explanation; unrelated research is never blocked. No new subscription checks were added.

## 4. Options for more sophisticated reasoning (owner decision)

| Option | What it adds | Cost / risk |
|---|---|---|
| **A. Keep deterministic (current)** | Predictable, testable, free; every number traceable to a tool | Wording and goal coverage limited to the catalogue |
| **B. Richer catalogue + scoring** | More objectives (pitching, saves, risk profiles), league-weighted scoring from standings gaps | Engineering time only |
| **C. Local/open model behind `provider.AnswerProvider`** | Freer language understanding and composition; tools stay the only data source | Hosting/RAM (the hosted app is already memory-limited) |
| **D. Paid API model behind the same provider interface** | Best language quality; tool-calling over the existing registry | **Needs owner approval** (cost, data sent off-platform); must keep the read-only + confirmed-write rules |

**Recommendation:** ship A now, grow it with B (pitching objectives need a pitching projection pool first), and
evaluate C/D later behind the existing `AnswerProvider` seam, keeping tools as the only data source and every
write behind a confirmed proposal. No paid dependency was introduced.

## 5. Tests and remaining verification

- `tests/test_ami_a5_strategy_coach.py` (10): the owner's six objectives, non-objectives (A1 questions, stat
  questions, general advice), intake content and read-only tools, follow-ups, top-N → A4 proposal, create →
  confirmed save, cross-page default strategy, stop, Free-user guidance + Pro explanation.
- A1–A4 and safety suites unchanged (114 passing together); full AMI set: no new failures vs Dev.
- **Browser QA still needed** (QA project, QA accounts, desktop + phone): the panel's coaching caption, the
  confirmation box for each proposal kind, cross-page behaviour, sign-in/sign-out.
