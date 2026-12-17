"""Discovery actions only return data. The calling script selects the player."""

import probatio as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .api import ApiError, Row, as_rows
from .catalog import grouped, item_data
from .const import DOMAIN
from .coordinator import NavidromeCoordinator, active

TEXT = vol.All(str, vol.Length(min=1, max=512))
LIMIT = vol.Optional("limit", default=20)
SIZE = vol.All(vol.Coerce(int), vol.Range(min=1, max=100))
OFFSET = vol.Optional("offset", default=0)
PAGING = {LIMIT: SIZE, OFFSET: vol.All(vol.Coerce(int), vol.Range(min=0, max=1000000))}
SONG = vol.Required("song_id")
SCHEMAS = {
    "get_random_song": {vol.Optional("genre"): TEXT},
    "get_random_album": {},
    "get_album": {vol.Required("album_id"): TEXT},
    "get_playlists": PAGING,
    "get_similar_songs": {SONG: TEXT, LIMIT: SIZE},
    "get_recently_added": PAGING,
    "get_unplayed_albums": PAGING,
    "get_favorites": PAGING,
    "get_playlist": {vol.Required("playlist_id"): TEXT, **PAGING},
    "get_lyrics": {SONG: TEXT},
    "search": {vol.Required("query"): TEXT, LIMIT: SIZE},
}


async def discover(coord: NavidromeCoordinator, action: str, params: Row) -> Row:
    api = coord.api
    limit = params.get("limit", 20)
    offset = params.get("offset", 0)
    if action == "get_random_song":
        data = await api.call("getRandomSongs", size=1, genre=params.get("genre"))
        rows = as_rows((data.get("randomSongs") or {}).get("song"))
        return {"items": [item_data("track", r) for r in rows]}
    if action in ("get_album", "get_random_album"):
        if action == "get_random_album":
            albums = await api.albums("random", 1)
            if not albums:
                return {"album": None, "items": []}
            album_id = albums[0]["id"]
        else:
            album_id = params["album_id"]
        album = (await api.call("getAlbum", id=album_id))["album"]
        return {
            "album": item_data("album", album),
            "items": [item_data("track", r) for r in as_rows(album.get("song"))],
        }
    if action == "get_similar_songs":
        data = await api.call("getSimilarSongs2", id=params["song_id"], count=limit)
        return {
            "items": [
                item_data("track", r)
                for r in as_rows((data.get("similarSongs2") or {}).get("song"))
            ]
        }
    if action == "get_recently_added":
        return {
            "items": [
                item_data("album", r) for r in await api.albums("newest", limit, offset)
            ]
        }
    if action == "get_unplayed_albums":
        rows = [r for r in coord.albums.values() if not r.get("playCount")]
        return {
            "items": [item_data("album", r) for r in rows[offset : offset + limit]],
            "total": len(rows),
        }
    if action == "get_playlists":
        data = (await api.call("getPlaylists")).get("playlists") or {}
        lists = as_rows(data.get("playlist"))
        return {
            "items": [item_data("playlist", r) for r in lists[offset : offset + limit]],
            "total": len(lists),
        }
    if action == "get_playlist":
        playlist = (await api.call("getPlaylist", id=params["playlist_id"]))["playlist"]
        tracks = as_rows(playlist.get("entry"))
        return {
            "name": playlist.get("name"),
            "total": len(tracks),
            "items": [item_data("track", r) for r in tracks[offset : offset + limit]],
        }
    if action == "get_favorites":
        rows = grouped((await api.call("getStarred2")).get("starred2") or {})
        return {
            "items": [item_data(k, r) for k, r in rows[offset : offset + limit]],
            "total": len(rows),
        }
    if action == "get_lyrics":
        data = await api.call("getLyricsBySongId", id=params["song_id"])
        lyrics = as_rows((data.get("lyricsList") or {}).get("structuredLyrics"))
        return {
            "lyrics": [
                {
                    "language": lyric.get("lang"),
                    "lines": [
                        line.get("value", "") for line in as_rows(lyric.get("line"))
                    ],
                }
                for lyric in lyrics
            ]
        }
    if action == "search":
        results = grouped(await api.search(params["query"], limit))
        return {"items": [item_data(k, r) for k, r in results]}
    raise ServiceValidationError("Unknown Navidrome action")


@callback
def register_services(hass: HomeAssistant):
    async def handle(call: ServiceCall):
        if (coord := active(hass)) is None:
            raise ServiceValidationError("Set up Navidrome first")
        try:
            return await discover(coord, call.service, dict(call.data))
        except ApiError as exc:
            raise HomeAssistantError(str(exc)) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise HomeAssistantError("Unexpected Navidrome response") from exc

    for name, schema in SCHEMAS.items():
        hass.services.async_register(
            DOMAIN,
            name,
            handle,
            schema=vol.Schema(schema),
            supports_response=SupportsResponse.ONLY,
        )
