---
name: memory
description: Read and write this repo's shared memory (decisions, gotchas, fix recipes, review checks, lessons). Use before touching an unfamiliar area and after learning something the next agent should know.
when-to-use: remember this, what do we know about, have we seen this before, save a lesson, handoff
metadata:
  author: choopyplug1
  short-description: Shared memory for every agent and Grok Bot
---

# Shared memory

Memory lives in `.grok/memory/` as small Markdown notes, committed with the code, so every
agent, every teammate and Grok Bot read the same thing. Only a short index is loaded into each
session (`.grok/rules/memory-index.md`); notes are opened on demand. That keeps context cheap.

```bash
G="python3 .grok/god-mode/godmode.py"
$G memory recall "checkout total wrong with coupon" -n 5         # search
$G memory recall "rate limit" --kind fix,gotcha --files src/api/limits.py
$G memory add gotcha "Stripe webhooks retry for 3 days" --body "make handlers idempotent" --paths "src/billing/**"
$G memory add decision "Postgres advisory locks for the job queue" --body "why, and what we rejected"
$G memory add fix "500 on empty cart -> None total" --body "guard in cart.total(), test_cart_empty" --paths "src/cart/**"
$G learn add "Run migrations through make db-migrate, never alembic directly"
$G learn add --check "New list endpoints must paginate"
$G memory handoff "done: X. not done: Y. next: Z"
```

- Notes that say the same thing are merged and counted, never duplicated.
- A lesson seen twice becomes a rule in `.grok/rules/learned.md`, loaded every session.
- A check is what reviewers look for when scanning a diff.
- Never store secrets, tokens, customer data or personal information.