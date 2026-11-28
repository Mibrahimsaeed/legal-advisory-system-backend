from fastapi import Request


def client_ip(request: Request) -> str:
    """The caller's address. Behind a proxy (Render, nginx) uvicorn must run with
    --proxy-headers so this is the real client, not the proxy."""
    return request.client.host if request.client else "unknown"
