
"""Twiggy authenticated MCP server.

Creates a fresh MCP server for every FastAPI lifespan so its
Streamable HTTP session manager is never restarted.
"""

from contextvars import ContextVar
from contextlib import asynccontextmanager
from typing import Any
import json

from . import core


# --------------------------------------------------
# AUTHENTICATED USER CONTEXT
# --------------------------------------------------

CURRENT_USER_ID: ContextVar[str | None] = ContextVar(
    "twiggy_current_user_id",
    default=None,
)


def _user() -> str:
    user_id = CURRENT_USER_ID.get()

    if not user_id:
        raise ValueError(
            "Missing authenticated user. "
            "Send Authorization: Bearer <token>."
        )

    return user_id


# --------------------------------------------------
# MCP TOOL FUNCTIONS
# --------------------------------------------------

def tool_search_restaurants(
    query: str = "",
    city: str | None = None,
    cuisine: str | None = None,
    vegetarian: bool | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    exclude_allergens: list[str] | None = None,
    spicy: bool = False,
    jain_friendly: bool = False,
    limit: int = 10,
) -> dict[str, Any]:

    return core.search_restaurants(
        _user(),
        query=query,
        city=city,
        cuisine=cuisine,
        vegetarian=vegetarian,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        exclude_allergens=exclude_allergens,
        spicy=spicy,
        jain_friendly=jain_friendly,
        limit=limit,
    )


def tool_get_menu(
    restaurant_id: str,
) -> dict[str, Any]:

    return core.restaurant_menu(
        _user(),
        restaurant_id,
    )


def tool_add_to_cart(
    dish_id: str,
    quantity: int = 1,
) -> dict[str, Any]:

    return core.add_to_cart(
        _user(),
        dish_id,
        quantity,
    )


def tool_view_cart() -> dict[str, Any]:

    return core.view_cart(_user())


def tool_preview_order() -> dict[str, Any]:

    return core.preview_order(_user())


def tool_place_order(
    confirmation_id: str,
) -> dict[str, Any]:

    return core.place_order(
        _user(),
        confirmation_id,
    )


def tool_track_order(
    order_id: str,
) -> dict[str, Any]:

    return core.track_order(
        _user(),
        order_id,
    )


def tool_cancel_order(
    order_id: str,
) -> dict[str, Any]:

    return core.cancel_order(
        _user(),
        order_id,
    )


# --------------------------------------------------
# MCP TOOL DEFINITIONS
# --------------------------------------------------

TOOL_DEFINITIONS = [
    {
        "name": "search_restaurants",
        "description": (
            "Search open restaurants using cuisine, diet, "
            "price, rating and ETA filters."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "city": {"type": "string"},
                "cuisine": {"type": "string"},
                "vegetarian": {"type": "boolean"},
                "max_price": {"type": "number"},
                "min_rating": {"type": "number"},
                "max_eta_minutes": {"type": "integer"},
                "exclude_allergens": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "spicy": {"type": "boolean"},
                "jain_friendly": {"type": "boolean"},
                "limit": {
                    "type": "integer",
                    "default": 10,
                },
            },
        },
    },
    {
        "name": "get_menu",
        "description": (
            "Get a restaurant menu and profile-safety information."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "restaurant_id": {"type": "string"},
            },
            "required": ["restaurant_id"],
        },
    },
    {
        "name": "add_to_cart",
        "description": (
            "Add an available dish to the authenticated user's cart."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dish_id": {"type": "string"},
                "quantity": {
                    "type": "integer",
                    "default": 1,
                },
            },
            "required": ["dish_id"],
        },
    },
    {
        "name": "view_cart",
        "description": (
            "View the authenticated user's cart and total."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "preview_order",
        "description": (
            "Validate the cart and generate an expiring "
            "confirmation ID. Does not place an order."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "place_order",
        "description": (
            "Place an order using a valid, unexpired "
            "and unused preview confirmation ID."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "confirmation_id": {"type": "string"},
            },
            "required": ["confirmation_id"],
        },
    },
    {
        "name": "track_order",
        "description": (
            "Track an order belonging to the authenticated user."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
            },
            "required": ["order_id"],
        },
    },
    {
        "name": "cancel_order",
        "description": (
            "Cancel an eligible order belonging to the authenticated user."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
            },
            "required": ["order_id"],
        },
    },
]


# --------------------------------------------------
# TOOL FUNCTION REGISTRY
# --------------------------------------------------

TOOL_FUNCTIONS = {
    "search_restaurants": tool_search_restaurants,
    "get_menu": tool_get_menu,
    "add_to_cart": tool_add_to_cart,
    "view_cart": tool_view_cart,
    "preview_order": tool_preview_order,
    "place_order": tool_place_order,
    "track_order": tool_track_order,
    "cancel_order": tool_cancel_order,
}


# --------------------------------------------------
# MCP SDK IMPORT
# --------------------------------------------------

try:
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import (
        TransportSecuritySettings,
    )

    MCP_SDK_AVAILABLE = True

except ImportError:
    FastMCP = None
    TransportSecuritySettings = None
    MCP_SDK_AVAILABLE = False


# --------------------------------------------------
# MCP TRANSPORT SECURITY
# --------------------------------------------------

def get_transport_security():
    """
    Allow the local development server and FastAPI TestClient.

    Host validation remains enabled. Only the listed hosts
    are accepted by the MCP transport.
    """

    if not MCP_SDK_AVAILABLE:
        return None

    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,

        allowed_hosts=[
            # FastAPI TestClient
            "testserver",
            "testserver:*",

            # Local development
            "localhost",
            "localhost:*",
            "127.0.0.1",
            "127.0.0.1:*",
            "[::1]",
            "[::1]:*",
        ],

        allowed_origins=[
            # TestClient and local development
            "http://testserver",
            "http://testserver:*",
            "http://localhost",
            "http://localhost:*",
            "http://127.0.0.1",
            "http://127.0.0.1:*",
        ],
    )


# --------------------------------------------------
# FALLBACK SESSION MANAGER
# --------------------------------------------------

class _FallbackSessionManager:
    """No-op lifecycle manager for offline fallback."""

    @asynccontextmanager
    async def run(self):
        yield


# --------------------------------------------------
# FALLBACK MCP SERVER
# --------------------------------------------------

class _FallbackMCP:
    """Minimal JSON-RPC fallback without the MCP SDK."""

    def __init__(self):
        self.session_manager = _FallbackSessionManager()

    def streamable_http_app(self):
        from fastapi import FastAPI, Request
        from fastapi.responses import JSONResponse

        sub = FastAPI()

        @sub.post("/mcp")
        async def handle(request: Request):
            body = await request.json()

            if isinstance(body, list):
                results = [
                    self._dispatch(item)
                    for item in body
                ]

                results = [
                    result
                    for result in results
                    if result is not None
                ]

                if not results:
                    return JSONResponse(
                        {},
                        status_code=202,
                    )

                return JSONResponse(results)

            result = self._dispatch(body)

            if result is None:
                return JSONResponse(
                    {},
                    status_code=202,
                )

            return JSONResponse(
                result,
                media_type="application/json",
            )

        return sub

    def _dispatch(
        self,
        body: dict[str, Any],
    ):
        request_id = body.get("id")
        method = body.get("method")
        params = body.get("params") or {}

        if method and method.startswith("notifications/"):
            return None

        if method == "initialize":
            requested = params.get(
                "protocolVersion",
                "2025-03-26",
            )

            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": requested,
                    "capabilities": {
                        "tools": {
                            "listChanged": False,
                        },
                    },
                    "serverInfo": {
                        "name": "Twiggy Food Commerce",
                        "version": "1.0.0",
                    },
                },
            }

        if method == "ping":
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {},
            }

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "tools": TOOL_DEFINITIONS,
                },
            }

        if method == "tools/call":
            name = (
                params.get("name") or ""
            ).strip()

            fn = TOOL_FUNCTIONS.get(name)

            if not fn:
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {
                        "code": -32602,
                        "message": "Unknown tool",
                    },
                }

            try:
                output = fn(
                    **(
                        params.get("arguments") or {}
                    )
                )

                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    output,
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "structuredContent": output,
                        "isError": False,
                    },
                }

            except Exception as exc:
                error = {
                    "error": str(exc),
                }

                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    error,
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {
                "code": -32601,
                "message": f"Method not found: {method}",
            },
        }


# --------------------------------------------------
# MCP SERVER FACTORY
# --------------------------------------------------

def create_mcp_server():
    """
    Create a fresh MCP server instance.

    A new instance is created for every FastAPI lifespan,
    preventing the session manager from being started twice.
    """

    if not MCP_SDK_AVAILABLE:
        return _FallbackMCP()

    server = FastMCP(
        "Twiggy Food Commerce",
        stateless_http=True,
        json_response=True,
        transport_security=get_transport_security(),
    )

    @server.tool()
    def search_restaurants(
        query: str = "",
        city: str | None = None,
        cuisine: str | None = None,
        vegetarian: bool | None = None,
        max_price: float | None = None,
        min_rating: float | None = None,
        max_eta_minutes: int | None = None,
        exclude_allergens: list[str] | None = None,
        spicy: bool = False,
        jain_friendly: bool = False,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Search open restaurants and safe dishes."""

        return tool_search_restaurants(
            query=query,
            city=city,
            cuisine=cuisine,
            vegetarian=vegetarian,
            max_price=max_price,
            min_rating=min_rating,
            max_eta_minutes=max_eta_minutes,
            exclude_allergens=exclude_allergens,
            spicy=spicy,
            jain_friendly=jain_friendly,
            limit=limit,
        )

    @server.tool()
    def get_menu(
        restaurant_id: str,
    ) -> dict[str, Any]:
        """Get a restaurant menu and safety information."""

        return tool_get_menu(restaurant_id)

    @server.tool()
    def add_to_cart(
        dish_id: str,
        quantity: int = 1,
    ) -> dict[str, Any]:
        """Add a dish to the authenticated user's cart."""

        return tool_add_to_cart(
            dish_id,
            quantity,
        )

    @server.tool()
    def view_cart() -> dict[str, Any]:
        """View the authenticated user's cart."""

        return tool_view_cart()

    @server.tool()
    def preview_order() -> dict[str, Any]:
        """Create a short-lived order confirmation preview."""

        return tool_preview_order()

    @server.tool()
    def place_order(
        confirmation_id: str,
    ) -> dict[str, Any]:
        """Place an order using a valid preview confirmation."""

        return tool_place_order(confirmation_id)

    @server.tool()
    def track_order(
        order_id: str,
    ) -> dict[str, Any]:
        """Track an order belonging to the authenticated user."""

        return tool_track_order(order_id)

    @server.tool()
    def cancel_order(
        order_id: str,
    ) -> dict[str, Any]:
        """Cancel an eligible order."""

        return tool_cancel_order(order_id)

    return server


# --------------------------------------------------
# COMPATIBILITY INSTANCE
# --------------------------------------------------

# The FastAPI application should use create_mcp_server()
# to create a fresh instance inside its application lifespan.
mcp = create_mcp_server()
