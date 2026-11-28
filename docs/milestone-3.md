# Milestone 3 — Architectural Evolution

## 1. Team & Repository

- **Team members:**
  - Luis Rodríguez ([@luisdaa22](https://github.com/luisdaa22))
  - Fernando Gallardo ([@GallardoFer](https://github.com/GallardoFer))
  - Luis Daniel ([@daneklu](https://github.com/daneklu))
  - Yair Emmanuel Arias Madera ([@yair91](https://github.com/yair91))
  - Ana Urrutia ([@anaaurrutiaa](https://github.com/anaaurrutiaa))
  - Lide González ([@lide8](https://github.com/lide8))
- **Store:** Raíz Plant Shop
- **Repository:** https://github.com/luisdaa22/Milestone-1-Understand-Establish-the-Baseline-

## 2. Change Request

The business signed an agreement with an external marketplace. Orders can now enter from two places:

1. the existing web storefront;
2. a marketplace API.

Marketplace orders bring an external order ID, buyer information, shipping information, and SKUs with quantities. The marketplace has already charged the buyer, so these orders **must not** go through our payment processor. Repeated requests for the same marketplace order **must not** create duplicates. Both entry points must use the same inventory, ordering and fulfillment behaviour.

## 3. Design pressure

After M2, the whole purchase lived inside `routes/checkout.py::place_order()` (105-line module). That one Flask view function did all of this:

- read the session cart and the form;
- validated the fulfillment option, the required fields and the address rule;
- checked stock;
- calculated subtotal and total;
- created `FakePaymentProcessor()` and charged it;
- created `Order` and `OrderItem`s, decremented stock and committed;
- cleared the cart, flashed a message and redirected.

This was observation **O3** in M1: the most important coordination knowledge was locked inside an HTTP handler. The marketplace needs the same steps, but without a cart, a form, flash messages or a card charge. Writing the API on top of the old code would have meant copying the complete checkout workflow into a second route. Two copies of the stock rule, the totals and the order creation would then drift apart the next time either one changed.

## 4. Decision

**Extract the purchase workflow into one order service that both entry points call. Keep the entry points as thin translators, and pass the payment behaviour in from outside.**

| Part | Responsibility |
|---|---|
| `ordering.py` — `OrderRequest`, `OrderLine` | Input that any channel can produce: customer, address, fulfillment code, `(sku, quantity)` lines, payment token, `source`, `external_order_id`. |
| `ordering.py` — `OrderService.place()` | The single purchase workflow: idempotency check, fulfillment option and address rule, required fields, SKU resolution, stock check, totals, `payment.charge()`, order and items, stock decrement, one commit. |
| `ordering.py` — errors | `EmptyOrder`, `InvalidFulfillment`, `MissingCustomerData`, `UnknownProduct`, `InsufficientStock`. `PaymentDeclined` still comes from `payments.py`. |
| `payments.py` — `PaymentMethod` | Protocol: `charge(amount_cents, token) -> reference`. |
| `payments.py` — `FakePaymentProcessor` | Storefront card payment (unchanged). |
| `payments.py` — `MarketplacePrepaid` | Marketplace orders: never charges; returns `prepaid_<external id>`. |
| `routes/checkout.py` | Storefront adapter: form and cart in, flash and redirect out. |
| `routes/marketplace.py` | Marketplace adapter: JSON in, JSON and an HTTP status out. |
| `models.Order` | New `source` and `external_order_id` columns with a unique constraint on the pair. |

### Alternatives we considered

| Alternative | Why we did not choose it |
|---|---|
| Copy the checkout logic into a new marketplace route | Fastest to write, but it duplicates the complete workflow. That is exactly what the change request rules out. |
| Add `if source == "marketplace"` branches inside `place_order()` | Keeps one copy, but mixes JSON, forms and flash messages in one function. The route would grow with every new channel. |
| Full hexagonal / ports-and-adapters layout with repositories and a domain package | Clean on paper, but it adds interfaces, folders and mapping code that this small app does not need. It would mean adopting a style because it has a name. |
| Queue or event-driven intake for marketplace orders | Useful at real marketplace volume, but it adds infrastructure and asynchronous failure modes that nothing in the requirements asks for. |

The chosen design keeps the parts that already worked (SQLAlchemy models, fulfillment catalog, templates) and moves only the workflow that both channels need.

## 5. Updated architecture view

```mermaid
flowchart LR
    Browser([Browser]) -->|form POST /checkout| Checkout
    Marketplace([Marketplace]) -->|JSON POST /api/marketplace/orders| MarketAPI

    subgraph Entry["Entry points (Flask)"]
        Checkout["routes/checkout.py<br/>cart + form → OrderRequest<br/>errors → flash / redirect"]
        MarketAPI["routes/marketplace.py<br/>JSON → OrderRequest<br/>errors → HTTP status"]
    end

    subgraph Core["Core ordering (no Flask)"]
        Service["ordering.py<br/>OrderService.place()<br/>OrderRequest / errors"]
    end

    Fulfillment["fulfillment.py<br/>catalog: standard / express / pickup"]
    Payments["payments.py<br/>PaymentMethod<br/>FakePaymentProcessor · MarketplacePrepaid"]
    Models["models.py<br/>Product · Order(source, external_order_id) · OrderItem"]
    DB[("SQLite<br/>unique(source, external_order_id)")]

    Checkout -->|FakePaymentProcessor| Service
    MarketAPI -->|MarketplacePrepaid| Service
    Checkout -.creates.-> Payments
    MarketAPI -.creates.-> Payments
    Service --> Fulfillment
    Service --> Models
    Service -->|"payment.charge() (injected)"| Payments
    Models --> DB
```

### Before → after

| | Before (M2) | After (M3) |
|---|---|---|
| Where the purchase workflow lives | Inside the Flask view `place_order()` | `OrderService.place()` in `ordering.py` |
| `routes/checkout.py` | 105 lines, workflow + HTTP | 79 lines, translation only |
| Entry points | 1 (web form) | 2 (web form, marketplace JSON) |
| Payment | `FakePaymentProcessor()` created inside the workflow | Chosen by the entry point and passed to the service |
| Can the workflow run without HTTP? | No | Yes (`tests/test_ordering_service.py`) |
| Duplicate protection | None | Lookup by `(source, external_order_id)` + DB unique constraint |

## 6. Boundaries and dependency direction

**New boundary:** `ordering.py` is the core. It does not import Flask, `request`, `session`, `flash` or the payment classes. It depends only on the fulfillment catalog, the models and a SQLAlchemy session.

**Direction:** entry points → core → models / fulfillment. The core never depends on an entry point. Payment is the one place where the direction is inverted on purpose: the core calls `payment.charge()` on whatever object it receives, and the entry point decides which one. That is why the marketplace can skip charging without the service knowing the marketplace exists.

**Enforced by a test:** `test_ordering_module_does_not_depend_on_flask` parses `ordering.py` and fails if it imports Flask.

**Unchanged boundaries:** catalog, cart, orders views, fulfillment catalog and the session cart stay as they were. The cart is still storefront-only; marketplace orders arrive with their own lines.

## 7. Duplicated knowledge

**Removed:**
- The purchase sequence (validate → stock → totals → pay → persist → decrement) now exists once, in `OrderService.place()`, instead of once per entry point.
- The stock rule, total calculation, fulfillment price and address rule, and `OrderItem` price snapshot are shared by both channels.

**Deliberately retained:**
- **Error translation is per entry point.** The web shows "Not enough stock for X" and redirects to the cart; the API returns `409 {"error": "not enough stock", "sku": ...}`. Each channel speaks its own language, so this is not duplicated policy.
- **Input parsing is per entry point.** Form fields and JSON have different shapes and validation needs.
- **`checkout_form()` still computes the displayed subtotal** from the cart for the page. The amount actually charged is calculated by the service. We kept this because the form page is presentation only, but it is listed as debt below.

## 8. Persistence and idempotency

- `Order.source` defaults to `"storefront"`. `Order.external_order_id` is `NULL` for storefront orders.
- A unique constraint `uq_orders_source_external_id` on `(source, external_order_id)` makes the database reject a second marketplace order with the same ID. `NULL`s never collide, so storefront orders are not affected.
- `OrderService.place()` first looks up `(source, external_order_id)`. If the order exists, it returns it with `created=False` **before** validating, checking stock or charging. The API answers `200` with the same `order_id`.
- If two identical requests race past the lookup, the second commit hits the unique constraint. The service catches the `IntegrityError`, rolls back, and returns the order that won.
- Order, items and stock decrement are still written in **one commit**, so a rejected request saves nothing.

**Manual evidence (local app):**

| Request | Response |
|---|---|
| POST `MKT-1001` (2 × Monstera, 1 × Pothos, express) | `201`, `order_id: 1`, `total_cents: 152600`, `payment_reference: prepaid_MKT-1001` |
| Same POST again | `200`, `created: false`, `order_id: 1` |
| POST `MKT-1002` with 99 Monsteras | `409 {"error": "not enough stock", "sku": "PLANT-100"}` |
| `orders` table | 1 row: `marketplace / MKT-1001 / express / 152600` |
| Stock | Monstera 8 → 6, Pothos 20 → 19 (decremented once) |

> Schema changed: run `python reset_db.py && python seed.py` on existing local databases.

## 9. Tests and CI

The full suite has **112 tests** and runs on every push and pull request in GitHub Actions.

| File | Tests | What it proves |
|---|---|---|
| `test_order_source.py` | 6 | Columns exist, storefront default, unique constraint per source |
| `test_payments.py` | 6 (7 cases) | Both methods fit `PaymentMethod`; prepaid never calls the processor |
| `test_ordering_service.py` | 9 (16 cases) | Service without HTTP: happy path, merged SKUs, idempotency (one charge, one decrement), every invalid request saves and charges nothing, pickup, declined payment, no Flask import |
| `test_marketplace_api.py` | 8 (17 cases) | 201 / 200 / 400 / 409 / 422, no card charge, pickup, default method, history shows the marketplace order, storefront still charges afterwards |
| Tests from M1 and M2 (`test_cart*`, `test_catalog`, `test_checkout*`, `test_fulfillment*`, `test_orders`) | 66 | Passed **without changes** after the refactor, so storefront behaviour is preserved |

## 10. Trade-offs

**What we gained**
- One purchase workflow for both channels. A new channel (another marketplace, an admin tool) only needs a small adapter.
- The workflow can be tested without HTTP, which is faster and makes the failure paths explicit.
- Charging is a choice made at the edge, so "already paid" needed no special case in the core.
- Idempotency is guaranteed by the database, not just by a check in code.

**What it costs**
- One more module (`ordering.py`, 181 lines) and a set of error classes that entry points must translate.
- To read a purchase end to end, you now open two files (route + service) instead of one.
- The service re-reads products by SKU even for storefront carts that already loaded them: one extra query per line.

## 11. Remaining technical debt

1. **No authentication on the marketplace API.** Anyone who can reach the URL can create orders. A real integration needs an API key or signed requests.
2. **Totals use our catalog prices**, not the amounts the marketplace charged. The payload has no prices, so we assume the marketplace sells at our prices. If that changes, the request needs prices and the service needs a rule for which one wins.
3. **A repeated ID with different content is not detected.** The original order is returned and the new content is ignored silently. A stricter integration would compare the payload and answer `409`.
4. **Charge before commit (M1 O4) is still there.** For the storefront, a failed commit after a successful charge leaves a charge without an order. Marketplace orders are not affected because they are not charged.
5. **No stock reservation or locking (M1 O4).** Two simultaneous orders for the last unit could both pass the stock check.
6. **The checkout page computes its own displayed total** (see section 7).
7. **No migrations.** Every schema change requires a local database reset.

## 12. Git workflow

| PR | Part | Author |
|---|---|---|
| #10 | `source` + `external_order_id` with unique constraint | Fernando Gallardo |
| #11 | `OrderService` and storefront refactor | Yair Emmanuel Arias Madera |
| #12 | `PaymentMethod` and `MarketplacePrepaid` | Luis Daniel |
| #13 | Marketplace API, order views and tests | Yair Emmanuel Arias Madera |
| this PR | `docs/milestone-3.md` | Yair Emmanuel Arias Madera |

Each PR ran CI before merging, and each one builds on the previous one.

## 13. AI use

- **Tools:** Claude (Anthropic) as a coding and writing assistant.
- **What it helped with:** proposing the split into service, payment method and entry points; drafting `ordering.py`, the marketplace route and their tests; running the manual API demo; drafting this document.
- **What the team reviewed and decided:** chose the design over the alternatives in section 4; split the work into PRs and owners; checked that the existing M1/M2 tests still pass without changes; ran the marketplace flow (create, repeat, out of stock) and checked the database; reviewed the trade-offs and the remaining debt and decided not to add authentication or price reconciliation in this milestone.
