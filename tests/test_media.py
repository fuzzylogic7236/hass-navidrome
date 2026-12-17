"""Exercise the Home Assistant browser, URL signing and media relay."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from conftest import ALBUM, AUDIO, TRACK
from homeassistant.components.http import auth
from homeassistant.components.media_player import (
    BrowseError,
    MediaClass,
    SearchMediaQuery,
    async_process_play_media_url,
)
from homeassistant.components.media_source import MediaSourceItem, Unresolvable
from homeassistant.helpers.http import KEY_HASS

from custom_components.navidrome import catalog, media_source
from custom_components.navidrome.const import PAGE_SIZE
from custom_components.navidrome.coordinator import NavidromeCoordinator
from custom_components.navidrome.proxy import NavidromeView

pytestmark = pytest.mark.asyncio


async def source(env):
    env.entry.runtime_data = NavidromeCoordinator(env.hass, env.entry, env.api)
    return await media_source.async_get_media_source(env.hass)


def uri(env, path=""):
    return MediaSourceItem.from_uri(
        env.hass, "media-source://navidrome" + ("/" + path if path else ""), None
    )


async def test_navigation(env):
    library = await source(env)
    root = await library.async_browse_media(uri(env))
    assert root.can_search and len(root.children) == 10
    for folder in root.children:
        page = await library.async_browse_media(uri(env, folder.identifier))
        assert page.children
        child = page.children[0]
        for _ in range(3):
            if child.can_play:
                break
            child = (
                await library.async_browse_media(uri(env, child.identifier))
            ).children[0]
        assert child.can_play and not child.can_expand
        audio = await library.async_resolve_media(uri(env, child.identifier))
        if folder.identifier == "radio":
            assert audio.url == "https://radio.example/audio"
        else:
            assert (
                audio.url.startswith("/api/navidrome/")
                and audio.mime_type == "audio/mpeg"
            )
    assert any(data.get("genre") == "Jazz / Funk & 鳥" for _, data, _ in env.requests)
    query = SearchMediaQuery(
        search_query="orbit", media_filter_classes=[MediaClass.TRACK]
    )
    found = await library.async_search_media(uri(env), query)
    assert len(found.result) == 1 and found.result[0].can_play
    assert "authSig=" in found.result[0].thumbnail
    assert "example-password" not in json.dumps(found.as_dict())
    with pytest.raises(Unresolvable):
        await library.async_resolve_media(uri(env, "albums"))
    for bad in ("track/..", "track/invalid!!", "track/YS8/extra", "albums~-1"):
        with pytest.raises(BrowseError):
            await library.async_browse_media(uri(env, bad))
    env.loaded.clear()
    with pytest.raises(Unresolvable):
        await library.async_resolve_media(uri(env, found.result[0].identifier))


async def test_paging(env):
    library = await source(env)
    env.albums = [{**ALBUM, "id": str(i)} for i in range(505)]
    env.tracks = [{**TRACK, "id": str(i)} for i in range(PAGE_SIZE + 1)]
    assert len(await env.api.catalog()) == 505
    for path in ("albums", catalog.identifier("playlist", "p1")):
        page = await library.async_browse_media(uri(env, path))
        assert (
            len(page.children) == PAGE_SIZE + 1
            and page.children[-1].title == "Next page"
        )
        next_page = await library.async_browse_media(
            uri(env, page.children[-1].identifier)
        )
        assert catalog.parse(next_page.children[0].identifier)[1] == str(PAGE_SIZE)


async def test_ha_signed_proxy(env, monkeypatch):
    hass = env.hass
    # Only the user store is simulated. HA authenticates each signed HTTP request.
    user = SimpleNamespace(
        id="test", is_active=True, local_only=False, refresh_tokens={}
    )
    token = SimpleNamespace(id="token", user=user)
    user.refresh_tokens["token"] = token
    hass.auth = Mock(
        async_get_user=AsyncMock(return_value=user),
        async_get_refresh_token=Mock(return_value=token),
    )
    monkeypatch.setattr(
        auth.Store, "async_load", AsyncMock(return_value={"content_user": "test"})
    )
    app = web.Application()
    app[KEY_HASS] = hass
    hass.http = None
    await auth.async_setup_auth(hass, app)
    NavidromeView(hass).register(hass, app, app.router)
    library = await source(env)
    track = (await library.async_browse_media(uri(env, "discover"))).children[0]
    play = await library.async_resolve_media(uri(env, track.identifier))
    signed = async_process_play_media_url(hass, play.url, allow_relative_url=True)
    assert (
        "authSig=" in signed
        and "example-password" not in signed
        and "apiKey" not in signed
    )
    async with TestServer(app) as relay:

        async def request(method="GET", path=signed, headers=None):
            async with env.session.request(
                method, relay.make_url(path), headers=headers
            ) as resp:
                return resp.status, resp.headers, await resp.read()

        assert (await request(path=play.url))[0] == 401
        assert (await request(path=signed.replace("/track/", "/cover/")))[0] == 401
        assert (await request(path=track.thumbnail))[2] == b"artwork"
        status, headers, body = await request("HEAD")
        assert (
            status == 200 and not body and int(headers["Content-Length"]) == len(AUDIO)
        )
        assert (await request())[2] == AUDIO
        status, headers, body = await request(headers={"Range": "bytes=2-6"})
        assert (
            status == 206
            and body == AUDIO[2:7]
            and headers["Content-Range"].startswith("bytes 2-6/")
        )
        assert (await request(headers={"Range": "bytes=990000-"}))[0] == 416
        env.media_type = "text/html"
        assert (await request())[0] == 502
        env.loaded.clear()
        assert (await request())[0] == 404
