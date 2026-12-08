# Player photos during the MLB lockout — sources evaluated (2026-12-08)

**Situation.** img.mlbstatic.com returns one identical generic image for every player id (checked 2026-12-08;
public report: MLB removed player likenesses from its sites when the 2026 lockout began). The app's id lookup is
correct; the images are withheld at the source.

**What the app does now** (`feature/player-photo-placeholders`): a cached check (two known players' images compared
every 6 hours) switches every headshot to an **initials + position badge** while MLB withholds photos, and back to MLB
photos automatically when they differ again. Override: `BASEBALL_PLAYER_PHOTOS=auto|mlb|initials`. No third-party
images are used.

## Alternatives

| Source | Coverage (measured 2026-12-08) | Identity match | Licence / commercial use | Cost | Caching | Attribution | Verdict |
|---|---|---|---|---|---|---|---|
| **Wikimedia Commons via Wikidata** (property P3541 = MLB player id → P18 image) | 2025 hitters: 88% on Wikidata, **74% with a photo** (sample 200); all 2025 players 57%; 12/12 stars | Exact by MLB id (no name matching) | Per-file free licences (CC BY, CC BY-SA, public domain) allow commercial reuse **of the photo**; they do **not** grant the player's publicity/personality rights — a commercial app showing players' likenesses during a dispute over likenesses needs a legal decision | Free | Allowed (thumbnails via the Commons API), keeping licence + attribution | **Required per image** (author, licence, link) — needs an attribution line/tooltip in the UI | Possible, **only after the owner decides the publicity-rights question**; also: not headshots (action shots, group photos, e.g. "posing with …", varied crops), uneven age/quality |
| ESPN / Yahoo / CBS headshot CDNs | High | Needs their own ids | Their terms don't permit reuse | — | No | — | **Rejected** (unauthorised) |
| Licensed photo / data providers (Getty, Imagn, AP; SportsDataIO / Sportradar headshot feeds) | High | Provider ids mapped to MLB ids | Licensed (MLBPA group licensing for player likeness usually separate) | Paid subscription | Per contract | Per contract | Not pursued (no paid service without approval) |
| MLB (img.mlbstatic.com) | Restored automatically | Exact | MLB's terms, as before | Free | As before | — | Kept; returns when MLB serves photos |

## Recommendation

Keep the initials badges (shipped on the branch) — they tell players apart and need no permissions. If photos are
wanted before MLB restores them, the only free option is Wikimedia Commons, and it needs: (1) the owner's decision on
showing player likenesses commercially while MLB/MLBPA withhold them, (2) a per-image attribution line, (3) a crop
step (many images aren't headshots). Not implemented.
