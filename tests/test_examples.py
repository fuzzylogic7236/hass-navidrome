"""Validate both YAML examples and drive the script through HA's native action call."""

from pathlib import Path

import pytest
import yaml
from homeassistant.components.automation.config import PLATFORM_SCHEMA
from homeassistant.components.script.config import SCRIPT_ENTITY_SCHEMA
from homeassistant.helpers import template
from homeassistant.helpers.script import Script

from custom_components.navidrome.coordinator import NavidromeCoordinator
from custom_components.navidrome.services import register_services

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.asyncio
async def test_native_script(env):
    hass = env.hass
    template.async_setup(hass)
    awaitable_calls = []

    async def record(call):
        awaitable_calls.append(dict(call.data))

    PLATFORM_SCHEMA(yaml.safe_load((EXAMPLES / "library_alert.yaml").read_text()))
    definition = SCRIPT_ENTITY_SCHEMA(
        yaml.safe_load((EXAMPLES / "play_random_song.yaml").read_text())
    )
    env.entry.runtime_data = NavidromeCoordinator(hass, env.entry, env.api)
    register_services(hass)
    hass.services.async_register("media_player", "play_media", record)
    script = Script(hass, definition["sequence"], "Play a random song", "script")
    await script.async_run({"speaker": "media_player.test"})
    assert len(awaitable_calls) == 1
    assert awaitable_calls[0]["media_content_id"].startswith(
        "media-source://navidrome/track/"
    )
    assert awaitable_calls[0]["entity_id"] in (
        "media_player.test",
        ["media_player.test"],
    )
    assert "genre" not in env.requests[-1][1]
    env.tracks = []
    await script.async_run({"speaker": "media_player.test", "genre": "Jazz"})
    assert env.requests[-1][1]["genre"] == "Jazz"
    assert len(awaitable_calls) == 1
