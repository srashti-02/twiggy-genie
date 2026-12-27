import json

from fastapi.testclient import TestClient

from app import core
from app.main import app


def _token(client, diet="veg", allergens=None, city="Delhi", budget=500):
    r = client.post("/api/eval/token", json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget})
    assert r.status_code == 200
    return r.json()["token"]


def test_eval_token_profile_isolation_and_order_confirmation(tmp_path):
    core.DB_PATH = tmp_path / "test.db"
    with TestClient(app) as client:
        h1 = {"Authorization": "Bearer " + _token(client, allergens=["peanuts"], budget=500)}
        h2 = {"Authorization": "Bearer " + _token(client, diet="nonveg", city="Delhi", budget=800)}

        profile = client.get("/api/profile", headers=h1)
        assert profile.status_code == 200
        assert profile.json()["diet"] == "veg"
        assert profile.json()["allergens"] == ["peanut"]

        search = client.get("/api/restaurants/search", headers=h1, params={"max_price": 300, "max_eta_minutes": 30, "spicy": True, "vegetarian": True})
        assert search.status_code == 200
        choices = search.json()["restaurants"]
        assert choices
        assert all(x["price"] <= 300 for x in choices)
        assert all("peanuts" not in x["allergens"] for x in choices)
        assert all(x["delivery_eta_minutes"] <= 30 for x in choices)

        dish_id = choices[0]["dish_id"]
        add = client.post("/api/cart/items", headers=h1, json={"dish_id": dish_id, "quantity": 1})
        assert add.status_code == 200
        assert add.json()["item_count"] == 1
        assert client.get("/api/cart", headers=h2).json()["item_count"] == 0

        preview = client.post("/api/cart/preview", headers=h1, json={})
        assert preview.status_code == 200
        confirmation_id = preview.json()["confirmation_id"]
        placed = client.post("/api/orders/confirm", headers=h1, json={"confirmation_id": confirmation_id})
        assert placed.status_code == 200
        assert placed.json()["status"] == "PLACED"
        replay = client.post("/api/orders/confirm", headers=h1, json={"confirmation_id": confirmation_id})
        assert replay.status_code == 409


def test_mcp_auth_and_tools(tmp_path):
    core.DB_PATH = tmp_path / "mcp.db"
    with TestClient(app) as client:
        unauth = client.post("/mcp", json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}})
        assert unauth.status_code == 401
        token = _token(client)
        headers = {"Authorization": "Bearer " + token}
        init = client.post("/mcp", headers=headers, json={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}})
        assert init.status_code == 200
        tools = client.post("/mcp", headers=headers, json={"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}})
        assert tools.status_code == 200
        names = {x["name"] for x in tools.json()["result"]["tools"]}
        assert names == {"search_restaurants","get_menu","add_to_cart","view_cart","preview_order","place_order","track_order","cancel_order"}
        call = client.post("/mcp", headers=headers, json={"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"search_restaurants","arguments":{"city":"Delhi","max_price":500,"vegetarian":True}}})
        assert call.status_code == 200
        content = call.json()["result"]["content"]
        result = json.loads(content[0]["text"])
        assert result["restaurants"]


def test_data_counts():
    root = core.DATA
    assert len(json.loads((root / "restaurants.json").read_text())) == 120
    assert len(json.loads((root / "dishes.json").read_text())) == 3000
    assert len(json.loads((root / "intents.json").read_text())) == 40
    restaurants = json.loads((root / "restaurants.json").read_text())
    dishes = json.loads((root / "dishes.json").read_text())
    intents = json.loads((root / "intents.json").read_text())
    assert restaurants[0]["id"] == "R001" and restaurants[-1]["id"] == "R120"
    assert dishes[0]["id"] == "D0001" and dishes[-1]["id"] == "D3000"
    assert intents[0]["profile"]["diet"] == "veg" and "expect" in intents[0]
    assert (root / "source_official" / "restaurants.json").exists()


def test_cart_rechecks_saved_diet_and_allergens_and_closed_shops(tmp_path):
    core.DB_PATH = tmp_path / "safety.db"
    with TestClient(app) as client:
        token = _token(client, diet="veg", allergens=["peanuts"], city="Delhi")
        headers = {"Authorization": "Bearer " + token}
        with core.db() as conn:
            unsafe = conn.execute("SELECT d.id FROM dishes d WHERE d.diet='nonveg' LIMIT 1").fetchone()[0]
            peanut_dish = conn.execute("SELECT d.id FROM dishes d WHERE d.allergens_json LIKE '%peanut%' LIMIT 1").fetchone()[0]
            closed_dish = conn.execute("SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id WHERE r.is_open=0 LIMIT 1").fetchone()[0]
        assert client.post("/api/cart/items", headers=headers, json={"dish_id":unsafe,"quantity":1}).status_code == 409
        assert client.post("/api/cart/items", headers=headers, json={"dish_id":peanut_dish,"quantity":1}).status_code == 409
        assert client.post("/api/cart/items", headers=headers, json={"dish_id":closed_dish,"quantity":1}).status_code == 409


def test_genie_stream_emits_visible_tool_calls(tmp_path):
    core.DB_PATH = tmp_path / "stream.db"
    with TestClient(app) as client:
        token = _token(client, diet="veg", allergens=["peanuts"], city="Delhi", budget=300)
        headers = {"Authorization":"Bearer "+token}
        response = client.post("/api/genie/chat/stream", headers=headers, json={"message":"Order something spicy under ₹300, no peanuts, within 30 minutes"})
        assert response.status_code == 200
        body = response.text
        assert '"type": "tool_start"' in body
        assert '"name": "search_restaurants"' in body
        assert '"type": "assistant_delta"' in body
        assert '"type": "cart_update"' in body
        assert '"type": "done"' in body


def test_confirmation_is_user_bound_and_cart_snapshot_bound(tmp_path):
    core.DB_PATH = tmp_path / "confirmation.db"
    with TestClient(app) as client:
        h1 = {"Authorization":"Bearer "+_token(client, diet="veg", city="Delhi")}
        h2 = {"Authorization":"Bearer "+_token(client, diet="veg", city="Delhi")}
        result=client.get('/api/restaurants/search',headers=h1,params={'max_price':300,'vegetarian':True}).json()['restaurants']
        first=result[0]
        client.post('/api/cart/items',headers=h1,json={'dish_id':first['dish_id'],'quantity':1})
        preview=client.post('/api/cart/preview',headers=h1,json={}).json()
        wrong_user=client.post('/api/orders/confirm',headers=h2,json={'confirmation_id':preview['confirmation_id']})
        assert wrong_user.status_code==403
        with core.db() as conn:
            alt=conn.execute("""SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
                WHERE d.price=? AND d.id<>? AND d.diet IN ('veg','jain') AND d.allergens_json='[]'
                AND d.available=1 AND r.is_open=1 LIMIT 1""",(first['price'],first['dish_id'])).fetchone()
        if alt:
            client.delete('/api/cart/items/'+first['dish_id'],headers=h1)
            client.post('/api/cart/items',headers=h1,json={'dish_id':alt['id'],'quantity':1})
            changed=client.post('/api/orders/confirm',headers=h1,json={'confirmation_id':preview['confirmation_id']})
            assert changed.status_code==409


def test_jain_profile_uses_official_jain_friendly_flag(tmp_path):
    core.DB_PATH = tmp_path / "jain.db"
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer " + _token(client, diet="jain", city="Bengaluru", budget=500)}
        search = client.get("/api/restaurants/search", headers=headers, params={"jain_friendly": True, "max_price": 500})
        assert search.status_code == 200
        results = search.json()["restaurants"]
        assert results
        assert all(item["diet"] == "jain" and item["jain_friendly"] for item in results)
        # D0003 is marked Jain-friendly in the official source; D0001 is not.
        assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0003", "quantity": 1}).status_code == 200
        assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 409


def test_confirmation_expiry_is_enforced(tmp_path):
    core.DB_PATH = tmp_path / "expiry.db"
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer " + _token(client, diet="veg", city="Bengaluru", budget=500)}
        assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
        preview = client.post("/api/cart/preview", headers=headers, json={}).json()
        with core.db() as conn:
            conn.execute("UPDATE confirmations SET expires_at=0 WHERE id=?", (preview["confirmation_id"],))
        expired = client.post("/api/orders/confirm", headers=headers, json={"confirmation_id": preview["confirmation_id"]})
        assert expired.status_code == 409
