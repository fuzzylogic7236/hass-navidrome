"""Config flow, transport and actual entity setup against a TLS test server."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntries
from homeassistant.const import Platform

from custom_components import navidrome as nd
from custom_components.navidrome import binary_sensor, button, client, sensor
from custom_components.navidrome.api import (
    ApiError,
    InvalidAuth,
    TLSFailure,
    normalize_url,
)
from custom_components.navidrome.config_flow import NavidromeFlow

pytestmark = pytest.mark.asyncio


async def test_login(env):
    assert await env.api.identify() == ("0.54.4", False)
    assert env.requests[0][1]["s"] != env.requests[1][1]["s"]
    keyed = await client.make_api(
        env.hass, {**env.data, "password": "", "api_key": "example-key"}
    )
    assert await keyed.identify() == ("0.54.4", False)
    bad = await client.make_api(env.hass, {**env.data, "password": "wrong"})
    with pytest.raises(InvalidAuth, match="Login rejected"):
        await bad.identify()
    untrusted = await client.make_api(env.hass, {**env.data, "private_ca": False})
    with pytest.raises(TLSFailure):
        await untrusted.identify()
    for issue in ("redirect", "html"):
        env.problem = issue
        with pytest.raises(ApiError):
            await env.api.identify()


async def test_flow(env):
    flow = NavidromeFlow()
    flow.hass = env.hass
    flow.context = {"source": "user"}
    form = await flow.async_step_user()
    valid = form["data_schema"](env.data)
    for url in (
        "http://host",
        "https://me:pass@host/",
        "https://host/?query=1",
        "https://host/#test",
    ):
        with pytest.raises(ValueError):
            normalize_url(url)
    for change, code in [
        ({"password": "bad"}, "invalid_auth"),
        ({"api_key": "also"}, "credentials"),
        ({"private_ca": False}, "tls"),
    ]:
        failed = await flow.async_step_user({**valid, **change})
        assert failed["errors"] == {"base": code}
    result = await flow.async_step_user(valid)
    assert result["type"] == "create_entry" and result["data"]["url"] == env.data["url"]


@pytest.mark.parametrize("admin", [False, True])
async def test_entry_and_entities(env, admin, monkeypatch):
    env.admin = admin
    setup = AsyncMock()
    unload = AsyncMock()
    monkeypatch.setattr(ConfigEntries, "async_forward_entry_setups", setup)
    monkeypatch.setattr(ConfigEntries, "async_unload_platforms_or_raise", unload)
    await nd.async_setup_entry(env.hass, env.entry)
    assert set(setup.await_args.args[1]) == {
        Platform.SENSOR,
        Platform.BINARY_SENSOR,
        Platform.BUTTON,
    }
    added = []
    for platform in (sensor, binary_sensor, button):
        await platform.async_setup_entry(env.hass, env.entry, added.extend)
    entities = {entity.key: entity for entity in added}
    assert len(entities) == 10 + int(admin)
    assert entities["tracks"].native_value == 2
    assert entities["online"].is_on
    assert ("scan_library" in entities) == admin
    if admin:
        await entities["scan_library"].async_press()
        assert env.scanning
    await nd.async_unload_entry(env.hass, env.entry)
    unload.assert_awaited_once()
    await env.entry.runtime_data.async_shutdown()
