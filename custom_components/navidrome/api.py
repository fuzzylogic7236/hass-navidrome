"""Asynchronous Navidrome OpenSubsonic client. Never put credentials in a URL."""

import secrets
import ssl
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from hashlib import md5
from typing import Any

import aiohttp
from yarl import URL

type Row = dict[str, Any]


class ApiError(Exception):
    """Safe to display. Never include response bodies, query strings or secrets."""


class InvalidAuth(ApiError):
    """The server rejected the account."""


class TLSFailure(ApiError):
    """Certificate validation failed."""


def normalize_url(value: str) -> str:
    url = URL(value.strip())
    if (
        url.scheme != "https"
        or not url.host
        or url.user is not None
        or url.password is not None
        or url.query_string
        or url.fragment
    ):
        raise ValueError("Enter an HTTPS server URL")
    return str(url).rstrip("/")


def as_rows(value: Any) -> list[Row]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise ApiError("Invalid list in the Navidrome response")
    return value


class NavidromeAPI:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        username: str,
        password: str = "",
        api_key: str = "",
        tls: ssl.SSLContext | bool = True,
    ):
        self.session = session
        self.url = normalize_url(url)
        self.username = username.strip()
        self._password = password
        self._key = api_key
        self._tls = tls
        if not self.username or bool(password) == bool(api_key):
            raise ValueError("Provide a user and exactly one authentication method")

    def _form(self, params: Mapping[str, Any]) -> dict[str, str]:
        data = {k: str(v) for k, v in params.items() if v is not None}
        data.update(v="1.16.1", f="json", c="HomeAssistant")
        if self._key:
            data["apiKey"] = self._key
        else:
            salt = secrets.token_hex(16)
            # Required by the legacy Subsonic protocol. Transport always uses TLS.
            token = md5(
                (self._password + salt).encode(), usedforsecurity=False
            ).hexdigest()
            data.update(u=self.username, t=token, s=salt)
        return data

    @asynccontextmanager
    async def request(
        self, endpoint: str, params: Mapping[str, Any], *, byte_range: str | None = None
    ) -> AsyncIterator[aiohttp.ClientResponse]:
        headers = {"Accept-Encoding": "identity"}
        if byte_range:
            headers["Range"] = byte_range
        timeout = aiohttp.ClientTimeout(
            total=None if endpoint == "stream" else 25, connect=10, sock_read=30
        )
        try:
            async with self.session.post(
                f"{self.url}/rest/{endpoint}.view",
                data=self._form(params),
                headers=headers,
                ssl=self._tls,
                allow_redirects=False,
                timeout=timeout,
            ) as response:
                if response.status in (401, 403):
                    raise InvalidAuth("Login rejected")
                if response.status not in (200, 206) and not (
                    endpoint == "stream" and response.status == 416
                ):
                    raise ApiError(f"{endpoint} returned HTTP {response.status}")
                yield response
        except (aiohttp.ClientSSLError, ssl.SSLError) as exc:
            raise TLSFailure("Navidrome certificate verification failed") from exc
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise ApiError("Could not reach Navidrome") from exc

    async def call(self, endpoint: str, **params: Any) -> Row:
        async with self.request(endpoint, params) as response:
            try:
                doc = await response.json(content_type=None)
                body = doc["subsonic-response"]
                if not isinstance(body, dict) or "status" not in body:
                    raise TypeError
            except (ValueError, KeyError, TypeError) as exc:
                raise ApiError("Unexpected Subsonic response") from exc
        if body["status"] != "ok":
            code = (body.get("error") or {}).get("code")
            if code in (40, 41, 42, 43, 44):
                raise InvalidAuth("Login rejected")
            if code == 50:
                raise ApiError("Navidrome denied access to this action")
            raise ApiError(f"Navidrome could not complete {endpoint}")
        return body

    async def identify(self) -> tuple[str, bool]:
        info = await self.call("ping")
        if str(info.get("type", "")).lower() != "navidrome":
            raise ApiError("Expected a Navidrome server")
        profile = (await self.call("getUser", username=self.username)).get("user") or {}
        if str(profile.get("username", "")).casefold() != self.username.casefold():
            raise InvalidAuth("Check the Navidrome username")
        return info.get("serverVersion", "unknown"), bool(profile.get("adminRole"))

    async def albums(
        self, mode: str, size: int, offset: int = 0, **filters: Any
    ) -> list[Row]:
        body = await self.call(
            "getAlbumList2", type=mode, size=size, offset=offset, **filters
        )
        return as_rows((body.get("albumList2") or {}).get("album"))

    async def search(self, query: str, count: int = 30) -> Row:
        return (
            await self.call(
                "search3",
                query=query,
                songCount=count,
                artistCount=count,
                albumCount=count,
            )
        ).get("searchResult3") or {}

    async def catalog(self) -> dict[str, Row]:
        """Page albums once per catalog refresh. Never fetch every audio file."""
        albums: dict[str, Row] = {}
        while True:
            batch = await self.albums("alphabeticalByName", 500, len(albums))
            old = len(albums)
            for album in batch:
                albums[str(album["id"])] = {
                    k: album[k]
                    for k in (
                        "id",
                        "artist",
                        "name",
                        "songCount",
                        "playCount",
                        "created",
                        "coverArt",
                    )
                    if k in album
                }
            if len(albums) - old != len(batch):
                raise ApiError("Catalog pages changed during refresh")
            if len(batch) < 500:
                return albums
