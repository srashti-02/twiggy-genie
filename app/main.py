
from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import core
from .mcp_server import (
    CURRENT_USER_ID,
    MCP_SDK_AVAILABLE,
    create_mcp_server,
)
from .agent import llm_plan


# --------------------------------------------------
# PROJECT PATHS
# --------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"


# --------------------------------------------------
# DYNAMIC MCP ASGI PROXY
# --------------------------------------------------

class MCPASGIProxy:
    """Forward requests to the MCP server active in this lifespan."""

    def __init__(self):
        self.asgi_app = None

    def set_app(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if self.asgi_app is None:
            response = JSONResponse(
                {"error": "MCP server is not running"},
                status_code=503,
            )
            await response(scope, receive, send)
            return

        await self.asgi_app(scope, receive, send)


_mcp_asgi = MCPASGIProxy()


class MCPProxyResponse(Response):
    """
    Forward /mcp requests to the MCP application.

    Normalize wildcard Accept headers because some MCP SDK
    versions do not treat */* as an explicit JSON response
    capability.
    """

    def __init__(self, scope):
        super().__init__(content=b"")
        self.scope_snapshot = dict(scope)

    async def __call__(self, scope, receive, send):
        forwarded = dict(self.scope_snapshot)

        # FastMCP Streamable HTTP endpoint.
        forwarded["path"] = "/mcp"
        forwarded["raw_path"] = b"/mcp"
        forwarded["root_path"] = ""

        # Read the existing Accept header.
        headers = list(forwarded.get("headers", []))

        accept_values = [
            value.decode("latin-1").lower()
            for key, value in headers
            if key.lower() == b"accept"
        ]

        accept_header = ",".join(accept_values).strip()

        # TestClient commonly sends */* by default.
        # Replace missing/wildcard Accept with the explicit
        # response types supported by the MCP endpoint.
        if (
            not accept_header
            or "*/*" in accept_header
            or "application/*" in accept_header
        ):
            headers = [
                (key, value)
                for key, value in headers
                if key.lower() != b"accept"
            ]

            headers.append(
                (
                    b"accept",
                    b"application/json, text/event-stream",
                )
            )

        forwarded["headers"] = headers

        await _mcp_asgi(
            forwarded,
            receive,
            send,
        )


# --------------------------------------------------
# MCP AUTHENTICATION CONTEXT MIDDLEWARE
# --------------------------------------------------

class MCPAuthContextMiddleware:
    """
    Authenticate MCP requests and preserve the authenticated
    user context through the complete ASGI request.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")

        if path != "/mcp" and not path.startswith("/mcp/"):
            await self.app(scope, receive, send)
            return

        headers = {
            key.lower(): value
            for key, value in scope.get("headers", [])
        }

        authorization = headers.get(
            b"authorization",
            b"",
        ).decode("latin-1")

        if not authorization.lower().startswith("bearer "):
            response = JSONResponse(
                {
                    "error": (
                        "Authorization: Bearer <token> required"
                    )
                },
                status_code=401,
            )
            await response(scope, receive, send)
            return

        bearer = authorization.split(" ", 1)[1].strip()
        user_id = core.decode_token(bearer)

        if not user_id:
            response = JSONResponse(
                {"error": "Invalid or expired bearer token"},
                status_code=401,
            )
            await response(scope, receive, send)
            return

        try:
            core.get_user(user_id)
        except core.DomainError:
            response = JSONResponse(
                {"error": "Unknown user"},
                status_code=401,
            )
            await response(scope, receive, send)
            return

        token = CURRENT_USER_ID.set(user_id)

        try:
            await self.app(scope, receive, send)
        finally:
            CURRENT_USER_ID.reset(token)


# --------------------------------------------------
# APPLICATION LIFESPAN
# --------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    core.init_db()

    # Create a new server instance every time the application starts.
    mcp_server = create_mcp_server()

    mcp_asgi_app = mcp_server.streamable_http_app()

    _mcp_asgi.set_app(mcp_asgi_app)

    try:
        async with mcp_server.session_manager.run():
            yield
    finally:
        _mcp_asgi.set_app(None)


# --------------------------------------------------
# FASTAPI APPLICATION
# --------------------------------------------------

app = FastAPI(
    title="Twiggy Genie",
    version="1.0.0",
    description=(
        "AI-powered food commerce backend with "
        "authenticated MCP tools and Genie web agent."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Mcp-Session-Id"],
)

app.add_middleware(MCPAuthContextMiddleware)

app.mount(
    "/static",
    StaticFiles(directory=STATIC),
    name="static",
)


# --------------------------------------------------
# MCP ROUTE
# --------------------------------------------------

@app.api_route(
    "/mcp",
    methods=["GET", "POST", "DELETE", "OPTIONS"],
)
async def mcp_exact_path(request: Request):
    return MCPProxyResponse(request.scope)


# Do not mount /mcp separately.
# Requests are forwarded through MCPProxyResponse.


# --------------------------------------------------
# AUTHENTICATION HELPERS
# --------------------------------------------------

def current_user(authorization: str | None) -> str:
    if (
        not authorization
        or not authorization.lower().startswith("bearer ")
    ):
        raise HTTPException(
            status_code=401,
            detail="Bearer token required",
        )

    token = authorization.split(" ", 1)[1].strip()
    user_id = core.decode_token(token)

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired bearer token",
        )

    try:
        core.get_user(user_id)
    except core.DomainError:
        raise HTTPException(
            status_code=401,
            detail="Unknown user",
        )

    return user_id


def handle_error(exc: core.DomainError):
    raise HTTPException(
        status_code=exc.status_code,
        detail=exc.message,
    )


# --------------------------------------------------
# REQUEST MODELS
# --------------------------------------------------

class ProfilePayload(BaseModel):
    name: str | None = "Twiggy User"
    email: str | None = None
    password: str | None = None
    address: str | None = "Main Market"
    city: str = "Delhi"

    diet: str = Field(
        default="veg",
        pattern="^(veg|nonveg|jain|eggetarian)$",
    )

    allergens: list[str] = Field(
        default_factory=list,
    )

    budget: int = Field(
        default=500,
        ge=50,
        le=100000,
    )

    latitude: float | None = None
    longitude: float | None = None


class LoginPayload(BaseModel):
    email: str
    password: str


class AddCartPayload(BaseModel):
    dish_id: str
    quantity: int = Field(
        default=1,
        ge=1,
        le=20,
    )


class PlacePayload(BaseModel):
    confirmation_id: str


class ChatPayload(BaseModel):
    message: str = Field(
        min_length=1,
        max_length=2000,
    )


# --------------------------------------------------
# EXCEPTION HANDLER
# --------------------------------------------------

@app.exception_handler(core.DomainError)
async def domain_error_handler(
    request: Request,
    exc: core.DomainError,
):
    return JSONResponse(
        {"detail": exc.message},
        status_code=exc.status_code,
    )


# --------------------------------------------------
# HOME AND HEALTH
# --------------------------------------------------

@app.get("/")
async def home():
    return FileResponse(
        STATIC / "index.html"
    )


@app.get("/health")
async def health():
    with core.db() as conn:
        restaurant_count = conn.execute(
            "SELECT COUNT(*) FROM restaurants"
        ).fetchone()[0]

        dish_count = conn.execute(
            "SELECT COUNT(*) FROM dishes"
        ).fetchone()[0]

    return {
        "status": "ok",
        "service": "twiggy-genie",
        "restaurants": restaurant_count,
        "dishes": dish_count,
        "mcp_endpoint": "/mcp",
        "official_mcp_sdk_available": MCP_SDK_AVAILABLE,
    }


# --------------------------------------------------
# AUTH APIs
# --------------------------------------------------

@app.post("/api/auth/signup")
async def signup(payload: ProfilePayload):
    try:
        user, token = core.create_user(
            payload.model_dump()
        )

        return {
            "user": user,
            "token": token,
        }

    except core.DomainError as exc:
        handle_error(exc)


@app.post("/api/auth/login")
async def auth_login(payload: LoginPayload):
    try:
        user, token = core.login(
            payload.email,
            payload.password,
        )

        return {
            "user": user,
            "token": token,
        }

    except core.DomainError as exc:
        handle_error(exc)


@app.post("/api/eval/token")
async def eval_token(payload: ProfilePayload):
    """Create a fresh user for automated evaluation."""

    try:
        user, token = core.create_user(
            payload.model_dump(),
            fresh=True,
        )

        return {"token": token}

    except core.DomainError as exc:
        handle_error(exc)


# --------------------------------------------------
# PROFILE APIs
# --------------------------------------------------

@app.get("/api/profile")
async def profile(
    authorization: str | None = Header(default=None),
):
    return core.get_user(
        current_user(authorization)
    )


@app.patch("/api/profile")
async def profile_update(
    payload: dict[str, Any],
    authorization: str | None = Header(default=None),
):
    user_id = current_user(authorization)

    try:
        return core.update_profile(
            user_id,
            payload,
        )

    except core.DomainError as exc:
        handle_error(exc)


# --------------------------------------------------
# RESTAURANT APIs
# --------------------------------------------------

@app.get("/api/restaurants/search")
async def restaurants_search(
    city: str | None = None,
    cuisine: str | None = None,
    vegetarian: bool | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    spicy: bool = False,
    jain_friendly: bool = False,
    query: str = "",
    limit: int = 10,
    authorization: str | None = Header(default=None),
):
    user_id = current_user(authorization)

    try:
        return core.search_restaurants(
            user_id,
            city=city,
            cuisine=cuisine,
            vegetarian=vegetarian,
            max_price=max_price,
            min_rating=min_rating,
            max_eta_minutes=max_eta_minutes,
            spicy=spicy,
            jain_friendly=jain_friendly,
            query=query,
            limit=limit,
        )

    except core.DomainError as exc:
        handle_error(exc)


@app.get("/api/restaurants/{restaurant_id}/menu")
async def get_menu(
    restaurant_id: str,
    authorization: str | None = Header(default=None),
):
    return core.restaurant_menu(
        current_user(authorization),
        restaurant_id,
    )


# --------------------------------------------------
# CART APIs
# --------------------------------------------------

@app.get("/api/cart")
async def get_cart(
    authorization: str | None = Header(default=None),
):
    return core.view_cart(
        current_user(authorization)
    )


@app.post("/api/cart/items")
async def cart_add(
    payload: AddCartPayload,
    authorization: str | None = Header(default=None),
):
    try:
        return core.add_to_cart(
            current_user(authorization),
            payload.dish_id,
            payload.quantity,
        )

    except core.DomainError as exc:
        handle_error(exc)


@app.delete("/api/cart/items/{dish_id}")
async def cart_remove(
    dish_id: str,
    authorization: str | None = Header(default=None),
):
    return core.remove_from_cart(
        current_user(authorization),
        dish_id,
    )


@app.post("/api/cart/preview")
async def cart_preview(
    authorization: str | None = Header(default=None),
):
    try:
        return core.preview_order(
            current_user(authorization)
        )

    except core.DomainError as exc:
        handle_error(exc)


# --------------------------------------------------
# ORDER APIs
# --------------------------------------------------

@app.post("/api/orders/confirm")
async def order_confirm(
    payload: PlacePayload,
    authorization: str | None = Header(default=None),
):
    try:
        return core.place_order(
            current_user(authorization),
            payload.confirmation_id,
        )

    except core.DomainError as exc:
        handle_error(exc)


@app.get("/api/orders")
async def get_orders(
    authorization: str | None = Header(default=None),
):
    return core.list_orders(
        current_user(authorization)
    )


@app.get("/api/orders/{order_id}/track")
async def order_track(
    order_id: str,
    authorization: str | None = Header(default=None),
):
    try:
        return core.track_order(
            current_user(authorization),
            order_id,
        )

    except core.DomainError as exc:
        handle_error(exc)


@app.post("/api/orders/{order_id}/cancel")
async def order_cancel(
    order_id: str,
    authorization: str | None = Header(default=None),
):
    try:
        return core.cancel_order(
            current_user(authorization),
            order_id,
        )

    except core.DomainError as exc:
        handle_error(exc)


# --------------------------------------------------
# GENIE STREAMING
# --------------------------------------------------

async def event_stream(
    user_id: str,
    message: str,
):
    """Stream tool activity and assistant response."""

    yield (
        "data: "
        + json.dumps({
            "type": "status",
            "message": "Genie is understanding your request…",
        })
        + "\n\n"
    )

    await asyncio.sleep(0.12)

    try:
        try:
            plan = await llm_plan(
                user_id,
                message,
            )
        except Exception:
            plan = None

        if plan is None:
            plan = core.genie_plan(
                user_id,
                message,
            )

        for tool in plan["tool_calls"]:
            yield (
                "data: "
                + json.dumps({
                    "type": "tool_start",
                    "name": tool["name"],
                    "input": tool["input"],
                })
                + "\n\n"
            )

            await asyncio.sleep(0.12)

            yield (
                "data: "
                + json.dumps({
                    "type": "tool_result",
                    "name": tool["name"],
                    "output": tool["output"],
                })
                + "\n\n"
            )

            await asyncio.sleep(0.1)

        words = plan["reply"].split(" ")

        for start in range(0, len(words), 5):
            chunk = " ".join(
                words[start:start + 5]
            )

            if start + 5 < len(words):
                chunk += " "

            yield (
                "data: "
                + json.dumps({
                    "type": "assistant_delta",
                    "text": chunk,
                })
                + "\n\n"
            )

            await asyncio.sleep(0.035)

        yield (
            "data: "
            + json.dumps({
                "type": "cart_update",
                "cart": plan["cart"],
            })
            + "\n\n"
        )

        yield (
            "data: "
            + json.dumps({"type": "done"})
            + "\n\n"
        )

    except core.DomainError as exc:
        yield (
            "data: "
            + json.dumps({
                "type": "error",
                "message": exc.message,
            })
            + "\n\n"
        )


@app.post("/api/genie/chat/stream")
async def genie_chat(
    payload: ChatPayload,
    authorization: str | None = Header(default=None),
):
    user_id = current_user(authorization)

    return StreamingResponse(
        event_stream(
            user_id,
            payload.message,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# --------------------------------------------------
# INTENTS API
# --------------------------------------------------

@app.get("/api/intents")
async def get_intents():
    intents_file = ROOT / "data" / "intents.json"

    if not intents_file.exists():
        raise HTTPException(
            status_code=404,
            detail="Intents dataset not found",
        )

    with open(
        intents_file,
        encoding="utf-8",
    ) as file:
        return json.load(file)


# --------------------------------------------------
# DEVELOPMENT SERVER
# --------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=int(os.getenv("PORT", "8001")),
        reload=True,
    )
