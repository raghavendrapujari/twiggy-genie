# Twiggy Genie

Mobile-friendly food ordering demo built with FastAPI, SQLite, JavaScript and MCP.

## 👉 [Open the live website](https://twiggy-genie-u78m.onrender.com)

https://twiggy-genie-u78m.onrender.com

(free hosting: the first visit can take about a minute)

## Try it
Choose **Continue as guest**, pick a restaurant, add a dish and tap **Place order**.

## Features
- 120 sample restaurants and 3,000 dishes, search by city or distance
- Cart, step-by-step test checkout and order tracking
- Rule-based assistant for diet, allergy and budget requests
- MCP server at `/mcp/` (bearer token)
- Layouts for phone, tablet and desktop

## Run locally
    pip install -r requirements.txt
    python app.py

## Limitations
- Demo only: no real payments, restaurants or delivery
- The assistant follows rules; it is not an AI model
- The login form does not verify identity
- Free hosting can reset carts and orders
- No evaluation script for `intents.json` yet
