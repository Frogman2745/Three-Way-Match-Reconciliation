"""Independent verification of the generated dataset against its ground truth.

Implements the CORRECT audit logic once, in Python (not SQL, so it is not a crib
sheet for Instruction 4), and proves four things:
  1. CLEAN baseline: every correct-logic check returns zero exceptions.
  2. DIFF: dirty DB differs from clean in exactly the logged rows, nowhere else.
  3. DETECTABILITY: every ROOT error is caught by correct logic on the dirty DB.
  4. EXPLAINED: every exception correct logic raises on the dirty DB is a logged
     ROOT or SYMPTOM, so no unlogged error slipped in.
"""
import math
import sqlite3
from collections import defaultdict

from common import (to_gal, qty_tolerance_gal, norm_ref, norm_tail, status_norm, PRICE_TOL, RF_TOL_PCT)

TABLES = ["bases", "products", "suppliers", "contract_prices", "personnel", "aircraft", "status_codes",
          "purchase_orders", "po_lines", "shipments", "manifests", "receipts", "loading_records",
          "inventory_adjustments", "inventory_counts", "invoices", "invoice_lines", "payments"]
PK = {"purchase_orders": "po_id", "po_lines": "po_line_id", "shipments": "shipment_id", "manifests": "manifest_id",
      "receipts": "receipt_id", "loading_records": "load_id", "inventory_adjustments": "adjustment_id",
      "inventory_counts": "count_id", "invoices": "invoice_id", "invoice_lines": "invoice_line_id",
      "payments": "payment_id", "aircraft": "aircraft_id", "bases": "base_id", "products": "product_id",
      "suppliers": "supplier_id", "contract_prices": "contract_price_id", "personnel": "person_id"}
ENTITY_TABLE = {"PURCHASE_ORDER": "purchase_orders", "PO_LINE": "po_lines", "SHIPMENT": "shipments",
                "MANIFEST": "manifests", "RECEIPT": "receipts", "LOAD": "loading_records",
                "INVENTORY_COUNT": "inventory_counts", "INVOICE": "invoices", "INVOICE_LINE": "invoice_lines",
                "PAYMENT": "payments", "AIRCRAFT": "aircraft"}
ENTITY_STATUS = {"purchase_orders": "PO", "shipments": "SHIPMENT", "receipts": "RECEIPT",
                 "loading_records": "LOAD", "invoices": "INVOICE", "aircraft": "AIRCRAFT"}


def load(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return {t: [dict(r) for r in con.execute(f"SELECT * FROM {t}")] for t in TABLES}


class Oracle:
    def __init__(self, D):
        self.D = D
        self.prod = {p["product_id"]: p for p in D["products"]}
        self.tails = {a["tail_number"]: a for a in D["aircraft"]}
        self.po = {p["po_id"]: p for p in D["purchase_orders"]}
        self.pol = {p["po_line_id"]: p for p in D["po_lines"]}
        self.shp_by_bol = {s["bol_number"]: s for s in D["shipments"]}
        self.mf_by_shp = {m["shipment_id"]: m for m in D["manifests"]}
        self.posted = [r for r in D["receipts"] if status_norm(r["status_code"]) == "POSTED"]
        self.posted_by_shp = {r["shipment_id"]: r for r in self.posted if r["shipment_id"]}
        self.po_numbers = {norm_ref(p["po_number"]) for p in D["purchase_orders"]}
        self.inv = {i["invoice_id"]: i for i in D["invoices"]}
        self.lines_by_inv = defaultdict(list)
        for l in D["invoice_lines"]:
            self.lines_by_inv[l["invoice_id"]].append(l)
        self.pays_by_inv = defaultdict(list)
        for p in D["payments"]:
            self.pays_by_inv[p["invoice_id"]].append(p)

    def lb(self, product_id):
        return self.prod[product_id]["lb_per_gal"]

    def rgal(self, r):
        return to_gal(r["qty_received"], r["uom"], self.lb(r["product_id"]))

    def receipt_for_line(self, l):
        s = self.shp_by_bol.get(l["bol_number_ref"])
        return self.posted_by_shp.get(s["shipment_id"]) if s else None

    def live_invoices(self, types=("INVOICE",)):
        return [i for i in self.D["invoices"] if i["invoice_type"] in types and status_norm(i["status_code"]) != "VOID"]

    def contract(self, supplier_id, product_id, day):
        for c in self.D["contract_prices"]:
            if (c["supplier_id"] == supplier_id and c["product_id"] == product_id and c["effective_from"] <= day
                    and (c["effective_to"] is None or day <= c["effective_to"])):
                return c
        return None

    # ---------------------------------------------------------------- checks
    def duplicate_invoices(self):
        flagged = set()
        exact, near = defaultdict(list), defaultdict(list)
        for i in self.live_invoices():
            exact[(i["supplier_id"], norm_ref(i["vendor_invoice_number"]))].append(i)
            sig = frozenset((l["bol_number_ref"], l["product_id"], l["qty_billed"]) for l in self.lines_by_inv[i["invoice_id"]])
            near[(i["supplier_id"], i["header_total"], norm_ref(i["po_number_ref"]), sig)].append(i)
        for groups in (exact, near):
            for g in groups.values():
                for i in sorted(g, key=lambda x: (x["invoice_date"], x["invoice_id"]))[1:]:
                    flagged.add(("INVOICE", i["invoice_id"]))
        return flagged

    def billed_gt_received(self):
        net = defaultdict(float)
        lines_of = defaultdict(list)
        for i in self.live_invoices(("INVOICE", "CREDIT_MEMO")):
            for l in self.lines_by_inv[i["invoice_id"]]:
                net[l["bol_number_ref"]] += to_gal(l["qty_billed"], l["uom"], self.lb(l["product_id"]))
                lines_of[l["bol_number_ref"]].append(l)
        flagged = set()
        for bol, billed in net.items():
            s = self.shp_by_bol.get(bol)
            r = self.posted_by_shp.get(s["shipment_id"]) if s else None
            received = self.rgal(r) if r else 0.0
            if billed - received > qty_tolerance_gal(received):
                for l in lines_of[bol]:
                    if l["qty_billed"] > 0:
                        flagged.add(("INVOICE_LINE", l["invoice_line_id"]))
        return flagged

    def _unit_ratio(self, a, b, product_id):
        if not a or not b or a <= 0 or b <= 0:
            return False
        x, k = math.log(a / b), math.log(self.lb(product_id))
        return abs(x - k) < 0.1 or abs(x + k) < 0.1

    def uom_mismatch(self):
        flagged = set()
        for r in self.posted:
            m = self.mf_by_shp.get(r["shipment_id"])
            if m and m["declared_qty"] is not None and m["declared_uom"]:
                if self._unit_ratio(self.rgal(r), to_gal(m["declared_qty"], m["declared_uom"], self.lb(r["product_id"])),
                                    r["product_id"]):
                    flagged.add(("RECEIPT", r["receipt_id"]))
        for i in self.live_invoices():
            for l in self.lines_by_inv[i["invoice_id"]]:
                r = self.receipt_for_line(l)
                if r and self._unit_ratio(to_gal(l["qty_billed"], l["uom"], self.lb(l["product_id"])), self.rgal(r),
                                          l["product_id"]):
                    flagged.add(("INVOICE_LINE", l["invoice_line_id"]))
        return flagged

    def receipt_vs_manifest(self):
        flagged = set()
        for r in self.posted:
            m = self.mf_by_shp.get(r["shipment_id"])
            if m and m["declared_qty"] is not None and m["declared_uom"]:
                declared = to_gal(m["declared_qty"], m["declared_uom"], self.lb(r["product_id"]))
                if abs(self.rgal(r) - declared) > qty_tolerance_gal(declared):
                    flagged.add(("RECEIPT", r["receipt_id"]))
        return flagged

    def load_over_capacity(self):
        flagged = set()
        for l in self.D["loading_records"]:
            a = self.tails.get(norm_tail(l["aircraft_tail"]))
            if status_norm(l["status_code"]) == "COMPLETED" and a and l["mixed_gal_loaded"] > a["max_load_mixed_gal"]:
                flagged.add(("LOAD", l["load_id"]))
        return flagged

    def received_without_po(self):
        return {("RECEIPT", r["receipt_id"]) for r in self.posted if r["po_line_id"] is None}

    def date_order(self):
        flagged = set()
        first_rcv = {}
        for r in self.posted:
            if r["po_line_id"]:
                po_id = self.pol[r["po_line_id"]]["po_id"]
                first_rcv[po_id] = min(first_rcv.get(po_id, "9999"), r["received_at"][:10])
        for po_id, d in first_rcv.items():
            if self.po[po_id]["order_date"] > d:
                flagged.add(("PURCHASE_ORDER", po_id))
        for i in self.live_invoices():
            for l in self.lines_by_inv[i["invoice_id"]]:
                r = self.receipt_for_line(l)
                if r and i["invoice_date"] < r["received_at"][:10]:
                    flagged.add(("INVOICE", i["invoice_id"]))
        for p in self.D["payments"]:
            if p["payment_date"] < self.inv[p["invoice_id"]]["invoice_date"]:
                flagged.add(("PAYMENT", p["payment_id"]))
        return flagged

    def running_balance(self):
        """Book balance per base+product from the opening count; a load that drives it negative is flagged."""
        opening, events = {}, defaultdict(list)
        for c in sorted(self.D["inventory_counts"], key=lambda c: c["counted_at"]):
            opening.setdefault((c["base_id"], c["product_id"]), (c["counted_at"], c["qty_conc_gal"]))
        for r in self.posted:
            events[(r["base_id"], r["product_id"])].append((r["received_at"], 0, self.rgal(r), None))
        for a in self.D["inventory_adjustments"]:
            events[(a["base_id"], a["product_id"])].append((a["adjusted_at"], 1, a["qty_conc_gal"], None))
        for l in self.D["loading_records"]:
            if status_norm(l["status_code"]) == "COMPLETED":
                conc = l["mixed_gal_loaded"] / (1 + self.prod[l["product_id"]]["water_gal_per_conc_gal"])
                events[(l["base_id"], l["product_id"])].append((l["loaded_at"], 2, -conc, l["load_id"]))
        flagged, minima = set(), {}
        for pair, evs in events.items():
            bal = opening.get(pair, (None, 0.0))[1]
            low = bal
            for _, _, q, load_id in sorted(evs, key=lambda e: (e[0], e[1])):
                bal += q
                low = min(low, bal)
                if load_id is not None and bal < -5:
                    flagged.add(("LOAD", load_id))
            minima[pair] = low
        return flagged, minima

    def manifests(self):
        flagged = set()
        for s in self.D["shipments"]:
            if status_norm(s["status_code"]) == "DELIVERED" and s["shipment_id"] not in self.mf_by_shp:
                flagged.add(("SHIPMENT", s["shipment_id"]))
        for m in self.D["manifests"]:
            if (m["declared_qty"] is None or m["declared_uom"] is None or m["product_code_ref"] is None
                    or norm_ref(m["po_number_ref"]) not in self.po_numbers):
                flagged.add(("MANIFEST", m["manifest_id"]))
        return flagged

    def orphan_loads(self):
        stocked = {(r["base_id"], r["product_id"]) for r in self.posted}
        return {("LOAD", l["load_id"]) for l in self.D["loading_records"]
                if norm_tail(l["aircraft_tail"]) not in self.tails or (l["base_id"], l["product_id"]) not in stocked}

    def statuses(self):
        valid = defaultdict(set)
        for s in self.D["status_codes"]:
            valid[s["entity_name"]].add(s["status_code"])
        flagged = set()
        ent = {"purchase_orders": "PURCHASE_ORDER", "shipments": "SHIPMENT", "receipts": "RECEIPT",
               "loading_records": "LOAD", "invoices": "INVOICE", "aircraft": "AIRCRAFT"}
        for t, e in ENTITY_STATUS.items():
            for row in self.D[t]:
                if row["status_code"] not in valid[e]:
                    flagged.add((ent[t], row[PK[t]]))
        open_line = {p["po_id"] for p in self.D["po_lines"] if not p["receipt_complete"]}
        for p in self.D["purchase_orders"]:
            if status_norm(p["status_code"]) == "CLOSED" and p["po_id"] in open_line:
                flagged.add(("PURCHASE_ORDER", p["po_id"]))
        for i in self.D["invoices"]:
            paid = sum(p["amount_paid"] for p in self.pays_by_inv[i["invoice_id"]])
            if status_norm(i["status_code"]) == "PAID" and not self.pays_by_inv[i["invoice_id"]]:
                flagged.add(("INVOICE", i["invoice_id"]))
            if (status_norm(i["status_code"]) != "PAID" and i["header_total"] > 0
                    and paid >= i["header_total"] - 0.01):
                flagged.add(("INVOICE", i["invoice_id"]))
        last = {}
        for l in self.D["loading_records"]:
            t = norm_tail(l["aircraft_tail"])
            if status_norm(l["status_code"]) == "COMPLETED" and t in self.tails:
                last[t] = max(last.get(t, ""), l["loaded_at"])
        for t, a in self.tails.items():
            if last.get(t, "") > a["status_updated_at"]:
                flagged.add(("AIRCRAFT", a["aircraft_id"]))
        return flagged

    def price(self):
        credited = set()
        for i in self.live_invoices(("CREDIT_MEMO",)):
            for l in self.lines_by_inv[i["invoice_id"]]:
                credited.add((l["bol_number_ref"], l["product_id"], -l["qty_billed"]))
        flagged = set()
        for i in self.live_invoices():
            for l in self.lines_by_inv[i["invoice_id"]]:
                if (l["bol_number_ref"], l["product_id"], l["qty_billed"]) in credited:
                    continue
                r = self.receipt_for_line(l)
                if not r:
                    continue
                c = self.contract(i["supplier_id"], l["product_id"], r["received_at"][:10])
                pl = self.pol.get(r["po_line_id"]) if r["po_line_id"] else None
                expected = pl["unit_price"] if pl and pl["fixed_price"] else c["unit_price"]
                lb = self.lb(l["product_id"])
                p = l["unit_price"]
                if l["uom"] != c["price_uom"]:
                    p = p / lb if l["uom"] == "GAL" else p * lb
                if abs(p - expected) > PRICE_TOL + 1e-9:
                    flagged.add(("INVOICE_LINE", l["invoice_line_id"]))
        return flagged

    def rollforward(self):
        out = []
        counts = defaultdict(list)
        for c in self.D["inventory_counts"]:
            counts[(c["base_id"], c["product_id"])].append(c)
        for pair, cs in counts.items():
            cs.sort(key=lambda c: c["counted_at"])
            for c0, c1 in zip(cs, cs[1:]):
                lo, hi = c0["counted_at"], c1["counted_at"]
                recv = sum(self.rgal(r) for r in self.posted
                           if (r["base_id"], r["product_id"]) == pair and lo < r["received_at"] <= hi)
                adj = sum(a["qty_conc_gal"] for a in self.D["inventory_adjustments"]
                          if (a["base_id"], a["product_id"]) == pair and lo < a["adjusted_at"] <= hi)
                used = sum(l["mixed_gal_loaded"] / (1 + self.prod[pair[1]]["water_gal_per_conc_gal"])
                           for l in self.D["loading_records"]
                           if (l["base_id"], l["product_id"]) == pair and status_norm(l["status_code"]) == "COMPLETED"
                           and lo < l["loaded_at"] <= hi)
                book = c0["qty_conc_gal"] + recv + adj - used
                var = c1["qty_conc_gal"] - book
                noise = 0.004 * (c0["qty_conc_gal"] + c1["qty_conc_gal"]) + 0.002 * recv + 2
                out.append(dict(key=f"{pair[0]}|{pair[1]}|{hi[:7]}", count_id=c1["count_id"], variance=var,
                                noise=noise, throughput=recv + used))
        return out

    def all_flags(self):
        rb, minima = self.running_balance()
        checks = dict(duplicate_invoices=self.duplicate_invoices(), billed_gt_received=self.billed_gt_received(),
                      uom_mismatch=self.uom_mismatch(), receipt_vs_manifest=self.receipt_vs_manifest(),
                      load_over_capacity=self.load_over_capacity(), received_without_po=self.received_without_po(),
                      date_order=self.date_order(), running_balance=rb, manifests=self.manifests(),
                      orphan_loads=self.orphan_loads(), statuses=self.statuses(), price=self.price())
        return checks, minima


# --------------------------------------------------------------------------- verification
def detectable(root, checks, rf_by_count):
    et, sub, ent = root["error_type"], root["subtype"], (root["entity_type"], root["entity_id"])
    if et == "DUPLICATE_INVOICE":
        return ent in checks["duplicate_invoices"]
    if et == "BILLED_GT_RECEIVED":
        return ent in checks["billed_gt_received"]
    if et == "RECEIVED_WITHOUT_PO":
        return ent in checks["received_without_po"]
    if et == "UOM_MISMATCH":
        return ent in checks["uom_mismatch"]
    if et == "OFF_BY_A_DIGIT":
        return ent in (checks["receipt_vs_manifest"] if ent[0] == "RECEIPT" else checks["load_over_capacity"])
    if et == "DATE_ORDER_VIOLATION":
        return ent in (checks["running_balance"] if sub == "load_before_any_receipt" else checks["date_order"])
    if et == "MISSING_TRUNCATED_MANIFEST":
        return ent in checks["manifests"]
    if et == "ORPHANED_LOAD":
        return ent in checks["orphan_loads"]
    if et == "STALE_INCONSISTENT_STATUS":
        return ent in checks["statuses"]
    if et == "PRICE_NE_CONTRACT":
        return ent in checks["price"]
    if et == "UNRECORDED_INVENTORY_LOSS":
        rf = rf_by_count[root["entity_id"]]
        return rf["variance"] < -max(abs(root["inventory_gal_impact"]) * 0.75, rf["noise"]) and \
            abs(rf["variance"]) > RF_TOL_PCT * rf["throughput"]
    raise ValueError(et)


def run(clean_path, dirty_path, gt, traps, changes):
    lines, ok = [], True

    def say(s=""):
        lines.append(s)

    C, D = load(clean_path), load(dirty_path)

    # 1. clean baseline
    say("1. CLEAN BASELINE - correct-logic exceptions (all must be 0)")
    cchecks, cmin = Oracle(C).all_flags()
    for k, v in cchecks.items():
        say(f"   {k:<22} {len(v)}")
        ok &= not v
    rf_clean = Oracle(C).rollforward()
    worst = max(abs(r["variance"]) / r["noise"] for r in rf_clean)
    say(f"   rollforward: worst |variance| / noise bound = {worst:.2f} (must be <= 1)")
    ok &= worst <= 1
    over_tol = sum(1 for r in rf_clean if abs(r["variance"]) > RF_TOL_PCT * r["throughput"])
    say(f"   rollforward: clean months outside the approved +/-1%-of-throughput rule = {over_tol} of {len(rf_clean)}"
        "  (measurement noise only; see the hint given to the analyst)")
    say(f"   lowest clean running book balance = {min(cmin.values()):.1f} conc gal (must be > -5)")
    ok &= min(cmin.values()) > -5

    # 2. diff
    say("\n2. DIFF - clean vs dirty rows must equal the logged row changes")
    actual = set()
    for t in TABLES:
        if t not in PK:
            continue
        a = {r[PK[t]]: r for r in C[t]}
        b = {r[PK[t]]: r for r in D[t]}
        for k in a.keys() | b.keys():
            if a.get(k) != b.get(k):
                actual.add((t, k))
    logged = {(c["table"], c["pk"]) for c in changes}
    say(f"   differing rows {len(actual)}, logged {len(logged)}, unlogged {len(actual - logged)}, "
        f"logged-but-unchanged {len(logged - actual)}")
    ok &= actual == logged

    # 3. detectability
    say("\n3. DETECTABILITY - every ROOT caught by correct logic on the dirty DB")
    dchecks, _ = Oracle(D).all_flags()
    rf_dirty = Oracle(D).rollforward()
    rf_by_count = {r["count_id"]: r for r in rf_dirty}
    roots = [g for g in gt if g["role"] == "ROOT"]
    by_type = defaultdict(lambda: [0, 0])
    for r in roots:
        hit = detectable(r, dchecks, rf_by_count)
        by_type[r["error_type"]][0] += 1
        by_type[r["error_type"]][1] += hit
        if not hit:
            say(f"   NOT DETECTABLE: {r['error_id']} {r['error_type']}/{r['subtype']} {r['entity_type']} {r['entity_id']}")
            ok = False
    for et, (n, h) in sorted(by_type.items()):
        say(f"   {et:<28} {h}/{n}")

    # 4. explained
    say("\n4. EXPLAINED - every correct-logic exception on the dirty DB is a logged ROOT/SYMPTOM")
    known = {(g["entity_type"], g["entity_id"]) for g in gt if g["entity_id"] is not None}
    from_keys = defaultdict(list)
    for g in gt:
        if g["entity_type"] == "BASE_PRODUCT_FROM":
            b, p, m = g["entity_key"].split("|")
            from_keys[(int(b), int(p))].append(m)
    loads = {l["load_id"]: l for l in D["loading_records"]}
    bpp = {g["entity_key"] for g in gt if g["entity_type"] == "BASE_PRODUCT_PERIOD"}
    unexplained = []
    for k, flags in dchecks.items():
        for f in flags:
            if f in known:
                continue
            if k == "running_balance":
                l = loads[f[1]]
                if any(m <= l["loaded_at"][:7] for m in from_keys.get((l["base_id"], l["product_id"]), [])):
                    continue
            unexplained.append((k, f))
    for r in rf_dirty:
        outside = abs(r["variance"]) > r["noise"]
        if outside and r["key"] not in bpp:
            unexplained.append(("rollforward", r["key"]))
    say(f"   unexplained exceptions: {len(unexplained)}")
    for u in unexplained[:20]:
        say(f"     {u}")
    ok &= not unexplained

    # 5. traps untouched
    say("\n5. TRAPS - live trap rows must not be in the row-change log")
    live = [t for t in traps if t["role"] == "TRAP"]
    touched = sum(1 for t in live if (ENTITY_TABLE[t["entity_type"]], t["entity_id"]) in logged)
    say(f"   live traps {len(live)}, touched by injection {touched}, superseded "
        f"{sum(1 for t in traps if t['role'] == 'TRAP_SUPERSEDED')}")
    ok &= touched == 0

    say("\nRESULT: " + ("PASS" if ok else "FAIL"))
    return ok, "\n".join(lines)
