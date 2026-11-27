"""Local fixture server is deterministic and serves stability fixtures."""

from __future__ import annotations

import json
from urllib.request import urlopen

from tests.fixtures.server import FixtureServer


def test_fixture_server_routes() -> None:
    with FixtureServer() as server:
        assert "Static page" in urlopen(f"{server.base_url}/static").read().decode()
        assert "Slow page" in urlopen(f"{server.base_url}/slow").read().decode()
        final = urlopen(f"{server.base_url}/redirect").read().decode()
        assert "Final" in final
        empty = urlopen(f"{server.base_url}/empty").read().decode()
        assert "<body></body>" in empty
        data = json.loads(urlopen(f"{server.base_url}/api/data").read())
        assert data["value"] == "loaded"
