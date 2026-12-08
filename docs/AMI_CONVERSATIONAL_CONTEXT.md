# AMI conversational context (owner assignment 2026-12-07)

Branch `feature/ami-conversational-context` (from Dev `b6c47ed`). Separate branches:
- `feature/draft-strategy-selection-simplify`: the draft-room strategy controls;
- `infra/bb-cloud-testing`: the cloud test VM toolkit.

## Why AMI showed the right context but didn't use it

The context line ("Trend Value · Francisco Lindor · last 4 seasons · OPS · strategy Good balanced lineup") was built
by `context.py` for **display only**. The answering paths never consulted it for intent:

- **No page-settings intent.** "What min filters should I use?" matched no route, so it fell through to the generic
  "Try 'Compare Aaron Judge and Juan Soto'…" clarification.
- **The selected strategy was a name, not a profile.** Its goal, approach and category priorities never shaped answers.
- **Conversation memory kept only the last stat answer's player ids.** As a result:
  - "he" after a coaching or profile answer, and first names like "Elly", were unresolved;
  - "which one should I rank higher?" was read as a saved-strategy lookup;
  - "save that finding" without the word "strategy" was refused as an action.
- **Temporary AMI state was not tied to the account**, so it survived sign-out or an account switch in the same
  browser.

## Architecture now

```
question ──► owner check (AMI temp state belongs to this account)
         ──► references: he / Elly / the other player / the first three / which one … → names (+ "I took …")
         ──► active strategy: "my queue" / bare "save that finding" → the selected Draft Strategy
         ──► rank_between (two players + "rank higher / better fit")
         ──► existing pipeline: save proposals → page settings → draft coach → strategy coach → router/tools
         ──► research focus updated (players discussed, last pair, last list, recommendation, strategy, owner)
```

### Components

| Piece | Role |
|---|---|
| `page_contract.py` | Per-page **control contract**: real labels, session keys, supported values and ranges, defaults, and where each control lives. Covers Trend Value, Valuation, Leaderboards, Career Totals, Historical Explorer and Comparison Tool. AMI reads only these keys. |
| `page_advisor.py` | A settings question is an **advice cue plus a control concept of the current page**. Answers are computed from the app's data: pool sizes per threshold, the selected player's window totals, a BA floor from the pool median, the 3/4/5 window trade-off, and Valuation weights. It says so when a control (e.g. PA) doesn't exist, and never changes a setting. |
| `strategy_context.py` | One `StrategyProfile` per question: the editor's selected strategy (id, name, approach, categories) plus the temporary coaching goal. An inferred goal is labelled as inferred. |
| `conversation.py` | Research focus inside the (session-only) conversation: discussed players, last pair, last list, recommendation, strategy id, owner hash. |
| `references.py` | Rewrites natural references to names before routing. Asks a focused question when "him" is genuinely ambiguous. A page's selected player wins right after the user navigates to that page. |
| `rank_between.py` | "Which one should I rank higher / fits my strategy better" from the last three seasons, weighted by the strategy's categories (AVG counts double when the strategy protects it). The saved finding is a one-line numeric summary. |
| `owner.py` | AMI temp state is dropped when a different account asks. "New conversation" clears temporary context only; saved strategies, findings and notes are untouched. |
| `present.py` + `ui.py` | Panel layout and controls:<br>- a short bold verdict is drawn as a heading; the interpretation line and data notes are small;<br>- long notes fold away, but the first stays visible;<br>- tables scroll inside the answer;<br>- follow-up and suggestion chips: outlined, 44 px, hover/pressed/focus states, auto-ask, 3 s duplicate guard. |
| `suite_voice_input.py` + component | Browser-native speech → editable text. See the next section. |

Pending confirmations stay bound to the account, strategy id, player and operation they were built for. A strategy
switch before Save still writes to the original strategy, as shown in the proposal box.

## Voice input

Reused from Music Practice Coach (`ami_voice_input`, Music dev `7afa1910`) and generalised as `suite_voice_input` for
any suite app, with an app-specific `normalizer`.

**How it works**
- The browser's own `SpeechRecognition` / `webkitSpeechRecognition` produces **text only**.
- The text is appended to the existing question box (now a 3-line text area) and **never submitted**.
- Undo puts the box back exactly as it was.
- Stale transcripts and duplicates are dropped.

**Edge cases handled**
- Permission denied, missing microphone, no speech, network failure, unsupported browser, and a non-https page.
- Android's one-shot recognizer is restarted between phrases.
- There is a 60 s listening limit.
- Listening stops when the page is hidden.

**Privacy.** The recognizer may send audio to the browser vendor's speech service (Chrome: Google; Safari: Apple
Siri/Dictation; Edge: Microsoft). AMI receives only the text. The panel says this under the microphone. No audio is
stored, and no paid API is used.

**Kill switch:** `BASEBALL_AMI_VOICE=0`.

| Browser | Expected support (vendor documentation) | Verified for Baseball |
|---|---|---|
| Desktop Chrome | yes (Google speech service) | not yet with real speech (Music: owner verified on desktop Chrome, localhost) |
| Microsoft Edge | API present; Music found empty results with a fake audio file | no |
| Android Chrome | yes (one-shot, restarted) | no — needs https (hosted Dev) and a real phone |
| iPhone Safari | yes when Siri & Dictation are enabled | no — needs https and a real iPhone |
| Firefox | no `SpeechRecognition` → "isn't available in this browser" message | no |

Cloud tests use a **mocked** `SpeechRecognition` (Playwright init script). Chrome on Windows and on Linux ignores fake
audio files for speech recognition (Music's finding), so real speech has to be checked by a person on real devices
after a hosted deploy.

## Optional language-model assistance — proposal, not enabled

**Deterministic layer today:** routing, references and the statistics tools; answers on these pages cost nothing.

**Where an LLM would add value:**
- interpreting unusual phrasings and multi-part questions;
- choosing which tools to call;
- writing a short explanation around the tool results.

**What stays deterministic:**
- every number still comes from the app's tools;
- the LLM never sees credentials, and gets no account data beyond the question, the context line and tool results;
- mutations still need the existing confirmed proposals.

**Proposed shape**
- Only when the deterministic router returns `clarify` (or low confidence), send the question, the context contract,
  the research focus and the tool schemas to a model that picks tools (`strict` tool definitions).
- The app runs the tools and composes the answer. The model may rephrase it, but numbers are copied from tool output
  and checked.
- Quick Answer stays deterministic and instant whenever the router is confident.

**Estimated cost per escalated question** (≈3k cached prompt + 1.5k new input + 300 output tokens, plus thinking):

| Model | List price (input / output per 1M tokens) | ≈ per question | 1,000 questions |
|---|---|---|---|
| Claude Haiku 5.5 (`claude-haiku-5-5`) | $0.10 / $0.50 | ≈ $0.0003–0.0006 | ≈ $0.30–0.60 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | $2 / $10 (cache reads $0.10) | ≈ $0.006–0.01 | ≈ $6–10 |
| Claude Opus 5.5 (`claude-opus-5-5`) | $4 / $20 (cache reads $0.20) | ≈ $0.013–0.02 | ≈ $13–20 |

**Safeguards**
- a per-user daily cap (e.g. 50 escalations);
- a monthly spend ceiling with a kill switch;
- a Pro-only option;
- usage logged without question text;
- a deterministic fallback on any API error or refusal.

**Privacy.** The question text, page context and tool outputs go to Anthropic's API. No secrets, emails or other
accounts' data are sent.

**Needs the owner's approval** before any key, spend or code. Recommended first step: log which questions end in
`clarify` for a week to measure how often escalation would happen.

## Known limitations (2026-12-07)

**Page coverage**
- Page contracts cover six research pages. Settings advice for Sleepers, Draft Assistant, Lineup Assistant, Waiver
  Wire and Trade Center still goes through their existing intents. Their controls are not yet in a contract.
- The Comparison Tool's default compares full careers, which misleads for short careers (Elly De La Cruz 3 seasons vs
  Lindor 11). `rank_between` uses the last 3 seasons; the compare tool itself is unchanged.

**Conversation and persistence**
- Research focus is per browser session: it survives page changes, not a full reload (it isn't saved to the cloud).
  Saved strategies, findings and notes persist as before.
- Nickname resolution covers first names and in-focus players. Arbitrary nicknames ("Vladdy") are not mapped.
- The strategy profile infers the goal from the strategy's name, approach and categories when no coaching goal is
  active. Explicit goals per strategy would need a new saved field.
