# -*- coding: utf-8 -*-
import os
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

AWS_TARGET_URL = (os.getenv("AWS_TARGET_URL") or "").strip().rstrip("/")
PORT = int(os.getenv("PORT", 8000))

HOP_BY_HOP_HEADERS = {
    "host",
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "accept-encoding",
}

http_client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global http_client
    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(120.0, connect=10.0),
        follow_redirects=True,
        verify=False,
    )
    yield
    if http_client:
        await http_client.aclose()


app = FastAPI(title="Tapsi Railway Reverse Proxy", docs_url=None, redoc_url=None, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/proxy-health")
async def proxy_health():
    return {
        "status": "ok",
        "role": "railway-reverse-proxy",
        "target_configured": bool(AWS_TARGET_URL),
        "target": AWS_TARGET_URL or "NOT_SET",
    }


@app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def forward_to_aws(full_path: str, request: Request):
    if not AWS_TARGET_URL:
        return Response(
            content='{"detail":"AWS_TARGET_URL is not configured on Railway."}',
            status_code=503,
            media_type="application/json",
        )

    target_url = f"{AWS_TARGET_URL}/{full_path}" if full_path else AWS_TARGET_URL
    if request.url.query:
        target_url = f"{target_url}?{request.url.query}"

    fwd_headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in HOP_BY_HOP_HEADERS
    }
    body = await request.body()

    try:
        upstream = await http_client.request(
            method=request.method,
            url=target_url,
            headers=fwd_headers,
            content=body,
        )
    except httpx.RequestError as e:
        return Response(
            content=f'{{"detail":"Upstream AWS connection error: {e}"}}',
            status_code=502,
            media_type="application/json",
        )

    resp_headers = {
        k: v
        for k, v in upstream.headers.items()
        if k.lower() not in HOP_BY_HOP_HEADERS and k.lower() != "content-encoding"
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=resp_headers,
    )


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")
