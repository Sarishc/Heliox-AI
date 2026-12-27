"""uvicorn 0.27.0 cut a slow answer off after five seconds if its request came right behind another one.

The web app sends requests that way, so live updates broke off, and slow reports could too.
"""

import asyncio
import socket
import threading
import time

import uvicorn


async def _app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
    if scope["path"] == "/slow":
        await asyncio.sleep(1.8)
    await send({"type": "http.response.body", "body": b"complete"})


def test_the_idle_timer_does_not_run_while_a_request_waits():
    listener = socket.create_server(("127.0.0.1", 0))
    config = uvicorn.Config(_app, http="httptools", lifespan="off", log_level="error", timeout_keep_alive=1)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        with socket.create_connection(listener.getsockname(), timeout=5) as client:
            client.sendall(b"GET /fast HTTP/1.1\r\nHost: x\r\n\r\nGET /slow HTTP/1.1\r\nHost: x\r\n\r\n")
            received = b""
            while part := client.recv(4096):  # the server closes the connection once it is idle
                received += part
        assert received.count(b"complete") == 2
    finally:
        server.should_exit = True
        thread.join(5)
