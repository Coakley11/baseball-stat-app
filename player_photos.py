"""Shared player headshot resolution and rendering for Baseball App modules."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

MLB_HEADSHOT_URL = (
    "https://img.mlbstatic.com/mlb-photos/image/upload/"
    "d_people:generic:headshot:83:current.png/w_{size},q_auto:best/"
    "v1/people/{mlbam_id}/headshot/silo/current.png"
)

_CACHE_FILENAME = "player_mlbam_cache.json"

# ---------------------------------------------------------------------------------------------------- photo source
# 2026 MLB lockout: img.mlbstatic.com serves the same generic home-plate image for every player id (checked
# 2026-12-08). Showing that image for every player says nothing, so while MLB withholds photos each player gets an
# initials + position badge instead. The MLB id lookup and URLs are kept: when MLB serves real photos again the
# automatic check sees different images for different players and photos come back without a code change.
#   BASEBALL_PLAYER_PHOTOS = auto (default) | mlb (always MLB URLs) | initials (always badges)
PHOTO_MODE_ENV = "BASEBALL_PLAYER_PHOTOS"
_PROBE_IDS = (592450, 660271)  # Aaron Judge, Shohei Ohtani: two players whose real photos always differ
_PROBE_TTL_SEC = 6 * 3600
_PROBE_FILE = "player_photo_source.json"  # last result, so a restart starts from the known state
# Until the first check answers, assume photos are withheld: a badge is harmless if MLB is serving photos again
# (the check switches them on within seconds), while MLB's one generic image for everyone is not (cloud QA
# photos-dev-cand: the first page after a server start showed it).
_probe_state: dict[str, Any] = {"t": 0.0, "generic": True, "loaded": False, "running": False}
_probe_lock = __import__("threading").Lock()


def _probe_mlb_generic() -> bool | None:
    """True when MLB serves byte-identical images for two different players (photos withheld), False when they
    differ, None when MLB couldn't be reached (the last known answer stays)."""
    import hashlib
    import urllib.request

    digests = []
    for pid in _PROBE_IDS:
        try:
            req = urllib.request.Request(MLB_HEADSHOT_URL.format(size=60, mlbam_id=pid),
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=3) as resp:  # noqa: S310 - fixed https MLB host
                digests.append(hashlib.md5(resp.read()).hexdigest())  # noqa: S324 - equality check only
        except Exception:
            return None
    return len(digests) == 2 and digests[0] == digests[1]


def _probe_path() -> Path:
    return app_base_dir() / "data" / _PROBE_FILE


def _load_probe_file() -> None:
    try:
        raw = json.loads(_probe_path().read_text(encoding="utf-8"))
        _probe_state["t"] = float(raw.get("t") or 0.0)
        _probe_state["generic"] = bool(raw.get("generic"))
    except Exception:
        pass


def _refresh_probe_in_background() -> None:
    """At most one check at a time, off the page's thread: a page never waits for MLB (owner 2026-12-08)."""
    import threading
    import time

    with _probe_lock:
        if _probe_state["running"]:
            return
        _probe_state["running"] = True

    def run() -> None:
        result = None
        try:
            result = _probe_mlb_generic()
        finally:
            with _probe_lock:
                if result is not None:
                    _probe_state["generic"] = bool(result)
                _probe_state["t"] = time.time()
                _probe_state["running"] = False
            try:
                _probe_path().parent.mkdir(parents=True, exist_ok=True)
                _probe_path().write_text(json.dumps({"t": _probe_state["t"], "generic": _probe_state["generic"]}),
                                         encoding="utf-8")
            except Exception:
                pass

    threading.Thread(target=run, name="mlb-photo-check", daemon=True).start()


def mlb_photos_withheld() -> bool:
    """Whether to show initials badges instead of MLB URLs: an env override, else the last check's answer. A check
    older than 6 hours is refreshed in the background (two small images); this call never waits for the network."""
    import os
    import sys
    import time

    mode = str(os.environ.get(PHOTO_MODE_ENV) or "auto").strip().lower()
    if mode == "mlb":
        return False
    if mode == "initials":
        return True
    if "pytest" in sys.modules and os.environ.get("BASEBALL_PHOTO_PROBE") != "1":
        return False  # tests never touch the network; they set the mode explicitly
    if not _probe_state["loaded"]:
        _probe_state["loaded"] = True
        _load_probe_file()
    if time.time() - float(_probe_state["t"]) > _PROBE_TTL_SEC:
        _refresh_probe_in_background()
    return bool(_probe_state["generic"])


_BADGE_COLORS = ("#1e3a5f", "#24557a", "#2f5d50", "#5b4b8a", "#7a4b2a", "#3f4a5a", "#6b2f3f", "#2d4f6b")


def initials_from_name(name: str | None) -> str:
    parts = [p for p in re.split(r"[\s.]+", str(name or "").strip()) if p and p.lower() not in ("jr", "sr", "ii", "iii", "iv")]
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


def initials_badge_url(name: str | None, position: str | None = None) -> str:
    """A self-contained SVG data URI: the player's initials, his position underneath, on a colour picked from the
    name (stable, so the same player always looks the same). No network, no third-party image."""
    import hashlib
    import urllib.parse

    ini = html.escape(initials_from_name(name))
    pos = html.escape(str(position or "").strip().upper()[:5])
    color = _BADGE_COLORS[int(hashlib.md5(str(name or "").encode("utf-8")).hexdigest(), 16) % len(_BADGE_COLORS)]  # noqa: S324
    y = "47" if pos else "50"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
           f'<circle cx="50" cy="50" r="50" fill="{color}"/>'
           f'<text x="50" y="{y}" dy=".35em" text-anchor="middle" font-family="Helvetica,Arial,sans-serif" '
           f'font-size="36" font-weight="700" fill="#ffffff">{ini}</text>'
           + (f'<text x="50" y="76" text-anchor="middle" font-family="Helvetica,Arial,sans-serif" font-size="15" '
              f'font-weight="600" fill="#dbe7f5">{pos}</text>' if pos else "")
           + "</svg>")
    return "data:image/svg+xml;utf8," + urllib.parse.quote(svg, safe="")
_PEOPLE_PHOTO_COLS = ("playerID", "nameFirst", "nameLast", "birthYear", "bbrefID", "retroID")


def _normalize_name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


# Built-in Lahman playerID → MLBAM map for common modern players (works without API/cache).
_KNOWN_MLBAM_BY_PLAYER_ID: dict[str, int] = {
    "harpebr03": 547180,  # Bryce Harper
    "troutmi01": 545361,  # Mike Trout
    "freemfr01": 518692,  # Freddie Freeman
    "pujolal01": 405395,  # Albert Pujols
    "sotodo01": 665742,   # Juan Soto
    "bettsmo01": 605141,  # Mookie Betts
    "judgeaa01": 592450,  # Aaron Judge
    "acunaro01": 660670,  # Ronald Acuña Jr.
    "oneiltr01": 656941,  # Tyler O'Neill
    "goldspau01": 502671, # Paul Goldschmidt
    "arenano01": 571448,  # Nolan Arenado
    "machama01": 592518,  # Manny Machado
    "tatisfe02": 665487,  # Fernando Tatis Jr.
    "guerrvl02": 665489,  # Vladimir Guerrero Jr.
    "bichetb01": 666182,  # Bo Bichette
    "alonspe01": 624413,  # Pete Alonso
    "deverra01": 646240,  # Rafael Devers
    "lindofr01": 596019,  # Francisco Lindor
    "seagerco01": 608369,  # Corey Seager
    "turneju01": 607208,  # Justin Turner
    "stantmi03": 519317,  # Giancarlo Stanton
    "kershcl01": 477132,  # Clayton Kershaw
    "degromj01": 594798,  # Jacob deGrom
    "colege01": 543037,   # Gerrit Cole
    "schmima01": 592191,  # Max Scherzer
    "verlaju01": 453286,  # Justin Verlander
}

# Normalized full-name keys for players when only a display name is available.
_KNOWN_MLBAM_BY_NAME: dict[str, int] = {
    _normalize_name_key(name): mlbam
    for name, mlbam in {
        "Bryce Harper": 547180,
        "Mike Trout": 545361,
        "Freddie Freeman": 518692,
        "Albert Pujols": 405395,
        "Juan Soto": 665742,
        "Mookie Betts": 605141,
        "Aaron Judge": 592450,
        "Ronald Acuna Jr.": 660670,
        "Ronald Acuña Jr.": 660670,
        "Paul Goldschmidt": 502671,
        "Nolan Arenado": 571448,
        "Manny Machado": 592518,
        "Fernando Tatis Jr.": 665487,
        "Vladimir Guerrero Jr.": 665489,
        "Pete Alonso": 624413,
        "Francisco Lindor": 596019,
        "Giancarlo Stanton": 519317,
    }.items()
}


def _seed_mlbam_id(
    *,
    player_id: str | None = None,
    full_name: str | None = None,
) -> int | None:
    pid = str(player_id or "").strip().lower()
    if pid and pid in _KNOWN_MLBAM_BY_PLAYER_ID:
        return _KNOWN_MLBAM_BY_PLAYER_ID[pid]
    name_key = _normalize_name_key(full_name or "")
    if name_key and name_key in _KNOWN_MLBAM_BY_NAME:
        return _KNOWN_MLBAM_BY_NAME[name_key]
    return None


def app_base_dir() -> Path:
    return Path(__file__).resolve().parent


def mlb_headshot_url(mlbam_id: int | str | None, *, size: int = 120) -> str | None:
    if mlbam_id is None:
        return None
    text = str(mlbam_id).strip()
    if not text or text == "nan":
        return None
    try:
        pid = int(float(text))
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    return MLB_HEADSHOT_URL.format(size=max(40, min(int(size), 400)), mlbam_id=pid)


def _cache_path(base_dir: Path | str | None = None) -> Path:
    root = Path(base_dir) if base_dir is not None else app_base_dir()
    return root / "data" / _CACHE_FILENAME


def _load_mlbam_cache(base_dir: Path | str | None = None) -> dict[str, int]:
    path = _cache_path(base_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for key, val in raw.items():
        try:
            out[str(key)] = int(val)
        except (TypeError, ValueError):
            continue
    return out


def _save_mlbam_cache(cache: dict[str, int], base_dir: Path | str | None = None) -> None:
    path = _cache_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


_PEOPLE_LOOKUP_MEMO: dict[str, tuple[int, pd.DataFrame]] = {}


def load_people_photo_lookup(base_dir: Path | str | None = None) -> pd.DataFrame:
    """Lahman People.csv slice used for playerID → name / birthYear resolution.

    Memoized per file version: every recommendation card resolved its photo
    through a fresh read_csv of People.csv on every Live Draft run. Callers only
    read the returned frame.
    """
    root = Path(base_dir) if base_dir is not None else app_base_dir()
    path = root / "People.csv"
    if not path.is_file():
        return pd.DataFrame(columns=list(_PEOPLE_PHOTO_COLS))
    try:
        version = path.stat().st_mtime_ns
    except OSError:
        version = -1
    memo = _PEOPLE_LOOKUP_MEMO.get(str(path))
    if memo is not None and memo[0] == version:
        return memo[1]
    people = _read_people_photo_lookup(path)
    _PEOPLE_LOOKUP_MEMO[str(path)] = (version, people)
    return people


def _read_people_photo_lookup(path: Path) -> pd.DataFrame:
    try:
        people = pd.read_csv(path, usecols=lambda c: c in _PEOPLE_PHOTO_COLS, low_memory=False)
    except (OSError, ValueError):
        try:
            people = pd.read_csv(path, low_memory=False)
        except OSError:
            return pd.DataFrame(columns=list(_PEOPLE_PHOTO_COLS))
        keep = [c for c in _PEOPLE_PHOTO_COLS if c in people.columns]
        people = people[keep].copy()
    if "playerID" not in people.columns:
        return pd.DataFrame(columns=list(_PEOPLE_PHOTO_COLS))
    people["playerID"] = people["playerID"].astype(str).str.strip()
    if "nameFirst" in people.columns and "nameLast" in people.columns:
        people["fullName"] = (
            people["nameFirst"].fillna("").astype(str).str.strip()
            + " "
            + people["nameLast"].fillna("").astype(str).str.strip()
        ).str.strip()
    return people


def _lookup_people_row(
    *,
    player_id: str | None = None,
    full_name: str | None = None,
    people_df: pd.DataFrame | None = None,
    base_dir: Path | str | None = None,
) -> dict[str, Any]:
    df = people_df if people_df is not None else load_people_photo_lookup(base_dir)
    if df is None or df.empty:
        return {}
    pid = str(player_id or "").strip()
    if pid and "playerID" in df.columns:
        match = df[df["playerID"].astype(str).str.strip().eq(pid)]
        if not match.empty:
            return match.iloc[0].to_dict()
    name = str(full_name or "").strip()
    if name and "fullName" in df.columns:
        exact = df[df["fullName"].astype(str).str.strip().eq(name)]
        if not exact.empty:
            return exact.iloc[0].to_dict()
        key = _normalize_name_key(name)
        if key:
            norm = df["fullName"].astype(str).map(_normalize_name_key)
            fuzzy = df[norm.eq(key)]
            if not fuzzy.empty:
                return fuzzy.iloc[0].to_dict()
    return {}


def _search_mlbam_via_api(full_name: str, birth_year: int | None = None) -> int | None:
    import urllib.parse
    import urllib.request

    query = urllib.parse.urlencode({"names": full_name, "hydrate": "currentTeam"})
    url = f"https://statsapi.mlb.com/api/v1/people/search?{query}"
    try:
        with urllib.request.urlopen(url, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    people = payload.get("people") if isinstance(payload, dict) else None
    if not isinstance(people, list) or not people:
        return None
    candidates: list[tuple[int, dict[str, Any]]] = []
    for person in people:
        if not isinstance(person, dict):
            continue
        pid = person.get("id")
        try:
            mlbam = int(pid)
        except (TypeError, ValueError):
            continue
        candidates.append((mlbam, person))
    if not candidates:
        return None
    if birth_year is not None and len(candidates) > 1:
        by_year = [
            (mlbam, p)
            for mlbam, p in candidates
            if str(p.get("birthDate") or "").startswith(str(int(birth_year)))
        ]
        if len(by_year) == 1:
            return by_year[0][0]
    return candidates[0][0]


def _cache_lookup(
    cache: dict[str, int],
    *,
    player_id: str | None = None,
    full_name: str | None = None,
) -> int | None:
    pid = str(player_id or "").strip()
    if pid and pid in cache:
        return cache[pid]
    name_key = _normalize_name_key(full_name or "")
    if name_key:
        by_name = cache.get(f"name:{name_key}")
        if by_name is not None:
            return int(by_name)
    return None


def _cache_store(
    cache: dict[str, int],
    mlbam_id: int,
    *,
    player_id: str | None = None,
    full_name: str | None = None,
) -> None:
    pid = str(player_id or "").strip()
    if pid:
        cache[pid] = mlbam_id
    name_key = _normalize_name_key(full_name or "")
    if name_key:
        cache[f"name:{name_key}"] = mlbam_id


def resolve_mlbam_id(
    *,
    player_id: str | None = None,
    full_name: str | None = None,
    mlbam_id: int | str | None = None,
    birth_year: int | None = None,
    people_df: pd.DataFrame | None = None,
    base_dir: Path | str | None = None,
    use_api: bool = True,
) -> tuple[int | None, str]:
    """Resolve a Lahman playerID or name to an MLBAM person id (cached)."""
    if mlbam_id is not None:
        try:
            resolved = int(float(str(mlbam_id).strip()))
            if resolved > 0:
                return resolved, "mlbam_column"
        except (TypeError, ValueError):
            pass

    pid = str(player_id or "").strip()
    row = _lookup_people_row(
        player_id=pid or None,
        full_name=full_name,
        people_df=people_df,
        base_dir=base_dir,
    )
    if not pid and row.get("playerID"):
        pid = str(row["playerID"]).strip()

    name = str(full_name or row.get("fullName") or "").strip()

    seeded = _seed_mlbam_id(player_id=pid or None, full_name=name)
    if seeded:
        return seeded, "seed_map"

    cache = _load_mlbam_cache(base_dir)
    cached = _cache_lookup(cache, player_id=pid or None, full_name=name)
    if cached:
        return cached, "cache"

    if not use_api or not name:
        return None, "placeholder_no_mlbam_id"

    by = birth_year
    if by is None and row.get("birthYear") is not None:
        try:
            by = int(float(row["birthYear"]))
        except (TypeError, ValueError):
            by = None

    found = _search_mlbam_via_api(name, by)
    if found:
        _cache_store(cache, found, player_id=pid or None, full_name=name)
        _save_mlbam_cache(cache, base_dir)
        return found, "api_lookup"
    return None, "placeholder_no_mlbam_id"


def _scalar_row_value(row: Any, *keys: str) -> Any:
    """Read a row field as a scalar — never return a Series (duplicate columns)."""
    if row is None or not hasattr(row, "get"):
        return None
    for key in keys:
        try:
            val = row.get(key)
        except Exception:
            val = None
        if val is None:
            continue
        if isinstance(val, pd.Series):
            non_null = val.dropna()
            val = non_null.iloc[0] if not non_null.empty else None
        elif isinstance(val, pd.DataFrame):
            if val.empty:
                continue
            col0 = val.iloc[:, 0]
            non_null = col0.dropna()
            val = non_null.iloc[0] if not non_null.empty else None
        if val is None or (isinstance(val, float) and pd.isna(val)):
            continue
        text = str(val).strip()
        if text and text.lower() != "nan":
            return val
    return None


def get_player_photo_info(
    *,
    player_id: str | None = None,
    full_name: str | None = None,
    mlbam_id: int | str | None = None,
    row: Any = None,
    people_df: pd.DataFrame | None = None,
    base_dir: Path | str | None = None,
    use_api: bool = True,
    image_size: int = 120,
) -> dict[str, Any]:
    """Return headshot URL and identity fields for a player."""
    if row is not None:
        if player_id is None:
            raw_id = _scalar_row_value(row, "playerID", "player_id")
            player_id = str(raw_id).strip() if raw_id is not None else None
            if not player_id:
                player_id = None
        if full_name is None:
            raw_name = _scalar_row_value(row, "fullName", "Player")
            full_name = str(raw_name).strip() if raw_name is not None else None
            if not full_name:
                full_name = None
        if mlbam_id is None:
            for col in ("MLBAM ID", "mlbam_id", "mlbamId"):
                val = _scalar_row_value(row, col)
                if val is not None and str(val).strip() not in ("", "nan"):
                    mlbam_id = val
                    break

    resolved, resolve_source = resolve_mlbam_id(
        player_id=player_id,
        full_name=full_name,
        mlbam_id=mlbam_id,
        people_df=people_df,
        base_dir=base_dir,
        use_api=use_api,
    )
    url = mlb_headshot_url(resolved, size=image_size) if resolved else None
    fallback_reason = resolve_source if url else resolve_source
    position = None
    if row is not None:
        raw_pos = _scalar_row_value(row, "Primary Position", "Pos", "position", "Position", "POS")
        position = str(raw_pos).strip() if raw_pos is not None and str(raw_pos).strip() not in ("", "nan") else None
    kind = "mlb" if url else "none"
    mlb_url = url
    if url and mlb_photos_withheld():
        # MLB serves one generic image for everyone: a badge that tells players apart instead (2026 lockout).
        url, kind, fallback_reason = initials_badge_url(full_name, position), "initials", "mlb_photos_withheld"
    elif not url and str(full_name or "").strip():
        # No MLB id found: the player's initials rather than the same ⚾ for everyone (owner 2026-12-08).
        url, kind = initials_badge_url(full_name, position), "initials"
    return {
        "player_id": str(player_id or "").strip() or None,
        "full_name": str(full_name or "").strip() or None,
        "mlbam_id": resolved,
        "headshot_url": url,
        # "Has a photo source" = an MLB id was resolved (callers retry the id lookup when False).
        "has_photo": bool(mlb_url),
        "photo_kind": kind,
        "mlb_headshot_url": mlb_url,
        "resolve_source": resolve_source,
        "fallback_reason": fallback_reason,
    }


def _safe_markdown(st: Any, body: str, *, allow_html: bool = True) -> None:
    if allow_html:
        try:
            st.markdown(body, unsafe_allow_html=True)
            return
        except TypeError:
            pass
    st.markdown(body)


def inject_player_photo_styles(st: Any) -> None:
    _safe_markdown(
        st,
        """
        <style>
        .bb-player-photo-wrap {
            display: flex;
            align-items: center;
            gap: 14px;
            margin: 8px 0 14px 0;
        }
        .bb-player-photo {
            width: 96px;
            height: 96px;
            border-radius: 50%;
            object-fit: cover;
            border: 2px solid rgba(26, 95, 191, 0.35);
            background: #e8eef5;
            flex-shrink: 0;
        }
        .bb-player-photo-sm {
            width: 72px;
            height: 72px;
        }
        .bb-player-photo-xs {
            width: 56px;
            height: 56px;
        }
        .bb-player-photo-title {
            font-size: 1.35rem;
            font-weight: 800;
            line-height: 1.15;
            margin: 0;
        }
        .bb-player-photo-sub {
            font-size: 0.9rem;
            color: #5a6472;
            margin-top: 4px;
        }
        .ld-rec-card-header {
            display: flex;
            gap: 12px;
            align-items: flex-start;
            margin-bottom: 6px;
        }
        .ld-rec-card-photo img {
            width: 64px;
            height: 64px;
            border-radius: 50%;
            object-fit: cover;
            border: 2px solid rgba(26, 95, 191, 0.25);
            background: #edf2f7;
        }
        .ld-rec-card-meta {
            flex: 1;
            min-width: 0;
        }
        .ld-rec-stat-line {
            font-size: 0.82rem;
            color: #334155;
            margin: 2px 0 4px 0;
        }
        .ld-rec-stat-line.ld-stat-chips {
            display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px; margin: 4px 0 6px 0;
        }
        .ld-stat-kicker {
            font-size: 0.68rem; font-weight: 800; letter-spacing: 0.06em; text-transform: uppercase;
            color: #64748b; margin-right: 2px;
        }
        .ld-stat-chip {
            display: inline-flex; align-items: baseline; gap: 3px; padding: 1px 7px; border-radius: 6px;
            background: #f1f5f9; color: #475569; font-size: 0.74rem; font-weight: 600; white-space: nowrap;
        }
        .ld-stat-chip b { color: #0b2540; font-size: 0.92rem; font-weight: 800; font-variant-numeric: tabular-nums; }
        .bb-facts {
            display: grid; grid-template-columns: repeat(auto-fit, minmax(104px, 1fr)); gap: 4px 10px;
            margin-top: 6px; font-size: 0.84rem;
        }
        .bb-fact { display: flex; flex-direction: column; min-width: 0; }
        .bb-fact-l { font-size: 0.68rem; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; color: #64748b; }
        .bb-fact-v { font-size: 0.98rem; font-variant-numeric: tabular-nums; }
        .ld-rec-grade {
            font-weight: 700;
            color: #0b3d6e;
        }
        .ld-pos-heat-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(88px, 1fr));
            gap: 8px;
            margin-top: 8px;
        }
        .ld-pos-heat-cell {
            border-radius: 10px;
            padding: 8px 6px;
            text-align: center;
            font-size: 12px;
            font-weight: 700;
            border: 1px solid rgba(0,0,0,0.06);
        }
        .ld-pos-heat-strong { background: #fee2e2; color: #991b1b; }
        .ld-pos-heat-moderate { background: #fef3c7; color: #92400e; }
        .ld-pos-heat-weak { background: #dcfce7; color: #166534; }
        .ld-pos-heat-need { box-shadow: inset 0 0 0 2px #6366f1; }
        .ld-pos-heat-label { display: block; font-size: 11px; font-weight: 800; }
        .ld-pos-heat-val { display: block; font-size: 10px; font-weight: 600; opacity: 0.9; }
        @media (max-width: 768px) {
            .ld-rec-card-header { gap: 10px; }
            .ld-rec-card-photo img { width: 52px; height: 52px; }
            .ld-pos-heat-grid { grid-template-columns: repeat(auto-fill, minmax(72px, 1fr)); gap: 6px; }
        }
        .bb-profile-card {
            border: 1px solid rgba(15, 23, 42, 0.12);
            border-radius: 12px;
            padding: 12px 14px;
            background: #fafbfc;
            margin-bottom: 10px;
        }
        .bb-profile-card-compact { padding: 10px 12px; }
        .bb-queue-headshot img, .bb-queue-headshot .bb-queue-placeholder {
            width: 36px;
            height: 36px;
            border-radius: 50%;
            object-fit: cover;
            border: 1px solid rgba(26, 95, 191, 0.25);
            background: #edf2f7;
            flex-shrink: 0;
        }
        .bb-queue-headshot .bb-queue-placeholder {
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 0.95rem;
            color: #64748b;
        }
        .bb-queue-row {
            display: flex;
            align-items: center;
            gap: 10px;
        }
        .bb-comparison-cards {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
            gap: 12px;
            margin: 10px 0 16px 0;
        }
        .bb-roster-recap-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
            gap: 12px;
            margin: 12px 0 18px 0;
        }
        .bb-roster-slot-label {
            font-size: 0.78rem;
            font-weight: 800;
            color: #0b3d6e;
            letter-spacing: 0.04em;
            margin-bottom: 4px;
        }
        .bb-profile-na {
            font-size: 0.82rem;
            color: #64748b;
            font-style: italic;
        }
        </style>
        """,
    )


def render_player_headshot_row(
    st: Any,
    photo_info: dict[str, Any],
    *,
    title: str = "",
    subtitle: str = "",
    size: int = 96,
) -> None:
    inject_player_photo_styles(st)
    url = str(photo_info.get("headshot_url") or "").strip()
    name = str(title or photo_info.get("full_name") or "Player").strip()
    sub = str(subtitle or "").strip()
    if url:
        img = f'<img class="bb-player-photo" src="{url}" alt="{name} headshot" width="{size}" height="{size}"/>'
    else:
        img = f'<div class="bb-player-photo" style="display:flex;align-items:center;justify-content:center;font-size:1.6rem;color:#64748b;">⚾</div>'
    sub_html = f'<div class="bb-player-photo-sub">{sub}</div>' if sub else ""
    _safe_markdown(
        st,
        f'<div class="bb-player-photo-wrap">{img}<div>'
        f'<div class="bb-player-photo-title">{name}</div>{sub_html}</div></div>',
    )


def render_rec_card_photo_html(photo_info: dict[str, Any], *, alt: str = "") -> str:
    url = str(photo_info.get("headshot_url") or "").strip()
    label = str(alt or photo_info.get("full_name") or "Player").strip()
    if url:
        return f'<div class="ld-rec-card-photo"><img src="{url}" alt="{label}"/></div>'
    return (
        '<div class="ld-rec-card-photo">'
        '<div style="width:64px;height:64px;border-radius:50%;background:#edf2f7;'
        'display:flex;align-items:center;justify-content:center;font-size:1.2rem;color:#64748b;">⚾</div></div>'
    )


PROJECTION_STAT_LIMITS: dict[str, float] = {"HR": 80, "RBI": 180, "R": 180, "SB": 100}
_PROJECTION_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "HR": ("proj_HR", "Projected HR"),
    "RBI": ("proj_RBI", "Projected RBI"),
    "R": ("proj_R", "Projected R"),
    "SB": ("proj_SB", "Projected SB"),
    "BA": ("proj_BA", "proj_AVG", "Projected AVG", "Projected BA", "AVG", "BA"),
    "OBP": ("proj_OBP", "Projected OBP"),
    "SLG": ("proj_SLG", "Projected SLG"),
    "OPS": ("proj_OPS", "Projected OPS"),
}
_ROSTER_RECAP_SLOTS = ("C", "1B", "2B", "3B", "SS", "OF", "OF", "OF", "UTIL")


def _row_get(row: Any, col: str) -> Any:
    if row is None:
        return None
    if hasattr(row, "get"):
        return row.get(col)
    try:
        return row[col]
    except (KeyError, TypeError, IndexError):
        return None


def _coerce_float(val: Any) -> float | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if pd.isna(num):
        return None
    return num


def extract_projection_value(row: Any, stat: str) -> float | None:
    """Read a single-season fantasy projection — never raw career counting totals."""
    if not hasattr(row, "get"):
        return None
    for col in _PROJECTION_COLUMN_ALIASES.get(stat, (f"proj_{stat}",)):
        val = _coerce_float(_row_get(row, col))
        if val is not None:
            return val
    return None


def projection_stat_plausible(stat: str, value: float | None) -> bool:
    if value is None:
        return False
    limit = PROJECTION_STAT_LIMITS.get(stat)
    if limit is not None and value > limit:
        return False
    if stat == "BA" and (value <= 0 or value > 0.450):
        return False
    return True


def compact_fantasy_stat_line(row: Any, *, prefix: str = "Proj:", require_projection: bool = True) -> str:
    """One-line projected fantasy stats for draft recommendation cards / Queue."""
    parts: list[str] = []

    # Prefer AVG first for 5×5 hitters (compact Queue: AVG · HR · RBI · R · SB).
    ba_val = extract_projection_value(row, "BA")
    if ba_val is None and not require_projection:
        ba_val = _coerce_float(_row_get(row, "BA"))
    if ba_val is not None and projection_stat_plausible("BA", ba_val):
        parts.append(f"{ba_val:.3f} AVG")

    for stat, label in (("HR", "HR"), ("RBI", "RBI"), ("R", "R"), ("SB", "SB")):
        val = extract_projection_value(row, stat)
        if val is None and not require_projection:
            val = _coerce_float(_row_get(row, stat))
        if val is None:
            continue
        if not projection_stat_plausible(stat, val):
            continue
        parts.append(f"{int(round(val))} {label}")

    if not parts:
        obp_val = extract_projection_value(row, "OBP")
        if obp_val is not None:
            parts.append(f"OBP {obp_val:.3f}")

    if not parts and not require_projection:
        for col in ("W", "SO", "SV", "ERA", "WHIP", "K/9"):
            val = _coerce_float(_row_get(row, col))
            if val is not None:
                fmt = "{:.2f}" if col in ("ERA", "WHIP", "K/9") else "{:.0f}"
                parts.append(f"{col} {fmt.format(val)}")

    body = " · ".join(parts[:6])
    if not body:
        return ""
    pref = str(prefix or "").strip()
    return f"{pref} {body}".strip() if pref else body


_STAT_CHIP_NAMES = {
    "AVG": "Batting average", "HR": "Home runs", "RBI": "Runs batted in", "R": "Runs", "SB": "Stolen bases",
    "OBP": "On-base percentage", "W": "Wins", "SO": "Strikeouts", "SV": "Saves", "ERA": "Earned run average",
    "WHIP": "Walks + hits per inning", "K/9": "Strikeouts per nine innings",
}


def stat_line_chips_html(line: str) -> str:
    """A compact_fantasy_stat_line string ("Proj: 0.289 AVG · 48 HR · …") as stat chips: the
    prefix as a small label, then one chip per stat with its value in bold. Same values, same
    order; nothing is recomputed. Falls back to the escaped line if it does not parse."""
    import html as _html

    text = str(line or "").strip()
    if not text:
        return ""
    prefix = ""
    if ":" in text.split(" ", 1)[0]:
        prefix, _, text = text.partition(" ")
    chips = []
    for part in [x.strip() for x in text.split(" · ") if x.strip()]:
        bits = part.split(" ", 1)
        if len(bits) != 2:
            return f'<div class="ld-rec-stat-line">{_html.escape(str(line))}</div>'
        a, b = bits
        numeric = lambda t: t[:1].isdigit() or (t[:1] in ".-" and t[1:2].isdigit())  # noqa: E731
        if not (numeric(a) or numeric(b)):
            return f'<div class="ld-rec-stat-line">{_html.escape(str(line))}</div>'
        value, label = (a, b) if numeric(a) else (b, a)
        if label in ("AVG", "OBP", "SLG", "OPS") and value.startswith("0."):
            value = value[1:]  # baseball convention: .289, as u1_answers.fmt_stat shows rates
        name = _STAT_CHIP_NAMES.get(label)
        title = f' title="{_html.escape(name)}"' if name else ""
        chips.append(f'<span class="ld-stat-chip"{title}><b>{_html.escape(value)}</b> {_html.escape(label)}</span>')
    if not chips:
        return f'<div class="ld-rec-stat-line">{_html.escape(str(line))}</div>'
    kicker = f'<span class="ld-stat-kicker">{_html.escape(prefix.rstrip(":"))}:</span>' if prefix else ""
    return f'<div class="ld-rec-stat-line ld-stat-chips">{kicker}{"".join(chips)}</div>'


def is_current_draft_pool_player(player_id: str, yearly_df: pd.DataFrame | None) -> bool:
    """True when the player is active/recent in the dataset (draft-pool eligible)."""
    if yearly_df is None or yearly_df.empty:
        return False
    if "playerID" not in yearly_df.columns or "yearID" not in yearly_df.columns:
        return False
    years = pd.to_numeric(
        yearly_df.loc[yearly_df["playerID"] == player_id, "yearID"],
        errors="coerce",
    ).dropna()
    if years.empty:
        return False
    latest_player_year = int(years.max())
    all_years = pd.to_numeric(yearly_df["yearID"], errors="coerce").dropna()
    latest_dataset_year = int(all_years.max()) if not all_years.empty else latest_player_year
    return latest_player_year in (2025, 2026) or latest_player_year >= latest_dataset_year - 1


def lookup_row_by_player_name(
    name: str,
    lookup_df: pd.DataFrame | None,
    *,
    name_col: str = "fullName",
) -> pd.Series | None:
    target = str(name or "").strip().lower()
    if not target or lookup_df is None or lookup_df.empty:
        return None
    col = name_col if name_col in lookup_df.columns else None
    if col is None:
        for alt in ("fullName", "Player", "player"):
            if alt in lookup_df.columns:
                col = alt
                break
    if col is None:
        return None
    for _, row in lookup_df.iterrows():
        full = str(row.get(col) or "").strip()
        if full.lower() == target or full == str(name or "").strip():
            return row
    return None


def roster_fit_display(row: Any) -> str:
    """Roster Fit Score from internal Draft Fit Score (unscaled 0–2+ range)."""
    try:
        from draft_score_display import COL_ROSTER_FIT, fmt_roster_fit_score
    except ImportError:
        COL_ROSTER_FIT = "Draft Fit Score"
        fmt_roster_fit_score = lambda v: str(v) if v is not None else ""  # type: ignore[misc,assignment]

    val = _row_get(row, COL_ROSTER_FIT)
    if val is None or (isinstance(val, float) and pd.isna(val)):
        val = _row_get(row, "Roster Fit Score")
    if val is None or (isinstance(val, float) and pd.isna(val)):
        val = _row_get(row, "roster_fit_score_at_pick")
    if val is None or (isinstance(val, float) and pd.isna(val)):
        val = _row_get(row, "Positional Fit")
    # Scored recommendation rows can carry 0.0 legitimately — treat missing only.
    if val is None or (isinstance(val, float) and pd.isna(val)):
        # Prefer a quiet dash over a permanent "calculating…" spinner for Queue.
        return "—"
    result = fmt_roster_fit_score(val)
    return result if result else "—"


def decision_score_display(row: Any) -> str:
    try:
        from draft_score_display import COL_PICK, fmt_pick_score
    except ImportError:
        COL_PICK = "Decision Score"
        fmt_pick_score = lambda v: str(v) if v is not None else ""  # type: ignore[misc,assignment]

    val = _row_get(row, COL_PICK)
    if val is None or (isinstance(val, float) and pd.isna(val)):
        val = _row_get(row, "Pick Score")
    if val is None or (isinstance(val, float) and pd.isna(val)):
        val = _row_get(row, "decision_score_at_pick")
    result = fmt_pick_score(val)
    return result if result else "Not available"


def market_rank_display(row: Any) -> str:
    val = _coerce_float(_row_get(row, "Market Rank"))
    if val is None:
        return "Not available"
    return str(int(round(val)))


def model_rank_display(row: Any) -> str:
    val = _coerce_float(_row_get(row, "Model Rank"))
    if val is None:
        return "Not available"
    return str(int(round(val)))


def fantasy_edge_display(row: Any) -> str:
    val = _coerce_float(_row_get(row, "Fantasy Edge"))
    if val is None:
        return "Not available"
    rounded = int(round(val))
    if rounded > 0:
        return f"+{rounded}"
    return str(rounded)


def adp_display(row: Any) -> str:
    for col in ("ADP", "ADP Rank", "Market Rank"):
        val = _row_get(row, col)
        if val is not None and not (isinstance(val, float) and pd.isna(val)):
            try:
                return str(int(round(float(val))))
            except (TypeError, ValueError):
                text = str(val).strip()
                if text:
                    return text
    return "—"


def inject_leaderboard_bar_chart_styles(st: Any) -> None:
    _safe_markdown(
        st,
        """
        <style>
        .bb-lb-chart { margin: 8px 0 16px 0; }
        .bb-lb-row {
            display: grid;
            grid-template-columns: 36px minmax(120px, 1.2fr) minmax(80px, 2fr) auto;
            gap: 10px;
            align-items: center;
            margin: 6px 0;
        }
        .bb-lb-photo img, .bb-lb-photo .bb-queue-placeholder {
            width: 32px;
            height: 32px;
            border-radius: 50%;
            object-fit: cover;
            border: 1px solid rgba(26, 95, 191, 0.25);
            background: #edf2f7;
        }
        .bb-lb-name { font-weight: 600; font-size: 0.92rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .bb-lb-bar-wrap { background: rgba(128,128,128,0.15); border-radius: 6px; height: 14px; overflow: hidden; }
        .bb-lb-bar { background: #1a5fbf; height: 100%; border-radius: 6px; min-width: 2px; }
        .bb-lb-val { font-variant-numeric: tabular-nums; font-weight: 700; font-size: 0.9rem; text-align: right; min-width: 48px; }
        </style>
        """,
    )


def render_top_n_leaderboard_bar_chart(
    st: Any,
    df: pd.DataFrame,
    name_col: str,
    value_col: str,
    title: str,
    *,
    top_n: int = 10,
    people_df: pd.DataFrame | None = None,
    use_api: bool = False,
    label_col: str | None = None,
) -> None:
    """HTML top-N horizontal bar chart with player headshots.

    ``label_col`` (optional) is the text shown for each row (e.g. "Aaron Judge (2024)" for a
    season list); the headshot is still looked up by ``name_col``."""
    if df is None or df.empty or value_col not in df.columns or name_col not in df.columns:
        return
    cols = [name_col, value_col] + ([label_col] if label_col and label_col in df.columns and label_col not in (name_col, value_col) else [])
    chart_df = df[cols].copy()
    chart_df[value_col] = pd.to_numeric(chart_df[value_col], errors="coerce")
    chart_df = chart_df.dropna(subset=[value_col]).sort_values(value_col, ascending=False).head(int(top_n))
    if chart_df.empty:
        return
    inject_leaderboard_bar_chart_styles(st)
    max_val = float(chart_df[value_col].max() or 1.0)
    rows_html: list[str] = []
    for _, row in chart_df.iterrows():
        name = str(row[name_col] or "").strip()
        val = float(row[value_col])
        photo_info = get_player_photo_info(full_name=name, row=row, people_df=people_df, use_api=use_api, image_size=64)
        head = render_queue_headshot_html(photo_info, size=32)
        pct = max(2.0, 100.0 * val / max_val) if max_val > 0 else 2.0
        if value_col in ("AVG", "OBP", "SLG", "OPS", "BA"):
            val_text = f"{val:.3f}".lstrip("0")
        elif value_col in ("ERA", "WHIP"):
            val_text = f"{val:.2f}"
        else:
            val_text = f"{val:,.0f}" if abs(val - round(val)) < 0.01 else f"{val:.1f}"
        rows_html.append(
            f'<div class="bb-lb-row">'
            f'<div class="bb-lb-photo">{head}</div>'
            f'<div class="bb-lb-name">{html.escape(str(row[label_col])) if label_col and label_col in chart_df.columns else name}</div>'
            f'<div class="bb-lb-bar-wrap"><div class="bb-lb-bar" style="width:{pct:.1f}%;"></div></div>'
            f'<div class="bb-lb-val">{val_text}</div>'
            f"</div>"
        )
    _safe_markdown(st, f'<div class="bb-lb-chart"><div style="font-weight:700;margin-bottom:8px;">{title}</div>{"".join(rows_html)}</div>')


QUEUE_PHOTO_CACHE_KEY = "_queue_headshot_ids"   # {lower name: {"id": int (0 = not found), "t": epoch}}
QUEUE_PHOTO_BUDGET_KEY = "_queue_headshot_api_budget"
QUEUE_PHOTO_API_PER_RUN = 4
QUEUE_PHOTO_MISS_RETRY_SEC = 3600.0


def queue_photo_info(session: Any, full_name: str, row: Any = None, *, allow_api: bool = True) -> dict[str, Any]:
    """Headshot info for a Draft Queue row: offline first (pool row id, seed map, cache file), then at
    most QUEUE_PHOTO_API_PER_RUN MLB lookups per page run. Results, including "not found", are kept
    in the session (misses retried after an hour) and in the app's id cache, so a queue never
    repeats requests. Call reset_queue_photo_budget(session) once per run before the rows."""
    import time as _time

    name = str(full_name or "").strip()
    cache = session.get(QUEUE_PHOTO_CACHE_KEY) if hasattr(session, "get") else None
    if not isinstance(cache, dict):
        cache = {}
        try:
            session[QUEUE_PHOTO_CACHE_KEY] = cache
        except Exception:
            pass
    key = name.lower()
    entry = cache.get(key) if isinstance(cache.get(key), dict) else None
    now = _time.time()
    if entry and (entry.get("id") or now - float(entry.get("t") or 0) < QUEUE_PHOTO_MISS_RETRY_SEC):
        return get_player_photo_info(row=row, full_name=name, mlbam_id=entry.get("id") or None, use_api=False)
    info = get_player_photo_info(row=row, full_name=name, use_api=False)
    if not info.get("has_photo") and allow_api and name:
        budget = int(session.get(QUEUE_PHOTO_BUDGET_KEY, QUEUE_PHOTO_API_PER_RUN) or 0) if hasattr(session, "get") else 0
        if budget > 0:
            try:
                session[QUEUE_PHOTO_BUDGET_KEY] = budget - 1
            except Exception:
                pass
            info = get_player_photo_info(row=row, full_name=name, use_api=True)
        else:
            return info  # no budget left this run: try again next run, nothing cached
    cache[key] = {"id": int(info.get("mlbam_id") or 0), "t": now}
    return info


def reset_queue_photo_budget(session: Any) -> None:
    try:
        session[QUEUE_PHOTO_BUDGET_KEY] = QUEUE_PHOTO_API_PER_RUN
    except Exception:
        pass


def render_queue_headshot_inline_html(photo_info: dict[str, Any], *, size: int = 22) -> str:
    """A small round headshot for one-line rows (the sidebar queue); a ⚾ only without a photo."""
    url = str(photo_info.get("headshot_url") or "").strip()
    label = str(photo_info.get("full_name") or "Player").strip().replace('"', "")
    if url:
        return (f'<img src="{url}" alt="{label}" width="{size}" height="{size}" '
                f'style="border-radius:50%;object-fit:cover;vertical-align:middle;margin-right:6px;"/>')
    return f'<span aria-hidden="true" style="display:inline-block;width:{size}px;margin-right:6px;">⚾</span>'


def render_queue_headshot_html(photo_info: dict[str, Any], *, size: int = 36) -> str:
    url = str(photo_info.get("headshot_url") or "").strip()
    label = str(photo_info.get("full_name") or "Player").strip()
    if url:
        return (
            f'<div class="bb-queue-headshot">'
            f'<img src="{url}" alt="{label}" width="{size}" height="{size}"/>'
            f"</div>"
        )
    return (
        '<div class="bb-queue-headshot">'
        '<div class="bb-queue-placeholder" aria-hidden="true">⚾</div>'
        "</div>"
    )


def build_draft_score_metrics_html(
    row: Any,
    *,
    show_decision_score: bool = False,
    show_player_grade: bool = True,
    show_roster_fit: bool = True,
    show_market_rank: bool = True,
    show_model_rank: bool = True,
    show_fantasy_edge: bool = False,
    show_scarcity: bool = False,
) -> str:
    """Labeled draft metrics block for profile cards."""

    def _line(label: str, value: str) -> str:
        # One fact per cell: a small label over its value (same words and values as before), with hover text
        # saying what it measures and how to read the number.
        try:
            from draft_score_display import score_explanation

            tip = html.escape(score_explanation(label), quote=True)
        except ImportError:
            tip = ""
        title = f' title="{tip}"' if tip else ""
        if not value or value == "Not available":
            return (f'<div class="bb-fact"{title}><span class="bb-fact-l">{label}</span>'
                    f'<span class="bb-profile-na">Not available</span></div>')
        return (f'<div class="bb-fact"{title}><span class="bb-fact-l">{label}</span>'
                f'<span class="ld-rec-grade bb-fact-v">{value}</span></div>')

    lines: list[str] = []
    if show_decision_score:
        lines.append(_line("Decision Score", decision_score_display(row)))
    if show_player_grade:
        lines.append(_line("Player Grade", player_grade_display(row)))
    if show_roster_fit:
        lines.append(_line("Roster Fit Score", roster_fit_display(row)))
    if show_scarcity:
        # Prefer pick-time Position Scarcity Score when pool Scarcity Score is a
        # fast-start placeholder (0.0 / missing) so cards show real scarcity.
        pos_scar = _row_get(row, "Position Scarcity Score")
        scar = _row_get(row, "Scarcity Score")
        try:
            scar_f = float(scar) if scar is not None and not pd.isna(scar) else None
        except (TypeError, ValueError):
            scar_f = None
        try:
            pos_f = float(pos_scar) if pos_scar is not None and not pd.isna(pos_scar) else None
        except (TypeError, ValueError):
            pos_f = None
        chosen = pos_f if (scar_f is None or scar_f == 0.0) and pos_f is not None else scar_f
        if chosen is None:
            chosen = pos_f if pos_f is not None else scar_f
        scar_txt = f"{chosen:.2f}" if chosen is not None else ""
        if scar_txt:
            lines.append(_line("Positional Scarcity", scar_txt))
    if show_market_rank:
        lines.append(_line("Market Rank", market_rank_display(row)))
    if show_model_rank:
        lines.append(_line("Model Rank", model_rank_display(row)))
    if show_fantasy_edge:
        lines.append(_line("Fantasy Edge", fantasy_edge_display(row)))
    if not lines:
        return ""
    return '<div class="bb-facts">' + "".join(lines) + "</div>"


def valuation_score_display(row: Any) -> str:
    try:
        from draft_score_display import fmt_valuation_score
    except ImportError:
        fmt_valuation_score = lambda v: str(v) if v is not None else ""  # type: ignore[misc,assignment]

    val = _row_get(row, "Valuation_Score")
    if val is None or (isinstance(val, float) and pd.isna(val)):
        val = _row_get(row, "Valuation Score")
    result = fmt_valuation_score(val)
    return result if result else "Not available"


def merge_profile_row(
    base_row: Any,
    draft_pool_df: pd.DataFrame | None,
    *,
    name_col: str = "fullName",
) -> pd.Series:
    """Merge trend/valuation row with draft-pool metrics (grade, ranks, roster fit)."""
    if base_row is None:
        return pd.Series(dtype=object)
    name = str(_row_get(base_row, "fullName") or _row_get(base_row, "Player") or "").strip()
    pool_row = lookup_row_by_player_name(name, draft_pool_df, name_col=name_col)
    if pool_row is None:
        return base_row if isinstance(base_row, pd.Series) else pd.Series(dict(base_row))
    merged = dict(pool_row.to_dict())
    src = base_row.to_dict() if hasattr(base_row, "to_dict") else dict(base_row)
    for key, val in src.items():
        if key not in merged or merged.get(key) is None or (
            isinstance(merged.get(key), float) and pd.isna(merged.get(key))
        ):
            merged[key] = val
    return pd.Series(merged)


def _trend_direction_label(val: float | None, *, is_rate: bool = False) -> str | None:
    if val is None:
        return None
    threshold = 0.005 if is_rate else 0.5
    if abs(val) < threshold:
        return "flat"
    return "↑" if val > 0 else "↓"


def _classify_trend_profile(row: Any) -> str:
    ops_trend = _coerce_float(_row_get(row, "OPS_trend"))
    hr_trend = _coerce_float(_row_get(row, "HR_trend"))
    if ops_trend is None:
        return "insufficient"
    if ops_trend >= 0.03 or (hr_trend is not None and hr_trend >= 3):
        return "breakout"
    if ops_trend <= -0.03 or (hr_trend is not None and hr_trend <= -3):
        return "decline"
    return "stable"


def build_trend_card_takeaway(row: Any) -> str:
    """Concise trend label for profile cards (no duplicate Proj: prose)."""
    profile = _classify_trend_profile(row)
    labels = {
        "breakout": "Breakout candidate — recent trend slopes are improving.",
        "decline": "Decline risk — recent trend slopes are fading.",
        "stable": "Stable profile — no strong breakout or decline signal.",
        "insufficient": "Insufficient trend data for a breakout/decline call.",
    }
    return labels.get(profile, "")


def build_trend_summary_text(row: Any, *, window_years: int | None = None) -> str:
    """Summarize existing *_trend slopes from Trend / Valuation page rows."""
    specs = (
        ("OPS_trend", "OPS", True),
        ("HR_trend", "HR", False),
        ("RBI_trend", "RBI", False),
        ("R_trend", "R", False),
        ("SB_trend", "SB", False),
        ("BA_trend", "AVG", True),
        ("XBH_noHR_trend", "2B+3B", False),
    )
    bits: list[str] = []
    for col, label, is_rate in specs:
        direction = _trend_direction_label(_coerce_float(_row_get(row, col)), is_rate=is_rate)
        if direction:
            bits.append(f"{label} {direction}")
    if not bits:
        return "Trend data unavailable"
    prefix = f"{int(window_years)}-year trend" if window_years else "Trend"
    return f"{prefix}: " + ", ".join(bits[:6])


def build_trend_slope_detail_text(row: Any) -> str:
    """Numeric per-year trend slopes for profile cards (no projection prose)."""
    specs = (
        ("OPS_trend", "OPS", True),
        ("HR_trend", "HR", False),
        ("XBH_noHR_trend", "2B+3B", False),
        ("RBI_trend", "RBI", False),
        ("SB_trend", "SB", False),
        ("R_trend", "R", False),
        ("BA_trend", "AVG", True),
    )
    bits: list[str] = []
    for col, label, is_rate in specs:
        val = _coerce_float(_row_get(row, col))
        if val is None:
            continue
        if is_rate:
            bits.append(f"{label} trend {val:+.3f}/yr")
        elif abs(val) >= 1:
            bits.append(f"{label} trend {int(round(val))}/yr")
        else:
            bits.append(f"{label} trend {val:+.1f}/yr")
    return ", ".join(bits) + "." if bits else ""


def build_trend_card_extra_summary(row: Any) -> str:
    """Breakout/decline takeaway plus numeric slopes — no Proj: duplication."""
    parts = [build_trend_card_takeaway(row), build_trend_slope_detail_text(row)]
    return " ".join(p for p in parts if p).strip()


def build_valuation_market_summary(row: Any) -> str:
    """Market vs model framing when ranks are available on the row or draft pool."""
    mkt = market_rank_display(row)
    mdl = model_rank_display(row)
    if mkt == "Not available" and mdl == "Not available":
        return ""
    edge = _coerce_float(_row_get(row, "Fantasy Edge"))
    signal = ""
    if edge is not None:
        if edge > 0:
            signal = " — undervalued by model"
        elif edge < 0:
            signal = " — overvalued vs model"
    return f"Valuation: model rank {mdl} vs market rank {mkt}{signal}"


def _describe_valuation_index(index: float | None) -> str:
    if index is None:
        return "not enough data to classify the valuation score"
    if index >= 0.90:
        return "elite valuation score"
    if index >= 0.75:
        return "very strong valuation score"
    if index >= 0.50:
        return "solid middle-tier valuation score"
    if index >= 0.25:
        return "low valuation score"
    return "very low valuation score"


def build_valuation_card_takeaway(row: Any) -> str:
    """Concise valuation takeaway for profile cards (no duplicate Proj: prose)."""
    try:
        from draft_score_display import fmt_valuation_score
    except ImportError:
        fmt_valuation_score = lambda v: str(v) if v is not None else ""  # type: ignore[misc,assignment]

    trend_score = _coerce_float(_row_get(row, "Trend_Score"))
    perf_score = _coerce_float(_row_get(row, "Perf_Score"))
    valuation_score = _coerce_float(_row_get(row, "Valuation_Score"))
    if valuation_score is None:
        return ""
    val_display = fmt_valuation_score(valuation_score) or "N/A"
    desc = _describe_valuation_index(valuation_score)
    parts = [f"Valuation takeaway: {val_display} ({desc})."]
    if perf_score is not None and trend_score is not None:
        parts.append(
            f"Current production score {perf_score:.1f}, trend score {trend_score:.1f} "
            "(positive trend = improving recent form)."
        )
    return " ".join(parts)


def render_analytics_profile_card(
    st: Any,
    row: Any,
    *,
    player_id: str | None = None,
    yearly_df: pd.DataFrame | None = None,
    draft_pool_df: pd.DataFrame | None = None,
    trend_summary: str = "",
    valuation_score_line: str = "",
    market_summary: str = "",
    extra_summary: str = "",
    show_decision_score: bool = False,
    show_valuation_score: bool = False,
    compact: bool = True,
    historical_note: str = "",
) -> None:
    """Shared profile card for Trend / Valuation pages."""
    pid = str(player_id or _row_get(row, "playerID") or "").strip() or None
    active = bool(pid and is_current_draft_pool_player(pid, yearly_df))
    display_row = merge_profile_row(row, draft_pool_df) if active and draft_pool_df is not None else row
    if not isinstance(display_row, pd.Series):
        display_row = pd.Series(display_row)

    summary_bits: list[str] = []
    if show_valuation_score and active:
        summary_bits.append(f"Valuation Score: {valuation_score_display(display_row)}")
    if trend_summary:
        summary_bits.append(trend_summary)
    if market_summary:
        summary_bits.append(market_summary)
    if extra_summary:
        summary_bits.append(extra_summary)
    reason = "<br/>".join(summary_bits)

    if not active and not historical_note:
        if show_valuation_score:
            historical_note = "Historical player — current draft valuation not applicable."
        else:
            historical_note = "Historical player — current draft projections not applicable."

    render_draft_player_profile_card(
        st,
        display_row,
        reason=reason,
        show_projection=active,
        show_grade=active,
        show_roster_fit=active,
        show_market_rank=active,
        show_model_rank=active,
        show_decision_score=show_decision_score and active,
        compact=compact,
        historical_note=historical_note if not active else "",
    )


def render_analytics_profile_cards_row(
    st: Any,
    entries: list[dict[str, Any]],
    *,
    yearly_df: pd.DataFrame | None = None,
    draft_pool_df: pd.DataFrame | None = None,
    window_years: int | None = None,
    show_valuation_score: bool = False,
    columns: int = 3,
) -> None:
    """Render up to N analytics profile cards in a responsive row."""
    if not entries:
        return
    cols_n = max(1, min(int(columns), 3))
    for start in range(0, len(entries), cols_n):
        chunk = entries[start : start + cols_n]
        st_cols = st.columns(len(chunk))
        for col, entry in zip(st_cols, chunk):
            row = entry.get("row")
            if row is None:
                continue
            trend_text = entry.get("trend_summary")
            if trend_text is None and row is not None:
                trend_text = build_trend_summary_text(row, window_years=window_years)
            with col:
                render_analytics_profile_card(
                    st,
                    row,
                    player_id=entry.get("player_id"),
                    yearly_df=yearly_df,
                    draft_pool_df=draft_pool_df,
                    trend_summary=str(trend_text or ""),
                    valuation_score_line=entry.get("valuation_score_line", ""),
                    market_summary=entry.get("market_summary", ""),
                    extra_summary=entry.get("extra_summary", ""),
                    show_valuation_score=show_valuation_score,
                    compact=True,
                )


def build_draft_profile_card_html(
    row: Any,
    photo_info: dict[str, Any],
    *,
    slot_label: str = "",
    reason: str = "",
    show_projection: bool = True,
    show_grade: bool = True,
    show_roster_fit: bool = True,
    show_adp: bool = False,
    show_decision_score: bool = False,
    show_market_rank: bool = True,
    show_model_rank: bool = True,
    show_fantasy_edge: bool = False,
    compact: bool = False,
    historical_note: str = "",
) -> str:
    name = str(_row_get(row, "fullName") or _row_get(row, "Player") or photo_info.get("full_name") or "Player")
    pos = str(_row_get(row, "Primary Position") or _row_get(row, "Position") or "—")
    # Prefer canonical MLB Team — never show fantasy manager name in the club field.
    # Pick records overwrite ``Team`` with the fantasy display name; MLB lives in ``MLB Team``.
    fantasy = str(
        _row_get(row, "Fantasy Team") or _row_get(row, "Draft Team") or ""
    ).strip()
    mlb = str(
        _row_get(row, "MLB Team") or _row_get(row, "mlb_team") or _row_get(row, "teamName") or ""
    ).strip()
    raw_team = str(_row_get(row, "Team") or "").strip()
    team = ""
    for candidate in (mlb, raw_team):
        if not candidate:
            continue
        if fantasy and candidate.casefold() == fantasy.casefold():
            continue
        # Numbered fantasy slots (Team A / Team 1) are not MLB clubs.
        if re.match(r"^Team\s+[A-Z0-9]+$", candidate, re.I):
            continue
        team = candidate
        break
    photo_html = render_rec_card_photo_html(photo_info, alt=name)
    meta_bits = [pos]
    if team:
        meta_bits.append(team)
    meta_line = " · ".join(meta_bits)
    detail_lines: list[str] = []
    if show_projection:
        stats = compact_fantasy_stat_line(row)
        if stats:
            detail_lines.append(stat_line_chips_html(stats))
        elif historical_note:
            detail_lines.append(f'<div class="bb-profile-na">{historical_note}</div>')
    elif historical_note:
        detail_lines.append(f'<div class="bb-profile-na">{historical_note}</div>')
    metrics_html = build_draft_score_metrics_html(
        row,
        show_decision_score=show_decision_score,
        show_player_grade=show_grade,
        show_roster_fit=show_roster_fit,
        show_market_rank=show_market_rank or show_adp,
        show_model_rank=show_model_rank or show_adp,
        show_fantasy_edge=show_fantasy_edge,
    )
    if metrics_html:
        detail_lines.append(metrics_html)
    if reason:
        detail_lines.append(f'<div style="font-size:0.86rem;margin-top:4px;color:#334155;">{reason}</div>')
    slot_html = f'<div class="bb-roster-slot-label">{slot_label}</div>' if slot_label else ""
    card_class = "bb-profile-card bb-profile-card-compact" if compact else "bb-profile-card"
    details_html = "".join(detail_lines)
    return (
        f'<div class="{card_class}">{slot_html}'
        f'<div class="ld-rec-card-header">{photo_html}<div class="ld-rec-card-meta">'
        f'<div style="font-size:1.02rem;font-weight:800;">{name}</div>'
        f'<div style="font-size:0.88rem;color:#475569;">{meta_line}</div>'
        f"{details_html}</div></div></div>"
    )


def render_draft_player_profile_card(
    st: Any,
    row: Any,
    *,
    slot_label: str = "",
    reason: str = "",
    show_projection: bool = True,
    show_grade: bool = True,
    show_roster_fit: bool = True,
    show_adp: bool = False,
    show_decision_score: bool = False,
    show_market_rank: bool = True,
    show_model_rank: bool = True,
    show_fantasy_edge: bool = False,
    compact: bool = False,
    historical_note: str = "",
) -> None:
    inject_player_photo_styles(st)
    try:
        photo_info = get_player_photo_info(row=row)
    except Exception:
        photo_info = {}
    html = build_draft_profile_card_html(
        row,
        photo_info,
        slot_label=slot_label,
        reason=reason,
        show_projection=show_projection,
        show_grade=show_grade,
        show_roster_fit=show_roster_fit,
        show_adp=show_adp,
        show_decision_score=show_decision_score,
        show_market_rank=show_market_rank,
        show_model_rank=show_model_rank,
        show_fantasy_edge=show_fantasy_edge,
        compact=compact,
        historical_note=historical_note,
    )
    _safe_markdown(st, html)


def render_draft_player_profile_cards(
    st: Any,
    rows: list[Any],
    *,
    columns: int = 2,
    **card_kwargs: Any,
) -> None:
    if not rows:
        return
    inject_player_photo_styles(st)
    cols = max(1, min(int(columns), 3))
    for start in range(0, len(rows), cols):
        chunk = rows[start : start + cols]
        st_cols = st.columns(len(chunk))
        for col, row in zip(st_cols, chunk):
            with col:
                render_draft_player_profile_card(st, row, **card_kwargs)


def render_insight_player_header(st: Any, row: Any) -> None:
    """Photo + name row above player-specific insight summaries."""
    if row is None:
        return
    inject_player_photo_styles(st)
    try:
        photo_info = get_player_photo_info(row=row)
    except Exception:
        photo_info = {}
    name = str(_row_get(row, "fullName") or _row_get(row, "Player") or "Player")
    pos = str(_row_get(row, "Primary Position") or "")
    fantasy = str(
        _row_get(row, "Fantasy Team") or _row_get(row, "Draft Team") or ""
    ).strip()
    mlb = str(
        _row_get(row, "MLB Team") or _row_get(row, "mlb_team") or _row_get(row, "teamName") or ""
    ).strip()
    raw_team = str(_row_get(row, "Team") or "").strip()
    team = ""
    for candidate in (mlb, raw_team):
        if not candidate:
            continue
        if fantasy and candidate.casefold() == fantasy.casefold():
            continue
        if re.match(r"^Team\s+[A-Z0-9]+$", candidate, re.I):
            continue
        team = candidate
        break
    subtitle = " · ".join(x for x in (pos, team) if x)
    render_player_headshot_row(st, photo_info, title=name, subtitle=subtitle, size=72)


def _split_position_tokens(primary_val: Any) -> list[str]:
    if primary_val is None or (isinstance(primary_val, float) and pd.isna(primary_val)):
        return []
    s = str(primary_val).upper().replace(" ", "")
    parts = re.split(r"[,/\+]", s)
    out = [p.strip() for p in parts if p.strip()]
    if not out:
        out = [str(primary_val).upper().strip()]
    return list(dict.fromkeys(out))


def _eligible_for_slot(pos_tokens: list[str], slot: str) -> bool:
    if slot == "UTIL":
        return not any(p in ("P", "SP", "RP") for p in pos_tokens)
    if slot == "OF":
        return any(p == "OF" for p in pos_tokens)
    if slot in ("C", "1B", "2B", "3B", "SS"):
        if pos_tokens == ["DH"]:
            return False
        if slot in pos_tokens:
            return True
        # Strict eligibility (owner decision 2026-11-08): only positions the player is listed at.
    return False


def assign_roster_recap_slots(roster_df: pd.DataFrame) -> list[tuple[str, pd.Series]]:
    """Map roster rows to fantasy lineup slots for completed-draft recap cards."""
    if roster_df is None or roster_df.empty:
        return []
    df = roster_df.copy()
    name_col = "fullName" if "fullName" in df.columns else "Player"
    if name_col not in df.columns:
        return []
    score_col = "Expected Fantasy Value" if "Expected Fantasy Value" in df.columns else None
    if score_col:
        df["_slot_score"] = pd.to_numeric(df[score_col], errors="coerce").fillna(0)
    else:
        df["_slot_score"] = 0.0
    pos_col = "Primary Position" if "Primary Position" in df.columns else None
    if pos_col:
        df["_pos_tokens"] = df[pos_col].apply(_split_position_tokens)
    else:
        df["_pos_tokens"] = [[] for _ in range(len(df))]
    assigned: set[Any] = set()
    slots_out: list[tuple[str, pd.Series]] = []
    of_count = 0
    for slot in _ROSTER_RECAP_SLOTS:
        display_slot = slot
        if slot == "OF":
            of_count += 1
            display_slot = f"OF{of_count}"
        best_ix = None
        best_score = -1.0
        for ix in df.index:
            if ix in assigned:
                continue
            toks = df.at[ix, "_pos_tokens"]
            if not isinstance(toks, list):
                toks = []
            if _eligible_for_slot(toks, slot):
                score = float(df.at[ix, "_slot_score"])
                if score > best_score:
                    best_score = score
                    best_ix = ix
        if best_ix is not None:
            assigned.add(best_ix)
            slots_out.append((display_slot, df.loc[best_ix]))
    for ix in df.index:
        if ix in assigned:
            continue
        name = str(df.at[ix, name_col])
        slots_out.append((str(df.at[ix, pos_col] if pos_col else "BN"), df.loc[ix]))
    return slots_out


def render_completed_roster_recap(
    st: Any,
    roster_df: pd.DataFrame,
    *,
    team_name: str = "",
    title: str = "Draft recap by position",
) -> None:
    """Position-slot recap cards with photo, name, team, and projected stat line."""
    if roster_df is None or roster_df.empty:
        return
    inject_player_photo_styles(st)
    heading = title if not team_name else f"{title} — {team_name}"
    st.markdown(f"**{heading}**")
    slots = assign_roster_recap_slots(roster_df)
    if not slots:
        return
    cards_html = "".join(
        build_draft_profile_card_html(
            row,
            get_player_photo_info(row=row),
            slot_label=f"{slot}:",
            show_adp=False,
            compact=True,
        )
        for slot, row in slots
    )
    _safe_markdown(st, f'<div class="bb-roster-recap-grid">{cards_html}</div>')


def render_comparison_profile_cards(
    st: Any,
    *,
    labels: list[str],
    player_ids: list[str],
    yearly_df: pd.DataFrame | None,
    projection_lookup_df: pd.DataFrame | None = None,
    draft_metrics_lookup_df: pd.DataFrame | None = None,
    projection_lookup_name_col: str = "fullName",
    strengths_map: dict[str, str] | None = None,
) -> None:
    """Side-by-side profile cards for the Comparison Tool."""
    if not labels:
        return
    inject_player_photo_styles(st)
    cards: list[str] = []
    for label, pid in zip(labels, player_ids):
        active = is_current_draft_pool_player(pid, yearly_df)
        proj_row = lookup_row_by_player_name(label, projection_lookup_df, name_col=projection_lookup_name_col)
        metrics_row = lookup_row_by_player_name(label, draft_metrics_lookup_df, name_col=projection_lookup_name_col)
        if proj_row is not None and metrics_row is not None:
            merged = dict(metrics_row.to_dict())
            for key, val in proj_row.to_dict().items():
                if key not in merged or merged.get(key) is None or (
                    isinstance(merged.get(key), float) and pd.isna(merged.get(key))
                ):
                    merged[key] = val
            display_row = pd.Series(merged)
        elif metrics_row is not None:
            display_row = metrics_row
        elif proj_row is not None:
            display_row = proj_row
        else:
            display_row = pd.Series({"fullName": label, "playerID": pid})
        try:
            photo_info = get_player_photo_info(player_id=pid, full_name=label, row=display_row)
        except Exception:
            photo_info = get_player_photo_info(full_name=label)
        reason = (strengths_map or {}).get(label, "")
        if active:
            cards.append(
                build_draft_profile_card_html(
                    display_row,
                    photo_info,
                    reason=reason,
                    show_projection=True,
                    show_grade=True,
                    show_roster_fit=True,
                    show_market_rank=True,
                    show_model_rank=True,
                )
            )
        else:
            cards.append(
                build_draft_profile_card_html(
                    display_row,
                    photo_info,
                    show_projection=False,
                    show_grade=False,
                    show_roster_fit=False,
                    show_market_rank=False,
                    show_model_rank=False,
                    historical_note="Not applicable — historical player",
                    reason=reason,
                )
            )
    _safe_markdown(st, f'<div class="bb-comparison-cards">{"".join(cards)}</div>')


def player_grade_display(row: Any) -> str:
    try:
        from draft_score_display import COL_EFV, fmt_player_grade
    except ImportError:
        COL_EFV = "Expected Fantasy Value"
        fmt_player_grade = lambda v: str(v) if v is not None else ""  # type: ignore[misc,assignment]

    val = _row_get(row, COL_EFV)
    if val is None or (isinstance(val, float) and pd.isna(val)):
        val = _row_get(row, "Player Grade")
        if val is not None and not (isinstance(val, float) and pd.isna(val)):
            try:
                from draft_score_display import _fmt_hundred_scale

                return _fmt_hundred_scale(val)
            except ImportError:
                n = float(val)
                if n > 1.5:
                    return f"{n:.2f}".rstrip("0").rstrip(".")
            except (TypeError, ValueError):
                pass
    result = fmt_player_grade(val)
    return result if result else "Not available"


def render_draft_pick_callout(
    st: Any,
    row: Any,
    *,
    headline: str,
    detail: str = "",
    variant: str = "success",
) -> None:
    """Draft Assistant / simulator callout with optional player photo."""
    inject_player_photo_styles(st)
    try:
        photo_info = get_player_photo_info(row=row)
    except Exception:
        photo_info = {}
    name = str(getattr(row, "get", lambda _k, _d="": _d)("fullName") or "Player")
    pos = str(getattr(row, "get", lambda _k, _d="": _d)("Primary Position") or "")
    team = str(getattr(row, "get", lambda _k, _d="": _d)("Team") or getattr(row, "get", lambda _k, _d="": _d)("teamName") or "")
    stats = compact_fantasy_stat_line(row)
    photo_html = render_rec_card_photo_html(photo_info, alt=name)
    meta = f"{pos}" + (f" · {team}" if team else "")
    metrics_html = build_draft_score_metrics_html(
        row,
        show_decision_score=True,
        show_player_grade=True,
        show_roster_fit=True,
        show_market_rank=True,
        show_model_rank=True,
    )
    stats_html = stat_line_chips_html(stats) if stats else ""
    detail_html = f'<div style="font-size:0.88rem;margin-top:4px;">{detail}</div>' if detail else ""
    border = "#16a34a" if variant == "success" else "#2563eb"
    bg = "#f0fdf4" if variant == "success" else "#eff6ff"
    _safe_markdown(
        st,
        f'<div style="border:1px solid {border};background:{bg};border-radius:12px;padding:12px 14px;">'
        f'<div class="ld-rec-card-header">{photo_html}<div class="ld-rec-card-meta">'
        f'<div style="font-weight:800;">{headline}</div>'
        f'<div style="font-size:0.95rem;"><strong>{name}</strong> — {meta}</div>'
        f"{metrics_html}{stats_html}{detail_html}</div></div></div>",
    )