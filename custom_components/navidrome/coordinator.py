"""Poll activity separately from expensive library refreshes."""

import logging
from datetime import datetime, timedelta
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ApiError, InvalidAuth, NavidromeAPI, Row, as_rows
from .catalog import item_data
from .const import CONF_LISTENERS, DOMAIN, POLL_SECONDS

_LOGGER = logging.getLogger(__name__)
type NavidromeEntry = ConfigEntry[NavidromeCoordinator]


def active(hass: HomeAssistant) -> NavidromeCoordinator | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


def listening(entries: list[Row], watched: set[str]) -> Row:
    users = set()
    details = {}
    for row in entries:
        user = (row.get("username") or "").casefold()
        if user:
            users.add(user)
        if user in watched:
            details.setdefault(user, []).append(
                {
                    k: row[k]
                    for k in ("title", "artist", "album", "id", "playerName")
                    if k in row
                }
            )
    return {
        "active_listeners": len(users),
        "sessions": len(entries),
        "listeners": details,
    }


def scan_time(value):
    if not value or str(value).startswith("0001-"):
        return None
    timestamp = datetime.fromisoformat(value)
    return timestamp if timestamp.tzinfo else None


class NavidromeCoordinator(DataUpdateCoordinator[Row]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: NavidromeAPI):
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(seconds=POLL_SECONDS),
            always_update=False,
        )
        self.entry_id = entry.entry_id
        self.api = api
        self.watched = {
            name.strip().casefold()
            for name in entry.options.get(CONF_LISTENERS, "").split(",")
            if name.strip()
        }
        self.albums: dict[str, Row] = {}
        self._stats: Row = {}
        self._refresh_at = 0.0
        self._scan: Row | None = None
        self.admin = False
        self.version = "unknown"

    async def _async_setup(self):
        try:
            self.version, self.admin = await self.api.identify()
        except InvalidAuth as exc:
            raise ConfigEntryAuthFailed(str(exc)) from exc
        except ApiError as exc:
            raise UpdateFailed(str(exc)) from exc

    async def _async_update_data(self) -> Row:
        try:
            scan = (await self.api.call("getScanStatus"))["scanStatus"]
            currently = (await self.api.call("getNowPlaying")).get("nowPlaying") or {}
            activity = listening(as_rows(currently.get("entry")), self.watched)
            scanning = bool(scan["scanning"])
            last = scan_time(scan.get("lastScan"))
            error = scan.get("error")
            finished = bool(
                self._scan is not None
                and not scanning
                and (self._scan["scanning"] or last != self._scan["last_scan"])
            )
            if not scanning and (finished or monotonic() >= self._refresh_at):
                await self._refresh_library()
            self._scan = {
                "scanning": scanning,
                "last_scan": last,
                "scan_error": str(error)[:250] if error else None,
            }
            if finished:
                self._event(
                    "scan_finished",
                    {
                        "last_scan": last.isoformat() if last else None,
                        "error": self._scan["scan_error"],
                        **self._stats,
                    },
                )
            return {"version": self.version, **self._scan, **activity, **self._stats}
        except InvalidAuth as exc:
            raise ConfigEntryAuthFailed(str(exc)) from exc
        except (ApiError, TypeError, KeyError, ValueError) as exc:
            raise UpdateFailed("Unable to refresh Navidrome data") from exc

    def _event(self, name: str, details: Row):
        self.hass.bus.async_fire(
            f"{DOMAIN}_{name}", {"entry_id": self.entry_id, **details}
        )

    async def _refresh_library(self):
        albums = await self.api.catalog()
        artists = (await self.api.call("getArtists")).get("artists") or {}
        stats = {
            "albums": len(albums),
            # Navidrome 0.54 omits songCount when its value is zero.
            "tracks": sum(int(row.get("songCount", 0)) for row in albums.values()),
            "artists": sum(
                len(as_rows(idx.get("artist"))) for idx in as_rows(artists.get("index"))
            ),
        }
        old = self._stats
        added = albums.keys() - self.albums.keys()
        removed = self.albums.keys() - albums.keys()
        self._stats = stats
        self.albums = albums
        self._refresh_at = monotonic() + 3600
        # The initial successful inventory is the reference point, not a bulk import.
        if not old or not (added or removed or old != stats):
            return
        self._event(
            "library_changed",
            {
                "previous": old,
                "current": stats,
                "albums_added": len(added),
                "albums_removed": len(removed),
            },
        )
        # Bound notification fan-out when thousands of albums are imported.
        for key in sorted(
            added, key=lambda k: albums[k].get("created") or "", reverse=True
        )[:25]:
            self._event("album_added", item_data("album", albums[key]))
