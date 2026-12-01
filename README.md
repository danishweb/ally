# Ally for Busy Hands

**The extra pair of hands you just talk to.**

Ally is a hands-free Gemini Live co-worker for people whose hands are busy. Our first use case is the small cloud kitchen at rush hour: cooks just talk, and Ally answers out loud and updates orders and stock in a real backend.

Built for **Build with Gemini: Pune Metro Edition** (GDG Pune, 5 December 2026). Theme: Local Business and Creator Tools.

> **Status: concept stage.** This repository holds the plan only. The prototype will be built during the hackathon on 5 December 2026, as the rules require.

## The problem

At 8pm in a small cloud kitchen, Zomato and Swiggy orders pile up while the cooks have both hands in the kadhai. Order tablets are built for someone standing and tapping, not for the people cooking. Orders run late, dishes stay on the menu after an ingredient runs out, and the owner only learns what sold or was wasted by counting at night.

## What Ally does

**For the cooks, during service**

- "Two paneer tikka done" marks the order ready.
- "What's next?" reads the queue in priority order.
- Warns before an order runs late.
- "Out of paneer" updates stock and pauses the dishes that need it.

**For the owner, at night**

- A summary of what sold, what was wasted and what to buy tomorrow.
- A drafted supplier reorder, sent only after the owner approves it.

## How it works (planned)

```
Kitchen screen (mic + live board)
        │  audio streamed through our server
        ▼
Gemini Live API  ── native audio, barge-in, Hindi / Marathi / English
        │  function calls
        ▼
Tools on Cloud Run  ── mark_ready, update_stock, flag_delay, pause_item, get_pending_orders
        │
        ▼
Firestore  ── orders, status, stock (nothing lost if a Live session drops)
```

- A normal Gemini call over the day's orders and stock writes the owner's night summary.
- The backend enforces the rules, for example stock never going below zero.
- In the demo, orders come from a clearly labelled simulated feed. Every result comes from a live Gemini call.

## Beyond the kitchen

Only the tool config changes per domain. The voice loop, backend and database stay the same.

| Where hands are busy | What they'd say | Tools Ally calls |
| --- | --- | --- |
| Cloud kitchen (our demo) | "Out of paneer" | Mark ready, update stock, pause item |
| Vehicle garage | "Brake pads changed on the Activa" | Update job card, ask for approval, draft the bill |
| PG or hostel | "Geyser fixed in room 4" | Close the ticket, notify the tenant |

## Stack (planned)

Gemini Live API · Gemini API · Google Cloud Run · Firestore · Google AI Studio / Antigravity

## License

MIT
