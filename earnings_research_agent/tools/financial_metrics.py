"""Shared canonical financial metrics and SEC XBRL aliases."""

# Curated core US-GAAP metrics kept small and high-signal for demo analysis.
# Priority order per canonical metric avoids double-counting alternate tags.
CORE_US_GAAP_TAGS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ),
    "cost_of_revenue": ("CostOfRevenue", "CostOfGoodsAndServicesSold"),
    "gross_profit": ("GrossProfit",),
    "operating_income": ("OperatingIncomeLoss",),
    "net_income": ("NetIncomeLoss",),
    "diluted_eps": ("EarningsPerShareDiluted",),
    "total_assets": ("Assets",),
    "total_liabilities": ("Liabilities",),
    "stockholders_equity": ("StockholdersEquity",),
    "cash_and_equivalents": ("CashAndCashEquivalentsAtCarryingValue",),
    "long_term_debt": ("LongTermDebtNoncurrent", "LongTermDebt"),
    "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capital_expenditures": ("PaymentsToAcquirePropertyPlantAndEquipment",),
}

# Precomputed tag -> canonical metric lookup
TAG_TO_METRIC: dict[str, str] = {
    tag: metric for metric, tags in CORE_US_GAAP_TAGS.items() for tag in tags
}


def canonical_metric(value: str) -> str:
    """Resolve only curated canonical names and known tags, never fuzzy guesses."""
    normalized = value.strip().casefold()
    aliases = {name.casefold(): name for name in CORE_US_GAAP_TAGS}
    aliases.update({tag.casefold(): metric for tag, metric in TAG_TO_METRIC.items()})
    if normalized not in aliases:
        raise ValueError(f"Unsupported financial metric: {value}")
    return aliases[normalized]
