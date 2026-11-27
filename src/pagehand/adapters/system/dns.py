"""System DNS resolver — every A/AAAA address, no filtering (policy decides)."""

from __future__ import annotations

import asyncio
import socket


class SystemResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            # Fail closed at the policy layer; an unresolved host is not public.
            return ()
        addresses: list[str] = []
        for info in infos:
            sockaddr = info[4]
            address = str(sockaddr[0])
            if address not in addresses:
                addresses.append(address)
        return tuple(addresses)


__all__ = ["SystemResolver"]
