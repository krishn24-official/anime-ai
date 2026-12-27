import pytest
from starlette.requests import Request

from app import config
from app.api.rate_limit import client_ip


def _request(peer="10.0.0.1", **headers):
    raw = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": (peer, 1234)})


@pytest.fixture
def on_render(monkeypatch):
    monkeypatch.setattr(config, "ON_RENDER", True)


def test_uses_cloudflare_address_on_render(on_render):
    request = _request(cf_connecting_ip="198.51.100.7", x_forwarded_for="1.2.3.4")
    assert client_ip(request) == "198.51.100.7"


@pytest.mark.parametrize("value", ["", "not-an-ip", "1.2.3.4, 5.6.7.8"])
def test_falls_back_to_the_socket_when_the_header_is_unusable(on_render, value):
    assert client_ip(_request(cf_connecting_ip=value)) == "10.0.0.1"


def test_one_ipv6_network_counts_as_one_client(on_render):
    first = client_ip(_request(cf_connecting_ip="2001:db8:1:2::1"))
    same = client_ip(_request(cf_connecting_ip="2001:db8:1:2:ffff::9"))
    other = client_ip(_request(cf_connecting_ip="2001:db8:1:3::1"))
    assert first == same != other
    assert client_ip(_request(cf_connecting_ip="::ffff:198.51.100.7")) == "198.51.100.7"
