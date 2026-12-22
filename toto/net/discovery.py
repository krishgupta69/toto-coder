"""Finding the coordinator on the Wi-Fi with mDNS, the way printers are found (`_toto._tcp`).

What mDNS says is only used to find an address. Anyone on the network could announce a fake
coordinator, but it couldn't sign its replies (see `auth.py`), so a paired worker ignores it. A
worker that isn't paired yet shows the coordinator's name and fingerprint, so the person can check
they match the screen that shows the pairing code. Addresses outside private ranges are ignored,
so an announcement can't send a worker to the internet.
"""

import asyncio
import ipaddress
import logging
import re
import socket
from dataclasses import dataclass
from typing import Any, Self

from zeroconf import IPVersion, ServiceInfo, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

from toto import __version__
from toto.net.protocol import ID, NAME

logger = logging.getLogger(__name__)

SERVICE = "_toto._tcp.local."
LOOK_S = 3.0
INFO_TIMEOUT_MS = 3000


@dataclass(frozen=True)
class Found:
    """A coordinator that announced itself."""

    coordinator_id: str
    name: str
    url: str


class Announcement:
    """Tells devices on the Wi-Fi where the coordinator is, until stopped."""

    def __init__(self, zeroconf: AsyncZeroconf | None, info: ServiceInfo | None) -> None:
        self._zeroconf = zeroconf
        self._info = info

    @classmethod
    async def start(cls, coordinator: Any, host: str, port: int) -> Self:
        """Announce on the interface the coordinator listens on. Problems only cost discovery."""
        if ipaddress.ip_address(host).is_loopback or ":" in host:
            return cls(None, None)
        coordinator_id = coordinator.store.coordinator_id
        name = coordinator.store.coordinator_name
        info = ServiceInfo(
            SERVICE,
            f"{name} ({coordinator_id[-4:]}).{SERVICE}",
            addresses=[socket.inet_aton(host)],
            port=port,
            properties={"id": coordinator_id, "name": name, "version": __version__},
            server=f"toto-{coordinator_id}.local.",
        )
        try:
            zeroconf = AsyncZeroconf(interfaces=[host], ip_version=IPVersion.V4Only)
            await zeroconf.async_register_service(info)
        except (OSError, RuntimeError) as error:
            logger.warning(
                "Couldn't announce the coordinator on the network (%s). Workers can still join "
                "with: toto worker --coordinator https://%s:%d",
                error,
                host,
                port,
            )
            return cls(None, None)
        return cls(zeroconf, info)

    async def stop(self) -> None:
        if self._zeroconf is None or self._info is None:
            return
        try:
            await self._zeroconf.async_unregister_service(self._info)
        finally:
            await self._zeroconf.async_close()


async def find_coordinators(look_s: float = LOOK_S) -> list[Found]:
    """Every coordinator that answers within `look_s` seconds."""
    names: set[str] = set()

    def on_change(
        zeroconf: Zeroconf, service_type: str, name: str, state_change: ServiceStateChange
    ) -> None:
        if state_change in (ServiceStateChange.Added, ServiceStateChange.Updated):
            names.add(name)

    try:
        zeroconf = AsyncZeroconf(ip_version=IPVersion.V4Only)
    except OSError as error:
        logger.warning("Can't look for coordinators on this network: %s", error)
        return []
    try:
        browser = AsyncServiceBrowser(zeroconf.zeroconf, [SERVICE], handlers=[on_change])
        await asyncio.sleep(look_s)
        await browser.async_cancel()
        found = [await _read(zeroconf, name) for name in sorted(names)]
    finally:
        await zeroconf.async_close()
    return [item for item in found if item is not None]


async def _read(zeroconf: AsyncZeroconf, name: str) -> Found | None:
    info = AsyncServiceInfo(SERVICE, name)
    if not await info.async_request(zeroconf.zeroconf, INFO_TIMEOUT_MS):
        return None
    properties = {
        key.decode(errors="replace"): (value or b"").decode(errors="replace")
        for key, value in info.properties.items()
    }
    return found_from(properties, info.parsed_addresses(IPVersion.V4Only), info.port)


def found_from(properties: dict[str, str], addresses: list[str], port: int | None) -> Found | None:
    """Check what an announcement says. Anything odd and it is ignored."""
    coordinator_id, name = properties.get("id", ""), properties.get("name", "")
    if not re.fullmatch(ID, coordinator_id) or not re.fullmatch(NAME, name) or not port:
        return None
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if (ip.is_private or ip.is_link_local) and not ip.is_loopback:
            return Found(coordinator_id, name, f"https://{address}:{port}")
    return None
