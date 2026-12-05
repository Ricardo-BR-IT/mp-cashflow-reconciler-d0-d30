# MP-CashFlow-Reconciler-D0-D30 (MERCADOPAGO)

Automates the reconciliation of net settlement amounts by mapping D+0, D+14, and D+30 liberation schedules against gross transaction data to identify fee discrepancies and anticipated liquidity gaps.

- **Live Cloud Console & OAuth Install:** https://www.cronorio.com.br/platform-hub/apps/mercadopago/mp-cashflow-reconciler-d0-d30
- **REST Execution Endpoint:** `https://www.cronorio.com.br/platform-hub/api/mercadopago/mp-cashflow-reconciler-d0-d30/execute`
- **Webhook Receiver:** `https://www.cronorio.com.br/platform-hub/webhooks/mercadopago/mp-cashflow-reconciler-d0-d30`
- **Commercial License (Stripe / PIX):** https://www.cronorio.com.br/venture-studio/apps/mp-cashflow-reconciler-d0-d30/checkout.php?plan=Pro&amount=79

## Run Tests Locally
```bash
pytest test_handler.py -v
```
