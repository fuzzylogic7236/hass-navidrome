"""Response-only actions, scan transitions, privacy and empty-library behavior."""

import json
from pathlib import Path
from unittest.mock import Mock

import probatio
import pytest
import yaml
from conftest import ALBUM, TRACK
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError

from custom_components import navidrome
from custom_components.navidrome.coordinator import NavidromeCoordinator
from custom_components.navidrome.services import SCHEMAS


@pytest.mark.asyncio
async def test_actions(env):
    hass = env.hass
    hass.http = Mock()
    await navidrome.async_setup(hass, {})
    hass.http.register_view.assert_called_once()
    coord = env.entry.runtime_data = NavidromeCoordinator(hass, env.entry, env.api)
    await coord.async_config_entry_first_refresh()
    cases = {
        "get_random_song": {"genre": "Jazz"},
        "get_random_album": {},
        "get_album": {"album_id": "a-1"},
        "get_playlists": {},
        "get_unplayed_albums": {},
        "get_recently_added": {},
        "get_favorites": {},
        "get_playlist": {"playlist_id": "p1"},
        "search": {"query": "orbit"},
        "get_lyrics": {"song_id": "song-1"},
        "get_similar_songs": {"song_id": "song-1"},
    }
    assert set(SCHEMAS) == set(cases)

    async def run(name, params):
        return await hass.services.async_call(
            "navidrome", name, params, blocking=True, return_response=True
        )

    for name, params in cases.items():
        response = await run(name, params)
        if name == "get_lyrics":
            assert response["lyrics"][0]["lines"] == ["test line"]
        else:
            assert response["items"]
            for row in response["items"]:
                assert row["media_content_id"].startswith("media-source://navidrome/")
                assert row["playable"] == (row["kind"] == "track")
                assert not (
                    {"path", "url", "apiKey", "password", "streamUrl", "coverArt"}
                    & row.keys()
                )
    env.tracks = []
    env.albums = []
    assert await run("get_random_song", {}) == {"items": []}
    assert await run("get_random_album", {}) == {"items": [], "album": None}
    env.loaded.clear()
    with pytest.raises(ServiceValidationError):
        await run("get_favorites", {})
    await coord.async_shutdown()


@pytest.mark.asyncio
async def test_events_and_privacy(env):
    hass = env.hass
    coord = NavidromeCoordinator(hass, env.entry, env.api)
    events = []

    @callback
    def record(e):
        events.append((e.event_type, dict(e.data)))

    for name in ("scan_finished", "library_changed", "album_added"):
        hass.bus.async_listen("navidrome_" + name, record)
    env.listeners = [
        dict(TRACK, username="demo"),
        dict(TRACK, username="other"),
        dict(TRACK, username="demo"),
    ]
    await coord.async_config_entry_first_refresh()
    assert coord.data["active_listeners"] == 2 and coord.data["sessions"] == 3
    assert coord.data["listeners"] == {}
    assert "other" not in str(coord.data)
    assert coord.data["tracks"] == 2 and coord.data["albums"] == 1
    assert not events
    coord.watched = {"demo"}
    env.scanning = True
    env.albums.append(dict(ALBUM, id="a-2", songCount=4))
    await coord.async_refresh()
    assert coord.data["albums"] == 1 and coord.data["scanning"]
    assert len(coord.data["listeners"]["demo"]) == 2
    assert "other" not in str(coord.data)
    assert "/private" not in str(coord.data)
    env.scanning = False
    env.last = "2026-01-02T12:00:00Z"
    await coord.async_refresh()
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert [event[0] for event in events] == [
        "navidrome_library_changed",
        "navidrome_album_added",
        "navidrome_scan_finished",
    ]
    assert events[0][1]["current"]["tracks"] == 6
    assert events[1][1]["id"] == "a-2"
    # Short scan entirely between two polling cycles, with an empty library.
    env.albums = []
    env.last = "2026-01-03T12:00:00Z"
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert events[-2][1]["albums_removed"] == 2
    assert events[-1][1]["tracks"] == 0
    assert sum(k == "getAlbumList2" for k, _, _ in env.requests) == 3
    await coord.async_shutdown()


@pytest.mark.asyncio
async def test_poll_recovery_with_empty_album(env):
    coord = NavidromeCoordinator(env.hass, env.entry, env.api)
    env.albums.append({"id": "a-2", "name": "Empty"})
    await coord.async_config_entry_first_refresh()
    assert coord.data["tracks"] == 2 and coord.data["albums"] == 2
    env.problem = "html"
    await coord.async_refresh()
    assert not coord.last_update_success
    assert coord.data["tracks"] == 2
    env.problem = None
    env.last = "2026-01-02T12:00:00Z"
    env.albums = [{"id": "a-2", "name": "Empty"}]
    await coord.async_refresh()
    assert coord.last_update_success
    assert coord.data["tracks"] == 0 and coord.data["albums"] == 1
    await coord.async_shutdown()


def test_package_contract():
    integration = Path(navidrome.__file__).parent
    assert not (integration / "media_player.py").exists()
    assert "media_player" not in navidrome.PLATFORMS
    actions = yaml.safe_load(
        (integration / "services.yaml").read_text(encoding="utf-8")
    )
    translations = json.loads(
        (integration / "translations/en.json").read_text(encoding="utf-8")
    )
    assert actions.keys() == SCHEMAS.keys() == translations["services"].keys()
    for k, fields in SCHEMAS.items():
        assert set(actions[k]["fields"]) == {str(key.schema) for key in fields}
    for bad in (-1, 0, 101):
        with pytest.raises(probatio.Invalid):
            probatio.Schema(SCHEMAS["get_favorites"])({"limit": bad})
