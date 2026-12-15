"""Private Linux connections and bidirectional settings messages."""

import asyncio
import socket
import struct

from aiohttp import UnixConnector


def peer_uid(transport):
    sock = transport.get_extra_info("socket")
    credentials = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    return struct.unpack("3i", credentials)[1]


class GatewayConnector(UnixConnector):
    def __init__(self, sockets, uid):
        super().__init__(path=str(sockets / str(uid) / "gateway.sock"))
        self.uid = uid

    async def connect(self, *args, **kwargs):
        connection = await super().connect(*args, **kwargs)
        if peer_uid(connection.transport) != self.uid:
            connection.close()
            raise ConnectionError("Wrong gateway owner")
        return connection


async def bridge(*operations):
    tasks = [asyncio.create_task(op) for op in operations]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
