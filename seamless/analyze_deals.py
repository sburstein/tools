#!/usr/bin/env python3
"""
Seamless/Grubhub Deal Analyzer
Finds optimal restaurant + order combos for Morgan Stanley meal credit.

Goal: Maximize food value while keeping out-of-pocket at $0-$5.

Usage:
  python3 analyze_deals.py --file /tmp/seamless_data.json
  echo '<json>' | python3 analyze_deals.py
  python3 analyze_deals.py --file data.json --credit 35 --max-oop 5
"""

import json
import re
import sys
import argparse

# Defaults
MS_CREDIT = 35.00
MAX_OOP = 5.00
NYC_TAX_RATE = 0.08875
GH_PLUS_SERVICE_FEE_RATE = 0.05  # ~5% with GH+
GH_PLUS_DELIVERY_FEE = 0.0
MIN_SERVICE_FEE = 0.50


def parse_promo(promo_text: str) -> dict:
    """Parse a promotion string into structured data."""
    text = promo_text.strip().lower()
    result = {
        "type": "none",
        "value": 0,
        "percent": 0,
        "min_order": 0,
        "description": promo_text.strip(),
        "is_earn_back": False,
        "is_multi_offer": False,
    }

    # "X offers available" — multi-offer, unknown details
    m = re.search(r'(\d+)\s*offers?\s*available', text)
    if m:
        result["type"] = "multi_offer"
        result["is_multi_offer"] = True
        result["value"] = int(m.group(1))  # number of offers
        return result

    # "Earn $X" — future credit, not immediate discount
    m = re.search(r'earn\s*\$(\d+(?:\.\d+)?)', text)
    if m:
        result["type"] = "earn_back"
        result["is_earn_back"] = True
        result["value"] = float(m.group(1))
        return result

    # "$X off $Y+" — immediate discount with minimum
    m = re.search(r'\$(\d+(?:\.\d+)?)\s*off\s*(?:your\s*order\s*of\s*)?\$(\d+(?:\.\d+)?)', text)
    if m:
        result["type"] = "dollar_off"
        result["value"] = float(m.group(1))
        result["min_order"] = float(m.group(2))
        return result

    # "$X off your order" or "$X off" — immediate discount, no minimum
    m = re.search(r'\$(\d+(?:\.\d+)?)\s*off', text)
    if m:
        result["type"] = "dollar_off"
        result["value"] = float(m.group(1))
        result["min_order"] = 0
        return result

    # "X% off $Y+" or "X% off"
    m = re.search(r'(\d+)%\s*off', text)
    if m:
        result["type"] = "percent_off"
        result["percent"] = int(m.group(1))
        m2 = re.search(r'\$(\d+(?:\.\d+)?)', text)
        if m2:
            result["min_order"] = float(m2.group(1))
        return result

    # "Free [item]" — bonus item
    if 'free' in text and any(w in text for w in ['bag', 'item', 'appetizer', 'drink', 'fries', 'side']):
        result["type"] = "free_item"
        result["value"] = 5  # estimated value of free item
        return result

    # "BOGO" — buy one get one
    if 'bogo' in text or 'buy one get one' in text:
        result["type"] = "bogo"
        result["value"] = 5  # estimated savings
        return result

    return result


def estimate_total(subtotal: float, discount: float = 0) -> dict:
    """Calculate estimated total for an order."""
    effective_subtotal = max(subtotal - discount, 0)
    tax = effective_subtotal * NYC_TAX_RATE
    service_fee = max(effective_subtotal * GH_PLUS_SERVICE_FEE_RATE, MIN_SERVICE_FEE) if effective_subtotal > 0 else 0
    total = effective_subtotal + tax + service_fee + GH_PLUS_DELIVERY_FEE
    oop = max(total - MS_CREDIT, 0)

    return {
        "subtotal": round(subtotal, 2),
        "discount": round(discount, 2),
        "effective_subtotal": round(effective_subtotal, 2),
        "tax": round(tax, 2),
        "service_fee": round(service_fee, 2),
        "total": round(total, 2),
        "out_of_pocket": round(oop, 2),
        "credit_used": round(min(total, MS_CREDIT), 2),
        "credit_wasted": round(max(MS_CREDIT - total, 0), 2),
    }


def find_optimal_subtotal(promo: dict) -> tuple[float, float]:
    """Find the optimal subtotal and discount amount to maximize food in the sweet spot.

    Returns (optimal_subtotal, discount_at_that_subtotal).
    Sweet spot: total between MS_CREDIT and MS_CREDIT + MAX_OOP.
    """
    if promo["type"] == "dollar_off":
        discount = promo["value"]
        min_order = promo["min_order"]
        # With a $X off discount, we can order more food for the same total
        # Target: total = MS_CREDIT to MS_CREDIT + MAX_OOP
        # total = (subtotal - discount) * (1 + tax + service) + min_fee_adj
        multiplier = 1 + NYC_TAX_RATE + GH_PLUS_SERVICE_FEE_RATE
        # For OOP = $0: total = MS_CREDIT → effective = (MS_CREDIT - 0.50) / multiplier
        target_effective_low = (MS_CREDIT - MIN_SERVICE_FEE) / multiplier
        # For OOP = MAX_OOP: total = MS_CREDIT + MAX_OOP
        target_effective_high = (MS_CREDIT + MAX_OOP - MIN_SERVICE_FEE) / multiplier
        # subtotal = effective + discount
        target_sub_low = target_effective_low + discount
        target_sub_high = target_effective_high + discount
        # Must meet minimum order
        target_sub_low = max(target_sub_low, min_order)
        # Aim for the middle-high end to maximize food value
        optimal = round(min(target_sub_high, target_sub_low + 3), 2)
        return optimal, discount if optimal >= min_order else 0

    elif promo["type"] == "percent_off":
        pct = promo["percent"] / 100
        min_order = promo["min_order"]
        effective_rate = 1 - pct
        multiplier = effective_rate * (1 + NYC_TAX_RATE + GH_PLUS_SERVICE_FEE_RATE)
        target_sub = (MS_CREDIT + MAX_OOP / 2 - MIN_SERVICE_FEE) / multiplier
        target_sub = max(target_sub, min_order)
        discount = round(target_sub * pct, 2)
        return round(target_sub, 2), discount

    elif promo["type"] in ("free_item", "bogo"):
        # These add value without changing the bill much
        # Just target the sweet spot without a discount
        multiplier = 1 + NYC_TAX_RATE + GH_PLUS_SERVICE_FEE_RATE
        target_effective = (MS_CREDIT + MAX_OOP / 2 - MIN_SERVICE_FEE) / multiplier
        return round(target_effective, 2), 0

    else:
        # No immediate discount (earn_back, multi_offer, none)
        multiplier = 1 + NYC_TAX_RATE + GH_PLUS_SERVICE_FEE_RATE
        # Target total right at credit amount (OOP = $0)
        target_effective = (MS_CREDIT - MIN_SERVICE_FEE) / multiplier
        return round(target_effective, 2), 0


def score_restaurant(restaurant: dict) -> dict:
    """Score and rank a restaurant deal."""
    promo = parse_promo(restaurant.get("promo_text", ""))
    opt_subtotal, discount = find_optimal_subtotal(promo)
    cost = estimate_total(opt_subtotal, discount)

    rating = restaurant.get("rating", 0) or 0
    reviews = restaurant.get("review_count", 0) or 0
    # Rating confidence: full weight at 200+ reviews, scaled below
    rating_confidence = min(reviews / 200, 1.0)
    rating_score = (rating / 5) * rating_confidence

    # === SCORING ===
    # Goal: maximize food value while staying in OOP $0-$5 range

    # 1. OOP penalty: 0 if in range, steep penalty if over
    oop = cost["out_of_pocket"]
    if oop <= MAX_OOP:
        oop_score = 10  # in range = good
    else:
        oop_score = -100  # over budget = disqualified

    # 2. Credit utilization: reward using more of the $35 credit
    credit_util = cost["credit_used"] / MS_CREDIT  # 0 to 1
    util_score = credit_util * 15  # up to 15 points for full utilization

    # 3. Food value: how much food (subtotal) you get
    food_score = opt_subtotal / 10  # roughly 2-4 points

    # 4. Promo value score
    promo_score = 0
    if promo["type"] == "dollar_off":
        promo_score = discount * 2  # immediate savings are great
    elif promo["type"] == "earn_back":
        promo_score = promo["value"] * 1.0  # future credit, still good
    elif promo["type"] == "multi_offer":
        promo_score = promo["value"] * 3  # multi-offer restaurants often have best deals
    elif promo["type"] in ("free_item", "bogo"):
        promo_score = 6  # bonus food
    elif promo["type"] == "percent_off":
        promo_score = discount * 1.5

    # 5. Quality score
    quality_score = rating_score * 8

    # Composite
    total_score = oop_score + util_score + food_score + promo_score + quality_score

    return {
        "name": restaurant.get("name", "Unknown"),
        "cuisine": restaurant.get("cuisine", ""),
        "rating": rating,
        "reviews": reviews,
        "delivery_eta": restaurant.get("delivery_eta", ""),
        "distance": restaurant.get("distance_note", ""),
        "promo_description": promo["description"],
        "promo_type": promo["type"],
        "promo_is_earn_back": promo["is_earn_back"],
        "promo_is_multi_offer": promo["is_multi_offer"],
        "optimal_subtotal": opt_subtotal,
        "discount": discount,
        "estimated_total": cost["total"],
        "out_of_pocket": oop,
        "credit_used": cost["credit_used"],
        "credit_wasted": cost["credit_wasted"],
        "food_value": opt_subtotal,  # what you're getting in menu-price food
        "cost": cost,
        "score": round(total_score, 2),
    }


def format_promo_badge(r: dict) -> str:
    """Format a concise promo badge for display."""
    pt = r["promo_type"]
    desc = r["promo_description"]
    if pt == "dollar_off":
        return f"SAVE ${r['discount']:.0f}"
    elif pt == "earn_back":
        return f"EARN ${r['discount']:.0f} BACK" if r['discount'] else desc
    elif pt == "multi_offer":
        return f"{desc}"
    elif pt == "percent_off":
        return desc
    elif pt in ("free_item", "bogo"):
        return desc
    return "No promo"


def main():
    parser = argparse.ArgumentParser(description="Seamless deal analyzer for MS meal credit")
    parser.add_argument("--file", "-f", help="JSON file with restaurant data")
    parser.add_argument("--credit", type=float, default=35.0, help="Morgan Stanley meal credit amount")
    parser.add_argument("--max-oop", type=float, default=5.0, help="Max out-of-pocket willing to pay")
    parser.add_argument("--format", choices=["table", "json"], default="table")
    args = parser.parse_args()

    global MS_CREDIT, MAX_OOP
    MS_CREDIT = args.credit
    MAX_OOP = args.max_oop

    if args.file:
        with open(args.file) as f:
            restaurants = json.load(f)
    else:
        restaurants = json.load(sys.stdin)

    if not restaurants:
        print("No restaurant data provided.")
        sys.exit(1)

    scored = [score_restaurant(r) for r in restaurants]
    # Split into in-range and over-budget
    in_range = [s for s in scored if s["out_of_pocket"] <= MAX_OOP]
    in_range.sort(key=lambda x: x["score"], reverse=True)

    if args.format == "json":
        print(json.dumps(in_range[:10], indent=2))
        return

    # === TABLE OUTPUT ===
    print(f"\n{'='*85}")
    print(f"  SEAMLESS DEAL FINDER")
    print(f"  MS Credit: ${MS_CREDIT:.2f} | Max OOP: ${MAX_OOP:.2f} | GH+ | Tip: $0")
    print(f"{'='*85}\n")

    if not in_range:
        print("  No deals found in the $0-$5 OOP range.\n")
        over = sorted(scored, key=lambda x: x["out_of_pocket"])
        if over:
            print("  Closest options:\n")
            for r in over[:3]:
                print(f"  {r['name']} — Total ${r['estimated_total']:.2f}, OOP ${r['out_of_pocket']:.2f}")
        return

    # Group: immediate discounts, earn-back, multi-offer, no-promo
    immediate = [r for r in in_range if r["promo_type"] in ("dollar_off", "percent_off", "free_item", "bogo")]
    earn_back = [r for r in in_range if r["promo_is_earn_back"]]
    multi = [r for r in in_range if r["promo_is_multi_offer"]]
    no_promo = [r for r in in_range if r["promo_type"] == "none"]

    def print_section(title, items, max_items=6):
        if not items:
            return
        print(f"  --- {title} ---\n")
        for i, r in enumerate(items[:max_items], 1):
            stars = "*" * int(r["rating"]) if r["rating"] else ""
            oop_display = f"${r['out_of_pocket']:.2f}" if r["out_of_pocket"] > 0 else "FREE"
            wasted = f" ({r['credit_wasted']:.0f} credit unused)" if r["credit_wasted"] > 2 else ""

            print(f"  #{i}  {r['name']}")
            print(f"      {r['cuisine']}  |  {stars} {r['rating']}  ({r['reviews']:,} reviews)  |  ETA: {r['delivery_eta']}  |  {r['distance']}")
            print(f"      PROMO: {r['promo_description']}")
            print(f"      Order ~${r['optimal_subtotal']:.2f} food → Total ${r['estimated_total']:.2f} → OOP: {oop_display}{wasted}")
            print()

    print_section("IMMEDIATE DISCOUNTS (saves $ now)", immediate)
    print_section("EARN-BACK CREDITS ($ for next order)", earn_back)
    print_section("MULTI-OFFER (click in to see deals)", multi)
    if not immediate and not earn_back and not multi:
        print_section("NO PROMO (still in budget)", no_promo, max_items=4)

    print(f"{'─'*85}")
    print(f"  Math: (food - discount) + 8.875% tax + ~5% service fee = total")
    print(f"  OOP = total - ${MS_CREDIT:.2f} credit (if total > credit, else $0)")
    print(f"  GH+: $0 delivery, reduced service fees | Tip excluded")
    print(f"{'─'*85}\n")


if __name__ == "__main__":
    main()
