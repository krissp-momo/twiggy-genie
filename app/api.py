from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import agent, services
from app.auth import clear_session_cookie, get_current_user, set_session_cookie
from app.services import ServiceError

router = APIRouter(prefix="/api", tags=["api"])


def _handle_service_error(exc: ServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_dict())


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class SignupRequest(BaseModel):
    email: str
    password: str
    full_name: str = ""
    city: str = "Bengaluru"
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = None
    address: str = ""


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = None
    address: str | None = None
    city: str | None = None
    lat: float | None = None
    lng: float | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = None
    spice_pref: str | None = None


class CreateTokenRequest(BaseModel):
    name: str = "default"


class EvalTokenRequest(BaseModel):
    diet: str
    allergens: list[str] | None = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int | None = None


class CartItemRequest(BaseModel):
    dish_id: str
    quantity: int
    mode: str = "set"
    replace_cart: bool = False


class PreviewRequest(BaseModel):
    budget: int | None = None
    acknowledge_high_value: bool = False


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    budget: int | None = None


class CancelOrderRequest(BaseModel):
    reason: str = "Cancelled by user"


class ChatStreamRequest(BaseModel):
    message: str


class ChatConfirmRequest(BaseModel):
    acknowledge_high_value: bool = False


# ---------------------------------------------------------------------------
# Auth & Eval Token
# ---------------------------------------------------------------------------


@router.post("/auth/signup")
def signup(payload: SignupRequest, response: Response) -> dict[str, Any]:
    try:
        user = services.create_user(
            payload.email,
            payload.password,
            full_name=payload.full_name,
            city=payload.city,
            diet=payload.diet,
            allergens=payload.allergens,
            default_budget=payload.default_budget,
            address=payload.address,
        )
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc
    set_session_cookie(response, user["id"])
    return {"user": user, "profile": services.get_profile(user["id"])}


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response) -> dict[str, Any]:
    try:
        user = services.authenticate_user(payload.email, payload.password)
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc
    set_session_cookie(response, user["id"])
    return {"user": user, "profile": services.get_profile(user["id"])}


@router.post("/auth/logout")
def logout(response: Response) -> dict[str, bool]:
    clear_session_cookie(response)
    return {"ok": True}


@router.get("/auth/me")
def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"user": user, "profile": services.get_profile(user["id"])}


@router.post("/eval/token")
def eval_token(payload: EvalTokenRequest) -> dict[str, Any]:
    """Create a fresh eval user with city-center location and return an MCP bearer token."""
    try:
        return services.create_eval_user_with_token(
            diet=payload.diet,
            allergens=payload.allergens,
            city=payload.city,
            budget=payload.budget,
        )
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


# ---------------------------------------------------------------------------
# Profile & MCP Tokens
# ---------------------------------------------------------------------------


@router.get("/profile")
def get_profile(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    try:
        return services.get_profile(user["id"])
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


@router.put("/profile")
def update_profile(
    payload: ProfileUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    try:
        return services.update_profile(user["id"], updates)
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


@router.get("/tokens")
def list_tokens(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"tokens": services.list_api_tokens(user["id"])}


@router.post("/tokens")
def create_token(
    payload: CreateTokenRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return services.create_api_token(user["id"], name=payload.name)


@router.delete("/tokens/{token_id}")
def revoke_token(
    token_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return services.revoke_api_token(user["id"], token_id)
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


# ---------------------------------------------------------------------------
# Catalog: Restaurants & Menus
# ---------------------------------------------------------------------------


@router.get("/restaurants")
def search_restaurants(
    query: str | None = None,
    cuisine: str | None = None,
    city: str | None = None,
    veg_only: bool = False,
    diet: str | None = None,
    max_price: int | None = Query(default=None, ge=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    include_closed: bool = False,
    limit: int = Query(default=12, ge=1, le=30),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    results = services.search_restaurants(
        user["id"],
        query=query,
        cuisine=cuisine,
        city=city,
        veg_only=veg_only,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        include_closed=include_closed,
        limit=limit,
    )
    return {"restaurants": results}


@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(
    restaurant_id: str,
    safe_only: bool = False,
    max_price: int | None = Query(default=None, ge=0),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return services.get_menu(
            user["id"],
            restaurant_id,
            safe_only=safe_only,
            max_price=max_price,
            max_spice=max_spice,
        )
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


# ---------------------------------------------------------------------------
# Cart
# ---------------------------------------------------------------------------


@router.get("/cart")
def get_cart(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return services.view_cart(user["id"])


@router.post("/cart/items")
def update_cart_item(
    payload: CartItemRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return services.add_or_update_cart_item(
            user["id"],
            payload.dish_id,
            payload.quantity,
            mode=payload.mode,
            replace_cart=payload.replace_cart,
        )
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


@router.delete("/cart")
def clear_cart(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return services.clear_cart(user["id"])


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------


@router.post("/orders/preview")
def preview_order(
    payload: PreviewRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return services.preview_order(
            user["id"],
            request_budget=payload.budget,
            acknowledge_high_value=payload.acknowledge_high_value,
        )
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


@router.post("/orders/place")
def place_order(
    payload: PlaceOrderRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return services.place_order(
            user["id"],
            payload.confirmation_id,
            request_budget=payload.budget,
        )
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


@router.get("/orders")
def list_orders(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"orders": services.list_orders(user["id"])}


@router.get("/orders/{order_id}")
def track_order(
    order_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return services.track_order(user["id"], order_id)
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


@router.post("/orders/{order_id}/cancel")
def cancel_order(
    order_id: str,
    payload: CancelOrderRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return services.cancel_order(user["id"], order_id, reason=payload.reason)
    except ServiceError as exc:
        raise _handle_service_error(exc) from exc


# ---------------------------------------------------------------------------
# Genie Streaming Chat & Code-Gated Order Confirmation
# ---------------------------------------------------------------------------


@router.post("/chat/stream")
async def chat_stream(
    payload: ChatStreamRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    return StreamingResponse(
        agent.stream_chat_turn(user["id"], payload.message),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat/confirm")
async def chat_confirm(
    payload: ChatConfirmRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await agent.confirm_pending_order(
        user["id"],
        acknowledge_high_value=payload.acknowledge_high_value,
    )


@router.post("/chat/reset")
def chat_reset(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    agent.reset_user_chat(user["id"])
    return {"ok": True}

