import json
import re
import hashlib
import hmac
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from statistics import mean
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

# Constants for Mercado Pago Brazil Fee Structure (Standard Rates)
MP_FEES = {
    "pix": Decimal("0.0099"),
    "debit_card": Decimal("0.0199"),
    "credit_card": {
        0: Decimal("0.0499"),   # D+0 Liberation
        14: Decimal("0.0399"),  # D+14 Liberation
        30: Decimal("0.0319")   # D+30 Liberation
    }
}

def _to_dec(val: Any) -> Decimal:
    """Converts input to Decimal with financial precision."""
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def _validate_cnpj(cnpj: str) -> bool:
    """Validates Brazilian CNPJ using Mod-11 algorithm."""
    cnpj = re.sub(r'\D', '', cnpj)
    if len(cnpj) != 14 or len(set(cnpj)) == 1:
        return False
    for n in [12, 13]:
        weights = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2] if n == 12 else [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        digit = sum(int(cnpj[i]) * weights[i] for i in range(n)) % 11
        if int(cnpj[n]) != (0 if digit < 2 else 11 - digit):
            return False
    return True

def _crc16_ccitt(data: str) -> str:
    """Computes CRC16-CCITT for PIX BRCode integrity checks."""
    poly = 0x1021
    res = 0xFFFF
    for char in data:
        res ^= (ord(char) << 8)
        for _ in range(8):
            if res & 0x8000:
                res = (res << 1) ^ poly
            else:
                res <<= 1
            res &= 0xFFFF
    return hex(res).upper()[2:].zfill(4)

def _get_expected_fee(method: str, amount: Decimal, cycle: int) -> Decimal:
    """Calculates expected MP fee based on payment method and liberation cycle."""
    if method.lower() == "pix":
        return (amount * MP_FEES["pix"]).quantize(Decimal("0.01"))
    if method.lower() == "debit_card":
        return (amount * MP_FEES["debit_card"]).quantize(Decimal("0.01"))
    
    rate = MP_FEES["credit_card"].get(cycle, MP_FEES["credit_card"][30])
    return (amount * rate).quantize(Decimal("0.01"))

async def _call_mp_api(endpoint: str, method: str, tenant_ctx: dict, params: dict = None) -> dict:
    """Optional live API call helper if access_token is present."""
    token = tenant_ctx.get("access_token")
    if not token:
        return {"error": "No access token provided for live sync"}
    
    try:
        import httpx
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=10.0) as client:
            url = f"https://api.mercadopago.com{endpoint}"
            resp = await client.request(method, url, headers=headers, params=params)
            return resp.json()
    except ImportError:
        return {"info": "httpx not installed, skipping live call"}

def execute_action(action: str, payload: dict, tenant_ctx: dict) -> dict:
    """
    Core logic for MP-CashFlow-Reconciler.
    Supports: reconcile_settlement_batch, calculate_effective_fee_variance, forecast_liquidity_by_liberation_date
    """
    merchant_id = payload.get("merchant_id")
    currency = payload.get("currency", "BRL")

    if action == "reconcile_settlement_batch":
        transactions = payload.get("transactions", [])
        expected_net = _to_dec(payload.get("expected_net_amount", 0))
        actual_net = Decimal("0.00")
        discrepancies = []

        for tx in transactions:
            gross = _to_dec(tx.get("amount", 0))
            method = tx.get("payment_method", "credit_card")
            cycle = tx.get("liberation_cycle", 30)
            fee = _get_expected_fee(method, gross, cycle)
            net = gross - fee
            actual_net += net
            
            if _to_dec(tx.get("reported_net", 0)) != net:
                discrepancies.append({"tx_id": tx.get("id"), "diff": float(net - _to_dec(tx.get("reported_net", 0)))})

        variance = actual_net - expected_net
        return {
            "status": "reconciled" if abs(variance) < 0.01 else "discrepancy_found",
            "merchant_id": merchant_id,
            "computed_net_total": float(actual_net),
            "variance": float(variance),
            "discrepancy_count": len(discrepancies),
            "discrepancies": discrepancies,
            "currency": currency,
            "timestamp": datetime.utcnow().isoformat()
        }

    elif action == "calculate_effective_fee_variance":
        gross = _to_dec(payload.get("gross_amount", 0))
        net = _to_dec(payload.get("net_amount", 0))
        cycle = payload.get("liberation_cycle_days", 30)
        
        actual_fee = gross - net
        effective_rate = (actual_fee / gross) if gross > 0 else Decimal(0)
        expected_rate = MP_FEES["credit_card"].get(cycle, MP_FEES["credit_card"][30])
        
        variance_bps = (effective_rate - expected_rate) * 10000
        return {
            "effective_rate": float(effective_rate),
            "expected_rate": float(expected_rate),
            "variance_bps": round(float(variance_bps), 2),
            "is_overcharged": variance_bps > 5, # 5bps threshold
            "recommendation": "Review liberation settings" if variance_bps > 5 else "Fees within margin"
        }

    elif action == "forecast_liquidity_by_liberation_date":
        pending = payload.get("pending_transactions", [])
        forecast = {}
        
        for tx in pending:
            created_at = datetime.fromisoformat(tx.get("date_created").replace("Z", ""))
            cycle = int(tx.get("liberation_days", 30))
            liberation_date = (created_at + timedelta(days=cycle)).date().isoformat()
            
            net = _to_dec(tx.get("amount", 0)) - _get_expected_fee(tx.get("method", "cc"), _to_dec(tx.get("amount", 0)), cycle)
            forecast[liberation_date] = forecast.get(liberation_date, Decimal(0)) + net
            
        return {
            "forecast_timeline": {k: float(v) for k, v in sorted(forecast.items())},
            "total_pending_liquidity": float(sum(forecast.values())),
            "avg_daily_release": float(mean(forecast.values())) if forecast else 0.0
        }

    raise ValueError(f"Unsupported action: {action}")

def handle_webhook(event_type: str, payload: dict, tenant_ctx: dict) -> dict:
    """
    Handles Mercado Pago Webhooks (payment, merchant_order, application_fee).
    """
    data = payload.get("data", payload)
    resource_id = data.get("id")
    
    # Logic for classifying and reacting to MP events
    if event_type in ["payment.created", "payment.updated"]:
        status = data.get("status")
        if status == "approved":
            # Trigger reconciliation for the specific payment
            recon = execute_action("calculate_effective_fee_variance", {
                "gross_amount": data.get("transaction_amount"),
                "net_amount": data.get("transaction_details", {}).get("net_received_amount"),
                "liberation_cycle_days": 30 # Defaulting for webhook
            }, tenant_ctx)
            return {
                "handled": True,
                "event_type": event_type,
                "resource_id": resource_id,
                "action_taken": "fee_variance_check",
                "result": recon
            }
            
    elif event_type == "merchant_order.updated":
        return {
            "handled": True,
            "event_type": event_type,
            "resource_id": resource_id,
            "status": "order_sync_queued"
        }

    return {"handled": False, "event_type": event_type, "reason": "unsupported_event_type"}

if __name__ == "__main__":
    # Example local test
    sample_payload = {
        "merchant_id": "123456789",
        "transactions": [
            {"id": "tx_001", "amount": 1000.0, "payment_method": "credit_card", "liberation_cycle": 30, "reported_net": 968.10},
            {"id": "tx_002", "amount": 500.0, "payment_method": "pix", "liberation_cycle": 0, "reported_net": 495.05}
        ],
        "expected_net_amount": 1463.15
    }
    print(json.dumps(execute_action("reconcile_settlement_batch", sample_payload, {}), indent=2))