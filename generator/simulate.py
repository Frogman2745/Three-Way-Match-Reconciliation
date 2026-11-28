"""Truth simulation and CLEAN documents.

The physical world (tank contents, trucks, aircraft loads) is simulated first.
Documents are then written from it with legitimate noise and legitimate
"looks-wrong-but-isn't" patterns (traps). No errors are injected here.
"""
import datetime as dt
import math

from common import (START, END, AS_OF, MONTH_MULT, SAFETY_STOCK_GAL, ts, ds, month_key, month_end,
                    days_in_month, daterange, poisson, money, round4)
from master import PAIRS, SUPPLIERS, FLEET, AIRCRAFT_TYPE_WEIGHT, people, contract_price

LOAD_RATE_PER_WEIGHT = 112.0      # loads per peak month per unit of demand weight
TRUCK_CAP = {"GAL": 4000.0, "LB": 45000.0}
P_CANCELLED_LOAD = 0.015
P_TAIL_VARIANT = 0.006
P_LATE_POSTING = 0.04
P_REVERSED_RECEIPT = 0.012
P_FIXED_PRICE = 0.08
P_REF_VARIANT = 0.02
P_PARTIAL_PAYMENT = 0.03
N_CREDIT_MEMO_REBILLS = 5


def _variant_ref(rng, ref):
    return rng.choice([ref.lower(), ref.replace("-", " ", 1), ref.replace("-", "", 1), ref + " "])


def _variant_tail(rng, tail):
    return rng.choice([tail.lower(), tail.replace("-", ""), tail.replace("-", " ")])


def _dt(day, minutes):
    return dt.datetime(day.year, day.month, day.day) + dt.timedelta(minutes=minutes)


class Sim:
    def __init__(self, rng, T):
        self.rng, self.T = rng, T
        self.prod = {p["product_id"]: p for p in T["products"]}
        self.sup = {s[0]: s for s in SUPPLIERS}
        self.bcode = {b["base_id"]: b["base_code"] for b in T["bases"]}
        for name in ("purchase_orders", "po_lines", "shipments", "manifests", "receipts", "loading_records",
                     "inventory_adjustments", "inventory_counts", "invoices", "invoice_lines", "payments"):
            T[name] = []
        self.traps = []
        self.seq = {}
        self.pairs = [dict(base_id=b, product_id=p, supplier_id=s, cap=float(c), start=st, weight=w,
                           on_hand=0.0, on_order=0.0, last_po_day=None)
                      for b, p, s, c, st, w in PAIRS]
        self.pending = []           # trucks not yet arrived
        self.trucks_by_line = {}    # po_line_id -> list of truck dicts
        self.act = {b: 0.0 for b in self.bcode}
        self.last_load_at = {}
        self.fleet = {}
        for a in T["aircraft"]:
            self.fleet.setdefault(a["_home_base"], []).append(a)
        self.incident = {}
        self.adj_plan = self._plan_adjustments()

    # ------------------------------------------------------------ helpers
    def next_id(self, key):
        self.seq[key] = self.seq.get(key, 0) + 1
        return self.seq[key]

    def trap(self, error_type, subtype, entity_type, entity_id, pair=None, period=None, supplier_id=None,
             detail=""):
        self.traps.append(dict(role="TRAP", error_type=error_type, subtype=subtype, entity_type=entity_type,
                               entity_id=entity_id, entity_key=None,
                               base_id=pair["base_id"] if pair else None,
                               product_id=pair["product_id"] if pair else None,
                               supplier_id=supplier_id, period=period, dollar_impact=0.0,
                               inventory_gal_impact=0.0, detail=detail))

    def pair_of(self, base_id, product_id):
        for p in self.pairs:
            if p["base_id"] == base_id and p["product_id"] == product_id:
                return p
        return None

    def _plan_adjustments(self):
        plan = {}
        for pr in self.pairs:
            evts = []
            d = dt.date(2026, 2, self.rng.randint(3, 25))
            evts.append((_dt(d, 600), "TANK_CLEANOUT", self.rng.uniform(80, 250)))
            for year in (2025, 2026):
                for _ in range(2):
                    d = dt.date(year, 6, 1) + dt.timedelta(days=self.rng.randint(0, 121))
                    evts.append((_dt(d, self.rng.randint(540, 1020)), "SPILL", self.rng.uniform(15, 120)))
            for when, reason, amt in evts:
                if when.date() >= pr["start"]:
                    plan.setdefault(when.date(), []).append((when, pr, reason, amt))
        return plan

    # ------------------------------------------------------------ main loop
    def run(self):
        for day in daterange(START, END):
            for pr in self.pairs:
                if pr["start"] == day:
                    self._open_pair(pr, day)
            events = []
            for pr in self.pairs:
                if pr["start"] <= day:
                    events.append((_dt(day, 360), 0, "reorder", pr))
                    events.append((_dt(day, 780), 0, "reorder", pr))
            for tr in [t for t in self.pending if t["arrival"].date() == day]:
                events.append((tr["arrival"], 1, "arrival", tr))
            for when, pr, reason, amt in self.adj_plan.get(day, []):
                events.append((when, 2, "adjust", (pr, reason, amt)))
            events.extend(self._generate_loads(day))
            events.sort(key=lambda e: (e[0], e[1]))
            for when, _, kind, payload in events:
                getattr(self, "_on_" + kind)(when, payload)
            if day == month_end(day):
                for pr in self.pairs:
                    if pr["start"] <= day:
                        self._count(pr, _dt(day, 23 * 60 + 30))
        self._finish_documents()
        return self.traps

    def _open_pair(self, pr, day):
        pr["on_hand"] = float(round(pr["cap"] * self.rng.uniform(0.55, 0.75))) if day == START else 0.0
        self.T["inventory_counts"].append(dict(
            count_id=self.next_id("count"), base_id=pr["base_id"], product_id=pr["product_id"],
            counted_at=ts(_dt(day - dt.timedelta(days=1), 23 * 60 + 30)), qty_conc_gal=pr["on_hand"],
            counted_by=people(self.T, "BASE_MGR", pr["base_id"])[0]))

    def _count(self, pr, when):
        noise = max(-0.004, min(0.004, self.rng.gauss(0, 0.0015)))
        self.T["inventory_counts"].append(dict(
            count_id=self.next_id("count"), base_id=pr["base_id"], product_id=pr["product_id"],
            counted_at=ts(when), qty_conc_gal=float(round(pr["on_hand"] * (1 + noise))),
            counted_by=people(self.T, "BASE_MGR", pr["base_id"])[0]))

    # ------------------------------------------------------------ loads
    def _generate_loads(self, day):
        out = []
        for b in sorted(self.bcode):
            active = [p for p in self.pairs if p["base_id"] == b and p["start"] <= day]
            self.act[b] = 0.85 * self.act[b] + self.rng.gauss(0, 0.35)
            w = sum(p["weight"] for p in active)
            lam = (LOAD_RATE_PER_WEIGHT * w * MONTH_MULT[day.month] / days_in_month(day)
                   * math.exp(self.act[b] - 0.22))
            n = poisson(self.rng, lam)
            if n and (b not in self.incident or self.rng.random() < 0.35):
                self.incident[b] = f"INC-{day:%y}-{self.next_id('inc' + str(day.year)):04d}"
            for m in sorted(self.rng.randint(420, 1170) for _ in range(n)):
                pr = self.rng.choices(active, weights=[p["weight"] for p in active])[0]
                out.append((_dt(day, m), 3, "load", pr))
        return out

    def _pick_aircraft(self, base, when):
        fleet = self.fleet[base]
        types = sorted({a["aircraft_type"] for a in fleet})
        order = self.rng.choices(types, weights=[AIRCRAFT_TYPE_WEIGHT[t] for t in types], k=1) + types
        for typ in order:
            ok = [a for a in fleet if a["aircraft_type"] == typ
                  and when - self.last_load_at.get(a["aircraft_id"], dt.datetime.min) >= dt.timedelta(minutes=45)]
            if ok:
                return self.rng.choice(ok)
        return None

    def _on_load(self, when, pr):
        ac = self._pick_aircraft(pr["base_id"], when)
        if ac is None:
            return
        mixed = int(ac["max_load_mixed_gal"] * self.rng.uniform(0.85, 1.0))
        conc = mixed / (1 + self.prod[pr["product_id"]]["water_gal_per_conc_gal"])
        cancelled = self.rng.random() < P_CANCELLED_LOAD
        if not cancelled:
            if pr["on_hand"] - conc < SAFETY_STOCK_GAL:
                return                                   # base out of retardant: load never happens
            pr["on_hand"] -= conc
        self.last_load_at[ac["aircraft_id"]] = when
        lid = self.next_id("load")
        tail = ac["tail_number"]
        b = pr["base_id"]
        row = dict(load_id=lid,
                   load_ticket_number=f"{self.bcode[b]}-{when:%y}{self.next_id(f'tk{b}{when.year}'):05d}",
                   base_id=b, product_id=pr["product_id"], aircraft_tail=tail,
                   incident_ref=self.incident.get(b), loaded_at=ts(when), mixed_gal_loaded=float(mixed),
                   loaded_by=self.rng.choice(people(self.T, "LOADER", b)),
                   status_code="CANCELLED" if cancelled else "COMPLETED", _aircraft_id=ac["aircraft_id"])
        if cancelled:
            self.trap("CANCELLED_LOAD", "voided_ticket", "LOAD", lid, pr, month_key(when),
                      detail="CANCELLED ticket; nothing left the tank")
        elif self.rng.random() < P_TAIL_VARIANT:
            row["aircraft_tail"] = _variant_tail(self.rng, tail)
            self.trap("TAIL_FORMAT_VARIANT", "resolves_after_normalising", "LOAD", lid, pr, month_key(when),
                      detail=f"'{row['aircraft_tail']}' is {tail}")
        self.T["loading_records"].append(row)

    # ------------------------------------------------------------ ordering & delivery
    def _on_reorder(self, when, pr):
        day = when.date()
        if pr["last_po_day"] == day:
            return
        position = pr["on_hand"] + pr["on_order"]
        season = 5 <= day.month <= 10
        if position >= pr["cap"] * (0.50 if season else 0.35):
            return
        sid = pr["supplier_id"]
        uom = self.sup[sid][5]
        lb = self.prod[pr["product_id"]]["lb_per_gal"]
        need = pr["cap"] * 0.88 - position
        if uom == "GAL":
            step, qty = 500.0, math.ceil(need / 500) * 500.0
            while qty > 0 and position + qty > pr["cap"] * 0.95:
                qty -= step
            conc = qty
        else:
            step, qty = 5000.0, math.ceil(need * lb / 5000) * 5000.0
            while qty > 0 and position + qty / lb > pr["cap"] * 0.95:
                qty -= step
            conc = qty / lb
        if qty <= 0:
            return
        pr["last_po_day"] = day
        po_id = self.next_id("po")
        T = self.T
        T["purchase_orders"].append(dict(
            po_id=po_id, po_number=f"PO-{day.year}-{self.next_id('pono' + str(day.year)):05d}",
            supplier_id=sid, ship_to_base_id=pr["base_id"], order_date=ds(day), status_code="OPEN",
            created_by=self.rng.choice(people(T, "BUYER"))))
        cp = contract_price(T, sid, pr["product_id"], ds(day))
        fixed = self.rng.random() < P_FIXED_PRICE
        price = round4(cp["unit_price"] * self.rng.uniform(0.965, 0.99)) if fixed else cp["unit_price"]
        line_id = self.next_id("pol")
        T["po_lines"].append(dict(po_line_id=line_id, po_id=po_id, line_no=1, product_id=pr["product_id"],
                                  qty_ordered=qty, uom=uom, unit_price=price, receipt_complete=0,
                                  fixed_price=int(fixed)))
        full = TRUCK_CAP[uom]
        loads = [full] * int(qty // full) + ([qty - full * int(qty // full)] if qty % full else [])
        ship = day + dt.timedelta(days=self.rng.randint(1, 2) if season else self.rng.randint(2, 4))
        self.trucks_by_line[line_id] = []
        scode = self.sup[sid][1]
        for i, q in enumerate(loads):
            if i:
                ship += dt.timedelta(days=self.rng.choice([0, 0, 1]))
            arrival = _dt(ship + dt.timedelta(days=self.rng.choice([0, 0, 1])), self.rng.randint(420, 930))
            truck = dict(pair=pr, po_id=po_id, po_line_id=line_id, qty=q, uom=uom,
                         conc=q if uom == "GAL" else q / lb, arrival=arrival, ship=ship, shipment_id=None)
            self.trucks_by_line[line_id].append(truck)
            pr["on_order"] += truck["conc"]
            if ship > END:
                continue                                  # not shipped within the period
            shp_id = self.next_id("shp")
            truck["shipment_id"] = shp_id
            T["shipments"].append(dict(
                shipment_id=shp_id, supplier_id=sid, dest_base_id=pr["base_id"],
                bol_number=f"BOL-{scode}-{self.next_id('bol' + scode):06d}",
                carrier_name=self.rng.choice(self.sup[sid][6]), ship_date=ds(ship),
                expected_arrival=ds(arrival.date()), status_code="IN_TRANSIT"))
            po_number = T["purchase_orders"][-1]["po_number"]
            ref = po_number
            mid = self.next_id("mf")
            if self.rng.random() < P_REF_VARIANT:
                ref = _variant_ref(self.rng, po_number)
                self.trap("REF_FORMAT_VARIANT", "manifest_po_ref", "MANIFEST", mid, pr, month_key(ship),
                          sid, f"'{ref}' is {po_number}")
            T["manifests"].append(dict(
                manifest_id=mid, shipment_id=shp_id, manifest_number=f"MF-{scode}-{mid:05d}",
                po_number_ref=ref, product_code_ref=self.prod[pr["product_id"]]["product_code"],
                declared_qty=q, declared_uom=uom, seal_number=f"SL{self.rng.randint(1000000, 9999999)}",
                issued_date=ds(ship)))
            if arrival <= AS_OF:
                self.pending.append(truck)

    def _on_arrival(self, when, tr):
        pr = tr["pair"]
        pr["on_hand"] += tr["conc"]
        pr["on_order"] -= tr["conc"]
        self.pending.remove(tr)
        T = self.T
        sid = pr["supplier_id"]
        lb = self.prod[pr["product_id"]]["lb_per_gal"]
        noise = max(-0.002, min(0.002, self.rng.gauss(0, 0.0008)))
        mixed_uom = False
        if tr["uom"] == "GAL":
            qty, uom = float(round(tr["qty"] * (1 + noise))), "GAL"
        elif self.rng.random() < 0.7:
            qty, uom = float(round(tr["qty"] * (1 + noise), -1)), "LB"
        else:
            qty, uom, mixed_uom = float(round(tr["qty"] / lb * (1 + noise))), "GAL", True
        receiver = self.rng.choice(people(T, "RECEIVER", pr["base_id"]))
        late = self.rng.random() < P_LATE_POSTING and when.date() <= END - dt.timedelta(days=5)
        posted = (when + dt.timedelta(days=self.rng.randint(1, 3), minutes=self.rng.randint(0, 300)) if late
                  else when + dt.timedelta(minutes=self.rng.randint(5, 90)))
        if self.rng.random() < P_REVERSED_RECEIPT:
            rid = self.next_id("rcv")
            bad = qty * 10 if self.rng.random() < 0.5 else qty + 900
            T["receipts"].append(dict(
                receipt_id=rid, receipt_number=f"RCV-{rid:06d}", base_id=pr["base_id"],
                shipment_id=tr["shipment_id"], po_line_id=tr["po_line_id"], product_id=pr["product_id"],
                received_at=ts(when), posted_at=ts(when + dt.timedelta(minutes=self.rng.randint(5, 25))),
                qty_received=bad, uom=uom, received_by=receiver, status_code="REVERSED"))
            self.trap("REVERSED_RECEIPT", "keyed_wrong_then_reversed", "RECEIPT", rid, pr, month_key(when), sid,
                      "REVERSED row must be excluded; the POSTED row that follows is correct")
            if not late:
                posted = when + dt.timedelta(minutes=self.rng.randint(40, 120))
        rid = self.next_id("rcv")
        T["receipts"].append(dict(
            receipt_id=rid, receipt_number=f"RCV-{rid:06d}", base_id=pr["base_id"], shipment_id=tr["shipment_id"],
            po_line_id=tr["po_line_id"], product_id=pr["product_id"], received_at=ts(when), posted_at=ts(posted),
            qty_received=qty, uom=uom, received_by=receiver, status_code="POSTED"))
        tr["receipt_id"] = rid
        if late:
            self.trap("LATE_POSTING", "posted_days_after_receipt", "RECEIPT", rid, pr, month_key(when), sid,
                      "posted_at is 1-3 days after received_at; physical date is received_at")
        if mixed_uom:
            self.trap("MIXED_UOM_LEGIT", "lb_order_received_in_gal", "RECEIPT", rid, pr, month_key(when), sid,
                      "PO and manifest in LB, tank dip recorded in GAL; equal after conversion")

    def _on_adjust(self, when, payload):
        pr, reason, amt = payload
        if pr["on_hand"] - amt < SAFETY_STOCK_GAL:
            return
        pr["on_hand"] -= amt
        self.T["inventory_adjustments"].append(dict(
            adjustment_id=self.next_id("adj"), base_id=pr["base_id"], product_id=pr["product_id"],
            adjusted_at=ts(when), qty_conc_gal=-round(amt, 2), reason_code=reason,
            approved_by=people(self.T, "BASE_MGR", pr["base_id"])[0],
            note="Annual tank cleanout residue" if reason == "TANK_CLEANOUT" else "Spill at loading pit, contained"))

    # ------------------------------------------------------------ documents after the fact
    def expected_price(self, line, received_date: str):
        po = self.po[line["po_id"]]
        if line["fixed_price"]:
            return line["unit_price"]
        return contract_price(self.T, po["supplier_id"], line["product_id"], received_date)["unit_price"]

    def _finish_documents(self):
        T, rng = self.T, self.rng
        self.po = {p["po_id"]: p for p in T["purchase_orders"]}
        shp = {s["shipment_id"]: s for s in T["shipments"]}
        for line in T["po_lines"]:
            trucks = self.trucks_by_line[line["po_line_id"]]
            done = all("receipt_id" in t for t in trucks)
            line["receipt_complete"] = int(done)
            self.po[line["po_id"]]["status_code"] = "CLOSED" if done else "OPEN"
            for t in trucks:
                if "receipt_id" in t:
                    shp[t["shipment_id"]]["status_code"] = "DELIVERED"
            got = [t for t in trucks if "receipt_id" in t]
            pr = trucks[0]["pair"]
            if len(got) >= 2:
                self.trap("SPLIT_DELIVERY", "multiple_receipts_one_line", "PO_LINE", line["po_line_id"], pr,
                          month_key(got[0]["arrival"]), pr["supplier_id"], f"{len(got)} receipts")
            if got and not done:
                self.trap("PARTIAL_OPEN_PO", "open_line_partly_received", "PO_LINE", line["po_line_id"], pr,
                          month_key(got[-1]["arrival"]), pr["supplier_id"], "receiving still open at period end")
        self._invoices()
        self._credit_memo_rebills()
        self._aircraft_status()

    def _new_invoice(self, sid, number, po_ref, inv_date, ap_date, inv_type="INVOICE"):
        iid = self.next_id("inv")
        inv = dict(invoice_id=iid, supplier_id=sid, vendor_invoice_number=number, invoice_type=inv_type,
                   po_number_ref=po_ref, invoice_date=ds(inv_date), ap_received_date=ds(ap_date), header_total=0.0,
                   status_code="RECEIVED", entered_by=self.rng.choice(people(self.T, "AP_CLERK")), approved_by=None)
        self.T["invoices"].append(inv)
        return inv

    def _add_line(self, inv, product_id, qty, uom, price, bol):
        n = sum(1 for l in self.T["invoice_lines"] if l["invoice_id"] == inv["invoice_id"]) + 1
        line = dict(invoice_line_id=self.next_id("invl"), invoice_id=inv["invoice_id"], line_no=n,
                    product_id=product_id, qty_billed=qty, uom=uom, unit_price=price,
                    line_amount=money(qty * price), bol_number_ref=bol)
        self.T["invoice_lines"].append(line)
        inv["header_total"] = money(inv["header_total"] + line["line_amount"])
        return line

    def _pay(self, inv, allow_partial=True):
        rng, T = self.rng, self.T
        terms = self.sup[inv["supplier_id"]][3]
        inv_date = dt.date.fromisoformat(inv["invoice_date"])
        ap = dt.date.fromisoformat(inv["ap_received_date"])
        pay = max(inv_date + dt.timedelta(days=terms + rng.randint(-6, 2)), ap + dt.timedelta(days=3))
        if pay > END:
            inv["status_code"] = "APPROVED" if ap <= END - dt.timedelta(days=4) else "RECEIVED"
            if inv["status_code"] == "APPROVED":
                inv["approved_by"] = rng.choice(people(T, "AP_APPROVER"))
            return
        inv["status_code"] = "PAID"
        inv["approved_by"] = rng.choice(people(T, "AP_APPROVER"))
        pay2 = pay + dt.timedelta(days=rng.randint(7, 14))
        if allow_partial and rng.random() < P_PARTIAL_PAYMENT and pay2 <= END:
            first = money(inv["header_total"] * rng.uniform(0.3, 0.7))
            self._payment(inv, pay, first)
            self._payment(inv, pay2, money(inv["header_total"] - first))
            self.trap("PARTIAL_PAYMENT", "two_payments_sum_to_total", "INVOICE", inv["invoice_id"],
                      supplier_id=inv["supplier_id"], period=month_key(pay), detail="paid in two instalments")
        else:
            self._payment(inv, pay, inv["header_total"])

    def _payment(self, inv, when, amount, method=None):
        method = method or ("EFT" if self.rng.random() < 0.85 else "CHECK")
        pid = self.next_id("pay")
        self.T["payments"].append(dict(payment_id=pid, invoice_id=inv["invoice_id"], payment_date=ds(when),
                                       amount_paid=amount, payment_method=method,
                                       payment_reference=f"{method[:3]}-{pid:06d}"))

    def _vendor_number(self, sid, when):
        n = self.next_id("vin" + str(sid))
        return {1: f"EL-INV-{n:05d}", 2: f"RC{n:06d}", 3: f"HD-{when.year}-{n:04d}", 4: f"CBL/{n:04d}"}[sid]

    def _price_for_supplier(self, sid, price):
        # Redcap (supplier 2) prints unit prices rounded to whole cents.
        return round4(float(f"{price:.2f}")) if sid == 2 else price

    def _invoices(self):
        T, rng = self.T, self.rng
        shp = {s["shipment_id"]: s for s in T["shipments"]}
        lines = {l["po_line_id"]: l for l in T["po_lines"]}
        for line_id, trucks in self.trucks_by_line.items():
            line = lines[line_id]
            po = self.po[line["po_id"]]
            sid = po["supplier_id"]
            pr = trucks[0]["pair"]
            got = [t for t in trucks if "receipt_id" in t]
            mode = self.sup[sid][4]
            batches = [[t] for t in got] if mode == "per_delivery" else ([got] if line["receipt_complete"] else [])
            if mode != "per_delivery" and not line["receipt_complete"]:
                for t in got:
                    self.trap("RECEIVED_NOT_INVOICED", "consolidated_invoice_pending", "RECEIPT", t["receipt_id"], pr,
                              month_key(t["arrival"]), sid, "supplier invoices after receiving completes")
            for batch in batches:
                last = max(t["arrival"].date() for t in batch)
                inv_date = last + dt.timedelta(days=rng.randint(1, 6) if mode == "per_delivery" else rng.randint(2, 7))
                ap = inv_date + dt.timedelta(days=rng.randint(0, 4))
                if ap > END:
                    for t in batch:
                        self.trap("RECEIVED_NOT_INVOICED", "invoice_not_yet_received", "RECEIPT", t["receipt_id"],
                                  pr, month_key(t["arrival"]), sid, "delivery near period end; no invoice yet")
                    continue
                ref = po["po_number"]
                inv = self._new_invoice(sid, self._vendor_number(sid, inv_date), ref, inv_date, ap)
                if rng.random() < P_REF_VARIANT:
                    inv["po_number_ref"] = _variant_ref(rng, ref)
                    self.trap("REF_FORMAT_VARIANT", "invoice_po_ref", "INVOICE", inv["invoice_id"], pr,
                              month_key(inv_date), sid, f"'{inv['po_number_ref']}' is {ref}")
                for t in batch:
                    rdate = ds(t["arrival"].date())
                    expected = self.expected_price(line, rdate)
                    price = self._price_for_supplier(sid, expected)
                    il = self._add_line(inv, line["product_id"], t["qty"], t["uom"], price,
                                        shp[t["shipment_id"]]["bol_number"])
                    self._price_traps(il, line, po, rdate, ds(inv_date), expected, price, pr)
                self._pay(inv)
        # same-amount invoices for split trucks look like duplicates but carry different BOLs
        groups = {}
        for inv in T["invoices"]:
            groups.setdefault((inv["supplier_id"], inv["po_number_ref"], inv["header_total"]), []).append(inv)
        for g in groups.values():
            if len(g) > 1:
                for inv in g[1:]:
                    self.trap("SAME_AMOUNT_SPLIT_INVOICE", "different_bol_same_amount", "INVOICE",
                              inv["invoice_id"], supplier_id=inv["supplier_id"], period=inv["invoice_date"][:7],
                              detail="same supplier, PO and amount as another invoice; different delivery")

    def _price_traps(self, il, line, po, rdate, idate, expected, price, pr):
        sid = po["supplier_id"]
        lid = il["invoice_line_id"]
        if line["fixed_price"]:
            self.trap("FIXED_PRICE_PO", "negotiated_price_overrides_contract", "INVOICE_LINE", lid, pr, rdate[:7],
                      sid, "PO line fixed_price=1; contract schedule does not apply")
        if price != expected:
            self.trap("CENT_ROUNDED_PRICE", "vendor_rounds_unit_price", "INVOICE_LINE", lid, pr, rdate[:7], sid,
                      f"billed {price} vs expected {expected}; within $0.01")
        if not line["fixed_price"]:
            c_inv = contract_price(self.T, sid, line["product_id"], idate)["unit_price"]
            if c_inv != expected or line["unit_price"] != expected:
                self.trap("PRICE_PERIOD_BOUNDARY", "receipt_date_rule", "INVOICE_LINE", lid, pr, rdate[:7], sid,
                          "contract price at invoice/PO date differs from price at receipt date")

    def _credit_memo_rebills(self):
        T, rng = self.T, self.rng
        pays = {}
        for p in T["payments"]:
            pays.setdefault(p["invoice_id"], []).append(p)
        trap_inv = {t["entity_id"] for t in self.traps if t["entity_type"] == "INVOICE"}
        cands = [i for i in T["invoices"] if i["status_code"] == "PAID" and len(pays.get(i["invoice_id"], [])) == 1
                 and i["supplier_id"] != 4 and i["invoice_date"] <= ds(END - dt.timedelta(days=75))
                 and i["invoice_id"] not in trap_inv]
        for orig in rng.sample(cands, N_CREDIT_MEMO_REBILLS):
            line = next(l for l in T["invoice_lines"] if l["invoice_id"] == orig["invoice_id"])
            correct = line["unit_price"]
            wrong = round4(correct * 1.04) if orig["supplier_id"] != 2 else round4(float(f"{correct * 1.04:.2f}"))
            line["unit_price"] = wrong
            line["line_amount"] = money(line["qty_billed"] * wrong)
            orig["header_total"] = line["line_amount"]
            pays[orig["invoice_id"]][0]["amount_paid"] = orig["header_total"]
            d0 = dt.date.fromisoformat(orig["invoice_date"])
            cm_date = d0 + dt.timedelta(days=rng.randint(12, 20))
            cm_ap = cm_date + dt.timedelta(days=rng.randint(0, 3))
            cm = self._new_invoice(orig["supplier_id"], "CM-" + orig["vendor_invoice_number"], orig["po_number_ref"],
                                   cm_date, cm_ap, "CREDIT_MEMO")
            self._add_line(cm, line["product_id"], -line["qty_billed"], line["uom"], wrong, line["bol_number_ref"])
            cm["status_code"], cm["approved_by"] = "PAID", rng.choice(people(T, "AP_APPROVER"))
            self._payment(cm, cm_ap + dt.timedelta(days=rng.randint(1, 5)), cm["header_total"], "CREDIT")
            rb = self._new_invoice(orig["supplier_id"], orig["vendor_invoice_number"] + "-R", orig["po_number_ref"],
                                   cm_date, cm_ap)
            self._add_line(rb, line["product_id"], line["qty_billed"], line["uom"], correct, line["bol_number_ref"])
            rb["status_code"], rb["approved_by"] = "PAID", rng.choice(people(T, "AP_APPROVER"))
            self._payment(rb, cm_ap + dt.timedelta(days=rng.randint(10, 25)), rb["header_total"])
            for inv, sub in ((orig, "original_overpriced_then_credited"), (cm, "credit_memo"), (rb, "rebill")):
                self.trap("CREDIT_MEMO_REBILL", sub, "INVOICE", inv["invoice_id"], supplier_id=orig["supplier_id"],
                          period=inv["invoice_date"][:7], detail=f"rebill group of {orig['vendor_invoice_number']}")

    def _aircraft_status(self):
        rng = self.rng
        last = {}
        for l in self.T["loading_records"]:
            last[l["_aircraft_id"]] = max(last.get(l["_aircraft_id"], ""), l["loaded_at"])
        floor = AS_OF - dt.timedelta(days=8)
        quiet = [a for a in self.T["aircraft"]
                 if last.get(a["aircraft_id"], "") < ts(AS_OF - dt.timedelta(days=4))]
        oos = {a["aircraft_id"] for a in rng.sample(quiet, min(2, len(quiet)))}
        for a in self.T["aircraft"]:
            lo = floor
            if a["aircraft_id"] in last:
                lo = max(lo, dt.datetime.fromisoformat(last[a["aircraft_id"]]) + dt.timedelta(minutes=1))
            hi = AS_OF - dt.timedelta(minutes=30)
            when = lo + dt.timedelta(seconds=rng.randint(0, max(0, int((hi - lo).total_seconds()))))
            a["status_updated_at"] = ts(when.replace(microsecond=0))
            a["status_code"] = ("OUT_OF_SERVICE" if a["aircraft_id"] in oos
                                else "ASSIGNED" if rng.random() < 0.25 else "AVAILABLE")
