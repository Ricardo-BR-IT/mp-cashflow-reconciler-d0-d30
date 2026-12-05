import pytest
from decimal import Decimal
from handler import execute_action, handle_webhook

def test_reconcile_settlement_batch_logic():
    """Verifies reconciliation logic with standard transaction data."""
    payload = {
        "merchant_id": "123456789",
        "expected_net_amount": 1463.15,
        "transactions": [
            {"id": "tx_001", "amount": 1000.0, "payment_method": "credit_card", "liberation_cycle": 30, "reported_net": 968.10},
            {"id": "tx_002", "amount": 500.0, "payment_method": "pix", "liberation_cycle": 0, "reported_net": 495.05}
        ]
    }
    result = execute_action("reconcile_settlement_batch", payload, {})
    assert result["status"] == "reconciled"
    assert result["merchant_id"] == "123456789"
    assert result["variance"] == 0.0
    assert result["discrepancy_count"] == 0

def test_calculate_effective_fee_variance_edge_cases():
    """Verifies fee variance calculation for overcharged scenarios."""
    # 1000 gross, 900 net = 10% fee. Expected 30-day credit is 3.19%.
    # Variance should be significant.
    payload = {
        "gross_amount": 1000.0,
        "net_amount": 900.0,
        "liberation_cycle_days": 30
    }
    result = execute_action("calculate_effective_fee_variance", payload, {})
    assert result["is_overcharged"] is True
    assert result["variance_bps"] > 500
    assert result["recommendation"] == "Review liberation settings"

def test_forecast_liquidity_by_liberation_date():
    """Verifies liquidity forecasting across multiple dates."""
    payload = {
        "pending_transactions": [
            {"amount": 1000.0, "method": "pix", "liberation_days": 0, "date_created": "2023-10-27T10:00:00Z"},
            {"amount": 1000.0, "method": "credit_card", "liberation_days": 30, "date_created": "2023-10-27T10:00:00Z"}
        ]
    }
    result = execute_action("forecast_liquidity_by_liberation_date", payload, {})
    timeline = result["forecast_timeline"]
    assert "2023-10-27" in timeline
    assert "2023-11-26" in timeline
    assert result["total_pending_liquidity"] > 1900.0

def test_handle_webhook_approved_payment():
    """Verifies webhook handling for approved payments."""
    payload = {
        "data": {
            "id": "12345",
            "status": "approved",
            "transaction_amount": 1000.0,
            "transaction_details": {"net_received_amount": 968.10}
        }
    }
    result = handle_webhook("payment.updated", payload, {})
    assert result["handled"] is True
    assert result["resource_id"] == "12345"
    assert result["action_taken"] == "fee_variance_check"
    assert result["result"]["is_overcharged"] is False

def test_invalid_action_raises_error():
    """Verifies system resilience against unsupported actions."""
    with pytest.raises(ValueError, match="Unsupported action"):
        execute_action("invalid_action", {}, {})

def test_webhook_unsupported_event():
    """Verifies webhook handling for unsupported event types."""
    result = handle_webhook("unknown.event", {}, {})
    assert result["handled"] is False
    assert result["reason"] == "unsupported_event_type"

def test_reconcile_discrepancy_detection():
    """Verifies that discrepancies are correctly identified."""
    payload = {
        "merchant_id": "999",
        "expected_net_amount": 0.0,
        "transactions": [
            {"id": "bad_tx", "amount": 1000.0, "payment_method": "pix", "reported_net": 0.0}
        ]
    }
    result = execute_action("reconcile_settlement_batch", payload, {})
    assert result["status"] == "discrepancy_found"
    assert result["discrepancy_count"] == 1
    assert result["discrepancies"][0]["tx_id"] == "bad_tx"