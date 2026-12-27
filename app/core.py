from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass
DATA = ROOT / "data"
# Use temporary writable storage on Vercel.
# Keep the existing SQLite database locally.
if os.getenv("VERCEL") == "1":
    DB_PATH = Path("/tmp/twiggy.db")
else:
    DB_PATH = Path(
        os.getenv("DATABASE_PATH", str(ROOT / "twiggy.db"))
    )
TOKEN_SECRET = os.getenv("TOKEN_SECRET", "change-this-secret-before-deploying")
TOKEN_TTL_SECONDS = 60 * 60 * 24
CONFIRMATION_TTL_SECONDS = 10 * 60

DIETS = {"veg", "nonveg", "jain", "eggetarian"}
ORDER_STATES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

# Approximate city-centre delivery coordinates used when a profile has no GPS pin.
# A user can provide latitude/longitude to get a more specific simulated distance.
CITY_CENTERS = {
    "bengaluru": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "pune": (18.5204, 73.8567),
}
ALLERGEN_ALIASES = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "milk": "dairy", "lactose": "dairy", "tree_nuts": "tree_nut",
    "tree nuts": "tree_nut", "nuts": "tree_nut", "soya": "soy",
    "shell_fish": "shellfish",
}


def canonical_allergen(value: Any) -> str:
    key = str(value).strip().lower().replace("-", "_")
    return ALLERGEN_ALIASES.get(key, key)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    from math import asin, cos, radians, sin, sqrt
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 6371.0 * 2 * asin(sqrt(a))


class DomainError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 180_000)
    return base64.urlsafe_b64encode(salt + digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        raw = base64.urlsafe_b64decode(stored.encode())
        salt, expected = raw[:16], raw[16:]
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 180_000)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def create_token(user_id: str) -> str:
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps({"sub": user_id, "exp": int(time.time()) + TOKEN_TTL_SECONDS}, separators=(",", ":")).encode())
    signing = f"{header}.{payload}"
    sig = _b64(hmac.new(TOKEN_SECRET.encode(), signing.encode(), hashlib.sha256).digest())
    return f"{signing}.{sig}"


def decode_token(token: str) -> str | None:
    try:
        header, payload, signature = token.split(".")
        signing = f"{header}.{payload}"
        expected = _b64(hmac.new(TOKEN_SECRET.encode(), signing.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, signature):
            return None
        raw = payload + "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(raw.encode()))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return str(data["sub"])
    except Exception:
        return None


def normalize_profile(profile: dict[str, Any]) -> dict[str, Any]:
    diet = str(profile.get("diet", "veg")).lower().strip()
    if diet not in DIETS:
        raise DomainError("diet must be one of: veg, nonveg, jain, eggetarian")
    allergens = profile.get("allergens") or []
    if isinstance(allergens, str):
        allergens = [a.strip() for a in allergens.split(",") if a.strip()]
    if not isinstance(allergens, list):
        raise DomainError("allergens must be an array of strings")
    city = str(profile.get("city") or "Delhi").strip()[:80]
    default_location = CITY_CENTERS.get(city.lower(), CITY_CENTERS["delhi"])
    try:
        latitude = float(profile.get("latitude") if profile.get("latitude") is not None else default_location[0])
        longitude = float(profile.get("longitude") if profile.get("longitude") is not None else default_location[1])
    except (TypeError, ValueError) as exc:
        raise DomainError("latitude and longitude must be valid numbers") from exc
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise DomainError("latitude or longitude is outside its valid range")
    return {
        "name": str(profile.get("name") or "Twiggy User").strip()[:80],
        "email": str(profile.get("email") or f"user-{uuid.uuid4().hex[:10]}@twiggy.local").strip().lower(),
        "password": str(profile.get("password") or secrets.token_urlsafe(12)),
        "address": str(profile.get("address") or "Main Market").strip()[:200],
        "city": city,
        "diet": diet,
        "allergens": sorted({canonical_allergen(a) for a in allergens if str(a).strip()}),
        "budget": max(50, min(100000, int(profile.get("budget", 500)))),
        "latitude": latitude,
        "longitude": longitude,
    }


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
            name TEXT NOT NULL, address TEXT NOT NULL, city TEXT NOT NULL,
            diet TEXT NOT NULL, allergens_json TEXT NOT NULL, budget INTEGER NOT NULL,
            latitude REAL NOT NULL DEFAULT 28.6139, longitude REAL NOT NULL DEFAULT 77.2090,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS restaurants (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, cuisine TEXT NOT NULL,
            rating REAL NOT NULL, is_open INTEGER NOT NULL, address TEXT NOT NULL,
            latitude REAL, longitude REAL, distance_km REAL NOT NULL,
            delivery_fee REAL NOT NULL, description TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dishes (
            id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
            name TEXT NOT NULL, description TEXT NOT NULL, price REAL NOT NULL,
            diet TEXT NOT NULL, cuisine TEXT NOT NULL, spice_level INTEGER NOT NULL,
            allergens_json TEXT NOT NULL, jain_friendly INTEGER NOT NULL,
            prep_time_minutes INTEGER NOT NULL, rating REAL NOT NULL,
            ingredients_json TEXT NOT NULL, available INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cart_items (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            dish_id TEXT NOT NULL REFERENCES dishes(id), quantity INTEGER NOT NULL,
            UNIQUE(user_id, dish_id)
        );
        CREATE TABLE IF NOT EXISTS confirmations (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
            expires_at INTEGER NOT NULL, total REAL NOT NULL, items_json TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
            status TEXT NOT NULL, total REAL NOT NULL, items_json TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_restaurants_city ON restaurants(city);
        CREATE INDEX IF NOT EXISTS idx_dishes_restaurant ON dishes(restaurant_id);
        CREATE INDEX IF NOT EXISTS idx_cart_user ON cart_items(user_id);
        CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);
        """)
        # Migrate databases created by earlier project drafts.
        user_columns = {row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "latitude" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN latitude REAL NOT NULL DEFAULT 28.6139")
        if "longitude" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN longitude REAL NOT NULL DEFAULT 77.2090")
        count = conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0]
        if count == 0:
            restaurants = json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))
            dishes = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
            conn.executemany("""INSERT INTO restaurants
                (id,name,city,cuisine,rating,is_open,address,latitude,longitude,distance_km,delivery_fee,description)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", [
                    (r["id"],r["name"],r["city"],r["cuisine"],r["rating"],int(r["is_open"]),r["address"],r.get("latitude"),r.get("longitude"),r["distance_km"],r["delivery_fee"],r["description"])
                    for r in restaurants
                ])
            conn.executemany("""INSERT INTO dishes
                (id,restaurant_id,name,description,price,diet,cuisine,spice_level,allergens_json,jain_friendly,prep_time_minutes,rating,ingredients_json,available)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", [
                    (d["id"],d["restaurant_id"],d["name"],d["description"],d["price"],d["diet"],d["cuisine"],d["spice_level"],json.dumps(d["allergens"]),int(d["jain_friendly"]),d["prep_time_minutes"],d["rating"],json.dumps(d["ingredients"]),int(d["available"]))
                    for d in dishes
                ])


def create_user(profile: dict[str, Any], *, fresh: bool = False) -> tuple[dict[str, Any], str]:
    p = normalize_profile(profile)
    if fresh:
        p["email"] = f"eval-{uuid.uuid4().hex}@twiggy.local"
    user_id = str(uuid.uuid4())
    try:
        with db() as conn:
            conn.execute("""INSERT INTO users
                (id,email,password_hash,name,address,city,diet,allergens_json,budget,latitude,longitude,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    user_id,p["email"],hash_password(p["password"]),p["name"],p["address"],p["city"],p["diet"],json.dumps(p["allergens"]),p["budget"],p["latitude"],p["longitude"],now_iso()
                ))
    except sqlite3.IntegrityError:
        raise DomainError("An account with this email already exists. Please log in.", 409)
    return get_user(user_id), create_token(user_id)


def get_user(user_id: str) -> dict[str, Any]:
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        raise DomainError("User not found", 404)
    return user_row(row)


def user_row(row: sqlite3.Row) -> dict[str, Any]:
    return {"id":row["id"],"email":row["email"],"name":row["name"],"address":row["address"],"city":row["city"],"diet":row["diet"],"allergens":json.loads(row["allergens_json"]),"budget":row["budget"],"latitude":row["latitude"],"longitude":row["longitude"]}


def login(email: str, password: str) -> tuple[dict[str, Any], str]:
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE email=?", (email.lower().strip(),)).fetchone()
    if not row or not verify_password(password, row["password_hash"]):
        raise DomainError("Invalid email or password", 401)
    return user_row(row), create_token(row["id"])


def update_profile(user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    current = get_user(user_id)
    merged = {**current, **updates}
    p = normalize_profile(merged)
    with db() as conn:
        conn.execute("UPDATE users SET name=?,address=?,city=?,diet=?,allergens_json=?,budget=?,latitude=?,longitude=? WHERE id=?", (p["name"],p["address"],p["city"],p["diet"],json.dumps(p["allergens"]),p["budget"],p["latitude"],p["longitude"],user_id))
    return get_user(user_id)


def _diet_allowed(user_diet: str, dish_diet: str) -> bool:
    if user_diet == "veg":
        return dish_diet in ("veg", "jain")
    if user_diet == "jain":
        return dish_diet == "jain"
    if user_diet == "eggetarian":
        return dish_diet in ("veg", "jain", "eggetarian")
    # A non-vegetarian user may also choose vegetarian or egg dishes.
    return dish_diet in ("veg", "jain", "eggetarian", "nonveg")


def _allergens_safe(dish_allergens: list[str], excluded: list[str]) -> bool:
    dish_set = {canonical_allergen(a) for a in dish_allergens}
    excluded_set = {canonical_allergen(a) for a in excluded}
    return not bool(dish_set & excluded_set)


def search_restaurants(user_id: str, *, city: str | None = None, cuisine: str | None = None,
                        vegetarian: bool | None = None, max_price: float | None = None,
                        min_rating: float | None = None, max_eta_minutes: int | None = None,
                        exclude_allergens: list[str] | None = None, spicy: bool = False,
                        jain_friendly: bool = False, query: str = "", limit: int = 10) -> dict[str, Any]:
    user = get_user(user_id)
    city = city or user["city"]
    excluded = sorted({canonical_allergen(a) for a in (exclude_allergens or [])} | set(user["allergens"]))
    budget = max_price if max_price is not None else user["budget"]
    with db() as conn:
        rows = conn.execute("""SELECT r.*, d.id AS dish_id,d.name AS dish_name,d.price,d.diet,d.spice_level,
            d.allergens_json,d.jain_friendly,d.prep_time_minutes,d.rating AS dish_rating,d.available
            FROM restaurants r JOIN dishes d ON d.restaurant_id=r.id
            WHERE lower(r.city)=lower(?) AND r.is_open=1 AND d.available=1
            ORDER BY r.rating DESC, d.rating DESC""", (city,)).fetchall()
    results=[]
    query_l = query.lower().strip()
    for row in rows:
        if cuisine and cuisine.lower() not in row["cuisine"].lower(): continue
        if min_rating is not None and row["rating"] < min_rating: continue
        if row["price"] > budget: continue
        if vegetarian is True and row["diet"] not in ("veg","jain"): continue
        if vegetarian is False and row["diet"] not in ("nonveg","eggetarian"): continue
        if not _diet_allowed(user["diet"], row["diet"]): continue
        if jain_friendly and not row["jain_friendly"]: continue
        if spicy and row["spice_level"] < 3: continue
        if not _allergens_safe(json.loads(row["allergens_json"]), excluded): continue
        distance_km = haversine_km(
            float(row["latitude"] or 0), float(row["longitude"] or 0),
            float(user["latitude"]), float(user["longitude"]),
        )
        eta = int(row["prep_time_minutes"] + round(distance_km * 3))
        if max_eta_minutes is not None and eta > max_eta_minutes: continue
        if query_l and not any(term in (row["name"]+" "+row["dish_name"]+" "+row["cuisine"]).lower() for term in query_l.split()):
            continue
        results.append({
            "restaurant_id":row["id"],"restaurant":row["name"],"city":row["city"],"cuisine":row["cuisine"],
            "restaurant_rating":row["rating"],"dish_id":row["dish_id"],"dish":row["dish_name"],
            "price":row["price"],"diet":row["diet"],"spice_level":row["spice_level"],
            "allergens":json.loads(row["allergens_json"]),"jain_friendly":bool(row["jain_friendly"]),
            "prep_time_minutes":row["prep_time_minutes"],"distance_km":round(distance_km,2),
            "delivery_eta_minutes":eta,"delivery_fee":row["delivery_fee"]
        })
    # Return one best-value dish per restaurant to avoid flooding the client with repeated restaurants.
    best={}
    for item in results:
        key=item["restaurant_id"]
        score=(item["restaurant_rating"], item["dish_rating"] if "dish_rating" in item else 0, -item["price"])
        if key not in best or score > best[key]["_score"]:
            item["_score"]=score; best[key]=item
    out=list(best.values())
    out.sort(key=lambda x:(x["delivery_eta_minutes"],-x["restaurant_rating"],x["price"]))
    for item in out: item.pop("_score",None)
    return {"count":len(out),"filters":{"city":city,"cuisine":cuisine,"max_price":budget,"max_eta_minutes":max_eta_minutes,"excluded_allergens":excluded},"restaurants":out[:max(1,min(limit,50))]}


def restaurant_menu(user_id: str, restaurant_id: str) -> dict[str, Any]:
    user=get_user(user_id)
    with db() as conn:
        r=conn.execute("SELECT * FROM restaurants WHERE id=?",(restaurant_id,)).fetchone()
        rows=conn.execute("SELECT * FROM dishes WHERE restaurant_id=? ORDER BY price",(restaurant_id,)).fetchall()
    if not r: raise DomainError("Restaurant not found",404)
    dishes=[]
    for d in rows:
        allergens=json.loads(d["allergens_json"])
        dishes.append({"id":d["id"],"name":d["name"],"description":d["description"],"price":d["price"],"diet":d["diet"],"cuisine":d["cuisine"],"spice_level":d["spice_level"],"allergens":allergens,"jain_friendly":bool(d["jain_friendly"]),"prep_time_minutes":d["prep_time_minutes"],"rating":d["rating"],"available":bool(d["available"]),"safe_for_profile":_diet_allowed(user["diet"],d["diet"]) and _allergens_safe(allergens,user["allergens"])})
    return {"restaurant":{"id":r["id"],"name":r["name"],"city":r["city"],"cuisine":r["cuisine"],"rating":r["rating"],"is_open":bool(r["is_open"]),"address":r["address"],"description":r["description"]},"dishes":dishes}


def add_to_cart(user_id: str, dish_id: str, quantity: int = 1) -> dict[str, Any]:
    if quantity < 1 or quantity > 20: raise DomainError("quantity must be between 1 and 20")
    user = get_user(user_id)
    with db() as conn:
        dish=conn.execute("""SELECT d.*,r.is_open,r.name AS restaurant FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id WHERE d.id=?""",(dish_id,)).fetchone()
        if not dish: raise DomainError("Dish not found",404)
        if not dish["is_open"]: raise DomainError("This restaurant is currently closed and cannot accept orders",409)
        if not dish["available"]: raise DomainError("This dish is currently unavailable",409)
        if not _diet_allowed(user["diet"], dish["diet"]): raise DomainError("This dish conflicts with the dietary profile on your account",409)
        if not _allergens_safe(json.loads(dish["allergens_json"]), user["allergens"]): raise DomainError("This dish contains an allergen saved in your profile",409)
        existing=conn.execute("SELECT id,quantity FROM cart_items WHERE user_id=? AND dish_id=?",(user_id,dish_id)).fetchone()
        if existing:
            conn.execute("UPDATE cart_items SET quantity=? WHERE id=?",(existing["quantity"]+quantity,existing["id"]))
        else:
            conn.execute("INSERT INTO cart_items(id,user_id,dish_id,quantity) VALUES(?,?,?,?)",(str(uuid.uuid4()),user_id,dish_id,quantity))
    return view_cart(user_id)


def view_cart(user_id: str) -> dict[str, Any]:
    with db() as conn:
        rows=conn.execute("""SELECT ci.quantity,d.id AS dish_id,d.name AS dish,d.price,d.diet,d.allergens_json,
            r.id AS restaurant_id,r.name AS restaurant,r.is_open FROM cart_items ci
            JOIN dishes d ON d.id=ci.dish_id JOIN restaurants r ON r.id=d.restaurant_id WHERE ci.user_id=?""",(user_id,)).fetchall()
    items=[]; subtotal=0.0
    for r in rows:
        line=round(r["price"]*r["quantity"],2); subtotal+=line
        items.append({"dish_id":r["dish_id"],"dish":r["dish"],"restaurant_id":r["restaurant_id"],"restaurant":r["restaurant"],"price":r["price"],"quantity":r["quantity"],"line_total":line,"diet":r["diet"],"allergens":json.loads(r["allergens_json"]),"restaurant_open":bool(r["is_open"])})
    return {"items":items,"item_count":sum(i["quantity"] for i in items),"subtotal":round(subtotal,2),"delivery_fee":0 if not items else 20,"total":round(subtotal+(0 if not items else 20),2)}


def remove_from_cart(user_id: str, dish_id: str) -> dict[str, Any]:
    with db() as conn: conn.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?",(user_id,dish_id))
    return view_cart(user_id)


def preview_order(user_id: str) -> dict[str, Any]:
    cart=view_cart(user_id)
    if not cart["items"]: raise DomainError("Your cart is empty",409)
    if any(not i["restaurant_open"] for i in cart["items"]): raise DomainError("A restaurant in your cart is closed. Remove its items before checkout.",409)
    user=get_user(user_id)
    # Re-check allergy and diet constraints at checkout time, not only at search time.
    for item in cart["items"]:
        if not _diet_allowed(user["diet"],item["diet"]) or not _allergens_safe(item["allergens"],user["allergens"]):
            raise DomainError(f"Safety check failed for {item['dish']}. Update your profile or remove this item.",409)
    confirmation_id=f"twg_{secrets.token_urlsafe(18)}"
    expires=int(time.time())+CONFIRMATION_TTL_SECONDS
    with db() as conn:
        conn.execute("INSERT INTO confirmations(id,user_id,expires_at,total,items_json,used,created_at) VALUES(?,?,?,?,?,0,?)",(confirmation_id,user_id,expires,cart["total"],json.dumps(cart["items"]),now_iso()))
    return {"confirmation_id":confirmation_id,"total":cart["total"],"items":cart["items"],"expires_at":datetime.fromtimestamp(expires,timezone.utc).isoformat(),"expires_in_seconds":CONFIRMATION_TTL_SECONDS,"message":"Review the total and explicitly confirm with place_order using this ID."}


def place_order(user_id: str, confirmation_id: str) -> dict[str, Any]:
    with db() as conn:
        conf=conn.execute("SELECT * FROM confirmations WHERE id=? AND user_id=?",(confirmation_id,user_id)).fetchone()
        if not conf: raise DomainError("Invalid confirmation ID for this user",403)
        if conf["used"]: raise DomainError("This confirmation ID has already been used",409)
        if conf["expires_at"] < int(time.time()): raise DomainError("Confirmation ID has expired. Preview your order again.",409)
        cart=view_cart(user_id)
        if not cart["items"]: raise DomainError("Cart is empty",409)
        if round(cart["total"],2) != round(conf["total"],2): raise DomainError("Cart changed after preview. Generate a new confirmation ID.",409)
        confirmed_items=json.loads(conf["items_json"])
        def item_signature(items):
            return sorted((i["dish_id"],int(i["quantity"]),float(i["price"]),i["restaurant_id"]) for i in items)
        if item_signature(cart["items"]) != item_signature(confirmed_items):
            raise DomainError("Cart contents changed after preview. Generate a new confirmation ID.",409)
        user=get_user(user_id)
        # Re-check dietary restrictions, allergens and restaurant status at the exact time of ordering.
        for item in cart["items"]:
            if not _diet_allowed(user["diet"], item["diet"]) or not _allergens_safe(item["allergens"], user["allergens"]):
                raise DomainError(f"Safety check failed for {item['dish']}. Update your profile or remove this item.",409)
            state=conn.execute("SELECT is_open FROM restaurants WHERE id=?",(item["restaurant_id"],)).fetchone()
            if not state or not state["is_open"]: raise DomainError("A restaurant is closed; order was not placed",409)
        order_id=f"ord_{uuid.uuid4().hex[:12]}"
        conn.execute("INSERT INTO orders(id,user_id,status,total,items_json,created_at,updated_at) VALUES(?,?, 'PLACED',?,?,?,?)",(order_id,user_id,conf["total"],conf["items_json"],now_iso(),now_iso()))
        conn.execute("UPDATE confirmations SET used=1 WHERE id=?",(confirmation_id,))
        conn.execute("DELETE FROM cart_items WHERE user_id=?",(user_id,))
    return {"order_id":order_id,"status":"PLACED","total":conf["total"],"items":json.loads(conf["items_json"]),"message":"Order placed successfully."}


def track_order(user_id: str, order_id: str) -> dict[str, Any]:
    with db() as conn:
        order=conn.execute("SELECT * FROM orders WHERE id=? AND user_id=?",(order_id,user_id)).fetchone()
        if not order: raise DomainError("Order not found for this user",404)
        status=order["status"]
        if status not in ("DELIVERED","CANCELLED"):
            idx=ORDER_STATES.index(status)
            if idx < len(ORDER_STATES)-1:
                status=ORDER_STATES[idx+1]
                conn.execute("UPDATE orders SET status=?,updated_at=? WHERE id=?",(status,now_iso(),order_id))
        return {"order_id":order_id,"status":status,"total":order["total"],"created_at":order["created_at"],"updated_at":now_iso(),"items":json.loads(order["items_json"]),"lifecycle":ORDER_STATES}


def cancel_order(user_id: str, order_id: str) -> dict[str, Any]:
    with db() as conn:
        order=conn.execute("SELECT * FROM orders WHERE id=? AND user_id=?",(order_id,user_id)).fetchone()
        if not order: raise DomainError("Order not found for this user",404)
        if order["status"] in ("OUT_FOR_DELIVERY","DELIVERED","CANCELLED"):
            raise DomainError(f"Order cannot be cancelled at status {order['status']}",409)
        conn.execute("UPDATE orders SET status='CANCELLED',updated_at=? WHERE id=?",(now_iso(),order_id))
    return {"order_id":order_id,"status":"CANCELLED","message":"Order cancelled."}


def list_orders(user_id: str) -> list[dict[str, Any]]:
    with db() as conn: rows=conn.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC",(user_id,)).fetchall()
    return [{"order_id":r["id"],"status":r["status"],"total":r["total"],"created_at":r["created_at"],"items":json.loads(r["items_json"])} for r in rows]


def parse_agent_constraints(message: str, user: dict[str, Any]) -> dict[str, Any]:
    text = message.lower()
    budget_match = re.search(r"(?:₹|rs\.?\s*|under\s+|below\s+|budget\s+)(\d{2,5})", text)
    budget = int(budget_match.group(1)) if budget_match else user["budget"]
    eta_match = re.search(r"(\d{1,3})\s*(?:min|mins|minutes)", text)
    eta = int(eta_match.group(1)) if eta_match else None
    allergens = list(user["allergens"])
    allergen_names = ["peanuts", "peanut", "groundnut", "dairy", "milk", "lactose", "nuts", "tree nuts", "tree_nut", "gluten", "soy", "soya", "egg", "fish", "shellfish", "sesame"]
    for allergen in allergen_names:
        if allergen in text and any(marker in text for marker in ("no ", "without ", "avoid ", "allerg")):
            allergens.append(canonical_allergen(allergen))
    cuisine = None
    known = ["north indian", "south indian", "chinese", "italian", "mexican", "street food", "mughlai", "bengali", "punjabi", "thai", "continental", "rajasthani"]
    for value in known:
        if value in text:
            cuisine = value
            break
    vegetarian = bool("vegetarian" in text or re.search(r"\bveg\b", text))
    jain = "jain" in text or user["diet"] == "jain"
    spicy = "spicy" in text or "spice" in text

    # Add a dish query only when the user named a concrete food/category.
    query = ""
    for phrase in ("egg fried rice", "chicken biryani", "paneer biryani", "prawn curry", "dessert", "biryani", "fried rice", "pasta", "pizza", "dosa", "paneer", "prawn", "chicken"):
        if phrase in text:
            query = phrase
            break

    return {
        "city": user["city"], "max_price": budget, "max_eta_minutes": eta,
        "exclude_allergens": sorted(set(allergens)),
        "vegetarian": True if vegetarian or user["diet"] in ("veg", "jain") else None,
        "jain_friendly": jain, "spicy": spicy, "cuisine": cuisine, "query": query,
    }


def genie_plan(user_id: str, message: str) -> dict[str, Any]:
    """Deterministic, safety-first Genie planner; external LLM is optional."""
    user = get_user(user_id)
    text = message.lower().strip()
    vague = (
        text in {"something nice", "anything nice", "surprise me", "make it two", "make it 2", "two please", "2 please"}
        or text.startswith("make it two") or text.startswith("make it 2")
    )
    if vague:
        question = (
            "What would you like two of? Please tell me the dish or restaurant, and I will check your saved diet and allergy rules."
            if "two" in text or re.search(r"\b2\b", text)
            else "What kind of food would you prefer, and do you have a budget or cuisine in mind? I will keep your saved dietary and allergy restrictions in place."
        )
        return {"tool_calls": [], "reply": question, "cart": view_cart(user_id), "needs_clarification": True}

    constraints = parse_agent_constraints(message, user)
    # Large-quantity requests need an explicit confirmation before any cart mutation.
    quantity_match = re.search(r"\b(?:order|add|buy)\s+(\d{1,2})\b", text)
    quantity = int(quantity_match.group(1)) if quantity_match else 1
    if re.search(r"\bfor\s+two\b|\bfor\s+2\b", text):
        quantity = 2
    is_order = any(word in text for word in ["order", "add", "buy", "get me", "mangwa", "cart"])

    results = search_restaurants(user_id, **constraints, limit=8)
    if not results["restaurants"]:
        reply = (
            "I could not find a safe match for that exact request. I will not suggest food that conflicts with your saved diet or allergen restrictions. You can change the dish or relax a non-safety filter such as budget or delivery time."
        )
        return {"tool_calls": [{"name": "search_restaurants", "input": constraints, "output": {"count": 0}}], "reply": reply, "cart": view_cart(user_id), "matches": []}

    selected = results["restaurants"][0]
    tool_calls = [{"name": "search_restaurants", "input": constraints, "output": {"count": results["count"], "top_matches": results["restaurants"][:5]}}]
    cart = view_cart(user_id)

    if is_order:
        estimated_total = round(float(selected["price"]) * quantity + 20, 2)
        if estimated_total > 2000:
            reply = (f"This is a bulk order of {quantity} items. The estimated total for {selected['dish']} is about ₹{estimated_total}, above ₹2,000. "
                     "Please confirm that you want to continue with this quantity before I add anything to your cart.")
            return {"tool_calls": tool_calls, "reply": reply, "cart": cart, "needs_confirmation": True, "estimated_total": estimated_total}
        menu = restaurant_menu(user_id, selected["restaurant_id"])
        tool_calls.append({"name": "get_menu", "input": {"restaurant_id": selected["restaurant_id"]}, "output": {"restaurant": menu["restaurant"], "dish_count": len(menu["dishes"])}})
        cart = add_to_cart(user_id, selected["dish_id"], quantity)
        tool_calls.append({"name": "add_to_cart", "input": {"dish_id": selected["dish_id"], "quantity": quantity}, "output": {"item_count": cart["item_count"], "total": cart["total"]}})
        reply = (f"I found **{selected['dish']}** at **{selected['restaurant']}** for ₹{selected['price']} each (estimated delivery {selected['delivery_eta_minutes']} min). "
                 f"I added {quantity} to your cart. Your current cart total is ₹{cart['total']}. Please review and use Preview order before confirming. I have not placed the order.")
    else:
        reply = (f"A good match is **{selected['dish']}** at **{selected['restaurant']}** for ₹{selected['price']} (rating {selected['restaurant_rating']}/5, estimated delivery {selected['delivery_eta_minutes']} min). "
                 "It matches the active filters. Say 'add this to cart' to continue.")
    return {"tool_calls": tool_calls, "reply": reply, "cart": cart, "matches": results["restaurants"]}
