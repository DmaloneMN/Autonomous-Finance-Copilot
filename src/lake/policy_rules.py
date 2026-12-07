"""Policy thresholds applied when building Gold tables.

These mirror the sample policies in knowledge/ (variance-thresholds.md, expense-approval.md,
vendor-management.md). When you replace those with real policies, update the numbers here
so the computed exceptions and the policy text the agents read stay consistent.
"""
from __future__ import annotations

# Budget Variance Policy: material if BOTH the percentage and the amount are exceeded.
MATERIAL_VARIANCE_PCT = 10.0
MATERIAL_VARIANCE_USD = 10_000.0
# Unfavourable variance above this percentage for any cost center is escalated to the CFO.
ESCALATION_VARIANCE_PCT = 25.0

# Spend Approval Policy: (lower bound USD, required approver).
APPROVAL_TIERS: list[tuple[float, str]] = [
    (100_000.0, "CFO with signed contract or PO"),
    (25_000.0, "VP Finance"),
    (5_000.0, "Department head"),
    (0.0, "Cost center manager"),
]

# Vendor Management Policy
STANDARD_PAYMENT_TERMS_DAYS = 30
PROFESSIONAL_SERVICES_TERMS_DAYS = 45
EXPIRED_CONTRACT_GRACE_DAYS = 30
VENDOR_CONCENTRATION_PCT = 25.0
FX_EXPOSURE_REVIEW_USD = 100_000.0


def required_approver(amount_usd: float) -> str:
    for lower_bound, approver in APPROVAL_TIERS:
        if amount_usd >= lower_bound:
            return approver
    return APPROVAL_TIERS[-1][1]
