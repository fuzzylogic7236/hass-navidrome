"""An isolated HTTPS Subsonic server and real Home Assistant value objects."""

import ssl
from datetime import UTC, datetime, timedelta
from hashlib import md5
from ipaddress import ip_address
from types import MappingProxyType, SimpleNamespace

import pytest_asyncio
from aiohttp import ClientSession, TCPConnector, ThreadedResolver, web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from homeassistant import loader
from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame

from custom_components.navidrome import client
from custom_components.navidrome.const import CA_FILE

TRACK = {
    "title": "Blue Window",
    "id": "song-1",
    "artist": "Orbit",
    "album": "City",
    "coverArt": "art-1",
    "contentType": "audio/mpeg",
    "path": "/private/music",
}
ALBUM = {
    "name": "City",
    "id": "a-1",
    "artist": "Orbit",
    "songCount": 2,
    "coverArt": "art-1",
}
ARTIST = {"name": "Orbit", "id": "ar-1"}
AUDIO = b"ID3" + bytes(range(255)) * 1024


def make_certificate(*, ca=True, expired=False):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    crt = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(hours=-1 if expired else 1))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    return crt, key


def test_context(tmp_path):
    crt, key = make_certificate()
    (tmp_path / CA_FILE).write_bytes(crt.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "test.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / CA_FILE, tmp_path / "test.key")
    return context


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = ConfigEntries(hass, {})
    loader.async_setup(hass)
    frame.async_setup(hass)
    hass.data["http.auth"] = "test-content-user"
    e = SimpleNamespace(
        hass=hass,
        requests=[],
        admin=False,
        scanning=False,
        albums=[ALBUM],
        last="2026-01-01T12:00:00Z",
        problem=None,
        error=None,
        tracks=[TRACK],
        listeners=[],
        media_type="audio/mpeg",
    )

    async def server(request):
        method = request.match_info["method"]
        data = dict(await request.post())
        e.requests.append((method, data, request.query_string))
        assert not request.query_string
        assert "password" not in data and "p" not in data
        if e.problem == "redirect":
            raise web.HTTPFound("/outside")
        if e.problem == "html":
            return web.Response(text="<html/>", content_type="text/html")
        if "apiKey" in data:
            assert "u" not in data and "t" not in data
            good = data["apiKey"] == "example-key"
        else:
            good = (
                data["u"] == "demo"
                and data["t"]
                == md5(
                    ("example-password" + data["s"]).encode(), usedforsecurity=False
                ).hexdigest()
            )
        base = {
            "status": "ok",
            "type": "navidrome",
            "serverVersion": "0.54.4",
            "version": "1.16.1",
        }
        if not good:
            return web.json_response(
                {
                    "subsonic-response": {
                        **base,
                        "status": "failed",
                        "error": {"code": 40, "message": "sensitive"},
                    }
                }
            )
        if method == "stream":
            if request.headers.get("Range") == "bytes=2-6":
                return web.Response(
                    status=206,
                    body=AUDIO[2:7],
                    content_type=e.media_type,
                    headers={
                        "Content-Range": f"bytes 2-6/{len(AUDIO)}",
                        "Accept-Ranges": "bytes",
                    },
                )
            if request.headers.get("Range"):
                return web.Response(
                    status=416, headers={"Content-Range": f"bytes */{len(AUDIO)}"}
                )
            return web.Response(body=AUDIO, content_type=e.media_type)
        if method == "getCoverArt":
            return web.Response(body=b"artwork", content_type="image/jpeg")
        offset = int(data.get("offset", 0))
        size = int(data.get("size", 500))
        if method == "startScan":
            e.scanning = True
        scan = {
            "scanning": e.scanning,
            "lastScan": e.last,
            "count": 999,
            "error": e.error,
        }
        group = {"artist": [ARTIST], "album": [ALBUM], "song": e.tracks}
        cases = {
            "ping": {},
            "getUser": {"user": {"username": "demo", "adminRole": e.admin}},
            "getScanStatus": {"scanStatus": scan},
            "startScan": {"scanStatus": scan},
            "getNowPlaying": {"nowPlaying": {"entry": e.listeners}},
            "getArtists": {"artists": {"index": [{"name": "O", "artist": [ARTIST]}]}},
            "getAlbumList2": {
                "albumList2": {"album": e.albums[offset : offset + size]}
            },
            "getArtist": {"artist": {**ARTIST, "album": [ALBUM]}},
            "getAlbum": {"album": {**ALBUM, "song": e.tracks}},
            "getStarred2": {"starred2": group},
            "search3": {"searchResult3": group},
            "getPlaylists": {"playlists": {"playlist": [{"id": "p1", "name": "Road"}]}},
            "getPlaylist": {
                "playlist": {"id": "p1", "name": "Road", "entry": e.tracks}
            },
            "getSong": {"song": TRACK},
            "getRandomSongs": {"randomSongs": {"song": e.tracks}},
            "getSimilarSongs2": {"similarSongs2": {"song": e.tracks}},
            "getGenres": {"genres": {"genre": [{"value": "Jazz / Funk & 鳥"}]}},
            "getSongsByGenre": {"songsByGenre": {"song": e.tracks}},
            "getInternetRadioStations": {
                "internetRadioStations": {
                    "internetRadioStation": [
                        {
                            "id": "r1",
                            "name": "FM",
                            "streamUrl": "https://radio.example/audio",
                        }
                    ]
                }
            },
            "getLyricsBySongId": {
                "lyricsList": {
                    "structuredLyrics": [
                        {"lang": "eng", "line": [{"value": "test line"}]}
                    ]
                }
            },
        }
        return web.json_response({"subsonic-response": {**base, **cases[method]}})

    app = web.Application()
    app.router.add_post("/rest/{method}.view", server)
    upstream = TestServer(app, scheme="https")
    await upstream.start_server(ssl=test_context(tmp_path))
    async with (
        upstream,
        ClientSession(connector=TCPConnector(resolver=ThreadedResolver())) as session,
    ):
        e.session = session
        monkeypatch.setattr(client, "async_get_clientsession", lambda _: session)
        e.data = {
            "username": "demo",
            "password": "example-password",
            "private_ca": True,
            "url": str(upstream.make_url("/"))
            .rstrip("/")
            .replace("http://", "https://"),
        }
        e.entry = ConfigEntry(
            domain="navidrome",
            title="Navidrome",
            version=1,
            minor_version=1,
            subentries_data=None,
            data=e.data,
            options={},
            unique_id=None,
            source="user",
            discovery_keys=MappingProxyType({}),
            state=ConfigEntryState.SETUP_IN_PROGRESS,
        )
        e.loaded = [e.entry]
        monkeypatch.setattr(
            ConfigEntries, "async_loaded_entries", lambda _, domain: e.loaded
        )
        e.api = await client.make_api(hass, e.data)
        yield e
        await hass.async_block_till_done()
