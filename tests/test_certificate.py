"""Exercise the native HA upload handler, config forms and TLS trust lifecycle."""

import json
import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
import pytest_asyncio
from aiohttp import FormData, web
from aiohttp.test_utils import TestServer
from conftest import make_certificate
from cryptography.hazmat.primitives.serialization import Encoding
from homeassistant.components.file_upload import DOMAIN, FileUploadData, FileUploadView
from homeassistant.helpers.http import KEY_HASS
from homeassistant.helpers.selector import FileSelector

from custom_components.navidrome.api import NavidromeAPI
from custom_components.navidrome.certificate import MAX_CERT_BYTES
from custom_components.navidrome.client import make_api
from custom_components.navidrome.config_flow import NavidromeFlow
from custom_components.navidrome.const import CA_FILE

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def setup_flow(env, tmp_path):
    # The server keeps the key and certificate. HA has no legacy file here.
    cert_path = (tmp_path / CA_FILE).rename(tmp_path / "fixture.crt")
    env.pem = cert_path.read_bytes()
    env.credentials = {k: v for k, v in env.data.items() if k != "private_ca"}
    flow = NavidromeFlow()
    flow.hass = env.hass
    flow.context = {"source": "user"}
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    store = env.hass.data[DOMAIN] = FileUploadData(uploads, {})
    app = web.Application()
    app[KEY_HASS] = env.hass
    app.router.add_post(FileUploadView.url, FileUploadView().post)
    async with TestServer(app) as server:

        async def upload(content):
            form = FormData()
            form.add_field("file", content, filename="certificate.crt")
            async with env.session.post(
                server.make_url(FileUploadView.url), data=form
            ) as response:
                assert response.status == 200
                return (await response.json())["file_id"]

        env.upload = upload
        yield flow
    assert not store.files and not list(uploads.iterdir())
    assert not (tmp_path / CA_FILE).exists()


@pytest.mark.parametrize("encoding", ["pem", "der"])
async def test_upload_and_restart(env, setup_flow, encoding):
    form = await setup_flow.async_step_user()
    schema = form["data_schema"]
    assert isinstance(schema.schema["ca_upload"], FileSelector)
    assert "private_ca" not in schema.schema
    data = (
        env.pem.replace(b"\n", b"\r\n")
        if encoding == "pem"
        else ssl.PEM_cert_to_DER_cert(env.pem.decode())
    )
    file_id = await env.upload(data)
    submitted = schema(dict(env.credentials, ca_upload=file_id))
    result = await setup_flow.async_step_user(submitted)
    assert result["type"] == "create_entry"
    saved = json.loads(json.dumps(result["data"]))
    assert saved["private_ca"] and saved["ca_pem"] == env.pem.decode()
    assert "ca_upload" not in saved and file_id not in str(saved)
    assert "certificate.crt" not in str(saved)
    assert await (await make_api(env.hass, saved)).identify() == ("0.54.4", False)


@pytest.mark.parametrize("resubmit_id", [True, False])
async def test_login_retry(env, setup_flow, resubmit_id):
    file_id = await env.upload(env.pem)
    failed = await setup_flow.async_step_user(
        dict(env.credentials, password="invalid", ca_upload=file_id)
    )
    assert failed["errors"] == {"base": "invalid_auth"}
    retry = failed["data_schema"](env.credentials)
    assert retry["private_ca"] is True
    if resubmit_id:
        retry["ca_upload"] = file_id
    result = await setup_flow.async_step_user(retry)
    assert result["data"]["ca_pem"] == env.pem.decode()


async def test_reject_bad_uploads(env, setup_flow, tmp_path):
    cases = [
        (b"", "invalid_ca"),
        (b"invalid", "invalid_ca"),
        (b"X" * (MAX_CERT_BYTES + 1), "invalid_ca"),
        (env.pem * 2, "invalid_ca"),
        (env.pem + (tmp_path / "test.key").read_bytes(), "invalid_ca"),
        (make_certificate(ca=False)[0].public_bytes(Encoding.PEM), "not_ca"),
        (make_certificate(expired=True)[0].public_bytes(Encoding.PEM), "ca_date"),
    ]
    for raw, reason in cases:
        file_id = await env.upload(raw)
        failed = await setup_flow.async_step_user(
            dict(env.credentials, ca_upload=file_id)
        )
        assert failed["errors"] == {"ca_upload": reason}
    missing = await setup_flow.async_step_user(
        dict(env.credentials, ca_upload=uuid4().hex)
    )
    assert missing["errors"] == {"ca_upload": "upload_missing"}
    assert not env.requests


@pytest.mark.parametrize("source", ["reconfigure", "reauth"])
async def test_reuse_and_replace(env, setup_flow, monkeypatch, source):
    flow = setup_flow
    flow.context = {"source": source}
    entry = SimpleNamespace(data=dict(env.data, api_key="", ca_pem=env.pem.decode()))
    monkeypatch.setattr(flow, f"_get_{source}_entry", lambda: entry)
    save = Mock(return_value={"type": "abort"})
    monkeypatch.setattr(flow, "async_update_reload_and_abort", save)
    submit = (
        flow.async_step_reconfigure
        if source == "reconfigure"
        else flow.async_step_reauth_confirm
    )
    schema = (await submit())["data_schema"]
    values = schema(env.credentials)
    assert values["private_ca"]
    await submit(values)
    save.assert_called_once_with(entry, data=entry.data)
    save.reset_mock()
    bad = await env.upload(make_certificate()[0].public_bytes(Encoding.PEM))
    failed = await submit(dict(values, ca_upload=bad))
    assert failed["errors"] == {"base": "tls"}
    save.assert_not_called()
    assert entry.data["ca_pem"] == env.pem.decode()
    good = await env.upload(env.pem)
    await submit(dict(values, ca_upload=good, private_ca=False))
    save.assert_called_once_with(entry, data=entry.data)


async def test_restore_default_trust(env, setup_flow, monkeypatch):
    flow = setup_flow
    flow.context = {"source": "reconfigure"}
    entry = SimpleNamespace(data=dict(env.data, api_key="", ca_pem=env.pem.decode()))
    monkeypatch.setattr(flow, "_get_reconfigure_entry", lambda: entry)
    save = Mock(return_value={"type": "abort"})
    monkeypatch.setattr(flow, "async_update_reload_and_abort", save)
    values = dict(env.credentials, private_ca=False)
    # The fixture server still requires our private CA, so disabling it fails.
    failed = await flow.async_step_reconfigure(values)
    assert failed["errors"] == {"base": "tls"}
    save.assert_not_called()
    # Simulate a move to a server that verifies with default trust.
    monkeypatch.setattr(
        NavidromeAPI, "identify", AsyncMock(return_value=("1.0", False))
    )
    await flow.async_step_reconfigure(values)
    save.assert_called_once_with(entry, data=dict(values, api_key=""))
