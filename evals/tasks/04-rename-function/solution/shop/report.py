from shop import pricing


def daily_report(orders):
    totals = [pricing.compute_total(order) for order in orders]
    return {"orders": len(totals), "revenue": round(sum(totals), 2)}
