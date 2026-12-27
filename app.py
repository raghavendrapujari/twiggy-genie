import os

import csv

import json

import uuid

import sqlite3

import random

import re

import secrets

import time

import base64

import urllib.request

import urllib.parse

import urllib.error

from math import radians, sin, cos, asin, sqrt

from pathlib import Path

from datetime import datetime, timezone

from contextlib import asynccontextmanager

from html import escape



from dotenv import load_dotenv

from fastapi import FastAPI, HTTPException, Request

from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from pydantic import BaseModel, Field

from mcp.server.fastmcp import FastMCP

from mcp.server.transport_security import TransportSecuritySettings



# --------------------------------------------------

# CONFIGURATION

# --------------------------------------------------



load_dotenv()



BASE_DIR = Path(__file__).resolve().parent

DATA_FILE = BASE_DIR / "data" / "dishes.csv"



DB_PATH = os.getenv("DATABASE_PATH", "genie2.db")

DB_FILE = Path(DB_PATH)

if not DB_FILE.is_absolute():

    DB_FILE = BASE_DIR / DB_FILE



API_TOKEN = os.getenv("MCP_API_TOKEN") or uuid.uuid4().hex

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")



DATA_DIR = BASE_DIR / "data"

CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]





# --------------------------------------------------

# DATABASE

# --------------------------------------------------



def db():

    connection = sqlite3.connect(DB_FILE, timeout=20)

    connection.row_factory = sqlite3.Row

    connection.execute("PRAGMA foreign_keys = ON")

    return connection





def hotel_name(rid):

    first = ["Annapurna", "Saffron", "Tulsi", "Malabar", "Charminar",

             "Konkan", "Mysore", "Punjab", "Marigold", "Coromandel",

             "Banyan", "Peacock", "Cardamom", "Lotus", "Nawabi",

             "Godavari", "Spice Route", "Jasmine", "Tamarind", "Sahyadri"]

    last = ["Kitchen", "Bhavan", "Dining", "Rasoi", "Foods", "Cafe"]

    n = int(rid[1:]) - 1

    return f"{first[n % 20]} {last[n // 20 % 6]}"





def init_db():

    conn = db()

    cur = conn.cursor()



    cur.executescript("""

    CREATE TABLE IF NOT EXISTS restaurants (

        id TEXT PRIMARY KEY,

        name TEXT NOT NULL,

        address TEXT NOT NULL,

        area TEXT NOT NULL,

        opening_hours TEXT NOT NULL,

        rating REAL NOT NULL,

        is_open INTEGER NOT NULL,

        lat REAL NOT NULL,

        lng REAL NOT NULL

    );



    CREATE TABLE IF NOT EXISTS dishes (

        id TEXT PRIMARY KEY,

        restaurant_id TEXT NOT NULL,

        name TEXT NOT NULL,

        veg_type TEXT,

        jain_friendly INTEGER,

        spice_level INTEGER,

        allergens TEXT,

        price REAL,

        prep_minutes INTEGER,

        rating REAL

    );



    CREATE TABLE IF NOT EXISTS carts (

        id TEXT PRIMARY KEY,

        user_id TEXT NOT NULL,

        restaurant_id TEXT NOT NULL,

        status TEXT NOT NULL

    );



    CREATE TABLE IF NOT EXISTS cart_items (

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        cart_id TEXT NOT NULL,

        dish_id TEXT NOT NULL,

        quantity INTEGER NOT NULL,

        UNIQUE(cart_id, dish_id),

        FOREIGN KEY(cart_id) REFERENCES carts(id),

        FOREIGN KEY(dish_id) REFERENCES dishes(id)

    );



    CREATE TABLE IF NOT EXISTS orders (

        id TEXT PRIMARY KEY,

        user_id TEXT NOT NULL,

        restaurant_id TEXT NOT NULL,

        items_json TEXT NOT NULL,

        total REAL NOT NULL,

        status TEXT NOT NULL,

        created_at TEXT NOT NULL

    );

    """)



    # Safe schema migrations for existing databases.

    order_columns = {row[1] for row in cur.execute("PRAGMA table_info(orders)").fetchall()}

    migrations = {

        "payment_method": "TEXT NOT NULL DEFAULT 'unknown'",

        "payment_status": "TEXT NOT NULL DEFAULT 'unknown'",

        "customer_phone": "TEXT NOT NULL DEFAULT ''",

        "delivery_address": "TEXT NOT NULL DEFAULT ''",

        "delivery_location": "TEXT NOT NULL DEFAULT ''",

    }

    for column, definition in migrations.items():

        if column not in order_columns:

            cur.execute(f"ALTER TABLE orders ADD COLUMN {column} {definition}")



    cur.executescript("""

    CREATE TABLE IF NOT EXISTS order_status_history (

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        order_id TEXT NOT NULL,

        status TEXT NOT NULL,

        note TEXT NOT NULL DEFAULT '',

        created_at TEXT NOT NULL,

        FOREIGN KEY(order_id) REFERENCES orders(id)

    );

    """)



    # Seed from JSON only when those files are present. This also allows

    # the supplied SQLite database to run when the optional data folder

    # is not included in a deployment package.

    restaurants_file = DATA_DIR / "restaurants.json"

    dishes_file = DATA_DIR / "dishes.json"

    if restaurants_file.exists() and dishes_file.exists():

        restaurants_data = json.loads(restaurants_file.read_text(encoding="utf-8"))

        dishes_data = json.loads(dishes_file.read_text(encoding="utf-8"))

        for r in restaurants_data:

            cur.execute(

                "INSERT OR REPLACE INTO restaurants VALUES (?,?,?,?,?,?,?,?,?)",

                (r["id"], hotel_name(r["id"]), f'{r["cuisine"]}, {r["city"]}', r["city"],

                 r["open_hours"], r["rating"], int(r["is_open"]), r["lat"], r["lng"]))

        for d in dishes_data:

            cur.execute(

                "INSERT OR REPLACE INTO dishes VALUES (?,?,?,?,?,?,?,?,?,?)",

                (d["id"], d["restaurant_id"], d["name"], d["veg_type"],

                 int(d["jain_friendly"]), d["spice_level"],

                 ";".join(d["allergens"]), d["price"], d["prep_minutes"],

                 d["rating"]))



    conn.commit()

    conn.close()





# --------------------------------------------------

# RESTAURANTS AND DISHES

# --------------------------------------------------



def search_restaurants(query="", area=""):

    conn = db()

    sql = "SELECT * FROM restaurants WHERE 1=1"

    params = []



    if query:

        sql += " AND name LIKE ?"

        params.append(f"%{query}%")



    if area:

        sql += " AND area LIKE ?"

        params.append(f"%{area}%")



    sql += " ORDER BY rating DESC"



    rows = conn.execute(sql, params).fetchall()

    conn.close()

    return [dict(row) for row in rows]





def get_menu(restaurant_id):

    conn = db()

    rows = conn.execute("""

        SELECT * FROM dishes

        WHERE restaurant_id = ?

        ORDER BY rating DESC

    """, (restaurant_id,)).fetchall()

    conn.close()

    return [dict(row) for row in rows]





def search_dishes(

    query="",

    restaurant_id="",

    veg_type="",

    jain_friendly=None,

    max_price=None,

    max_spice=None,

    exclude_allergens=None

):

    conn = db()



    sql = "SELECT * FROM dishes WHERE 1=1"

    params = []



    if query:

        sql += " AND name LIKE ?"

        params.append(f"%{query}%")



    if restaurant_id:

        sql += " AND restaurant_id = ?"

        params.append(restaurant_id)



    if veg_type:

        sql += " AND LOWER(veg_type) = LOWER(?)"

        params.append(veg_type)



    if jain_friendly is not None:

        sql += " AND jain_friendly = ?"

        params.append(int(jain_friendly))



    if max_price is not None:

        sql += " AND price <= ?"

        params.append(max_price)



    if max_spice is not None:

        sql += " AND spice_level <= ?"

        params.append(max_spice)



    sql += " ORDER BY rating DESC"



    rows = conn.execute(sql, params).fetchall()

    conn.close()



    results = [dict(row) for row in rows]



    if exclude_allergens:

        excluded = {

            item.strip().lower()

            for item in exclude_allergens

        }



        results = [

            dish for dish in results

            if not excluded.intersection({

                item.strip().lower()

                for item in (dish["allergens"] or "").split(";")

            })

        ]



    return results[:100]





# --------------------------------------------------

# CART AND ORDER FUNCTIONS

# --------------------------------------------------



def create_cart(user_id, restaurant_id):

    conn = db()



    restaurant = conn.execute(

        "SELECT is_open FROM restaurants WHERE id = ?",

        (restaurant_id,)

    ).fetchone()



    if restaurant and not restaurant["is_open"]:

        conn.close()

        raise ValueError("This restaurant is closed")



    if not restaurant:

        conn.close()

        raise ValueError("Restaurant not found")



    cart_id = str(uuid.uuid4())



    conn.execute("""

        INSERT INTO carts VALUES (?, ?, ?, ?)

    """, (cart_id, user_id, restaurant_id, "active"))



    conn.commit()

    conn.close()



    return {

        "cart_id": cart_id,

        "user_id": user_id,

        "restaurant_id": restaurant_id,

        "status": "active"

    }





def get_cart(cart_id):

    conn = db()



    cart = conn.execute(

        "SELECT * FROM carts WHERE id = ?",

        (cart_id,)

    ).fetchone()



    if not cart:

        conn.close()

        raise ValueError("Cart not found")



    items = conn.execute("""

        SELECT d.id, d.name, d.price, d.restaurant_id,

               ci.quantity,

               d.price * ci.quantity AS subtotal

        FROM cart_items ci

        JOIN dishes d ON d.id = ci.dish_id

        WHERE ci.cart_id = ?

    """, (cart_id,)).fetchall()



    item_list = [dict(item) for item in items]

    total = round(

        sum(item["subtotal"] for item in item_list), 2

    )



    conn.close()



    return {

        "cart_id": cart_id,

        "user_id": cart["user_id"],

        "restaurant_id": cart["restaurant_id"],

        "items": item_list,

        "total": total

    }





def add_to_cart(cart_id, dish_id, quantity=1):

    if quantity < 1 or quantity > 50:

        raise ValueError("Quantity must be between 1 and 50")



    conn = db()



    cart = conn.execute("""

        SELECT * FROM carts

        WHERE id = ? AND status = 'active'

    """, (cart_id,)).fetchone()



    dish = conn.execute(

        "SELECT * FROM dishes WHERE id = ?",

        (dish_id,)

    ).fetchone()



    if not cart:

        conn.close()

        raise ValueError("Active cart not found")



    if not dish:

        conn.close()

        raise ValueError("Dish not found")



    if dish["restaurant_id"] != cart["restaurant_id"]:

        conn.close()

        raise ValueError(

            "You can only order from one restaurant per cart."

        )



    existing = conn.execute("""

        SELECT quantity FROM cart_items

        WHERE cart_id = ? AND dish_id = ?

    """, (cart_id, dish_id)).fetchone()



    if existing:

        conn.execute("""

            UPDATE cart_items

            SET quantity = ?

            WHERE cart_id = ? AND dish_id = ?

        """, (

            existing["quantity"] + quantity,

            cart_id,

            dish_id

        ))

    else:

        conn.execute("""

            INSERT INTO cart_items(cart_id, dish_id, quantity)

            VALUES (?, ?, ?)

        """, (cart_id, dish_id, quantity))



    conn.commit()

    conn.close()



    return get_cart(cart_id)





def set_quantity(cart_id, dish_id, quantity):

    conn = db()

    cart = conn.execute(

        "SELECT id FROM carts WHERE id = ? AND status = 'active'",

        (cart_id,)).fetchone()

    if not cart:

        conn.close()

        raise ValueError("Active cart not found")



    if quantity == 0:

        conn.execute(

            "DELETE FROM cart_items WHERE cart_id = ? AND dish_id = ?",

            (cart_id, dish_id))

    else:

        conn.execute(

            "UPDATE cart_items SET quantity = ? "

            "WHERE cart_id = ? AND dish_id = ?",

            (quantity, cart_id, dish_id))

    conn.commit()

    conn.close()

    return get_cart(cart_id)





def place_order(cart_id, user_id, payment_method, payment_status,

                customer_phone="", delivery_address="", delivery_location=""):

    """Create an order without pretending an online payment was processed."""

    upi = {"PhonePe", "Google Pay", "Paytm"}

    allowed_methods = upi | {"Cash on delivery"}

    if payment_method not in allowed_methods:

        raise ValueError("Choose a payment method.")

    if payment_status != ("test_paid" if payment_method in upi else "pay_on_delivery"):

        raise ValueError("Invalid payment state.")



    cart = get_cart(cart_id)

    if cart["user_id"] != user_id:

        raise ValueError("This cart belongs to another user.")

    if not cart["items"]:

        raise ValueError("Your cart is empty.")

    if not customer_phone or not re.fullmatch(r"[6-9]\d{9}", customer_phone):

        raise ValueError("Enter a valid 10-digit mobile number.")

    if not delivery_address.strip():

        raise ValueError("Enter your delivery address.")



    order_id = "TWG-" + uuid.uuid4().hex[:10].upper()

    created_at = datetime.now(timezone.utc).isoformat()

    initial_status = "confirmed"



    conn = db()

    try:

        conn.execute("BEGIN IMMEDIATE")

        if not conn.execute(

                "UPDATE carts SET status = 'ordered' WHERE id = ? AND status = 'active'",

                (cart_id,)).rowcount:

            raise ValueError("This cart was already ordered.")

        conn.execute("""

            INSERT INTO orders (

                id, user_id, restaurant_id, items_json, total, status, created_at,

                payment_method, payment_status, customer_phone, delivery_address,

                delivery_location

            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

        """, (

            order_id, user_id, cart["restaurant_id"], json.dumps(cart["items"]),

            cart["total"], initial_status, created_at, payment_method,

            payment_status, customer_phone, delivery_address.strip(),

            delivery_location or ""

        ))

        conn.execute(

            "INSERT INTO order_status_history(order_id, status, note, created_at) VALUES (?, ?, ?, ?)",

            (order_id, initial_status, "Demo: confirmed automatically. No restaurant was notified.", created_at)

        )

        conn.execute("UPDATE carts SET status = 'ordered' WHERE id = ?", (cart_id,))

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()

    return get_order_status(order_id)





def get_order_status(order_id):

    """Return the persisted status. Never advance an order based on elapsed time."""

    conn = db()

    row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()

    if not row:

        conn.close()

        raise ValueError("Order not found")

    order = dict(row)

    history = conn.execute(

        "SELECT status, note, created_at FROM order_status_history WHERE order_id = ? ORDER BY id",

        (order_id,)

    ).fetchall()

    conn.close()

    order["items"] = json.loads(order.pop("items_json"))

    # Anyone with an order ID can read this: never include contact details

    for private in ("user_id", "customer_phone", "delivery_address", "delivery_location"):

        order.pop(private, None)

    order["status_history"] = [dict(item) for item in history]

    return order





ORDER_TRANSITIONS = {

    "pending_restaurant_acceptance": {"confirmed", "rejected", "cancelled"},

    "confirmed": {"preparing", "cancelled"},

    "preparing": {"ready_for_pickup", "cancelled"},

    "ready_for_pickup": {"delivery_partner_assigned"},

    "delivery_partner_assigned": {"picked_up"},

    "picked_up": {"out_for_delivery"},

    "out_for_delivery": {"delivered"},

}





def update_order_status(order_id, new_status, note=""):

    allowed_statuses = {status for values in ORDER_TRANSITIONS.values() for status in values}

    if new_status not in allowed_statuses:

        raise ValueError("Unsupported order status.")

    conn = db()

    try:

        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()

        if not row:

            raise ValueError("Order not found")

        current = row["status"]

        if new_status not in ORDER_TRANSITIONS.get(current, set()):

            raise ValueError(f"Invalid status transition: {current} → {new_status}")

        now = datetime.now(timezone.utc).isoformat()

        conn.execute("UPDATE orders SET status = ? WHERE id = ?", (new_status, order_id))

        conn.execute(

            "INSERT INTO order_status_history(order_id, status, note, created_at) VALUES (?, ?, ?, ?)",

            (order_id, new_status, note.strip(), now)

        )

        conn.commit()

    except Exception:

        conn.rollback()

        raise

    finally:

        conn.close()

    return get_order_status(order_id)





def list_recent_orders(limit=100):

    conn = db()

    rows = conn.execute(

        """SELECT id, user_id, restaurant_id, total, status, created_at,

                  payment_method, payment_status, customer_phone, delivery_address

           FROM orders ORDER BY created_at DESC LIMIT ?""",

        (max(1, min(int(limit), 200)),)

    ).fetchall()

    conn.close()

    return [dict(row) for row in rows]





# --------------------------------------------------

# MCP SERVER

# --------------------------------------------------



mcp = FastMCP(

    "Twiggy Genie",

    stateless_http=True,

    streamable_http_path="/",

    # Public host on Render; access is protected by the bearer token.

    transport_security=TransportSecuritySettings(

        enable_dns_rebinding_protection=False),

)





@mcp.tool(name="search_restaurants")

def search_restaurants_tool(query: str = "", area: str = ""):

    """Find restaurants by name or city."""

    return search_restaurants(query, area)





@mcp.tool()

def get_restaurant_menu(restaurant_id: str):

    """Get all menu dishes for a restaurant."""

    return get_menu(restaurant_id)





@mcp.tool()

def search_menu(

    query: str = "",

    restaurant_id: str = "",

    veg_type: str = "",

    max_price: float = None,

    max_spice: int = None,

    jain_friendly: bool = None,

    exclude_allergens: list[str] = None

):

    """Search menu items by name, food type, price and spice."""

    return search_dishes(

        query=query,

        restaurant_id=restaurant_id,

        veg_type=veg_type,

        max_price=max_price,

        max_spice=max_spice,

        jain_friendly=jain_friendly,

        exclude_allergens=exclude_allergens

    )





@mcp.tool()

def create_shopping_cart(user_id: str, restaurant_id: str):

    """Create a shopping cart."""

    return create_cart(user_id, restaurant_id)





@mcp.tool()

def add_item_to_cart(

    cart_id: str,

    dish_id: str,

    quantity: int = 1

):

    """Add a dish to a shopping cart."""

    return add_to_cart(cart_id, dish_id, quantity)





@mcp.tool()

def view_cart(cart_id: str):

    """View cart contents and total."""

    return get_cart(cart_id)





@mcp.tool()

def checkout_cart(cart_id: str, user_id: str, confirmed: bool = False):

    """Prepare checkout; final order creation must use the website checkout form."""

    if not confirmed:

        return {"needs_confirmation": True, "cart": get_cart(cart_id)}

    cart = get_cart(cart_id)

    if cart["user_id"] != user_id:

        raise ValueError("This cart belongs to another user.")

    return {

        "needs_website_checkout": True,

        "message": "Please complete checkout on the Twiggy Genie website with a valid phone number, delivery address, and supported payment option. No order or payment has been created by the assistant."

    }





@mcp.tool()

def track_order(order_id: str):

    """Check the latest simulated order status."""

    return get_order_status(order_id)





mcp_app = mcp.streamable_http_app()





# --------------------------------------------------

# WEB APPLICATION

# --------------------------------------------------



@asynccontextmanager

async def lifespan(app):

    init_db()

    async with mcp.session_manager.run():

        yield





app = FastAPI(

    title="Twiggy Genie",

    description="Food ordering API and MCP server",

    lifespan=lifespan

)





# Protect the MCP endpoint with a bearer token.

@app.middleware("http")

async def mcp_authentication(request: Request, call_next):

    if request.url.path.startswith("/mcp"):

        authorization = request.headers.get("Authorization", "")



        if authorization != f"Bearer {API_TOKEN}":

            return JSONResponse(

                {"detail": "Unauthorized"},

                status_code=401

            )



    return await call_next(request)





app.mount("/mcp", mcp_app)





# --------------------------------------------------

# SINGLE-FILE HTML WEBSITE

# --------------------------------------------------



HTML_PAGE = r"""

<!DOCTYPE html>

<html lang="en">

<head>

<meta charset="UTF-8">

<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">

<title>Twiggy Genie</title>

<meta name="theme-color" content="#ff5a1f">

<link href="https://fonts.googleapis.com/css2?family=Poppins:wght@400;600;800&display=swap" rel="stylesheet">

<link rel="icon" href="data:,">

<style>

*{box-sizing:border-box}

body{margin:0;background:#f7f7fa;color:#20202a;font-family:Arial,sans-serif}

header{background:#17172a;color:white;padding:20px 5%;display:flex;justify-content:space-between;align-items:center}

header h1{margin:0;color:#ff8c42}

main{max-width:1250px;margin:25px auto;padding:0 18px;display:grid;grid-template-columns:1.5fr 1fr;gap:20px}

.panel{background:white;border-radius:14px;padding:20px;box-shadow:0 3px 15px #0000000b;margin-bottom:18px}

h2{margin-top:0;font-size:20px}

input,select{padding:11px;border:1px solid #ddd;border-radius:8px;font-size:14px}

button{border:0;background:#ff7b35;color:white;padding:10px 14px;border-radius:8px;cursor:pointer;font-weight:bold}

button:hover{background:#e96120}

.search{display:flex;gap:8px;margin-bottom:15px}

.search input{flex:1;min-width:0}

.card{border:1px solid #eee;border-radius:10px;padding:13px;margin:10px 0}

.card h3{margin:0 0 7px}

.muted{color:#777;font-size:13px}

.price{font-weight:bold;color:#d65b22}

.row{display:flex;justify-content:space-between;gap:10px;align-items:center}

#chatLog{height:260px;overflow:auto;background:#fafafa;border:1px solid #eee;border-radius:10px;padding:12px;margin-bottom:10px}

.message{margin:9px 0;padding:10px;border-radius:9px;background:#eee;white-space:pre-wrap}

.user{background:#fff0e7;text-align:right}

.tool{font-size:12px;color:#555;border-left:3px solid #ff8c42;padding:6px 9px;margin:7px 0}

main>section{min-width:0}

.card{overflow-wrap:anywhere}

.chips{display:flex;gap:8px;overflow-x:auto;margin-bottom:12px;padding-bottom:4px}

.chips button{background:#fff0e7;color:#b84a12;white-space:nowrap;border-radius:20px}

@media(max-width:800px){

header{padding:14px;flex-direction:column;gap:4px;text-align:center}

header h1{font-size:24px}

main{grid-template-columns:minmax(0,1fr);padding:0 10px;margin:12px auto 80px}

.panel{padding:14px;scroll-margin-top:8px}

input,select{font-size:16px;min-height:44px;min-width:0}

select{flex:1}

button{min-height:44px}

.card>button{width:100%}

.card h3{font-size:16px}

}

header{position:sticky;top:0;z-index:5}

.panel{border:1px solid #eee}

.card{box-shadow:0 2px 8px #0000000d}

.card h3{line-height:1.3}

#nav{display:none}

#toast{position:fixed;left:50%;transform:translateX(-50%);bottom:90px;background:#17172a;color:#fff;padding:12px 18px;border-radius:24px;opacity:0;pointer-events:none;transition:opacity .2s;z-index:20;white-space:nowrap}

#toast.on{opacity:1}

@media(min-width:801px){

main>section:nth-child(2){position:sticky;top:90px;align-self:start;max-height:calc(100vh - 110px);overflow:auto}

}

@media(max-width:800px){

header{padding:10px}

header span{display:none}

header h1{font-size:20px}

.panel{scroll-margin-top:60px}

.chips{flex-wrap:wrap;overflow:visible}

main{margin-bottom:90px}

#nav{display:flex;position:fixed;left:0;right:0;bottom:0;background:#fff;border-top:1px solid #ddd;padding:6px 6px calc(6px + env(safe-area-inset-bottom));gap:4px;z-index:10}

#nav button{flex:1;background:none;color:#20202a;font-size:12px;padding:6px 2px}

#nav #cartBar{background:#ff7b35;color:#fff}

}

body{font-family:Poppins,Arial,sans-serif;background:#fff8f2}

input,select,button{font-family:inherit}

header{background:#fffffff0;color:#20202a;box-shadow:0 2px 14px #0000000f}

header h1{color:#ff5a1f;font-weight:800}

.hero{max-width:1214px;margin:18px auto 0;padding:44px 30px;border-radius:26px;color:#fff;background:linear-gradient(120deg,#ff4d2d,#ff8c1a 60%,#ffb62e);position:relative;overflow:hidden}

.hero h2{font-size:clamp(28px,5vw,48px);line-height:1.15;margin:0 0 10px;font-weight:800;max-width:640px}

.hero p{margin:0 0 20px}

.hero button{background:#fff;color:#e8440f;border-radius:30px;padding:12px 22px;margin:0 8px 8px 0}

.hero button:hover{background:#fff0e7}

.hero .food{position:absolute;right:5%;top:50%;translate:0 -50%;font-size:120px;animation:float 3s ease-in-out infinite}

@keyframes float{50%{transform:translateY(-14px)}}

.panel{border-radius:22px;border:0;box-shadow:0 8px 28px #ff7b3518}

input,select{border-radius:12px;background:#fff}

input:focus{outline:2px solid #ff7b35;border-color:transparent}

button{border-radius:12px;background:linear-gradient(120deg,#ff5a1f,#ff8c1a);transition:transform .15s,box-shadow .15s}

button:hover{transform:translateY(-2px);box-shadow:0 6px 14px #ff5a1f40;background:#f2601c}

.chips button{background:#fff0e7;border:1px solid #ffd9c2}

.card{border-radius:18px;border-color:#ffe6d6;transition:transform .2s,box-shadow .2s}

.card:hover{transform:translateY(-3px);box-shadow:0 10px 24px #ff7b3526}

.card h3{display:flex;align-items:center;gap:10px}

.thumb{display:grid;place-items:center;flex:none;width:48px;height:48px;border-radius:14px;background:linear-gradient(135deg,#ffe3cf,#fff3c9);font-size:26px}

@media(max-width:800px){

header h1{margin:0}

.hero{margin:10px 10px 0;padding:26px 20px}

.hero .food{display:none}

#nav button:hover{transform:none;box-shadow:none}

#nav button:not(#cartBar){background:none}

}

@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}

#pay{position:fixed;inset:0;background:#0008;display:none;align-items:flex-end;justify-content:center;z-index:30}

#pay.on{display:flex}

#pay>div{background:#fff;width:100%;max-width:420px;padding:20px;border-radius:22px 22px 0 0;display:grid;gap:10px}

@media(min-width:801px){#pay{align-items:center}#pay>div{border-radius:22px}}

.steps{display:grid;gap:6px;margin-top:8px}

.steps div{padding:9px 12px;border-radius:10px;background:#f1f1f4;color:#777}

.steps div.done{background:#e5f7e9;color:#176b30;font-weight:600}

.qty{display:flex;align-items:center;gap:12px}

.qty button{width:44px;height:44px;padding:0;font-size:22px}

.card>.row .remove{background:#fdecea;color:#b3261e}

#pay>div{max-height:92vh;overflow:auto}

#pay input{width:100%}

.dishPhoto{height:160px;border-radius:14px;margin-bottom:10px;display:grid;place-items:center;font-size:60px;overflow:hidden;background:linear-gradient(135deg,#ffe3cf,#fff3c9)}

.dishPhoto img,.thumb img{width:100%;height:100%;object-fit:cover}

.thumb{overflow:hidden;width:64px;height:64px}

#chatLog{height:420px;position:relative}

#gate{position:fixed;inset:0;z-index:40;overflow:auto;padding:16px;display:flex;background:linear-gradient(135deg,#ff4d2d,#ffb62e)}

#gate[hidden]{display:none}

#gate form{margin:auto;width:100%;max-width:400px;background:#fff;padding:24px;border-radius:24px;display:grid;gap:12px}

#gate h2{margin:0}

#gate input{font-size:16px;min-width:0}

.step{display:grid;gap:10px}

.step[hidden]{display:none}

.top{max-width:1214px;margin:14px auto 0;padding:0 18px}

.top .loc{background:none;color:#20202a;padding:6px 0;max-width:100%;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}

.top .loc:hover{background:none;box-shadow:none}

#topSearch{width:100%;font-size:16px;padding:15px 18px;box-shadow:0 4px 16px #0000000f}

.top h2{margin:20px 0 10px}

#cats{display:flex;gap:16px;overflow-x:auto;padding-bottom:8px}

#cats button{background:none;color:#444;padding:0;flex:none;box-shadow:none;font-weight:600}

#cats span{display:grid;place-items:center;width:84px;height:84px;margin-bottom:6px;border-radius:50%;overflow:hidden;font-size:42px;background:#ffe9d6}

#cats img,.cover img{width:100%;height:100%;object-fit:cover}

#restaurants{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:16px}

#restaurants>button{grid-column:1/-1}

.rest{margin:0;padding:0;overflow:hidden;cursor:pointer}

.cover{height:150px;display:grid;place-items:center;font-size:64px;background:linear-gradient(135deg,#ffe3cf,#fff3c9)}

.info{padding:12px;display:grid;gap:4px}

.info h3{margin:0}

.rate{background:#1c8c4a;color:#fff;border-radius:7px;padding:2px 7px;font-size:13px}

.closed .cover{filter:grayscale(1)}

.chips button.active{background:#ff5a1f;color:#fff}

#gate fieldset{border:0;padding:0;margin:0;min-width:0}

.gallery{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}

.gallery span{height:80px;border-radius:14px;overflow:hidden;display:grid;place-items:center;font-size:34px;background:#ffe9d6}

.banner{height:220px;border-radius:22px;overflow:hidden;display:grid;place-items:center;font-size:80px;background:#ffe9d6;margin-bottom:10px}

.gallery img,.banner img{width:100%;height:100%;object-fit:cover}

@media(max-width:800px){.banner{height:150px}}

#gate{background:radial-gradient(circle at 20% 10%,#ffb62e,#ff4d2d 55%,#7a1f3d)}

.gatebox{margin:auto;width:100%;max-width:940px;display:grid;grid-template-columns:1.1fr 1fr;background:#fff;border-radius:30px;overflow:hidden;box-shadow:0 30px 80px #0005;animation:rise .6s ease-out}

@keyframes rise{from{opacity:0;transform:translateY(30px)}}

.art{position:relative;display:grid;grid-template-columns:1fr 1fr;grid-auto-rows:1fr;gap:4px;background:#2b1420;min-height:240px}

.art span{display:grid;place-items:center;overflow:hidden;font-size:60px;min-height:0;background:#ffe3cf;position:relative}

.art i{font-style:normal}

.art img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}

.slogan{position:absolute;left:0;right:0;bottom:0;padding:40px 22px 18px;color:#fff;background:linear-gradient(transparent,#000c);display:grid}

.slogan b{font-size:30px;line-height:1.2}

#gate form{margin:0;max-width:none;padding:28px;border-radius:0;gap:10px}

#gate label{display:grid;gap:4px;font-size:13px;font-weight:600}

#gate .ghost{background:#fff0e7;color:#c2440c}

#gate .go{padding:15px;font-size:16px}

#gate .link{background:none;color:#777;box-shadow:none;text-decoration:underline}

.banner{position:relative;height:280px;font-size:80px}

.banner>div:first-child{position:absolute;inset:0;display:grid;place-items:center}

.over{position:absolute;inset:0;display:flex;flex-direction:column;justify-content:center;align-items:flex-start;padding:28px;color:#fff;background:linear-gradient(90deg,#000c,#0000)}

.over h2{font-size:clamp(24px,4vw,42px);margin:0}

.over p{font-size:16px}

.over button{font-size:16px;padding:12px 24px}

@media(max-width:800px){

.gatebox{grid-template-columns:1fr}

.art{min-height:200px;height:200px}

.slogan b{font-size:22px}

#gate form{padding:20px}

.banner{height:200px}

}

body{-webkit-tap-highlight-color:transparent;overflow-x:hidden}

button,.rest{touch-action:manipulation}

/* phones and tablets */

@media(max-width:1024px){

main{grid-template-columns:minmax(0,1fr);margin-bottom:100px}

main>section:nth-child(2){position:static;max-height:none;overflow:visible}

#nav{display:flex;position:fixed;left:0;right:0;bottom:0;justify-content:center;background:#fff;border-top:1px solid #eee;box-shadow:0 -4px 16px #0000000d;padding:6px 6px calc(6px + env(safe-area-inset-bottom));gap:4px;z-index:10}

#nav button{flex:1;max-width:140px;min-height:52px;background:none;color:#20202a;font-size:12px;padding:6px 2px;box-shadow:none}

#nav #cartBar{background:#ff5a1f;color:#fff}

#toast{bottom:100px}

.panel{scroll-margin-top:64px}

input,select{font-size:16px;min-height:46px}

button{min-height:44px}

}

/* phones */

@media(max-width:600px){

main{padding:0 8px}

.panel{padding:12px;border-radius:18px}

.top{padding:0 10px}

.chips,#cityChips,#dishChips{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none}

.chips button{flex:none}

#cats span{width:68px;height:68px;font-size:34px}

#restaurants{grid-template-columns:minmax(0,1fr);gap:12px}

.rest{display:grid;grid-template-columns:112px minmax(0,1fr)}

.cover{height:100%;min-height:120px;font-size:44px}

.info{padding:10px}

.dishPhoto{height:170px}

header{flex-direction:row;justify-content:space-between;padding:8px 12px}

header button{min-height:36px;font-size:12px;padding:6px 10px}

.gatebox{border-radius:22px}

.art{height:150px;min-height:150px}

}

</style>

</head>

<body>

<div id="gate"><div class="gatebox">

<div class="art"><span data-photo="Biryani"><i>🍛</i></span><span data-photo="Masala_dosa"><i>🥞</i></span><span data-photo="Barbecue_chicken"><i>🍗</i></span><span data-photo="Gulab_jamun"><i>🍨</i></span>

<div class="slogan"><b>Great food,<br>a tap away.</b><small>120 sample restaurants in 6 cities</small></div></div>

<form onsubmit="login(event)">

<h2>🍊 Twiggy Genie</h2>

<div class="muted">Tell us where to deliver. Demo project: no food is delivered.</div>

<label>Full name<input id="uName" autocomplete="name" required minlength="2" placeholder="Your name"></label>

<label>Mobile number<input id="uPhone" type="tel" inputmode="numeric" autocomplete="tel-national" required pattern="[6-9][0-9]{9}" maxlength="10" placeholder="10-digit number"></label>

<label>Email<input id="uMail" type="email" autocomplete="email" required placeholder="you@example.com"></label>

<label>Delivery address<input id="uAddress" autocomplete="street-address" required minlength="5" placeholder="House no, street, area"></label>

<button type="button" class="ghost" onclick="gateLocation()">📍 Use my current location</button>

<small id="gateLoc">Tap the button to fill your address automatically.</small>

<button class="go">Start ordering →</button>

<button type="button" class="link" onclick="guest()">Continue as guest</button>

</form></div></div>



<header>

<h1>🍊 Twiggy Genie</h1>

<span>Smart Food Ordering Assistant</span>

<button id="who" onclick="logout()">Log out</button>

</header>



<div class="top">

<div class="banner"><div data-photo="Thali">🍛</div>

<div class="over"><h2>Hungry? We've got you.</h2>

<p>Biryani, dosa, paneer and more.</p>

<button onclick="goTo('homePanel')">Order now</button></div></div>

<button class="loc" onclick="findNearby()">📍 <span id="deliverTo">Set my location</span> ▾</button>

<input id="topSearch" type="search" placeholder="Search for biryani, dosa, paneer..." enterkeyhint="search"

onkeydown="if(event.key==='Enter')browse(this.value.trim())">

<h2>What's on your mind?</h2>

<div id="cats"></div>

</div>



<main>

<section>

<div class="panel" id="homePanel">

<h2>Restaurants for you</h2>

<div class="chips">

<button onclick="toggle(this,'top')">⭐ Rating 4.5+</button>

<button onclick="toggle(this,'open')">🟢 Open now</button>

</div>

<div class="search">

<input id="area" placeholder="Type or tap a city" enterkeyhint="search"

onkeydown="if(event.key==='Enter')loadRestaurants()">

<button onclick="loadRestaurants()">Search</button>

</div>

<div class="chips" id="cityChips"></div>

<div class="search">

<button onclick="findNearby()">📍 Near me</button>

<select id="radius" onchange="if(here)loadRestaurants()">

<option value="3">Within 3 km</option>

<option value="5" selected>Within 5 km</option>

<option value="10">Within 10 km</option>

<option value="15">Within 15 km</option>

<option value="20">Within 20 km</option>

</select>

</div>

<div id="restaurants">Loading...</div>

</div>



<div class="panel" id="menuPanel">

<h2>Restaurant menu</h2>

<div class="search">

<input id="dishSearch" placeholder="Search dishes" enterkeyhint="search"

onkeydown="if(event.key==='Enter')searchDishes()">

<button onclick="searchDishes()">Search</button>

</div>

<div class="search">

<select id="foodType">

<option value="">All types</option>

<option value="veg">Vegetarian</option>

<option value="nonveg">Non-vegetarian</option>

<option value="egg">Egg</option>

</select>

<select id="maxSpice">

<option value="">Any spice</option>

<option value="0">0</option>

<option value="1">1</option>

<option value="2">2</option>

<option value="3">3</option>

<option value="4">4</option>

<option value="5">5</option>

</select>

</div>

<div class="chips" id="dishChips"></div>

<div id="menu">Choose a restaurant.</div>

</div>

</section>



<section>

<div class="panel" id="cartPanel">

<h2>🛒 Your cart</h2>

<div id="cartItems">Your cart is empty.</div>

<div class="row">

<strong>Total: ₹<span id="total">0</span></strong>

<button onclick="checkout()">Place order</button>

</div>

<p id="cartMessage" class="muted"></p>

</div>



<div class="panel" id="chatPanel">

<h2>🤖 Genie Assistant</h2>

<div id="chatLog">

<div class="message">Hello! Find restaurants, explore dishes, or track your order.</div>

</div>

<div class="search">

<input id="chatInput" placeholder="What would you like to eat?"

onkeydown="if(event.key==='Enter')sendChat()">

<button onclick="sendChat()">Send</button>

</div>

</div>



<div class="panel" id="trackPanel">

<h2>Track your order</h2>

<div class="search">

<input id="orderId" placeholder="Enter order ID">

<button onclick="trackOrder()">Track</button>

</div>

<div class="chips" id="orderChips"></div>

<div id="orderResult" class="muted"></div>

</div>

</section>

</main>

<p class="muted" style="text-align:center">Food photos are representative, from Wikipedia / Wikimedia Commons.</p>

<nav id="nav">

<button onclick="goTo('homePanel')">🏠<br>Home</button>

<button onclick="goTo('menuPanel')">🍽️<br>Menu</button>

<button id="cartBar" onclick="goTo('cartPanel')">🛒<br>Cart</button>

<button onclick="goTo('chatPanel')">🤖<br>Chat</button>

<button onclick="goTo('trackPanel')">📦<br>Track</button>

</nav>

<div id="toast" role="status"></div>

<div id="pay"><div>

<h2 style="margin:0">Checkout · ₹<span id="payAmount"></span></h2>

<div class="muted">Test mode: no money is charged and no food is delivered.</div>

<div id="step1" class="step">

<strong>Step 1 of 3: Delivery address</strong>

<input id="phone" type="tel" inputmode="numeric" maxlength="10" placeholder="10-digit mobile number">

<input id="address" autocomplete="street-address" placeholder="House no, street, area">

<button onclick="useLocation()">📍 Use my current location</button>

<small id="locText"></small>

<button onclick="toPayment()">Deliver here</button>

</div>

<div id="step2" class="step" hidden>

<strong>Step 2 of 3: Payment method</strong>

<button onclick="choose('PhonePe')">PhonePe (test)</button>

<button onclick="choose('Google Pay')">Google Pay (test)</button>

<button onclick="choose('Paytm')">Paytm (test)</button>

<button onclick="pay('Cash on delivery')">Cash on delivery</button>

<button onclick="step(1)" style="background:#777">Back</button>

</div>

<div id="step3" class="step" hidden>

<strong>Step 3 of 3: <span id="payName"></span> test payment</strong>

<button id="approve" onclick="pay(chosen)">Approve test payment</button>

<button onclick="declinePay()" style="background:#b3261e">Decline</button>

</div>

<div id="step4" class="step" hidden>

<div style="font-size:60px;text-align:center">✅</div>

<h2 style="margin:0;text-align:center">Order confirmed</h2>

<div id="doneText" style="text-align:center"></div>

<button onclick="closePay();goTo('trackPanel')">Track order</button>

</div>

<button id="cancelPay" onclick="closePay()" style="background:#777">Cancel</button>

</div></div>



<script>

let selectedRestaurant = "";

const filters = {};

let cartId = "";

let cartRestaurant = "";

let here = null;

let nearbyIds = null;

let names = {};

const userId = "demo-user";



async function api(url, options={}) {

    const response = await fetch(url, {

        headers: {"Content-Type":"application/json"},

        ...options

    });

    const data = await response.json();

    if (!response.ok) throw new Error(data.detail || "Request failed");

    return data;

}



function safe(value) {

    return String(value ?? "").replace(/[&<>"']/g, c => ({

        "&":"&amp;", "<":"&lt;", ">":"&gt;",

        '"':"&quot;", "'":"&#39;"

    }[c]));

}



async function loadRestaurants() {

    try {

        const area = document.getElementById("area").value;

        let url = "/api/restaurants?area=" + encodeURIComponent(area);

        if(here) url += `&lat=${here.lat}&lng=${here.lng}&radius=` +

            document.getElementById("radius").value;

        let list = await api(url);

        if(filters.top) list = list.filter(r => r.rating >= 4.5);

        if(filters.open) list = list.filter(r => r.is_open);

        nearbyIds = here ? new Set(list.map(r => r.id)) : null;

        list.forEach(r => names[r.id] = r.name);



        const box = document.getElementById("restaurants");

        box.innerHTML = "";



        let shown = 0;

        const more = document.createElement("button");

        more.textContent = "Show more";

        const addCards = () => {

        more.remove();

        list.slice(shown, shown += 6).forEach(r => {

            const el = document.createElement("div");

            el.className = "card rest" + (r.is_open ? "" : " closed");

            el.innerHTML = `

                <div class="cover" data-photo="${photo(r.address)}">${icon(r.address)}</div>

                <div class="info">

                    <h3>${safe(r.name)}</h3>

                    <div><span class="rate">★ ${r.rating}</span>

                    ${r.distance_km !== undefined ? ` · ${r.distance_km} km` : ""}

                    ${r.is_open ? "" : " · <b>Closed</b>"}</div>

                    <div class="muted">${safe(r.address)}<br>${safe(r.opening_hours)}</div>

                </div>`;

            el.tabIndex = 0;

            el.onclick = () => loadMenu(r.id);

            el.onkeydown = e => { if(e.key === "Enter") loadMenu(r.id); };

            box.appendChild(el);

        });

        if(shown < list.length) box.appendChild(more);

        };

        more.onclick = addCards;

        addCards();

        if(!list.length) box.textContent = here ? "No restaurants in this distance. Choose a bigger one or tap a city." : "No restaurants found. Tap a city above.";

    } catch(e) {

        alert(e.message);

    }

}



async function loadMenu(id) {

    try {

        selectedRestaurant = id;

        const dishes = await api(`/api/restaurants/${id}/menu`);

        showDishes(dishes);

        goTo("menuPanel");

    } catch(e) {

        alert(e.message);

    }

}



async function searchDishes() {

    try {

        const q = document.getElementById("dishSearch").value;

        const veg = document.getElementById("foodType").value;

        const spice = document.getElementById("maxSpice").value;



        let url = `/api/dishes?query=${encodeURIComponent(q)}`;

        if(selectedRestaurant) url += `&restaurant_id=${selectedRestaurant}`;

        if(veg) url += `&veg_type=${encodeURIComponent(veg)}`;

        if(spice !== "") url += `&max_spice=${spice}`;



        let dishes = await api(url);

        if(!selectedRestaurant && nearbyIds)

            dishes = dishes.filter(d => nearbyIds.has(d.restaurant_id));

        showDishes(dishes);

    } catch(e) {

        alert(e.message);

    }

}



function showDishes(dishes, box = document.getElementById("menu")) {

    box.innerHTML = "";



    if(!dishes.length) {

        box.textContent = "No dishes found.";

        return;

    }



    let shown = 0;

    const more = document.createElement("button");

    more.textContent = "Show more";

    const addCards = () => {

    more.remove();

    dishes.slice(shown, shown += 3).forEach(d => {

        const el = document.createElement("div");

        el.className = "card";

        el.innerHTML = `

            <div class="dishPhoto" data-photo="${photo(d.name)}">${icon(d.name)}</div>

            <div class="row">

                <h3>${safe(d.name)}</h3>

                <span class="price">₹${d.price}</span>

            </div>

            <div class="muted">

                ${names[d.restaurant_id] ? safe(names[d.restaurant_id]) + "<br>" : ""}

                ${safe(d.veg_type)} · Spice ${d.spice_level}/5 ·

                ⭐ ${d.rating} · ${d.prep_minutes} min

            </div>

            <div class="muted">

                Jain friendly: ${d.jain_friendly ? "Yes" : "No"} ·

                Allergens: ${safe(d.allergens || "Not specified")}

            </div>

            <button style="margin-top:10px">Add to cart</button>

        `;

        el.querySelector("button").onclick = () => addDish(d);

        box.appendChild(el);

    });

    if(shown < dishes.length) box.appendChild(more);

    };

    more.onclick = addCards;

    addCards();

}



async function addDish(dish) {

    try {

        if(cartId && dish.restaurant_id !== cartRestaurant) {

            if(!confirm("Your cart has food from another restaurant. Clear it and add this dish?")) return;

            cartId = "";

        }

        selectedRestaurant = dish.restaurant_id;



        if(!cartId) {

            const cart = await api("/api/carts", {

                method:"POST",

                body:JSON.stringify({

                    user_id:userId,

                    restaurant_id:selectedRestaurant

                })

            });

            cartId = cart.cart_id;

            cartRestaurant = selectedRestaurant;

        }



        const cart = await withCart(() => postItem(dish.id, 1));



        showCart(cart);

        toast("✅ Added to cart");

    } catch(e) {

        alert(e.message);

    }

}



function showCart(cart) {

    cartData = cart;

    remember("cart", cart);

    const box = document.getElementById("cartItems");

    box.innerHTML = "";



    if(!cart.items.length) box.textContent = "Your cart is empty.";



    cart.items.forEach(item => {

        const el = document.createElement("div");

        el.className = "card";

        el.innerHTML = `

            <strong>${safe(item.name)}</strong>

            <div class="row" style="margin-top:8px">

                <div class="qty">

                    <button aria-label="Decrease">−</button>

                    <strong>${item.quantity}</strong>

                    <button aria-label="Increase">+</button>

                </div>

                <span class="price">₹${item.subtotal}</span>

                <button class="remove">🗑 Remove</button>

            </div>`;

        const [minus, plus, remove] = el.querySelectorAll("button");

        minus.onclick = () => changeQty(item.id, item.quantity - 1);

        plus.onclick = () => changeQty(item.id, item.quantity + 1);

        remove.onclick = () => changeQty(item.id, 0);

        box.appendChild(el);

    });



    document.getElementById("total").textContent = cart.total;

    const bar = document.getElementById("cartBar");

    bar.textContent = cart.items.length ? `🛒 ₹${cart.total}` : "🛒 Cart";

}



let cartData = null;

let paying = false;

let spot = "";



function useLocation() {

    const text = document.getElementById("locText");

    if(!navigator.geolocation) return text.textContent = "Location not supported. Type your address.";

    text.textContent = "Finding your location...";

    navigator.geolocation.getCurrentPosition(pos => {

        spot = `${pos.coords.latitude.toFixed(5)},${pos.coords.longitude.toFixed(5)}`;

        fillAddress(pos.coords.latitude, pos.coords.longitude, "address", "locText");

    }, () => text.textContent = "Location not allowed. Type your address.");

}

let trackTimer;



function remember(key, value) {

    try { localStorage.setItem(key, JSON.stringify(value)); } catch(e) {}

}

function recall(key, fallback) {

    try { return JSON.parse(localStorage.getItem(key)) || fallback; }

    catch(e) { return fallback; }

}

function send(url, body) {

    return api(url, {method:"POST", body:JSON.stringify(body)});

}

function postItem(dish_id, quantity) {

    return send(`/api/carts/${cartId}/items`, {dish_id, quantity});

}



// The free server can restart and forget carts: rebuild from the browser copy

async function withCart(action) {

    try { return await action(); }

    catch(e) {

        if(!/cart not found/i.test(e.message)) throw e;

        const cart = await send("/api/carts",

            {user_id:userId, restaurant_id:cartRestaurant});

        cartId = cart.cart_id;

        const same = cartData && cartData.restaurant_id === cartRestaurant;

        for(const item of same ? cartData.items : [])

            await postItem(item.id, item.quantity);

        return await action();

    }

}



let changing = false;

async function changeQty(id, quantity) {

    if(changing || quantity > 50) return;

    changing = true;

    try {

        showCart(await withCart(() => api(`/api/carts/${cartId}/items/${id}`,

            {method:"PUT", body:JSON.stringify({quantity})})));

    } catch(e) {

        alert(e.message);

    } finally {

        changing = false;

    }

}



function checkout() {

    if(!cartId || !cartData.items.length) return alert("Add an item first.");

    document.getElementById("payAmount").textContent = cartData.total;

    step(1);

    document.getElementById("pay").classList.add("on");

}

function closePay() {

    document.getElementById("pay").classList.remove("on");

}



let chosen = "";

function step(n) {

    [1,2,3,4].forEach(i => document.getElementById("step" + i).hidden = i !== n);

    document.getElementById("cancelPay").hidden = n === 4;

}

function toPayment() {

    if(!/^[6-9]\d{9}$/.test(document.getElementById("phone").value.trim()))

        return alert("Enter a valid 10-digit mobile number.");

    if(!document.getElementById("address").value.trim())

        return alert("Enter your delivery address.");

    step(2);

}

function choose(method) {

    chosen = method;

    document.getElementById("payName").textContent = method;

    step(3);

}

function declinePay() {

    alert("Test payment declined. No order was placed.");

    step(2);

}



async function pay(method) {

    if(paying) return;

    const phone = document.getElementById("phone").value.trim();

    const address = document.getElementById("address").value.trim();

    remember("details", {phone, address, spot});

    paying = true;

    const buttons = document.querySelectorAll("#pay button");

    buttons.forEach(b => b.disabled = true);

    try {

        await new Promise(done => setTimeout(done, 1200));

        const order = await withCart(() => send(`/api/carts/${cartId}/checkout`, {

            user_id:userId,

            payment_method:method,

            payment_status:method === "Cash on delivery" ? "pay_on_delivery" : "test_paid",

            customer_phone:phone,

            delivery_address:address,

            delivery_location:spot || ""

        }));

        remember("cart", null);

        saveOrder(order.id);

        cartId = "";

        cartData = null;

        selectedRestaurant = "";

        document.getElementById("cartItems").textContent = "Your cart is empty.";

        document.getElementById("total").textContent = "0";

        document.getElementById("cartBar").textContent = "🛒 Cart";

        const paid = method === "Cash on delivery"

            ? "Pay on delivery" : `${method} test payment approved`;

        document.getElementById("doneText").textContent = `${paid} · Order ${order.id}`;

        document.getElementById("cartMessage").textContent = `✅ Order ${order.id} confirmed (demo).`;

        document.getElementById("orderId").value = order.id;

        step(4);

        trackOrder();

    } catch(e) {

        alert(e.message);

    } finally {

        paying = false;

        buttons.forEach(b => b.disabled = false);

    }

}



async function trackOrder() {

    clearTimeout(trackTimer);

    const id = document.getElementById("orderId").value.trim();

    if(!id) return;

    let order;

    try {

        order = await api("/api/orders/" + encodeURIComponent(id));

    } catch(e) {

        document.getElementById("orderResult").textContent = e.message || "Unable to load order status.";

        return;

    }



    const steps = [

        "confirmed", "preparing",

        "ready_for_pickup", "delivery_partner_assigned", "picked_up",

        "out_for_delivery", "delivered"

    ];

    const labels = [

        "✅ Order confirmed", "👨‍🍳 Preparing",

        "🍱 Ready for pickup", "🛵 Delivery partner assigned", "📦 Picked up",

        "🚴 Out for delivery", "🎉 Delivered"

    ];

    const now = steps.indexOf(order.status);

    const terminal = ["rejected", "cancelled"].includes(order.status);

    const statusText = order.status.replaceAll("_", " ");

    document.getElementById("orderResult").innerHTML =

        `<strong>${safe(order.id)}</strong> · ₹${order.total}` +

        `<br><strong>Status:</strong> ${safe(statusText)}` +

        `<br><strong>Payment:</strong> ${safe(order.payment_status || "unknown")}` +

        `<br><strong>Method:</strong> ${safe(order.payment_method || "unknown")}` +

        `<div class="steps">` + labels.map((l, n) =>

            `<div class="${n <= now ? "done" : ""}">${l}</div>`).join("") +

        `</div>` +

        (terminal ? `<p><strong>Order ${safe(statusText)}.</strong></p>` : "") +

        `<p class="muted">This assessment demo does not connect to a real restaurant or delivery partner. Later steps change only when an admin updates them.</p>`;



    // Poll only to read manual updates; polling never changes the order status.

    if(!terminal && order.status !== "delivered") trackTimer = setTimeout(trackOrder, 10000);

}



function addMessage(text, type="message") {

    const log = document.getElementById("chatLog");

    const el = document.createElement("div");

    el.className = "message " + type;

    el.textContent = text;

    log.appendChild(el);

    log.scrollTop = log.scrollHeight;

}



async function sendChat() {

    const input = document.getElementById("chatInput");

    const message = input.value.trim();

    if(!message) return;



    addMessage(message, "user");

    input.value = "";



    try {

        const response = await fetch("/api/chat", {

            method:"POST",

            headers:{"Content-Type":"application/json"},

            body:JSON.stringify({message,user_id:userId})

        });



        if(!response.ok) throw new Error("Chat request failed");



        const reader = response.body.getReader();

        const decoder = new TextDecoder();

        let buffer = "";



        while(true) {

            const {value, done} = await reader.read();

            if(done) break;



            buffer += decoder.decode(value, {stream:true});

            const parts = buffer.split("\n\n");

            buffer = parts.pop();



            for(const part of parts) {

                if(!part.startsWith("data: ")) continue;

                const event = JSON.parse(part.slice(6));



                if(event.type === "tool") {

                    addMessage(

                        `Tool: ${event.name} — ${event.status}`,

                        "tool"

                    );

                }



                if(event.type === "text") addMessage(event.content);

                if(event.type === "dishes" && event.items.length) {

                    const log = document.getElementById("chatLog");

                    const picks = document.createElement("div");

                    log.appendChild(picks);

                    showDishes(event.items, picks);

                    log.scrollTop = picks.offsetTop - log.offsetTop;

                }

            }

        }

    } catch(e) {

        addMessage("Sorry, something went wrong: " + e.message);

    }

}



function findNearby() {

    if(!navigator.geolocation) return alert("Location is not supported.");

    navigator.geolocation.getCurrentPosition(pos => {

        here = {lat:pos.coords.latitude, lng:pos.coords.longitude};

        document.getElementById("area").value = "";

        selectedRestaurant = cartId ? selectedRestaurant : "";

        document.getElementById("deliverTo").textContent = "Near your location";

        loadRestaurants();

    }, () => alert("Please allow location access, or tap a city."));

}



// Show up to 3 dish suggestions while typing

let timer;

document.getElementById("dishSearch").addEventListener("input", e => {

    clearTimeout(timer);

    const q = e.target.value.trim();

    if(q.length < 2) return;

    timer = setTimeout(async () => {

        const found = await api("/api/dishes?query=" + encodeURIComponent(q));

        const top = [...new Set(found.map(d => d.name.split(" (")[0]))];

        chips("dishChips", top.slice(0, 3), name => {

            e.target.value = name;

            searchDishes();

        });

    }, 300);

});



function toast(text) {

    const t = document.getElementById("toast");

    t.textContent = text;

    t.classList.add("on");

    setTimeout(() => t.classList.remove("on"), 1500);

}



function icon(text) {

    const icons = [["biryani","🍛"],["dosa","🥞"],["pizza","🍕"],["burger","🍔"],

        ["noodle","🍜"],["chinese","🥡"],["rice","🍚"],["chicken","🍗"],["mutton","🍖"],

        ["fish","🐟"],["prawn","🦐"],["seafood","🦐"],["dessert","🍨"],["jamun","🍮"],

        ["paneer","🧀"],["idli","🍘"],["roll","🌯"],["chaat","🥗"],["south","🥘"],["north","🫓"]];

    const found = icons.find(([word]) => text.toLowerCase().includes(word));

    return found ? found[1] : "🍽️";

}



// Representative photos from Wikipedia; the icon stays if none loads

function photo(text) {

    const pages = [["biryani","Biryani"],["masala dosa","Masala_dosa"],["dosa","Dosa"],["idli","Idli"],["medu vada","Medu_vada"],["vada pav","Vada_pav"],["fish","Fried_fish"],["butter chicken","Butter_chicken"],["chettinad","Chicken_Chettinad"],["kathi roll","Kati_roll"],["kung pao","Kung_Pao_chicken"],["grilled chicken","Barbecue_chicken"],["paneer butter","Paneer_makhani"],["chilli paneer","Chilli_paneer"],["paneer","Paneer_tikka"],["aloo paratha","Paratha"],["bhel","Bhelpuri"],["brownie","Chocolate_brownie"],["bhature","Chole_bhature"],["crab","Crab_meat"],["dabeli","Dabeli"],["dal makhani","Dal_makhani"],["fried rice","Fried_rice"],["custard","Custard"],["jamun","Gulab_jamun"],["jeera rice","Jeera_rice"],["lemon rice","Lemon_rice"],["khichdi","Khichdi"],["pani puri","Panipuri"],["pav bhaji","Pav_bhaji"],["chikki","Chikki"],["prawn","Prawn_curry"],["quinoa","Quinoa"],["rasmalai","Ras_malai"],["upma","Upma"],["rogan","Rogan_josh"],["sprouts","Sprouting"],["noodle","Chow_mein"],["manchurian","Manchurian_(dish)"],["thali","Thali"],["rice","Fried_rice"],["roll","Kati_roll"],["chaat","Chaat"],["chicken","Chicken_curry"],["dessert","Gulab_jamun"],["seafood","Fried_fish"],["chinese","Chow_mein"],["south","Dosa"],["north","Thali"]];

    const found = pages.find(([word]) => text.toLowerCase().includes(word));

    return found ? found[1] : "";

}

const photos = {};

function loadPhotos() {

    document.querySelectorAll("[data-photo]").forEach(async el => {

        const page = el.dataset.photo;

        delete el.dataset.photo;

        if(!page) return;

        photos[page] ||= fetch("https://en.wikipedia.org/api/rest_v1/page/summary/" + page)

            .then(r => r.json()).then(j => j.thumbnail?.source).catch(() => null);

        const src = await photos[page];

        if(!src) return;

        const img = new Image();

        img.alt = page.replace("_", " ");

        img.onload = () => el.replaceChildren(img);

        img.src = src;

    });

}

new MutationObserver(loadPhotos).observe(document.body, {childList:true, subtree:true});



function toggle(button, key) {

    filters[key] = !filters[key];

    button.classList.toggle("active", filters[key]);

    loadRestaurants();

}



// Search dishes across all restaurants

function browse(dish) {

    selectedRestaurant = cartId ? cartRestaurant : "";

    const before = selectedRestaurant;

    selectedRestaurant = "";

    document.getElementById("dishSearch").value = dish;

    searchDishes().then(() => selectedRestaurant = before);

    goTo("menuPanel");

}



[["Biryani","🍛"],["Dosa","🥞"],["Paneer","🧀"],["Chicken","🍗"],["Idli","🍘"],

 ["Roll","🌯"],["Rice","🍚"],["Jamun","🍨"]].forEach(([name, emoji]) => {

    const b = document.createElement("button");

    b.innerHTML = `<span data-photo="${photo(name)}">${emoji}</span>${name}`;

    b.onclick = () => browse(name);

    document.getElementById("cats").appendChild(b);

});



function goTo(id) {

    document.getElementById(id).scrollIntoView({behavior:"smooth"});

}



function chips(boxId, values, onTap) {

    const box = document.getElementById(boxId);

    box.innerHTML = "";

    values.forEach(v => {

        const b = document.createElement("button");

        b.textContent = v;

        b.onclick = () => onTap(v);

        box.appendChild(b);

    });

}



function savedOrders() {

    try { return JSON.parse(localStorage.getItem("orders")) || []; }

    catch(e) { return []; }

}



function showOrderChips(ids) {

    chips("orderChips", ids, id => {

        document.getElementById("orderId").value = id;

        trackOrder();

    });

}



function saveOrder(id) {

    const ids = [id, ...savedOrders()].slice(0, 3);

    try { localStorage.setItem("orders", JSON.stringify(ids)); } catch(e) {}

    showOrderChips(ids);

}



function fillDetails(p) {

    document.getElementById("phone").value = p.phone;

    document.getElementById("address").value = p.address;

    spot = p.spot || "";

    document.getElementById("who").textContent = `Log out (${p.name.split(" ")[0]})`;

    document.getElementById("gate").hidden = true;

    document.getElementById("deliverTo").textContent = "Deliver to: " + p.address;

}

let gateSpot = "";

// Turn coordinates into a street address (OpenStreetMap)

async function fillAddress(lat, lng, inputId, noteId) {

    const note = document.getElementById(noteId);

    note.textContent = "Finding your address...";

    try {

        const res = await fetch("https://nominatim.openstreetmap.org/reverse?format=jsonv2" +

            `&lat=${lat}&lon=${lng}`);

        const place = await res.json();

        if(!place.display_name) throw new Error();

        document.getElementById(inputId).value = place.display_name.slice(0, 180);

        note.textContent = "✅ Address added. Check it and add your house number. © OpenStreetMap";

    } catch(e) {

        note.textContent = "Couldn't find the address. Please type it.";

    }

}

function gateLocation() {

    const text = document.getElementById("gateLoc");

    if(!navigator.geolocation) return text.textContent = "Location not supported.";

    text.textContent = "Finding your location...";

    navigator.geolocation.getCurrentPosition(pos => {

        gateSpot = `${pos.coords.latitude.toFixed(5)},${pos.coords.longitude.toFixed(5)}`;

        here = {lat:pos.coords.latitude, lng:pos.coords.longitude};

        fillAddress(here.lat, here.lng, "uAddress", "gateLoc");

        loadRestaurants();

    }, () => text.textContent = "Location not allowed. You can still continue.");

}

function login(event) {

    event.preventDefault();

    const value = id => document.getElementById(id).value.trim();

    const p = {name:value("uName"), phone:value("uPhone"), email:value("uMail"),

        address:value("uAddress"), spot:gateSpot};

    if(!/^[6-9]\d{9}$/.test(p.phone)) return alert("Enter a valid 10-digit mobile number.");

    if(p.name.length < 2 || p.address.length < 5) return alert("Enter your name and full address.");

    remember("profile", p);

    fillDetails(p);

}

function guest() {

    const p = {name:"Guest", phone:"", address:""};

    remember("profile", p);

    fillDetails(p);

}

function logout() {

    ["profile","details","cart","orders"].forEach(k => localStorage.removeItem(k));

    Object.keys(localStorage).filter(k => k.startsWith("order:"))

        .forEach(k => localStorage.removeItem(k));

    location.reload();

}



chips("cityChips", ["Bengaluru","Mumbai","Delhi","Hyderabad","Chennai","Pune"], city => {

    document.getElementById("area").value = city;

    here = null;

    loadRestaurants();

});

chips("dishChips", ["Biryani","Dosa","Paneer","Chicken","Idli"], dish => {

    document.getElementById("dishSearch").value = dish;

    searchDishes();

});

showOrderChips(savedOrders());

const oldDetails = recall("details", {});

document.getElementById("phone").value = oldDetails.phone || "";

document.getElementById("address").value = oldDetails.address || "";

const profile = recall("profile", null);

if(profile) fillDetails(profile);

loadPhotos();

const oldCart = recall("cart", null);

if(oldCart && oldCart.items.length) {

    cartId = oldCart.cart_id;

    cartRestaurant = selectedRestaurant = oldCart.restaurant_id;

    showCart(oldCart);

}

loadRestaurants();

</script>

</body>

</html>

"""





@app.get("/", response_class=HTMLResponse)

def home():

    return HTML_PAGE





# --------------------------------------------------

# REST API

# --------------------------------------------------



@app.get("/health")

def health():

    return {"status": "ok", "application": "Twiggy Genie"}





@app.get("/api/restaurants")

def api_restaurants(query: str = "", area: str = "",

                    lat: float = None, lng: float = None,

                    radius: float = 5):

    results = search_restaurants(query, area)

    if lat is None or lng is None:

        return results



    for r in results:

        # Straight-line (haversine) distance in km

        a = (sin(radians(r["lat"] - lat) / 2) ** 2

             + cos(radians(lat)) * cos(radians(r["lat"]))

             * sin(radians(r["lng"] - lng) / 2) ** 2)

        r["distance_km"] = round(12742 * asin(sqrt(a)), 1)



    return sorted(

        (r for r in results if r["distance_km"] <= radius),

        key=lambda r: r["distance_km"])





@app.get("/api/restaurants/{restaurant_id}/menu")

def api_menu(restaurant_id: str):

    conn = db()

    exists = conn.execute(

        "SELECT id FROM restaurants WHERE id = ?",

        (restaurant_id,)

    ).fetchone()

    conn.close()



    if not exists:

        raise HTTPException(404, "Restaurant not found")



    return get_menu(restaurant_id)





@app.get("/api/dishes")

def api_dishes(

    query: str = "",

    restaurant_id: str = "",

    veg_type: str = "",

    jain_friendly: bool = None,

    max_price: float = None,

    max_spice: int = None,

    exclude_allergens: str = ""

):

    allergens = [

        x.strip() for x in exclude_allergens.split(",") if x.strip()

    ]



    return search_dishes(

        query=query,

        restaurant_id=restaurant_id,

        veg_type=veg_type,

        jain_friendly=jain_friendly,

        max_price=max_price,

        max_spice=max_spice,

        exclude_allergens=allergens

    )





class CartRequest(BaseModel):

    user_id: str = "demo-user"

    restaurant_id: str





class AddItemRequest(BaseModel):

    dish_id: str

    quantity: int = Field(default=1, ge=1, le=50)





class OrderRequest(BaseModel):

    user_id: str = "demo-user"

    payment_method: str

    payment_status: str

    customer_phone: str

    delivery_address: str

    delivery_location: str = ""





class OrderStatusRequest(BaseModel):

    status: str

    note: str = ""





@app.post("/api/carts")

def api_create_cart(body: CartRequest):

    try:

        return create_cart(body.user_id, body.restaurant_id)

    except ValueError as exc:

        raise HTTPException(400, str(exc))





@app.post("/api/carts/{cart_id}/items")

def api_add_item(cart_id: str, body: AddItemRequest):

    try:

        return add_to_cart(cart_id, body.dish_id, body.quantity)

    except ValueError as exc:

        raise HTTPException(400, str(exc))





class QuantityRequest(BaseModel):

    quantity: int = Field(ge=0, le=50)





@app.put("/api/carts/{cart_id}/items/{dish_id}")

def api_set_quantity(cart_id: str, dish_id: str, body: QuantityRequest):

    try:

        return set_quantity(cart_id, dish_id, body.quantity)

    except ValueError as exc:

        raise HTTPException(400, str(exc))





@app.get("/api/carts/{cart_id}")

def api_get_cart(cart_id: str):

    try:

        return get_cart(cart_id)

    except ValueError as exc:

        raise HTTPException(404, str(exc))





@app.post("/api/carts/{cart_id}/checkout")

def api_checkout(cart_id: str, body: OrderRequest):

    try:

        return place_order(

            cart_id, body.user_id, body.payment_method, body.payment_status,

            body.customer_phone, body.delivery_address, body.delivery_location

        )

    except ValueError as exc:

        raise HTTPException(400, str(exc))





@app.get("/api/orders/{order_id}")

def api_order(order_id: str):

    try:

        return get_order_status(order_id)

    except ValueError as exc:

        raise HTTPException(404, str(exc))





@app.get("/api/admin/orders")

def api_admin_list_orders(request: Request, limit: int = 100):

    if not ADMIN_TOKEN:

        raise HTTPException(503, "Admin order management is disabled. Configure ADMIN_TOKEN on the server.")

    supplied = request.headers.get("X-Admin-Token", "")

    if not secrets.compare_digest(supplied, ADMIN_TOKEN):

        raise HTTPException(401, "Unauthorized")

    return list_recent_orders(limit)





@app.post("/api/admin/orders/{order_id}/status")

def api_admin_update_order_status(order_id: str, body: OrderStatusRequest, request: Request):

    if not ADMIN_TOKEN:

        raise HTTPException(503, "Admin status updates are disabled. Configure ADMIN_TOKEN on the server.")

    supplied = request.headers.get("X-Admin-Token", "")

    if not secrets.compare_digest(supplied, ADMIN_TOKEN):

        raise HTTPException(401, "Unauthorized")

    try:

        return update_order_status(order_id, body.status, body.note)

    except ValueError as exc:

        raise HTTPException(400, str(exc))





# --------------------------------------------------

# STREAMING CHAT

# --------------------------------------------------



class ChatRequest(BaseModel):

    message: str

    user_id: str = "demo-user"





def assistant(message):

    text = message.lower()

    order = re.search(r"twg-[0-9a-f]+", text)

    if order:

        try:

            o = get_order_status(order.group().upper())

            return f"Order {o['id']}: {o['status'].replace('_', ' ')}.", []

        except ValueError:

            return "I couldn't find that order ID.", []



    words = {"peanut": "peanut", "tree nut": "tree_nut", "cashew": "tree_nut",

             "dairy": "dairy", "milk": "dairy", "gluten": "gluten",

             "egg": "egg", "soy": "soy", "shellfish": "shellfish"}

    avoid = set()

    if re.search(r"\bno\b|without|allerg|free", text):

        for word, code in words.items():

            if re.search(rf"(no|without|allergic to)\s+{word}|{word}s?[ -](free|allergy)", text):

                avoid.add(code)

        if re.search(r"(no|without|allergic to)\s+nuts?|nut allergy", text):

            avoid |= {"peanut", "tree_nut"}

        if "allerg" in text and not avoid:

            return "Which allergy? Try: no peanuts, no dairy, gluten free.", []



    price = re.search(r"(?:under|below|within|less than|rs\.?|₹)\s*(\d+)", text)

    dish = next((w for w in ["biryani", "dosa", "idli", "paneer", "chicken",

                             "fish", "mutton", "prawn", "rice", "noodle",

                             "roll", "thali", "jamun", "paratha", "curry"]

                 if w in text and w not in avoid), "")

    nonveg = bool(re.search(r"non[ -]?veg", text))

    veg = not nonveg and bool(re.search(r"\bveg|vegetarian", text))

    jain = "jain" in text

    spicy = "spicy" in text

    city = next((c for c in CITIES if c.lower() in text), "")



    if not (price or dish or nonveg or veg or jain or spicy or city or avoid):

        return ("Tell me what you'd like, for example: "

                "spicy veg food under 300 in Bengaluru, no peanuts."), []



    sql = ("SELECT d.* FROM dishes d JOIN restaurants r "

           "ON r.id = d.restaurant_id WHERE r.is_open = 1 AND d.name LIKE ?")

    params = [f"%{dish}%"]

    for use, clause, value in (

            (price, "d.price <= ?", float(price.group(1)) if price else 0),

            (veg, "d.veg_type = ?", "veg"),

            (nonveg, "d.veg_type = ?", "nonveg"),

            (jain, "d.jain_friendly = ?", 1),

            (spicy, "d.spice_level >= ?", 3),

            (city, "r.area = ?", city)):

        if use:

            sql += " AND " + clause

            params.append(value)



    conn = db()

    rows = [dict(x) for x in conn.execute(sql + " ORDER BY d.rating DESC", params)]

    conn.close()

    found = [d for d in rows

             if not avoid & set((d["allergens"] or "").split(";"))][:3]



    if not found:

        return "No dishes match all of that. Try a higher price or fewer filters.", []

    note = " Please confirm allergens with the restaurant." if avoid else ""

    return f"Here are my top {len(found)} picks.{note}", found





@app.post("/api/chat")

async def api_chat(body: ChatRequest):

    answer, dishes = assistant(body.message.strip())



    async def events():

        for event in ({"type": "text", "content": answer},

                      {"type": "dishes", "items": dishes}):

            yield "data: " + json.dumps(event) + "\n\n"



    return StreamingResponse(events(), media_type="text/event-stream")





# --------------------------------------------------

# RUN LOCALLY

# --------------------------------------------------



if __name__ == "__main__":

    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
