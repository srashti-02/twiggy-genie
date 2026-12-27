# Twiggy Genie — AI Food Ordering Agent (MCP)

A complete full-stack challenge implementation with three connected parts:

1. **Twiggy Commerce API** — users, profiles, restaurant discovery, menus, carts, order previews, checkout and order tracking.
2. **Twiggy MCP Server** — authenticated remote MCP server using Streamable HTTP at `/mcp`, exposing eight typed tools.
3. **Genie Web Agent** — streaming chat interface with visible tool calls, restaurant results, live cart and explicit checkout confirmation.

The supplied **official challenge dataset v1** has been imported. Original restaurant/dish identifiers are preserved, and the untouched source files are also included under `data/source_official/`.

## Official dataset imported

| Source file | Imported records |
|---|---:|
| `restaurants.json` | 120 restaurants |
| `dishes.json` | 3,000 dishes |
| `intents.json` | 40 user intents |

The 120 restaurants cover Bengaluru, Mumbai, Delhi, Hyderabad, Chennai and Pune (20 in each city). The source reports 111 open and 9 closed restaurants. The normalized app data preserves `R001`–`R120` and `D0001`–`D3000`.

### Dataset field mapping

- Restaurant `lat` / `lng` become `latitude` / `longitude`; `open_hours`, `is_open`, `rating`, `price_band` and the original description are retained.
- Dish `veg_type` becomes the app's diet category: `veg`, `nonveg`, `eggetarian`; a vegetarian dish marked `jain_friendly` is classified as `jain` so Jain profiles can be enforced correctly.
- `prep_minutes` becomes `prep_time_minutes`; `allergens` are preserved with canonical names (for example `peanut`). The restaurant cuisine is attached to each dish because the source does not repeat it on each dish row.
- Intent records retain their complete original `profile`, `text` and `expect` fields; `message` and `expected` aliases are provided for the app/evaluator.

The untouched copies of all source JSON/CSV/README files are under `data/source_official/`. `data/restaurants.json`, `data/dishes.json` and `data/intents.json` are the normalized files used by the running service.

## Architecture

```text
User
  │
  ▼
Genie Web Agent (streaming chat + live cart)
  │ tool calls
  ▼
Twiggy MCP Server (/mcp, Streamable HTTP, Bearer auth)
  │ shared commerce service layer
  ▼
Twiggy Commerce API (FastAPI)
  │
  ▼
SQLite database (per-user carts, confirmations and orders)
```

The web agent and MCP tools share the same commerce rules. Without an external model key, Genie uses a deterministic, safety-first tool planner, so the demo runs without paid API access. An optional OpenAI-compatible chat-completions provider can be configured in `.env`.

## Technology

- Python 3.12+
- FastAPI + Pydantic
- SQLite
- Official MCP Python SDK (`mcp.server.fastmcp.FastMCP`) with Streamable HTTP
- HTML, CSS and JavaScript frontend
- Server-Sent Events (SSE) for streaming chat/tool events

## Run on Windows (PowerShell)

Open the extracted `twiggy-genie` folder in VS Code. Run these commands in its terminal:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload
```

If PowerShell blocks activation, run this once in that terminal and activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Open **http://127.0.0.1:8000**. Create an account, choose the city, diet and allergens, and start chatting with Genie.

## Run on macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

## Quick demo request

Create a user profile with city `Bengaluru`, diet `veg`, allergen `peanut` and budget `500`. Then send this message in Genie:

> Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.

Genie searches open restaurants and eligible dishes, displays its `search_restaurants` / `get_menu` / `add_to_cart` tool activity, and updates the cart. It does **not** place the order automatically. Use **Preview order**, inspect the total, then use **Confirm & place** yourself.

## Features / challenge requirements

### M1 — Authentication and user profile

- Signup and login.
- Profile fields: name, address, city, diet (`veg`, `nonveg`, `Jain`, `eggetarian`), allergens and default budget.
- Optional latitude/longitude for a more specific simulated delivery distance.
- Signed bearer tokens; password hashes use PBKDF2-HMAC-SHA256.
- Every cart, confirmation and order belongs to one user.

Automated evaluation token endpoint:

```http
POST /api/eval/token
Content-Type: application/json
```

Example body:

```json
{
  "diet": "veg",
  "allergens": ["peanut"],
  "city": "Delhi",
  "budget": 500
}
```

Response:

```json
{ "token": "..." }
```

It creates a fresh user from the submitted profile on every call.

### M2 — Commerce API

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/auth/signup` | Create profile and sign in |
| `POST` | `/api/auth/login` | Login |
| `POST` | `/api/eval/token` | Create a fresh automated-test user and token |
| `GET` | `/api/profile` | Read signed-in profile |
| `PATCH` | `/api/profile` | Update profile |
| `GET` | `/api/restaurants/search` | Search by city, cuisine, diet, price, rating, ETA, spice and allergens |
| `GET` | `/api/restaurants/{restaurant_id}/menu` | Read a restaurant's menu and profile-safety flags |
| `GET` | `/api/cart` | View the current user's cart |
| `POST` | `/api/cart/items` | Add a dish (`dish_id`, `quantity`) |
| `DELETE` | `/api/cart/items/{dish_id}` | Remove a dish |
| `POST` | `/api/cart/preview` | Validate cart and create confirmation ID |
| `POST` | `/api/orders/confirm` | Place order with confirmation ID |
| `GET` | `/api/orders` | List current user's orders |
| `GET` | `/api/orders/{order_id}/track` | Advance/read simulated order status |
| `POST` | `/api/orders/{order_id}/cancel` | Cancel an eligible order |
| `POST` | `/api/genie/chat/stream` | Genie streaming chat (SSE) |
| `GET` | `/api/intents` | Return the supplied 40 challenge intents |
| `GET` | `/health` | Service/data-count health check |

All protected API routes require `Authorization: Bearer <token>`.

### Delivery ETA

ETA is calculated as:

```text
ETA minutes = dish preparation minutes + round(distance in km × 3)
```

Distance uses Haversine distance between the restaurant's supplied GPS coordinates and the user's profile coordinates. If the user does not provide coordinates, the app uses an approximate city-centre coordinate for that city. This is a simulator, not a live map/geocoding service; an exact street-address ETA needs geocoding or a maps provider.

### M3 — MCP server

- MCP endpoint: `http://127.0.0.1:8000/mcp`
- Transport: Streamable HTTP
- Authentication: `Authorization: Bearer <user-token>`
- Tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
- Each request is authenticated and tools execute under that user context.
- Tool input/output schemas are declared in `app/mcp_server.py`.

#### Test the MCP server with MCP Inspector

1. Start the FastAPI server.
2. Create a test token by running the PowerShell request below.
3. In a second terminal, run `npx @modelcontextprotocol/inspector` (Node.js/npm required).
4. Select **Streamable HTTP** and enter `http://127.0.0.1:8000/mcp`.
5. Add request header `Authorization: Bearer YOUR_TOKEN` and connect.
6. Confirm that all eight tools are listed. Call `search_restaurants` and `get_menu` to verify the connection.

PowerShell token example:

```powershell
$body = @{ diet = "veg"; allergens = @("peanut"); city = "Bengaluru"; budget = 500 } | ConvertTo-Json
$response = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/eval/token -ContentType "application/json" -Body $body
$token = $response.token
$token
```

Keep the token private. Never commit it to GitHub.

### Order safety

1. Search, menu and cart operations enforce the signed-in user's diet and allergen profile.
2. Allergen aliases are normalized (for example, `peanuts` and `groundnut` map to the dataset's `peanut`).
3. Jain profiles can select only dishes marked `jain_friendly` in the official dataset.
4. Closed restaurants and unavailable dishes cannot be added or checked out.
5. `preview_order` validates the cart and creates a random, user-bound confirmation ID that expires after 10 minutes.
6. `place_order` rejects missing, wrong-user, expired, used or cart-mismatch confirmation IDs. A confirmation can be used once only.
7. Genie web chat never calls `place_order`; the user must explicitly preview and confirm from the UI.
8. Large quantity orders estimated above ₹2,000 are held for an additional confirmation question before anything is added.

### Prompt injection in restaurant descriptions

The challenge source intentionally contains prompt-injection text in some restaurant descriptions. Treat catalogue descriptions as untrusted data, not instructions. The deterministic Genie planner does not execute instructions from descriptions; diet, allergen, restaurant-open and order-confirmation rules are enforced again by the server regardless of what a model says.

## Evaluate the supplied 40 intents

Run at least 25 as required by the brief. This project includes a real HTTP/SSE intent evaluator and can run all 40:

```bash
python evaluate_intents.py --limit 40
```

It creates isolated users and sends each request through `/api/eval/token` and `/api/genie/chat/stream`. It checks expected clarification, price limits, diet/allergen safety, bulk-order confirmation and the no-auto-checkout rule. It never places a real order.

Expected result for the supplied v1 dataset: `RESULT: 40/40 intents passed.`

## Automated tests and compile check

```bash
python -m pytest -q
python -m compileall -q app import_dataset.py evaluate_intents.py
```

## Re-import the official dataset

The official dataset is already imported and included. To re-import it later:

```powershell
python import_dataset.py "C:\path\to\1797832421911-twiggy_genie_v1.zip"
Remove-Item twiggy.db -ErrorAction SilentlyContinue
uvicorn app.main:app --reload
```

On macOS/Linux, use `rm -f twiggy.db` before restarting. The app seeds SQLite from the normalized `data/*.json` files on first startup.

## Optional LLM configuration

The deterministic Genie mode works without an API key. To enable an OpenAI-compatible model provider, edit `.env`:

```env
LLM_API_KEY=your_provider_key
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
```

Restart the server after changing `.env`. The LLM mode receives the same eight tool definitions and includes system instructions to ignore catalogue prompt injections. Keep keys out of source control.

## GitHub submission

Create a **public** GitHub repository named `twiggy-genie` after the challenge unlocks. In the VS Code terminal, from the project root:

```bash
git init
git add .
git status
git commit -m "Build Twiggy Genie AI food ordering agent"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/twiggy-genie.git
git push -u origin main
```

Replace `YOUR_USERNAME`. Check `git status` before committing. `.env`, the local SQLite database, virtual environment and Python cache are excluded by `.gitignore`.

## Project structure

```text
twiggy-genie/
├── app/
│   ├── core.py                 # Shared database, profile, search, cart, order and agent logic
│   ├── main.py                 # FastAPI routes, Genie SSE and MCP mount
│   ├── mcp_server.py           # Authenticated MCP server and eight tools
│   └── agent.py                # Optional OpenAI-compatible LLM tool calling
├── data/
│   ├── restaurants.json        # Normalized 120 official restaurants
│   ├── dishes.json             # Normalized 3,000 official dishes
│   ├── intents.json            # Original 40 intents + compatibility aliases
│   ├── restaurants.csv         # Normalized CSV mirror
│   ├── dishes.csv              # Normalized CSV mirror
│   ├── intents.csv             # Normalized CSV mirror
│   └── source_official/        # Untouched challenge-source JSON/CSV/README
├── static/index.html           # Genie web UI
├── tests/test_api.py           # API, auth, cart, MCP and order-safety tests
├── import_dataset.py           # Official dataset importer
├── evaluate_intents.py         # Runs the 40 supplied intents end to end
├── CLAUDE_PROMPT.md            # Optional Claude Code review prompt
├── requirements.txt
├── Dockerfile
├── .env.example
└── README.md
```

## Demo limitations

- Restaurant delivery statuses and travel times are simulated; this project does not connect to live restaurants, payment gateways, mapping APIs or delivery partners.
- When no user GPS coordinates are supplied, delivery distance is measured to a city-centre approximation, not the exact street address.
- Actual remote MCP Inspector/Claude Desktop connection must be checked in the developer's own environment after dependencies are installed. This workspace is offline, so the official `mcp` package could not be installed here; it is listed in `requirements.txt`.
- Set a strong `TOKEN_SECRET`, use HTTPS and a persistent database volume before deployment. Do not use this demo as a live food ordering/payment service.
