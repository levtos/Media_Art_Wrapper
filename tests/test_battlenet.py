import asyncio
from dataclasses import dataclass
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
import types


@dataclass
class _ArtworkQuery:
    title: str | None


@dataclass
class _ArtworkResult:
    provider_name: str
    image_url: str | None
    confidence: float = 1.0
    image: bytes | None = None
    content_type: str = "image/jpeg"


class _ArtworkProvider:
    pass


def _load_provider():
    package = types.ModuleType("maw_test.providers")
    package.__path__ = []
    base = types.ModuleType("maw_test.providers.base")
    base.ArtworkProvider = _ArtworkProvider
    base.ArtworkQuery = _ArtworkQuery
    base.ArtworkResult = _ArtworkResult
    sys.modules["maw_test"] = types.ModuleType("maw_test")
    sys.modules["maw_test.providers"] = package
    sys.modules["maw_test.providers.base"] = base

    path = (
        Path(__file__).parents[1]
        / "custom_components"
        / "media_art_wrapper"
        / "providers"
        / "battlenet.py"
    )
    spec = spec_from_file_location("maw_test.providers.battlenet", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _FakeResponse:
    def __init__(self, *, html: str = "", image: bytes = b"", content_type: str = "image/jpeg"):
        self.status = 200
        self.headers = {"Content-Type": content_type}
        self._html = html
        self._image = image

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    def raise_for_status(self):
        return None

    async def text(self, **kwargs):
        return self._html

    async def read(self):
        return self._image


class _FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if "blizzard.com" in url:
            return _FakeResponse(
                html='<meta property="og:image" content="https://cdn.example/hearthstone.jpg">'
            )
        return _FakeResponse(image=b"cover-bytes")


def test_battlenet_provider_resolves_hearthstone_without_credentials():
    module = _load_provider()
    session = _FakeSession()
    result = asyncio.run(module.BattleNetProvider().fetch(session, _ArtworkQuery("Hearthstone")))

    assert result is not None
    assert result.provider_name == "battlenet"
    assert result.image_url == "https://cdn.example/hearthstone.jpg"
    assert result.image == b"cover-bytes"
    assert len(session.calls) == 2
