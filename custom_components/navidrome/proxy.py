"""Authenticated stream and artwork relay. No user-provided upstream URLs."""

import re

import aiohttp
from aiohttp import web
from homeassistant.helpers.http import HomeAssistantView

from .api import ApiError
from .catalog import decode, encode
from .coordinator import active

PREFIX = "/api/navidrome"
IMAGES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}


def path(entry_id: str, kind: str, key: str) -> str:
    return f"{PREFIX}/{entry_id}/{kind}/{encode(key)}"


class NavidromeView(HomeAssistantView):
    url = PREFIX + "/{entry_id}/{kind}/{token}"
    name = "api:navidrome:media"
    requires_auth = True

    def __init__(self, hass):
        self.hass = hass

    async def get(self, request, entry_id, kind, token):
        coord = active(self.hass)
        if not coord or entry_id != coord.entry_id or kind not in ("track", "cover"):
            raise web.HTTPNotFound
        try:
            key = decode(token)
        except ValueError:
            raise web.HTTPNotFound from None
        is_cover = kind == "cover"
        byte_range = None if is_cover else request.headers.get("Range")
        if byte_range and not re.fullmatch(
            r"bytes=(?:[0-9]+-[0-9]*|-[0-9]+)", byte_range
        ):
            raise web.HTTPRequestRangeNotSatisfiable
        response = None
        try:
            async with coord.api.request(
                "getCoverArt" if is_cover else "stream",
                {"id": key, "size": 320 if is_cover else None},
                byte_range=byte_range,
            ) as src:
                if src.status == 416:
                    raise web.HTTPRequestRangeNotSatisfiable(
                        headers={
                            k: src.headers[k]
                            for k in ("Content-Range",)
                            if k in src.headers
                        }
                    )
                mime = src.content_type
                if is_cover:
                    if mime not in IMAGES:
                        raise web.HTTPNotFound
                elif not (
                    mime.startswith("audio/")
                    or mime in ("application/ogg", "application/octet-stream")
                ):
                    raise web.HTTPBadGateway
                headers = {
                    k: src.headers[k]
                    for k in (
                        "Content-Length",
                        "Content-Range",
                        "Accept-Ranges",
                        "Last-Modified",
                    )
                    if k in src.headers
                }
                headers["Content-Type"] = mime
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Cache-Control"] = (
                    "private, max-age=600" if is_cover else "private, no-store"
                )
                response = web.StreamResponse(status=src.status, headers=headers)
                await response.prepare(request)
                if request.method != "HEAD":
                    async for chunk in src.content.iter_chunked(65536):
                        await response.write(chunk)
                await response.write_eof()
                return response
        except ApiError, aiohttp.ClientError, ConnectionError, TimeoutError:
            if response is None or not response.prepared:
                raise web.HTTPBadGateway from None
            # Do not splice an error document into a partially delivered track.
            if request.transport:
                request.transport.close()
            return response

    head = get
