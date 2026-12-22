"""Shutdown must not wait for a connection the client has reset."""
import asyncio
import socket
import sys
import unittest
from unittest.mock import patch

import uvicorn

from module.api.server import WebServer


async def app(scope, receive, send):
    await send({'type': 'http.response.start', 'status': 200, 'headers': [(b'content-length', b'2')]})
    await send({'type': 'http.response.body', 'body': b'ok'})


class ResetConnectionTest(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'asyncio proactor transport only')
    def test_shutdown_does_not_wait_for_reset_connection(self):
        async def scenario():
            server = WebServer(uvicorn.Config(app, host='127.0.0.1', port=0, log_config=None,
                                              lifespan='off', timeout_graceful_shutdown=5))
            serving = asyncio.create_task(server.serve())
            while not server.started:
                await asyncio.sleep(0.01)
            asyncio_server = server.servers[0]
            port = asyncio_server.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection('127.0.0.1', port)
            writer.write(b'GET / HTTP/1.1\r\nHost: test\r\n\r\n')
            await reader.readuntil(b'ok')
            transports = list(asyncio_server._clients)  # keep it alive: the real one waits for GC
            started = asyncio.get_running_loop().time()
            # What Windows raises when the client has already reset the connection.
            with patch.object(socket.socket, 'shutdown', side_effect=ConnectionResetError(10054, 'reset'), create=True):
                server.should_exit = True
                await serving
            elapsed = asyncio.get_running_loop().time() - started
            self.assertEqual(len(transports), 1)
            self.assertIsNotNone(asyncio_server._waiters, 'the asyncio defect was not triggered')
            writer.transport.abort()
            return elapsed

        with self.assertLogs('asyncio', 'ERROR'):
            elapsed = asyncio.run(scenario())
        self.assertLess(elapsed, 2)


if __name__ == '__main__':
    unittest.main()
