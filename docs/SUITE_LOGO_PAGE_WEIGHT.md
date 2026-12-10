# Suite logo: keep the artwork out of the page text

For developers of Command Center, Music Practice Coach, Investment, Applied Intelligence, Future Lens and Baseball Explorer.
Written 2026-12-10 from measurements in Baseball Explorer. No other repository was changed.

## What to do

1. Take `suite_parent_brand.py` from Baseball branch `fix/suite-logo-page-weight` (commit `664c46d`). The public functions are
   unchanged.
2. In `.streamlit/config.toml`, set `enableStaticServing = true` under `[server]`. Without it nothing breaks and nothing
   improves: the helper embeds the picture as before.
3. Before switching it on, look through the repository's `static/` folder. Everything in it becomes readable by anyone who
   has the address. Check that no code writes to it.
4. Take the page-weight tests from `tests/test_suite_parent_brand.py`.
5. Check the hosted app: the logo is visible, and the request for `app/static/branding/daniel_ai_suite.png` returns 200.

## The defect

The helper put the approved logo (1,175,161 bytes) into a `st.markdown` block as base64 text: 1,567,396 characters on every
page. Streamlit's front end parses the markdown blocks again when the page refreshes. On a page that refreshes by itself
(`st.fragment(run_every=…)`), the browser did nothing else. A static page pays once, so the problem is easy to miss there.

## Measurements

Same cloud machine, one job at a time, Chromium. Baseball Dev `8ffee59` against the same code with only this fix.

| | Before | After |
|---|---|---|
| Waiting draft lobby, desktop: frames per second | 2 | 37 |
| Waiting draft lobby, phone size: frames per second | 2 | 33 |
| Waiting lobby: browser main thread busy | 100% | 51% |
| Waiting lobby: browser memory | 362 MB | 158 MB |
| Two people in the lobby: frames per second, each | 2 and 2 | 30 and 31 |
| Leaving the lobby page | 19.2 s | 11.1 s |
| Saved Draft Library: longest freeze | 550 ms | 183 ms |
| Data sent for the first page | 1,729 KB | 162 KB |
| Markdown text on a page | 1.68 million characters | 0.11–0.12 million |

Not improved: time until the first page is ready (30–31 s cold, 12 s warm) and opening the lobby (34 s). Those are server
time. Research pages that do not refresh by themselves ran at 60 frames per second before and after.

The logo looks the same: same file, 112 × 94 px in the sidebar. The browser loads the file once and then caches it.

## Who is affected

The same helper is in the development branches of all six repositories (Command Center `18e2adb` and the copies made from
it). It is not in either Suite sync script, so each copy must be changed. At the time of writing only Baseball and Music
served their static folder.

## Where it should live

Proposed, for the owner to decide: Command Center holds the original `suite_parent_brand.py`, its test and the artwork, and
the sync script copies them. Until then a fix in one repository does not reach the others.

## Preventing it

- The tests fail when the rendered logo block is larger than a few kilobytes while static files are served.
- Rule: a picture over about 30 KB goes in by address, not as base64 in markdown. Large CSS goes in once per page.
- Symptom to recognise: buttons that need many seconds or several clicks only on pages with a `run_every` fragment, while the
  server log shows the click handled quickly.

## Still open

- The fix has not been seen on Streamlit Community Cloud yet. It is checked on our test server only.
- Baseball, smaller: the AMI emblem (26 KB) is embedded two or three times, the player-photo CSS (4 KB) six or more times,
  and the main stylesheet (31 KB) is part of every refresh. They account for part of the 51% that remains in the lobby.
