"""uvicorn server that does not wait for connections asyncio has lost track of."""
import asyncio

import uvicorn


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
