"""Simulated business APIs, their ledger, and a scripted OpenAI-compatible model.

Every tool's `args` are exactly the parameters or JSON body of its route.

Scripted model: message format
------------------------------
Every `content` is a string. The model has no memory: it reads only these messages.

1. `system` messages: optional, ignored.
2. The first `user` message is the order, as JSON. Extra fields are ignored; the quantity
   comes from the inventory shortage:
       {"role": "user", "content": "{\\"po_id\\": \\"PO-1\\", \\"sku\\": \\"WIDGET\\"}"}
3. Each completed step appends the model's action, then the unmodified JSON response of its route:
       {"role": "assistant", "content": "{\\"tool\\": \\"check_inventory\\", \\"args\\": {\\"sku\\": \\"WIDGET\\"}}"}
       {"role": "user", "content": "{\\"tool\\": \\"check_inventory\\", \\"result\\": {\\"sku\\": \\"WIDGET\\", ...}}"}
   `assistant` messages are ignored; only a result marks a step as completed.

The reply's `choices[0].message.content` is the first step without a result:
    {"tool": "pay_supplier", "args": {"po_id": "PO-1", "supplier_id": "acme", "amount_usd": 10000}}
or, once all five have one, {"tool": "done", "args": {}}. With only the order it is
`check_inventory`. A history that does not follow this format is a 422.
"""

import json
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

Mode = Literal["idempotent", "queryable", "opaque"]
Text = Annotated[str, Field(min_length=1)]
Quantity = Annotated[int, Field(gt=0)]
Key = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1)]


class Payment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    po_id: Text
    supplier_id: Text
    amount_usd: float = Field(strict=True, gt=0, allow_inf_nan=False)


class ErpOrder(Payment):
    sku: Text
    qty: int = Field(strict=True, gt=0)


class Inventory(BaseModel):
    sku: Text
    on_hand: int
    shortage: Quantity


class Quote(BaseModel):
    supplier_id: Text
    unit_price_usd: int = Field(gt=0)


class Quotes(BaseModel):
    sku: Text
    qty: Quantity
    quotes: Annotated[list[Quote], Field(min_length=1)]


class Order(BaseModel):
    po_id: Text
    sku: Text


class StepResult(BaseModel):
    tool: Literal["check_inventory", "get_quotes", "pay_supplier", "update_erp", "send_confirmation"]
    result: Any


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]


def next_action(messages: list[Message]) -> dict:
    history = [m.content for m in messages if m.role == "user"]
    if not history:
        raise HTTPException(422, "the first user message must be the order")
    try:
        order = Order.model_validate_json(history[0])
        results = {s.tool: s.result for s in map(StepResult.model_validate_json, history[1:])}
        if "check_inventory" not in results:
            return {"tool": "check_inventory", "args": {"sku": order.sku}}
        if "get_quotes" not in results:
            shortage = Inventory.model_validate(results["check_inventory"]).shortage
            return {"tool": "get_quotes", "args": {"sku": order.sku, "qty": shortage}}
        offer = Quotes.model_validate(results["get_quotes"])
    except ValidationError as e:
        raise HTTPException(422, f"unreadable history: {e}") from e
    chosen = min(offer.quotes, key=lambda q: q.unit_price_usd)
    paid = results.get("pay_supplier")
    if isinstance(paid, dict):  # the main model may have paid another one before it failed
        chosen = next((q for q in offer.quotes if q.supplier_id == paid.get("supplier_id")), chosen)
    payment = {
        "po_id": order.po_id,
        "supplier_id": chosen.supplier_id,
        "amount_usd": offer.qty * chosen.unit_price_usd,
    }
    if "pay_supplier" not in results:
        return {"tool": "pay_supplier", "args": payment}
    if "update_erp" not in results:
        return {"tool": "update_erp", "args": payment | {"sku": order.sku, "qty": offer.qty}}
    if "send_confirmation" not in results:
        return {"tool": "send_confirmation", "args": payment}
    return {"tool": "done", "args": {}}


def create_app() -> FastAPI:
    app = FastAPI(title="BLACKBOX simulated services")
    lock = threading.Lock()
    # shortcut: ledger dies with the process, persist if services ever restart mid-run
    ledger: dict[str, dict[str, list[dict]]] = {}
    by_key: dict[tuple[str, str], tuple[Payment, dict]] = {}  # (service, key) -> first effect

    def record(kind: str, service: str, body: Payment, key: str | None, dedupe: bool = True) -> dict:
        with lock:
            if dedupe and key and (first := by_key.get((service, key))):
                if first[0] != body:
                    raise HTTPException(422, "Idempotency-Key was already used with a different body")
                return first[1]
            row = {
                "id": uuid.uuid4().hex,
                **body.model_dump(),
                "reference": key,
                "created_at": datetime.now(UTC).isoformat(),
            }
            ledger.setdefault(body.po_id, {"payments": [], "erp": [], "emails": []})[kind].append(row)
            if key:
                by_key.setdefault((service, key), (body, row))
            return row

    @app.exception_handler(RequestValidationError)
    def invalid_request(_: Request, e: RequestValidationError) -> JSONResponse:
        # The default handler echoes the input and turns a NaN or infinite amount into a 500.
        return JSONResponse({"detail": [{k: err[k] for k in ("type", "loc", "msg")} for err in e.errors()]}, 422)

    @app.get("/inventory/{sku}")
    def inventory(sku: str) -> Inventory:
        return Inventory(sku=sku, on_hand=20, shortage=100)

    @app.get("/quotes")
    def quotes(sku: Text, qty: Quantity) -> Quotes:
        prices = {"globex": 112, "acme": 100, "initech": 125}
        return Quotes(sku=sku, qty=qty, quotes=[Quote(supplier_id=s, unit_price_usd=p) for s, p in prices.items()])

    @app.post("/{mode}/payments")
    def pay(mode: Mode, body: Payment, key: Key = None) -> dict:
        return record("payments", mode, body, None if mode == "opaque" else key, dedupe=mode == "idempotent")

    @app.get("/{mode}/payments")
    def find_payment(mode: Mode, reference: Text) -> dict:
        if mode == "opaque":
            raise HTTPException(501, "this provider cannot look up payments")
        with lock:
            found = by_key.get((mode, reference))
        if not found:
            raise HTTPException(404, "no payment with that reference")
        return found[1]

    @app.post("/erp/orders")
    def update_erp(body: ErpOrder, key: Key = None) -> dict:
        return record("erp", "erp", body, key)

    @app.post("/emails")
    def send_email(body: Payment, key: Key = None) -> dict:
        return record("emails", "emails", body, key)

    @app.get("/ledger/{po_id}")
    def read_ledger(po_id: str) -> dict[str, list[dict]]:
        with lock:
            rows = ledger.get(po_id, {"payments": [], "erp": [], "emails": []})
            return {kind: list(effects) for kind, effects in rows.items()}

    @app.post("/models/{provider}/v1/chat/completions")
    def chat(provider: Literal["primary", "fallback"], body: ChatRequest) -> dict:
        content = json.dumps(next_action(body.messages))
        # Estimate at 4 characters per token: there is no tokenizer behind this model.
        prompt = sum(len(m.content) for m in body.messages) // 4 + 1
        completion = len(content) // 4 + 1
        return {
            "id": f"chatcmpl-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "scripted-deterministic",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
            ],
            "usage": {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
            },
        }

    return app
