"""
scripts/redis_relay.py
Transparent local port forwarder from 127.0.0.1:6379 to WSL Redis.
Ensures Celery, Django, and tests communicate seamlessly with Redis on 127.0.0.1:6379.
"""

import asyncio
import subprocess
import sys


def get_wsl_ip():
    try:
        out = subprocess.check_output(['wsl', '-d', 'Ubuntu', 'hostname', '-I'], text=True)
        ip = out.split()[0]
        return ip
    except Exception:
        return '172.28.189.69'


async def pipe(reader, writer):
    try:
        while not reader.at_eof():
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def handle_client(client_reader, client_writer, target_host, target_port):
    try:
        server_reader, server_writer = await asyncio.open_connection(target_host, target_port)
    except Exception:
        client_writer.close()
        return

    await asyncio.gather(
        pipe(client_reader, server_writer),
        pipe(server_reader, client_writer)
    )


async def main():
    target_host = get_wsl_ip()
    print(f"Starting Redis relay on 127.0.0.1:6379 -> {target_host}:6379", flush=True)
    server = await asyncio.start_server(
        lambda r, w: handle_client(r, w, target_host, 6379),
        '127.0.0.1', 6379
    )
    print("Redis relay active on 127.0.0.1:6379", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == '__main__':
    asyncio.run(main())

