"""Browse, search and resolve audio for the existing Home Assistant players."""

from datetime import timedelta

from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.media_player import (
    BrowseError,
    MediaClass,
    MediaType,
    SearchMedia,
    SearchMediaQuery,
)
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.core import HomeAssistant

from . import catalog
from .api import ApiError, Row
from .const import DOMAIN, NAME, PAGE_SIZE
from .coordinator import active
from .proxy import path

CLASSES = {
    "track": MediaClass.TRACK,
    "album": MediaClass.ALBUM,
    "artist": MediaClass.ARTIST,
    "genre": MediaClass.GENRE,
    "playlist": MediaClass.PLAYLIST,
    "station": MediaClass.CHANNEL,
}


async def async_get_media_source(hass: HomeAssistant):
    return NavidromeSource(hass)


def folder(identifier: str | None, name: str, children=None, search=False):
    return BrowseMediaSource(
        domain=DOMAIN,
        identifier=identifier,
        media_class=MediaClass.DIRECTORY,
        media_content_type=MediaType.MUSIC,
        title=name,
        can_play=False,
        can_expand=True,
        can_search=search,
        children=children,
    )


class NavidromeSource(MediaSource):
    name = NAME

    def __init__(self, hass: HomeAssistant):
        super().__init__(DOMAIN)
        self.hass = hass

    def _node(self, entry_id: str, kind: str, row: Row):
        thumb = None
        if cover := row.get("coverArt"):
            thumb = async_sign_path(
                self.hass, path(entry_id, "cover", str(cover)), timedelta(minutes=30)
            )
        playable = kind in ("track", "station")
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=catalog.identifier(kind, str(row["id"])),
            title=catalog.title(kind, row),
            thumbnail=thumb,
            media_class=CLASSES[kind],
            media_content_type=catalog.mime(row) if playable else MediaType.MUSIC,
            can_play=playable,
            can_expand=not playable,
        )

    async def async_browse_media(self, item: MediaSourceItem):
        coord = active(self.hass)
        if not coord:
            raise BrowseError("Navidrome is unavailable")
        if not item.identifier:
            return folder(
                None, NAME, [folder(k, v) for k, v in catalog.ROOT.items()], search=True
            )
        try:
            kind, key, offset = catalog.parse(item.identifier)
            page = await catalog.browse(coord.api, kind, key, offset)
            children = [self._node(coord.entry_id, k, r) for k, r in page.entries]
            if page.more:
                base = catalog.identifier(kind, key)
                children.append(
                    folder(f"{base}~{offset // PAGE_SIZE + 1}", "Next page")
                )
            return folder(item.identifier, page.name, children)
        except (ApiError, KeyError, ValueError, TypeError) as exc:
            raise BrowseError("Unable to browse this Navidrome folder") from exc

    async def async_search_media(self, item: MediaSourceItem, query: SearchMediaQuery):
        coord = active(self.hass)
        if not coord:
            raise BrowseError("Navidrome is unavailable")
        if not query.search_query.strip():
            return SearchMedia(result=[])
        try:
            results = catalog.grouped(await coord.api.search(query.search_query))
            return SearchMedia(
                result=[
                    self._node(coord.entry_id, k, r)
                    for k, r in results
                    if not query.media_filter_classes
                    or CLASSES[k] in query.media_filter_classes
                ]
            )
        except (ApiError, KeyError, ValueError, TypeError) as exc:
            raise BrowseError("Navidrome search failed") from exc

    async def async_resolve_media(self, item: MediaSourceItem):
        coord = active(self.hass)
        if not coord:
            raise Unresolvable("Navidrome is unavailable")
        try:
            kind, key, offset = catalog.parse(item.identifier or "")
            if not offset and kind == "track":
                song = (await coord.api.call("getSong", id=key))["song"]
                # HA signs relative media URLs for the selected player on demand.
                return PlayMedia(path(coord.entry_id, "track", key), catalog.mime(song))
            if not offset and kind == "station":
                return PlayMedia(
                    await catalog.station_url(coord.api, key), "audio/mpeg"
                )
        except (ApiError, KeyError, ValueError, TypeError) as exc:
            raise Unresolvable("Could not resolve the selected audio") from exc
        raise Unresolvable("Select a track or station")
