"""Founders audit, dimension secrets-public-repo: API keys must reach the connector exactly as typed.

SEC-1: ``TW_KEYS__<NAME>`` environment values must not be type-coerced (a digit-only key lost its leading zeros,
       '1234E567' became 'inf', 'on' became 'True', 'null' became '').
SEC-2: PUT /api/config must refuse (422) a key value that is not a string instead of saving its Python repr over
       the real secret.
"""
from __future__ import annotations

import copy
import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tw-secrets-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_APP__NO_SCHEDULER", "1")

import pytest  # noqa: E402

from tankerwatch import config as config_mod  # noqa: E402
from tankerwatch.config import DEFAULTS, Settings, _apply_env  # noqa: E402

# Shapes _coerce() would mangle, and what a connector must receive for each.
AWKWARD_KEYS = {
    "TW_KEYS__EIA": "00012345",            # int() drops the leading zeros
    "TW_KEYS__ALPHAVANTAGE": "1234E567",   # float() -> inf
    "TW_KEYS__DATALASTIC": "on",           # bool -> True
    "TW_KEYS__AISSTREAM": "null",          # null-like -> ''
    "TW_KEYS__OPENSKY": "[abc]",           # yaml.safe_load -> ['abc']
    "TW_KEYS__NEWSAPI": " padded ",        # whitespace is part of what was typed
}


@pytest.fixture
def awkward_env(monkeypatch):
    for k, v in AWKWARD_KEYS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("TW_UI__CRT", "on")          # a non-key override must still be coerced
    monkeypatch.setenv("TW_APP__NO_SCHEDULER", "1")
    yield


class TestEnvKeysVerbatim:
    def test_apply_env_keeps_key_strings_verbatim(self, awkward_env):
        cfg = _apply_env(copy.deepcopy(DEFAULTS))
        for env_name, typed in AWKWARD_KEYS.items():
            name = env_name[len("TW_KEYS__"):].lower()
            assert cfg["keys"][name] == typed, (name, cfg["keys"][name])
            assert isinstance(cfg["keys"][name], str)
        # coercion still applies outside the keys section
        assert cfg["ui"]["crt"] is True

    def test_settings_key_returns_what_was_typed(self, awkward_env):
        s = Settings(path=_TMP / "does-not-exist.yaml")
        assert s.key("eia") == "00012345"
        assert s.key("alphavantage") == "1234E567"
        assert s.key("datalastic") == "on"
        assert s.key("aisstream") == "null"
        assert s.key("opensky") == "[abc]"
        assert s.has_key("eia", "alphavantage", "datalastic", "aisstream")

    def test_coerce_itself_unchanged_for_other_sections(self):
        assert config_mod._coerce("00012345") == 12345
        assert config_mod._coerce("on") is True
        assert config_mod._coerce("null") == ""


@pytest.fixture(scope="module")
def api_client():
    import tankerwatch.db as dbmod
    from fastapi.testclient import TestClient
    from tankerwatch import api as api_mod
    from tankerwatch.config import settings as live
    saved_path, saved_data = live.path, copy.deepcopy(live.data)
    live.data.setdefault("app", {})["no_scheduler"] = "1"
    live.data["app"]["data_dir"] = str(_TMP / "data")
    live.data["data_mode"] = "simulation"
    live.path = _TMP / "config.yaml"
    dbmod._db = None
    app = api_mod.create_app()
    with TestClient(app) as c:
        yield c
    dbmod._db = None
    live.path, live.data = saved_path, saved_data      # leave no test keys behind for sibling modules


class TestConfigPutKeyShape:
    REAL = "DLSECRETKEY123456789"

    def _put(self, client, body, **kw):
        return client.put("/api/config", json=body, **kw)

    def test_non_string_key_is_422_and_real_key_survives(self, api_client):
        from tankerwatch.config import settings as live
        assert self._put(api_client, {"keys": {"datalastic": self.REAL}}).status_code == 200
        assert live.key("datalastic") == self.REAL
        file_before = live.path.read_text()

        for bad in ({"nested": "SECRETINERR123"}, ["SECRETINERR123"], True, False):
            r = self._put(api_client, {"keys": {"datalastic": bad}})
            assert r.status_code == 422, (bad, r.status_code, r.text)
            assert "must be a string" in r.text
            assert "SECRETINERR123" not in r.text and self.REAL not in r.text
            assert live.key("datalastic") == self.REAL
            assert live.path.read_text() == file_before
            assert "nested" not in live.path.read_text() and "SECRETINERR123" not in live.path.read_text()

        # the keys section itself must be a mapping
        r = self._put(api_client, {"keys": ["datalastic", "x"]})
        assert r.status_code == 422, r.text
        assert live.key("datalastic") == self.REAL

    def test_numeric_and_masked_values_behave(self, api_client):
        from tankerwatch.config import settings as live
        assert self._put(api_client, {"keys": {"eia": "00012345"}}).status_code == 200
        assert live.key("eia") == "00012345"                  # leading zeros kept through YAML round-trip
        # a bare JSON number is kept as its text (what the user typed), never a repr of a container
        assert self._put(api_client, {"keys": {"eia": 4242}}).status_code == 200
        assert live.key("eia") == "4242"
        # a masked value round-tripped from GET never overwrites the real key, and null is "leave alone"
        masked = api_client.get("/api/config").json()["keys"]["eia"]
        assert self._put(api_client, {"keys": {"eia": masked}}).status_code == 200
        assert self._put(api_client, {"keys": {"eia": None}}).status_code == 200
        assert live.key("eia") == "4242"
