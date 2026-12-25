"""uvicorn server helpers: dual-stack IPv4/IPv6 sockets and fast shutdown."""
import asyncio
import errno
import os
import socket

import uvicorn


def _is_ipv6_unavailable_error(exc: OSError) -> bool:
    """Return True when the OS does not have IPv6 enabled or available."""
    errno_values = {
        errno.EAFNOSUPPORT,
        errno.EPROTONOSUPPORT,
        errno.EADDRNOTAVAIL,
        getattr(errno, 'ENODEV', -1),
        getattr(errno, 'ENOPROTOOPT', -1),
        getattr(errno, 'EOPNOTSUPP', -1),
    }
    winerror_values = {10042, 10043, 10045, 10047, 10049}
    return exc.errno in errno_values or getattr(exc, 'winerror', None) in winerror_values


def create_dual_stack_sockets(
    port: int,
    backlog: int = 2048,
    *,
    allow_ipv6_fallback: bool = False,
) -> list[socket.socket]:
    """Create independent IPv4 (0.0.0.0) and IPv6 (::) listening sockets on `port`."""
    sockets: list[socket.socket] = []
    listen_port = int(port)
    try:
        for family, address in ((socket.AF_INET, '0.0.0.0'), (socket.AF_INET6, '::')):
            listener = None
            try:
                listener = socket.socket(family, socket.SOCK_STREAM)
                if os.name != 'nt':
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                listener.bind((address, listen_port))
                listener.listen(backlog)
                listener.setblocking(False)
            except OSError as exc:
                if listener is not None:
                    listener.close()
                if family == socket.AF_INET6 and allow_ipv6_fallback and _is_ipv6_unavailable_error(exc):
                    break
                raise
            sockets.append(listener)
            if listen_port == 0:
                listen_port = listener.getsockname()[1]
        return sockets
    except Exception:
        for listener in sockets:
            listener.close()
        raise


def bind_listen_sockets(host: str, port: int, backlog: int = 2048) -> list[socket.socket] | None:
    """Bind IPv4+IPv6 sockets for wildcard hosts, or return None for explicit hosts."""
    text = str(host or '').strip()
    if text in ('0.0.0.0', '::', '[::]'):
        return create_dual_stack_sockets(
            port,
            backlog=backlog,
            allow_ipv6_fallback=(text == '0.0.0.0'),
        )
    return None


class WebServer(uvicorn.Server):
    async def _wait_tasks_to_complete(self):
        """Wait for connections and requests, but not for Server.wait_closed().

        On Windows, a client reset makes sock.shutdown() raise inside asyncio's
        _call_connection_lost(), which then skips server._detach(). The dead
        transport keeps wait_closed() pending until timeout_graceful_shutdown,
        delaying exit and updates by 10 seconds. uvicorn's own sets are already
        accurate: connection_lost() runs before the failing call.
        """
        state = self.server_state
        while (state.connections or state.tasks) and not self.force_exit:
            await asyncio.sleep(0.1)
