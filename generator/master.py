"""Master / reference data. Everything here is FICTIONAL.

Product constants (density, mix ratio) and prices are invented placeholders,
not properties of any real retardant product.
"""
import datetime as dt

from common import START, ds, ts

BASES = [  # base_id, code, name, region
    (1, "KVB", "Kestrel Valley Air Tanker Base", "NORTH"),
    (2, "IWF", "Ironwood Flats Air Tanker Base", "NORTH"),
    (3, "SBR", "Sable Ridge Air Tanker Base", "CENTRAL"),
    (4, "JNH", "Juniper Hollow Air Tanker Base", "CENTRAL"),
    (5, "TMP", "Tamarack Point Air Tanker Base", "SOUTH"),
    (6, "OHM", "Owlhead Mesa Air Tanker Base", "SOUTH"),
]

PRODUCTS = [  # product_id, code, name, lb_per_gal, water_gal_per_conc_gal
    (1, "RX-100", "RX-100 Liquid Concentrate", 11.20, 5.00),
    (2, "RX-200", "RX-200 Liquid Concentrate", 10.80, 4.50),
    (3, "RX-HV", "RX-HV High-Viscosity Concentrate", 11.60, 6.00),
]

SUPPLIERS = [  # supplier_id, code, name, terms, invoicing mode, unit, carriers
    (1, "ELC", "Emberline Chemical Co.", 30, "per_delivery", "GAL", ["Sagebrush Freight", "Westline Tank Lines"]),
    (2, "RCS", "Redcap Supply LLC", 45, "per_delivery", "GAL", ["Basin Bulk Carriers"]),
    (3, "HDF", "High Desert Fire Products Inc.", 30, "per_delivery", "GAL", ["Westline Tank Lines"]),
    (4, "CBL", "Canyon Bulk Logistics", 30, "consolidated", "LB", ["Canyon Bulk Logistics Fleet"]),
]

# Which base stocks which product, from whom. One pair starts mid-period.
PAIRS = [  # base_id, product_id, supplier_id, pair capacity (conc gal), start date, demand weight
    (1, 1, 1, 18000, START, 1.0),
    (2, 1, 2, 18000, START, 0.8),
    (2, 2, 3, 12000, START, 0.6),
    (3, 2, 3, 15000, START, 0.8),
    (4, 1, 1, 16000, START, 0.9),
    (5, 3, 4, 40000, START, 1.3),
    (6, 1, 2, 14000, START, 1.0),
    (6, 3, 4, 9000, dt.date(2026, 5, 15), 0.4),
]

# Effective-dated contract prices: supplier, product, uom, [(from, to, price)]
CONTRACTS = [
    (1, 1, "GAL", [("2025-01-01", "2025-12-31", 3.2150), ("2026-01-01", None, 3.3275)]),
    (2, 1, "GAL", [("2025-01-01", "2025-12-31", 3.1890), ("2026-01-01", "2026-06-30", 3.2845),
                   ("2026-07-01", None, 3.3465)]),
    (3, 2, "GAL", [("2025-01-01", "2025-12-31", 3.4425), ("2026-01-01", None, 3.5530)]),
    (4, 3, "LB",  [("2025-01-01", "2025-12-31", 0.3085), ("2026-01-01", None, 0.3172)]),
]

FLEET = {  # base_id: {type: count}
    1: {"SEAT": 2, "LAT": 2}, 2: {"SEAT": 2, "LAT": 2, "VLAT": 1}, 3: {"SEAT": 2, "LAT": 1},
    4: {"SEAT": 2, "LAT": 2}, 5: {"SEAT": 1, "LAT": 2, "VLAT": 2}, 6: {"SEAT": 3, "LAT": 1},
}
AIRCRAFT_CAP = {"SEAT": 800, "LAT": 3000, "VLAT": 9000}   # fictional mixed-gal capacities
AIRCRAFT_TYPE_WEIGHT = {"SEAT": 0.5, "LAT": 0.4, "VLAT": 0.1}

FIRST = ["Avery", "Jordan", "Morgan", "Riley", "Casey", "Quinn", "Rowan", "Emerson", "Harper", "Parker",
         "Reese", "Sawyer", "Hayden", "Logan", "Dakota", "Skyler", "Finley", "Elliot", "Marlowe", "Tatum",
         "Arden", "Blake", "Cameron", "Devon", "Ellis", "Jules", "Kendall", "Lane", "Micah", "Noel"]
LAST = ["Halvorsen", "Okafor", "Brennan", "Castellan", "Nakamura", "Whitfield", "Delacroix", "Sorensen",
        "Abernathy", "Quintero", "Lindqvist", "Fairbanks", "Arroyo", "Thorne", "Kowalczyk", "Pemberton",
        "Ashdown", "Valdane", "Merriweather", "Stroud", "Okonkwo", "Barlowe", "Calloway", "Tennant"]

STATUS_CODES = [
    ("PO", "OPEN", "Ordered; receiving not complete", 0), ("PO", "CLOSED", "All lines received", 1),
    ("PO", "CANCELLED", "Order cancelled", 1),
    ("SHIPMENT", "IN_TRANSIT", "Shipped, not yet received", 0), ("SHIPMENT", "DELIVERED", "Received at base", 1),
    ("SHIPMENT", "CANCELLED", "Shipment cancelled", 1),
    ("RECEIPT", "POSTED", "Receipt posted to inventory", 1),
    ("RECEIPT", "REVERSED", "Receipt reversed (entry error); excluded from inventory", 1),
    ("LOAD", "COMPLETED", "Load delivered to aircraft", 1), ("LOAD", "CANCELLED", "Ticket voided; nothing loaded", 1),
    ("INVOICE", "RECEIVED", "Received by AP, not yet approved", 0), ("INVOICE", "APPROVED", "Approved for payment", 0),
    ("INVOICE", "ON_HOLD", "Payment held pending review", 0), ("INVOICE", "PAID", "Paid in full", 1),
    ("INVOICE", "VOID", "Voided", 1),
    ("AIRCRAFT", "AVAILABLE", "Available for dispatch", 0), ("AIRCRAFT", "ASSIGNED", "Assigned to incident", 0),
    ("AIRCRAFT", "OUT_OF_SERVICE", "Unavailable (maintenance)", 0),
    ("EXCEPTION", "OPEN", "Not yet reviewed", 0), ("EXCEPTION", "IN_REVIEW", "Under review", 0),
    ("EXCEPTION", "RESOLVED", "Confirmed and corrected", 1), ("EXCEPTION", "FALSE_POSITIVE", "Not an error", 1),
]


def build_master(rng):
    T = {}
    T["bases"] = []
    for bid, code, name, region in BASES:
        cap = sum(p[3] for p in PAIRS if p[0] == bid)
        T["bases"].append(dict(base_id=bid, base_code=code, base_name=name, region=region,
                               conc_capacity_gal=float(cap), is_active=1))
    T["products"] = [dict(product_id=p, product_code=c, product_name=n, lb_per_gal=lb,
                          water_gal_per_conc_gal=r, is_active=1) for p, c, n, lb, r in PRODUCTS]
    T["suppliers"] = [dict(supplier_id=s, supplier_code=c, supplier_name=n, payment_terms_days=t, is_active=1)
                      for s, c, n, t, *_ in SUPPLIERS]

    T["contract_prices"] = []
    cid = 0
    for sid, pid, uom, periods in CONTRACTS:
        scode = SUPPLIERS[sid - 1][1]
        for f, t, price in periods:
            cid += 1
            T["contract_prices"].append(dict(
                contract_price_id=cid, supplier_id=sid, product_id=pid,
                contract_number=f"C-{scode}-{f[:4]}", price_uom=uom, unit_price=price,
                effective_from=f, effective_to=t))

    # Personnel: fictional generated names, unique.
    names = [f"{f} {l}" for f in FIRST for l in LAST]
    rng.shuffle(names)
    T["personnel"] = []
    pid = 0

    def add(role, base):
        nonlocal pid
        pid += 1
        start = dt.date(2019, 1, 1) + dt.timedelta(days=rng.randint(0, 5 * 365))
        T["personnel"].append(dict(person_id=pid, employee_code=f"E{1000 + pid}", full_name=names[pid],
                                   role_code=role, home_base_id=base, active_from=ds(start), active_to=None))
        return pid
    for bid, *_ in BASES:
        add("BASE_MGR", bid)
        for _ in range(2):
            add("RECEIVER", bid)
        for _ in range(3):
            add("LOADER", bid)
    for role, n in (("BUYER", 2), ("AP_CLERK", 3), ("AP_APPROVER", 2)):
        for _ in range(n):
            add(role, None)

    # Aircraft (status filled in after the simulation knows the last load).
    T["aircraft"] = []
    aid, tail = 0, 100
    for bid in sorted(FLEET):
        for typ, n in FLEET[bid].items():
            for _ in range(n):
                aid += 1
                tail += 1
                T["aircraft"].append(dict(aircraft_id=aid, tail_number=f"XT-{tail}", aircraft_type=typ,
                                          max_load_mixed_gal=float(AIRCRAFT_CAP[typ]), status_code="AVAILABLE",
                                          status_updated_at=ts(dt.datetime(2026, 9, 30, 12, 0)),
                                          _home_base=bid))
    T["status_codes"] = [dict(entity_name=e, status_code=c, description=d, is_terminal=t)
                         for e, c, d, t in STATUS_CODES]
    return T


def people(T, role, base=None):
    return [p["person_id"] for p in T["personnel"]
            if p["role_code"] == role and (base is None or p["home_base_id"] == base)]


def contract_price(T, supplier_id, product_id, on_date: str):
    for c in T["contract_prices"]:
        if (c["supplier_id"] == supplier_id and c["product_id"] == product_id
                and c["effective_from"] <= on_date
                and (c["effective_to"] is None or on_date <= c["effective_to"])):
            return c
    raise ValueError(f"no contract price for supplier {supplier_id} product {product_id} on {on_date}")
