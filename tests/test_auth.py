from __future__ import annotations

from app.auth import (
    generate_api_token,
    hash_api_token,
    hash_password,
    sign_session_cookie,
    verify_password,
    verify_session_cookie,
)
from app.services import _compute_cart_hash


def test_bcrypt_password_hashing():
    hashed = hash_password("s3cret-pass")
    assert hashed != "s3cret-pass"
    assert verify_password("s3cret-pass", hashed) is True
    assert verify_password("wrong-pass", hashed) is False


def test_api_token_hashing_and_prefix():
    raw, digest, prefix = generate_api_token()
    assert raw.startswith("tg_")
    assert raw != digest
    assert len(digest) == 64
    assert hash_api_token(raw) == digest
    assert raw.startswith(prefix)


def test_session_cookie_roundtrip_and_tamper_rejection():
    cookie = sign_session_cookie("user-123")
    assert verify_session_cookie(cookie) == "user-123"
    assert verify_session_cookie(cookie + "x") is None
    assert verify_session_cookie("garbage") is None


def test_cart_hash_binds_user_restaurant_items_and_total():
    items_a = [{"dish_id": "D0001", "quantity": 1, "price": 200}, {"dish_id": "D0002", "quantity": 2, "price": 100}]
    items_b = list(reversed(items_a))
    h1 = _compute_cart_hash("u1", "R001", items_a, 400)
    h2 = _compute_cart_hash("u1", "R001", items_b, 400)
    h_diff_user = _compute_cart_hash("u2", "R001", items_a, 400)
    h_diff_qty = _compute_cart_hash("u1", "R001", [{"dish_id": "D0001", "quantity": 2, "price": 200}], 400)
    assert h1 == h2  # Order-independent
    assert h1 != h_diff_user
    assert h1 != h_diff_qty
