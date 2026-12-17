"""Shared, credential-free media identifiers and catalog navigation."""

import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from urllib.parse import urlsplit

from .api import ApiError, NavidromeAPI, Row, as_rows
from .const import DOMAIN, PAGE_SIZE

ROOT = {
    "newest": "Recently added",
    "recent": "Recently played",
    "frequent": "Most played",
    "favorites": "Favorites",
    "artists": "Artists",
    "albums": "Albums",
    "genres": "Genres",
    "playlists": "Playlists",
    "radio": "Internet radio",
    "discover": "Discover",
}
ALBUM_FILTERS = {
    "albums": "alphabeticalByName",
    "newest": "newest",
    "frequent": "frequent",
    "recent": "recent",
}
KINDS = {"artist", "album", "playlist", "genre", "track", "station"}


def encode(value: str) -> str:
    return urlsafe_b64encode(value.encode()).decode().rstrip("=")


def decode(value: str) -> str:
    if not re.fullmatch(r"[\w-]{1,1024}", value, re.ASCII):
        raise ValueError("Invalid media identifier")
    result = urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
    if encode(result) != value or any(ord(c) < 32 for c in result):
        raise ValueError("Invalid media identifier")
    return result


def identifier(kind: str, key: str = "") -> str:
    return f"{kind}/{encode(key)}" if key else kind


def parse(path: str) -> tuple[str, str, int]:
    base, sep, page = path.partition("~")
    if sep and not re.fullmatch(r"[1-9]\d{0,5}", page, re.ASCII):
        raise ValueError
    offset = int(page or 0) * PAGE_SIZE
    kind, _, token = base.partition("/")
    if kind in ROOT and base == kind:
        return kind, "", offset
    if kind not in KINDS:
        raise ValueError
    return kind, decode(token), offset


def title(kind: str, row: Row) -> str:
    label = row.get("title") or row.get("name") or row.get("value") or "Untitled"
    return (
        f"{label} · {row['artist']}"
        if kind in ("track", "album") and row.get("artist")
        else label
    )


def item_data(kind: str, row: Row) -> Row:
    """Only allow metadata fields intended for automations. Never return file paths."""
    data = {
        k: row[k]
        for k in (
            "title",
            "name",
            "artist",
            "album",
            "duration",
            "year",
            "genre",
            "playCount",
            "songCount",
        )
        if k in row
    }
    key = str(row["id"])
    return {
        **data,
        "id": key,
        "kind": kind,
        "media_content_type": "music",
        "media_content_id": f"media-source://{DOMAIN}/{identifier(kind, key)}",
        "playable": kind in ("track", "station"),
    }


def grouped(data: Row) -> list[tuple[str, Row]]:
    return [
        (kind, row)
        for field, kind in (("artist", "artist"), ("album", "album"), ("song", "track"))
        for row in as_rows(data.get(field))
    ]


def mime(song: Row) -> str:
    value = song.get("transcodedContentType") or song.get("contentType") or ""
    return value if value.startswith("audio/") else "audio/mpeg"


async def stations(api: NavidromeAPI) -> list[Row]:
    info = (await api.call("getInternetRadioStations")).get(
        "internetRadioStations"
    ) or {}
    return as_rows(info.get("internetRadioStation"))


async def station_url(api: NavidromeAPI, key: str) -> str:
    for row in await stations(api):
        if str(row["id"]) == key:
            url = row["streamUrl"]
            parsed = urlsplit(url)
            if (
                parsed.scheme in ("http", "https")
                and parsed.hostname
                and parsed.username is None
            ):
                return url
    raise ApiError("Radio station unavailable")


@dataclass
class Page:
    name: str
    entries: list[tuple[str, Row]]
    more: bool


async def browse(api: NavidromeAPI, kind: str, key: str, offset: int) -> Page:
    """Use server paging where available and bound the response sent to HA."""
    label = ROOT.get(kind, kind.title())
    remote = False
    if kind in ALBUM_FILTERS:
        entries = [
            ("album", r)
            for r in await api.albums(ALBUM_FILTERS[kind], PAGE_SIZE + 1, offset)
        ]
        remote = True
    elif kind == "artists":
        data = (await api.call("getArtists")).get("artists") or {}
        entries = [
            ("artist", a)
            for index in as_rows(data.get("index"))
            for a in as_rows(index.get("artist"))
        ]
    elif kind == "favorites":
        entries = grouped((await api.call("getStarred2")).get("starred2") or {})
    elif kind == "genres":
        data = (await api.call("getGenres")).get("genres") or {}
        entries = [
            ("genre", dict(r, id=r["value"]))
            for r in as_rows(data.get("genre"))
            if r.get("value")
        ]
    elif kind == "genre":
        label = key
        data = (
            await api.call(
                "getSongsByGenre", genre=key, offset=offset, count=PAGE_SIZE + 1
            )
        ).get("songsByGenre") or {}
        entries = [("track", r) for r in as_rows(data.get("song"))]
        remote = True
    elif kind == "playlists":
        data = (await api.call("getPlaylists")).get("playlists") or {}
        entries = [("playlist", r) for r in as_rows(data.get("playlist"))]
    elif kind in ("playlist", "album", "artist"):
        data = (await api.call("get" + kind.title(), id=key))[kind]
        label = title(kind, data)
        field, child = {
            "playlist": ("entry", "track"),
            "album": ("song", "track"),
            "artist": ("album", "album"),
        }[kind]
        entries = [(child, r) for r in as_rows(data.get(field))]
    elif kind == "radio":
        entries = [("station", r) for r in await stations(api)]
    elif kind == "discover":
        data = (await api.call("getRandomSongs", size=30)).get("randomSongs") or {}
        entries = [("track", r) for r in as_rows(data.get("song"))]
    else:
        raise ValueError
    if not remote:
        entries = entries[offset:]
    return Page(label, entries[:PAGE_SIZE], len(entries) > PAGE_SIZE)
