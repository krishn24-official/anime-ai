"""Rate-limit dependencies for routes, and how a client's IP address is found."""

import ipaddress
import logging

from fastapi import Request

from app import config
from app.services.rate_limit_service import RateLimit

logger = logging.getLogger(__name__)


def client_ip(request: Request) -> str:
    """The address to rate-limit.

    On Render every request arrives through Cloudflare, which overwrites
    CF-Connecting-IP with the address that connected to it. X-Forwarded-For is never
    used: proxies append to whatever the client sent, so its first entry can be forged.
    Outside Render nothing sets CF-Connecting-IP for us, so only the socket is trusted.
    """
    address = request.client.host if request.client else "unknown"

    if config.ON_RENDER:
        forwarded = request.headers.get("cf-connecting-ip", "").strip()
        if _is_ip(forwarded):
            address = forwarded
        else:
            logger.warning(
                "CF-Connecting-IP missing or invalid; rate limiting by proxy address"
            )

    return _network(address)


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _network(address: str) -> str:
    """IPv6 users control a whole /64, so count that as one client."""
    if not _is_ip(address):
        return address
    ip = ipaddress.ip_address(address)
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        # Built from the integer so a scope id ("fe80::1%eth0") can't get in the way.
        return str(ipaddress.ip_network((int(ip), 64), strict=False))
    return str(ip)


def limit_by_ip(limit: RateLimit):
    """Route dependency: `dependencies=[Depends(limit_by_ip(LOGIN_PER_IP))]`."""

    async def dependency(request: Request) -> None:
        await limit.hit(client_ip(request))

    return dependency
