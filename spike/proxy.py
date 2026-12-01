"""Small TCP proxy in front of Elasticsearch; /ctl/mode says ok, refuse or hang. Throwaway (spike 4.2)."""

import asyncio
from pathlib import Path

MODE = Path("/ctl/mode")


def mode():
    try:
        return MODE.read_text().strip() or "ok"
    except OSError:
        return "ok"


async def pump(reader, writer):
    try:
        while data := await reader.read(65536):
            if mode() == "refuse":
                break
            while mode() == "hang":
                await asyncio.sleep(0.2)
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


async def handle(reader, writer):
    while mode() == "hang":
        await asyncio.sleep(0.2)
    if mode() == "refuse":
        writer.transport.abort()
        return
    try:
        up_reader, up_writer = await asyncio.open_connection("elasticsearch", 9200)
    except OSError:
        writer.transport.abort()
        return
    await asyncio.gather(pump(reader, up_writer), pump(up_reader, writer))


async def main():
    async with await asyncio.start_server(handle, "0.0.0.0", 9200) as server:
        await server.serve_forever()


asyncio.run(main())
