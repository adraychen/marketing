import pytest
from backend.connectors.instagram import authorized_read, ContentError


def test_page_read_and_fallback():
    calls = []
    def fetch(key):
        calls.append(key)
        if key == "bad":
            raise ContentError("Instagram profile unavailable. Authentication failed")
        return key
    assert authorized_read("page", "bad", fetch) == "page"
    assert calls == ["page"]
    assert authorized_read("bad", "other", fetch) == "other"
    assert calls == ["page", "bad", "other"]


def test_no_retry_for_rate_limit():
    calls = []
    def fetch(key):
        calls.append(key)
        raise ContentError("Rate limited")
    with pytest.raises(ContentError):
        authorized_read("page", "other", fetch)
    assert calls == ["page"]
