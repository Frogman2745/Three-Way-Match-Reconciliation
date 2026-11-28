"""Error injection with a complete ground-truth log.

Every mutation is recorded twice:
  * ground truth  - one ROOT row per injected error, plus SYMPTOM rows naming other
                    records a correct audit may legitimately flag because of it;
  * row changes   - every (table, primary key) added, modified or deleted, so the
                    verifier can prove the dirty DB differs from the clean baseline
                    in exactly the logged rows and nowhere else.
"""
import datetime as dt

from common import (END, AS_OF, ts, ds, month_key, money, round4, norm_tail, to_gal, qty_tolerance_gal,
                    status_norm)
from master import PAIRS, SUPPLIERS, contract_price, people

PK = {"purchase_orders": "po_id", "po_lines": "po_line_id", "shipments": "shipment_id",
      "manifests": "manifest_id", "receipts": "receipt_id", "loading_records": "load_id",
      "inventory_adjustments": "adjustment_id", "inventory_counts": "count_id", "invoices": "invoice_id",
      "invoice_lines": "invoice_line_id", "payments": "payment_id", "aircraft": "aircraft_id"}

# Target rates: error type -> (population, rate). Fixed-count types use rate None.
RATES = {
    "DUPLICATE_INVOICE": ("invoices (type INVOICE)", 0.02),
    "BILLED_GT_RECEIVED": ("invoice lines", 0.02),
    "RECEIVED_WITHOUT_PO": ("posted receipts", 0.015),
    "UOM_MISMATCH/receipt": ("posted receipts", 0.01),
    "UOM_MISMATCH/invoice_line": ("invoice lines", 0.01),
    "OFF_BY_DIGIT/receipt": ("posted receipts", 0.01),
    "OFF_BY_DIGIT/load": ("completed loads", 0.0015),
    "MISSING_TRUNCATED_MANIFEST": ("delivered shipments", 0.03),
    "ORPHANED_LOAD": ("completed loads", 0.002),
    "PRICE_NE_CONTRACT": ("invoice lines", 0.025),
}


RESERVED_TRAP_TYPES = {"REVERSED_RECEIPT", "LATE_POSTING", "MIXED_UOM_LEGIT", "REF_FORMAT_VARIANT",
                       "TAIL_FORMAT_VARIANT", "CANCELLED_LOAD", "CREDIT_MEMO_REBILL", "PARTIAL_PAYMENT"}


class Injector:
    def __init__(self, rng, T, traps):
        self.rng, self.T, self.traps = rng, T, traps
        self.gt, self.changes, self.summary = [], [], []
        self.reserved = set()
        self.loss_pm = set()
        self.n_err = 0
        self.idx = {t: {r[pk]: r for r in T[t]} for t, pk in PK.items()}
        self.prod = {p["product_id"]: p for p in T["products"]}
        self.sup = {s[0]: s for s in SUPPLIERS}
        self.tails = {a["tail_number"] for a in T["aircraft"]}
        self.ac_by_tail = {a["tail_number"]: a for a in T["aircraft"]}
        self.pair_cfg = {(b, p): dict(supplier_id=s, cap=c, start=st) for b, p, s, c, st, _ in PAIRS}
        self.manifest_by_shp = {m["shipment_id"]: m for m in T["manifests"]}
        self.shp_by_bol = {s["bol_number"]: s for s in T["shipments"]}
        self.posted_by_shp = {r["shipment_id"]: r for r in T["receipts"] if r["status_code"] == "POSTED"}
        self.lines_by_inv, self.pays_by_inv = {}, {}
        for l in T["invoice_lines"]:
            self.lines_by_inv.setdefault(l["invoice_id"], []).append(l)
        for p in T["payments"]:
            self.pays_by_inv.setdefault(p["invoice_id"], []).append(p)
        self.vendor_numbers = {(i["supplier_id"], i["vendor_invoice_number"]) for i in T["invoices"]}
        # Rare, specific traps are kept pure (never also injected). Widespread patterns
        # (split deliveries, rounding, price boundaries) stay eligible; if an injection
        # lands on one, supersede_traps() relabels that trap row.
        for t in traps:
            if t["error_type"] not in RESERVED_TRAP_TYPES:
                continue
            self.reserved.add((t["entity_type"], t["entity_id"]))
            for pl in self._po_lines_of(t["entity_type"], t["entity_id"]) if t["entity_type"] != "LOAD" else []:
                self.reserved.add(("PO_LINE", pl))
            if t["entity_type"] == "MANIFEST":
                self.reserved.add(("SHIPMENT", self.idx["manifests"][t["entity_id"]]["shipment_id"]))

    # ------------------------------------------------------------ bookkeeping
    def _po_lines_of(self, etype, eid):
        if etype == "RECEIPT":
            r = self.idx["receipts"][eid]
            return [r["po_line_id"]] if r["po_line_id"] else []
        if etype == "MANIFEST":
            r = self.posted_by_shp.get(self.idx["manifests"][eid]["shipment_id"])
            return [r["po_line_id"]] if r and r["po_line_id"] else []
        lines = (self.lines_by_inv.get(eid, []) if etype == "INVOICE" else [self.idx["invoice_lines"][eid]])
        out = []
        for l in lines:
            r = self.receipt_for_line(l)
            if r and r["po_line_id"]:
                out.append(r["po_line_id"])
        return out

    def receipt_for_line(self, line):
        s = self.shp_by_bol.get(line["bol_number_ref"])
        return self.posted_by_shp.get(s["shipment_id"]) if s else None

    def touch(self, table, row, eid, change="modified"):
        self.changes.append(dict(table=table, pk=row[PK[table]], change=change, error_id=eid))

    def add_row(self, table, row, eid):
        self.T[table].append(row)
        self.idx[table][row[PK[table]]] = row
        self.touch(table, row, eid, "added")

    def delete_row(self, table, row, eid):
        self.T[table].remove(row)
        del self.idx[table][row[PK[table]]]
        self.touch(table, row, eid, "deleted")

    def next_pk(self, table):
        return max(self.idx[table]) + 1

    def root(self, etype, sub, ent_type, ent_id, base=None, product=None, supplier=None, period=None,
             dollar=0.0, gal=0.0, detail="", key=None):
        self.n_err += 1
        eid = f"E{self.n_err:04d}"
        self.gt.append(dict(error_id=eid, role="ROOT", error_type=etype, subtype=sub, entity_type=ent_type,
                            entity_id=ent_id, entity_key=key, base_id=base, product_id=product,
                            supplier_id=supplier, period=period, dollar_impact=round(dollar, 2),
                            inventory_gal_impact=round(gal, 2), detail=detail))
        return eid

    def sym(self, eid, ent_type, ent_id=None, key=None, detail=""):
        r = next(g for g in self.gt if g["error_id"] == eid and g["role"] == "ROOT")
        self.gt.append(dict(r, role="SYMPTOM", entity_type=ent_type, entity_id=ent_id, entity_key=key,
                            dollar_impact=0.0, inventory_gal_impact=0.0, detail=detail))

    def pm(self, base, product, when):
        return f"{base}|{product}|{when[:7]}"

    def free(self, *keys):
        return not any(k in self.reserved for k in keys)

    def reserve(self, *keys):
        self.reserved.update(keys)

    def n_for(self, key, pop):
        return max(1, round(RATES[key][1] * pop))

    def record_summary(self, key, pop, injected):
        label, rate = RATES.get(key, ("fixed count", None))
        self.summary.append(dict(error_type=key, population=label, population_n=pop,
                                 target_rate=rate, injected=injected))

    # ------------------------------------------------------------ helpers
    def gal(self, qty, uom, product_id):
        return to_gal(qty, uom, self.prod[product_id]["lb_per_gal"])

    def inv_po_line(self, line):
        r = self.receipt_for_line(line)
        return r["po_line_id"] if r else None

    def reprice(self, inv, eid):
        new_total = money(sum(l["line_amount"] for l in self.lines_by_inv[inv["invoice_id"]]))
        if new_total == inv["header_total"]:
            return                                   # e.g. a label-only UoM flip: amounts unchanged
        inv["header_total"] = new_total
        self.touch("invoices", inv, eid)
        pays = self.pays_by_inv.get(inv["invoice_id"], [])
        if len(pays) == 1:
            pays[0]["amount_paid"] = inv["header_total"]
            self.touch("payments", pays[0], eid)
            self.sym(eid, "PAYMENT", pays[0]["payment_id"], detail="paid the incorrect amount")

    def sym_receipt_chain(self, eid, receipt):
        """Symptoms of a wrong receipt quantity: PO line, invoice lines for that delivery, pair-month, later balance."""
        if receipt["po_line_id"]:
            self.sym(eid, "PO_LINE", receipt["po_line_id"], detail="billed vs received at PO-line level")
        bol = self.idx["shipments"][receipt["shipment_id"]]["bol_number"] if receipt["shipment_id"] else None
        for l in self.T["invoice_lines"]:
            if bol and l["bol_number_ref"] == bol:
                self.sym(eid, "INVOICE_LINE", l["invoice_line_id"], detail="billed vs received for the delivery")
        b, p = receipt["base_id"], receipt["product_id"]
        self.sym(eid, "BASE_PRODUCT_PERIOD", key=self.pm(b, p, receipt["received_at"]), detail="roll-forward variance")
        self.sym(eid, "BASE_PRODUCT_FROM", key=f"{b}|{p}|{receipt['received_at'][:7]}",
                 detail="running-balance exceptions on this base+product from this month on")

    def unique_vendor_number(self, sid, base_number):
        n, cand = 0, base_number
        while (sid, cand) in self.vendor_numbers:
            n += 1
            cand = f"{base_number}{n}"
        self.vendor_numbers.add((sid, cand))
        return cand

    # ------------------------------------------------------------ run all
    def run(self):
        T = self.T
        pop = dict(
            invoices=sum(1 for i in T["invoices"] if i["invoice_type"] == "INVOICE"),
            lines=len(T["invoice_lines"]),
            receipts=sum(1 for r in T["receipts"] if r["status_code"] == "POSTED"),
            loads=sum(1 for l in T["loading_records"] if l["status_code"] == "COMPLETED"),
            shipments=sum(1 for s in T["shipments"] if s["status_code"] == "DELIVERED"))
        self.unrecorded_loss(6)
        self.received_without_po(self.n_for("RECEIVED_WITHOUT_PO", pop["receipts"]), pop["receipts"])
        self.load_before_stock(4)
        self.receipt_qty_errors(pop["receipts"])
        self.billed_gt_received(self.n_for("BILLED_GT_RECEIVED", pop["lines"]), pop["lines"])
        self.uom_invoice_lines(self.n_for("UOM_MISMATCH/invoice_line", pop["lines"]), pop["lines"])
        self.price_variance(self.n_for("PRICE_NE_CONTRACT", pop["lines"]), pop["lines"])
        self.duplicates(self.n_for("DUPLICATE_INVOICE", pop["invoices"]), pop["invoices"])
        self.date_order_docs(4)
        self.manifests(self.n_for("MISSING_TRUNCATED_MANIFEST", pop["shipments"]), pop["shipments"])
        self.orphan_loads(self.n_for("ORPHANED_LOAD", pop["loads"]), pop["loads"])
        self.load_digit_errors(self.n_for("OFF_BY_DIGIT/load", pop["loads"]), pop["loads"])
        self.statuses()
        self.supersede_traps()
        return self.gt, self.changes, self.summary

    # ------------------------------------------------------------ 13. unrecorded inventory loss
    def unrecorded_loss(self, n):
        T, rng = self.T, self.rng
        counts = {}
        for c in T["inventory_counts"]:
            counts.setdefault((c["base_id"], c["product_id"]), []).append(c)
        loads_conc = {}
        for l in T["loading_records"]:
            if l["status_code"] == "COMPLETED":
                k = self.pm(l["base_id"], l["product_id"], l["loaded_at"])
                r = self.prod[l["product_id"]]["water_gal_per_conc_gal"]
                loads_conc[k] = loads_conc.get(k, 0.0) + l["mixed_gal_loaded"] / (1 + r)
        cands = []
        for (b, p), cs in counts.items():
            cs.sort(key=lambda c: c["counted_at"])
            for i in range(1, len(cs)):
                c = cs[i]
                if int(c["counted_at"][5:7]) not in (6, 7, 8, 9):
                    continue
                key = self.pm(b, p, c["counted_at"])
                loss = round(0.04 * loads_conc.get(key, 0.0))
                if loss >= 600 and all(x["qty_conc_gal"] - loss >= 300 for x in cs[i:]):
                    cands.append((b, p, i, loss, key))
        rng.shuffle(cands)
        used_pairs, done = set(), 0
        for b, p, i, loss, key in cands:
            if done == n or (b, p) in used_pairs:
                continue
            used_pairs.add((b, p))
            cs = counts[(b, p)]
            c = cs[i]
            price = contract_price(T, self.pair_cfg[(b, p)]["supplier_id"], p, c["counted_at"][:10])
            per_gal = price["unit_price"] * (self.prod[p]["lb_per_gal"] if price["price_uom"] == "LB" else 1)
            eid = self.root("UNRECORDED_INVENTORY_LOSS", "shrink_not_documented", "INVENTORY_COUNT",
                            c["count_id"], b, p, price["supplier_id"], key[-7:], dollar=loss * per_gal, gal=-loss,
                            detail=f"{loss} conc gal disappeared during the month with no adjustment record")
            for x in cs[i:]:
                x["qty_conc_gal"] = float(x["qty_conc_gal"] - loss)
                self.touch("inventory_counts", x, eid)
            self.sym(eid, "BASE_PRODUCT_PERIOD", key=key, detail="roll-forward variance")
            self.loss_pm.add(key)
            self.reserve(("PM", key))
            done += 1
        self.record_summary("UNRECORDED_INVENTORY_LOSS", len(cands), done)

    # ------------------------------------------------------------ 3. received without PO
    def received_without_po(self, n, pop):
        T, rng = self.T, self.rng
        pairs = sorted(self.pair_cfg)
        done, tries = 0, 0
        while done < n and tries < 500:
            tries += 1
            b, p = rng.choice(pairs)
            cfg = self.pair_cfg[(b, p)]
            sid = cfg["supplier_id"]
            uom = self.sup[sid][5]
            lb = self.prod[p]["lb_per_gal"]
            span = (END - dt.timedelta(days=25) - cfg["start"]).days - 20
            day = cfg["start"] + dt.timedelta(days=20 + rng.randint(0, span))
            when = dt.datetime(day.year, day.month, day.day) + dt.timedelta(minutes=rng.randint(420, 900))
            qty = float(rng.choice([1500, 2000, 2500, 3000]) if uom == "GAL" else rng.choice([15000, 20000, 25000, 30000]))
            q_gal = to_gal(qty, uom, lb)
            later = [c for c in T["inventory_counts"] if c["base_id"] == b and c["product_id"] == p
                     and c["counted_at"] > ts(when)]
            if not later or any(c["qty_conc_gal"] + q_gal > cfg["cap"] * 0.98 for c in later):
                continue
            scode = self.sup[sid][1]
            shp = dict(shipment_id=self.next_pk("shipments"), supplier_id=sid, dest_base_id=b,
                       bol_number=f"BOL-{scode}-{900001 + done:06d}", carrier_name=rng.choice(self.sup[sid][6]),
                       ship_date=ds(day - dt.timedelta(days=1)), expected_arrival=ds(day), status_code="DELIVERED")
            ref = rng.choice([None, "VERBAL ORDER", "RUSH - NO PO"])
            eid = self.root("RECEIVED_WITHOUT_PO", "unauthorized_delivery", "RECEIPT", None, b, p, sid,
                            month_key(when), detail=f"delivery accepted with no PO; vendor reference {ref!r}")
            self.add_row("shipments", shp, eid)
            mf = dict(manifest_id=self.next_pk("manifests"), shipment_id=shp["shipment_id"],
                      manifest_number=f"MF-{scode}-9{done:04d}", po_number_ref=ref,
                      product_code_ref=self.prod[p]["product_code"], declared_qty=qty, declared_uom=uom,
                      seal_number=f"SL{rng.randint(1000000, 9999999)}", issued_date=shp["ship_date"])
            self.add_row("manifests", mf, eid)
            noise = max(-0.002, min(0.002, rng.gauss(0, 0.0008)))
            rq = float(round(qty * (1 + noise))) if uom == "GAL" else float(round(qty * (1 + noise), -1))
            rc = dict(receipt_id=self.next_pk("receipts"), receipt_number=f"RCV-{self.next_pk('receipts'):06d}",
                      base_id=b, shipment_id=shp["shipment_id"], po_line_id=None, product_id=p,
                      received_at=ts(when), posted_at=ts(when + dt.timedelta(minutes=rng.randint(5, 90))),
                      qty_received=rq, uom=uom, received_by=rng.choice(people(T, "RECEIVER", b)),
                      status_code="POSTED")
            self.add_row("receipts", rc, eid)
            self.gt[-1]["entity_id"] = rc["receipt_id"]
            for c in later:
                c["qty_conc_gal"] = float(round(c["qty_conc_gal"] + q_gal))
                self.touch("inventory_counts", c, eid)
            inv_date = day + dt.timedelta(days=rng.randint(2, 6))
            ap = inv_date + dt.timedelta(days=rng.randint(0, 3))
            price = contract_price(T, sid, p, ds(day))["unit_price"]
            sim_number = {1: "EL-INV-9", 2: "RC9", 3: f"HD-{inv_date.year}-9", 4: "CBL/9"}[sid] + f"{done:03d}"
            inv = dict(invoice_id=self.next_pk("invoices"), supplier_id=sid,
                       vendor_invoice_number=self.unique_vendor_number(sid, sim_number), invoice_type="INVOICE",
                       po_number_ref=ref, invoice_date=ds(inv_date), ap_received_date=ds(ap), header_total=0.0,
                       status_code="APPROVED", entered_by=rng.choice(people(T, "AP_CLERK")),
                       approved_by=rng.choice(people(T, "AP_APPROVER")))
            self.add_row("invoices", inv, eid)
            line = dict(invoice_line_id=self.next_pk("invoice_lines"), invoice_id=inv["invoice_id"], line_no=1,
                        product_id=p, qty_billed=qty, uom=uom, unit_price=price, line_amount=money(qty * price),
                        bol_number_ref=shp["bol_number"])
            self.add_row("invoice_lines", line, eid)
            self.lines_by_inv[inv["invoice_id"]] = [line]
            inv["header_total"] = line["line_amount"]
            pay_date = inv_date + dt.timedelta(days=self.sup[sid][3] + rng.randint(-5, 2))
            if pay_date <= END:
                inv["status_code"] = "PAID"
                pay = dict(payment_id=self.next_pk("payments"), invoice_id=inv["invoice_id"],
                           payment_date=ds(pay_date), amount_paid=inv["header_total"], payment_method="EFT",
                           payment_reference=f"EFT-{self.next_pk('payments'):06d}")
                self.add_row("payments", pay, eid)
                self.pays_by_inv[inv["invoice_id"]] = [pay]
                self.sym(eid, "PAYMENT", pay["payment_id"], detail="unauthorized purchase paid")
            self.gt[[g["error_id"] for g in self.gt].index(eid)]["dollar_impact"] = inv["header_total"]
            for et, ei in (("SHIPMENT", shp["shipment_id"]), ("MANIFEST", mf["manifest_id"]),
                           ("INVOICE", inv["invoice_id"]), ("INVOICE_LINE", line["invoice_line_id"])):
                self.sym(eid, et, ei, detail="document of the unauthorized delivery")
            self.reserve(("RECEIPT", rc["receipt_id"]), ("SHIPMENT", shp["shipment_id"]),
                         ("INVOICE", inv["invoice_id"]), ("INVOICE_LINE", line["invoice_line_id"]))
            done += 1
        self.record_summary("RECEIVED_WITHOUT_PO", pop, done)

    # ------------------------------------------------------------ 5d. loads recorded before any stock existed
    def load_before_stock(self, n):
        T, rng = self.T, self.rng
        b, p = 6, 3
        start = self.pair_cfg[(b, p)]["start"]
        first = min(r["received_at"] for r in T["receipts"]
                    if r["base_id"] == b and r["product_id"] == p and r["status_code"] == "POSTED")
        cands = [l for l in T["loading_records"] if l["base_id"] == b and l["product_id"] == p
                 and l["status_code"] == "COMPLETED" and l["loaded_at"] > first
                 and l["loaded_at"][:7] == first[:7] and self.free(("LOAD", l["load_id"]))]
        lo = dt.datetime(start.year, start.month, start.day, 7, 0)
        hi = dt.datetime.fromisoformat(first) - dt.timedelta(minutes=30)
        done = 0
        for l in sorted(rng.sample(cands, min(n, len(cands))), key=lambda x: x["load_id"]):
            new = lo + dt.timedelta(seconds=rng.randint(0, int((hi - lo).total_seconds())))
            old = l["loaded_at"]
            l["loaded_at"] = ts(new)
            eid = self.root("DATE_ORDER_VIOLATION", "load_before_any_receipt", "LOAD", l["load_id"], b, p,
                            self.pair_cfg[(b, p)]["supplier_id"], month_key(new),
                            detail=f"loaded_at keyed {ts(new)}, actual {old}; first receipt {first}")
            self.touch("loading_records", l, eid)
            self.sym(eid, "BASE_PRODUCT_PERIOD", key=self.pm(b, p, ts(new)), detail="intra-month timing only")
            self.reserve(("LOAD", l["load_id"]))
            done += 1
        self.record_summary("DATE_ORDER_VIOLATION/load_before_any_receipt", len(cands), done)

    # ------------------------------------------------------------ 7 + 4. receipt quantity errors
    def _receipt_cands(self):
        out = []
        for r in self.T["receipts"]:
            if (r["status_code"] == "POSTED" and r["po_line_id"] and r["shipment_id"] in self.manifest_by_shp
                    and self.free(("RECEIPT", r["receipt_id"]), ("PO_LINE", r["po_line_id"]),
                                  ("PM", self.pm(r["base_id"], r["product_id"], r["received_at"])))):
                out.append(r)
        return out

    def receipt_qty_errors(self, pop):
        rng = self.rng
        n_digit = self.n_for("OFF_BY_DIGIT/receipt", pop)
        n_uom = self.n_for("UOM_MISMATCH/receipt", pop)
        cands = self._receipt_cands()
        rng.shuffle(cands)
        done_d = done_u = 0
        for r in cands:
            if done_d == n_digit and done_u == n_uom:
                break
            if not self.free(("RECEIPT", r["receipt_id"]), ("PO_LINE", r["po_line_id"])):
                continue
            lb = self.prod[r["product_id"]]["lb_per_gal"]
            old_q, old_u = r["qty_received"], r["uom"]
            old_gal = to_gal(old_q, old_u, lb)
            if done_d < n_digit:
                kind = rng.choices(["x10", "div10", "transposed"], [0.35, 0.25, 0.40])[0]
                new_q = old_q * 10 if kind == "x10" else float(round(old_q / 10)) if kind == "div10" else None
                if kind == "transposed":
                    s = str(int(old_q))
                    pairs = [i for i in range(len(s) - 1) if s[i] != s[i + 1]]
                    if pairs:
                        i = rng.choice(pairs)
                        new_q = float(int(s[:i] + s[i + 1] + s[i] + s[i + 2:]))
                    if new_q is None or abs(to_gal(new_q, old_u, lb) - old_gal) <= 3 * qty_tolerance_gal(old_gal):
                        kind, new_q = "x10", old_q * 10
                r["qty_received"] = new_q
                etype, sub, new_u = "OFF_BY_A_DIGIT", f"receipt_{kind}", old_u
                done_d += 1
            else:
                kind = rng.choice(["label_flipped", "number_in_other_unit"])
                if kind == "label_flipped":
                    new_q, new_u = old_q, "LB" if old_u == "GAL" else "GAL"
                else:
                    new_q = float(round(old_q * lb)) if old_u == "GAL" else float(round(old_q / lb))
                    new_u = old_u
                r["qty_received"], r["uom"] = new_q, new_u
                etype, sub = "UOM_MISMATCH", f"receipt_{kind}"
                done_u += 1
            delta = to_gal(new_q, new_u, lb) - old_gal
            eid = self.root(etype, sub, "RECEIPT", r["receipt_id"], r["base_id"], r["product_id"],
                            self.idx["shipments"][r["shipment_id"]]["supplier_id"], r["received_at"][:7],
                            gal=delta, detail=f"recorded {new_q} {new_u}; correct {old_q} {old_u}")
            self.touch("receipts", r, eid)
            self.sym_receipt_chain(eid, r)
            self.reserve(("RECEIPT", r["receipt_id"]), ("PO_LINE", r["po_line_id"]),
                         ("PM", self.pm(r["base_id"], r["product_id"], r["received_at"])))
        self.record_summary("OFF_BY_DIGIT/receipt", pop, done_d)
        self.record_summary("UOM_MISMATCH/receipt", pop, done_u)

    # ------------------------------------------------------------ invoice-line errors
    def _line_cands(self):
        out = []
        for l in self.T["invoice_lines"]:
            inv = self.idx["invoices"][l["invoice_id"]]
            pl = self.inv_po_line(l)
            if (inv["invoice_type"] == "INVOICE" and pl and len(self.pays_by_inv.get(inv["invoice_id"], [])) <= 1
                    and self.free(("INVOICE", inv["invoice_id"]), ("INVOICE_LINE", l["invoice_line_id"]),
                                  ("PO_LINE", pl))):
                out.append((l, inv, pl))
        self.rng.shuffle(out)
        return out

    def _line_root(self, etype, sub, l, inv, dollar, detail):
        r = self.receipt_for_line(l)
        eid = self.root(etype, sub, "INVOICE_LINE", l["invoice_line_id"], r["base_id"], l["product_id"],
                        inv["supplier_id"], r["received_at"][:7], dollar=dollar, detail=detail)
        self.touch("invoice_lines", l, eid)
        self.sym(eid, "INVOICE", inv["invoice_id"])
        return eid

    def billed_gt_received(self, n, pop):
        done = 0
        for l, inv, pl in self._line_cands():
            if done == n:
                break
            if not self.free(("INVOICE", inv["invoice_id"]), ("PO_LINE", pl)):
                continue
            f = self.rng.uniform(1.03, 1.12)
            old = l["qty_billed"]
            new = float(round(old * f)) if l["uom"] == "GAL" else float(round(old * f, -1))
            l["qty_billed"], l["line_amount"] = new, money(new * l["unit_price"])
            eid = self._line_root("BILLED_GT_RECEIVED", "qty_inflated", l, inv,
                                  money((new - old) * l["unit_price"]), f"billed {new} {l['uom']}; shipped {old}")
            self.sym(eid, "PO_LINE", pl)
            self.reprice(inv, eid)
            self.reserve(("INVOICE", inv["invoice_id"]), ("PO_LINE", pl))
            done += 1
        self.record_summary("BILLED_GT_RECEIVED", pop, done)

    def uom_invoice_lines(self, n, pop):
        done = 0
        for l, inv, pl in self._line_cands():
            if done == n:
                break
            if not self.free(("INVOICE", inv["invoice_id"]), ("PO_LINE", pl)):
                continue
            lb = self.prod[l["product_id"]]["lb_per_gal"]
            old_amt = l["line_amount"]
            if l["uom"] == "GAL" and self.rng.random() < 0.5:
                kind = "number_in_lb_labelled_gal"
                l["qty_billed"] = float(round(l["qty_billed"] * lb))
            else:
                kind = "label_flipped"
                l["uom"] = "LB" if l["uom"] == "GAL" else "GAL"
            l["line_amount"] = money(l["qty_billed"] * l["unit_price"])
            eid = self._line_root("UOM_MISMATCH", f"invoice_{kind}", l, inv, l["line_amount"] - old_amt,
                                  f"billed {l['qty_billed']} {l['uom']} at {l['unit_price']}")
            self.sym(eid, "PO_LINE", pl)
            self.reprice(inv, eid)
            self.reserve(("INVOICE", inv["invoice_id"]), ("PO_LINE", pl))
            done += 1
        self.record_summary("UOM_MISMATCH/invoice_line", pop, done)

    def price_variance(self, n, pop):
        done = 0
        for l, inv, pl in self._line_cands():
            if done == n:
                break
            if not self.free(("INVOICE", inv["invoice_id"])):
                continue
            lbp = self.sup[inv["supplier_id"]][5] == "LB"
            up = self.rng.random() < 0.8
            f = (self.rng.uniform(1.06, 1.10) if up else self.rng.uniform(0.90, 0.94)) if lbp else \
                (self.rng.uniform(1.02, 1.08) if up else self.rng.uniform(0.94, 0.98))
            old = l["unit_price"]
            new = round4(old * f) if inv["supplier_id"] != 2 else round4(float(f"{old * f:.2f}"))
            if abs(new - old) <= 0.015:
                continue
            l["unit_price"], l["line_amount"] = new, money(l["qty_billed"] * new)
            eid = self._line_root("PRICE_NE_CONTRACT", "overbilled" if up else "underbilled", l, inv,
                                  money(l["qty_billed"] * (new - old)), f"billed {new}; expected {old}")
            self.reprice(inv, eid)
            self.reserve(("INVOICE", inv["invoice_id"]))
            done += 1
        self.record_summary("PRICE_NE_CONTRACT", pop, done)

    # ------------------------------------------------------------ 1. duplicate invoices
    def duplicates(self, n, pop):
        T, rng = self.T, self.rng
        cands = [i for i in T["invoices"] if i["invoice_type"] == "INVOICE"
                 and i["invoice_date"] <= ds(END - dt.timedelta(days=20))
                 and self.free(("INVOICE", i["invoice_id"]))
                 and all(self.free(("PO_LINE", pl)) for pl in self._po_lines_of("INVOICE", i["invoice_id"]))]
        done = 0
        for orig in rng.sample(cands, min(n, len(cands))):
            exact = rng.random() < 0.6
            num = orig["vendor_invoice_number"]
            new_num = num if exact else self.unique_vendor_number(
                orig["supplier_id"], rng.choice([num + "-1", num + "A", num + " ", " " + num]))
            d = dt.date.fromisoformat(orig["invoice_date"]) + dt.timedelta(days=rng.randint(0, 12))
            d = min(d, END - dt.timedelta(days=5))
            ap = min(d + dt.timedelta(days=rng.randint(0, 4)), END)
            clerks = [c for c in people(T, "AP_CLERK") if c != orig["entered_by"]]
            dup = dict(orig, invoice_id=self.next_pk("invoices"), vendor_invoice_number=new_num,
                       invoice_date=ds(d), ap_received_date=ds(ap), entered_by=rng.choice(clerks),
                       status_code="RECEIVED", approved_by=None)
            pays = []
            pay_date = ap + dt.timedelta(days=rng.randint(5, 20))
            if rng.random() < 0.5 and pay_date <= END:
                dup["status_code"], dup["approved_by"] = "PAID", rng.choice(people(T, "AP_APPROVER"))
            elif ap <= END - dt.timedelta(days=4):
                dup["status_code"], dup["approved_by"] = "APPROVED", rng.choice(people(T, "AP_APPROVER"))
            pls = self._po_lines_of("INVOICE", orig["invoice_id"])
            r0 = self.receipt_for_line(self.lines_by_inv[orig["invoice_id"]][0])
            eid = self.root("DUPLICATE_INVOICE", "exact_number" if exact else "near_duplicate_number", "INVOICE",
                            dup["invoice_id"], r0["base_id"], r0["product_id"], orig["supplier_id"], ds(d)[:7],
                            dollar=dup["header_total"],
                            detail=f"copy of invoice_id {orig['invoice_id']} ({num!r} -> {new_num!r}); "
                                   f"{'PAID' if dup['status_code'] == 'PAID' else 'not yet paid'}")
            self.add_row("invoices", dup, eid)
            self.lines_by_inv[dup["invoice_id"]] = []
            for l in self.lines_by_inv[orig["invoice_id"]]:
                nl = dict(l, invoice_line_id=self.next_pk("invoice_lines"), invoice_id=dup["invoice_id"])
                self.add_row("invoice_lines", nl, eid)
                self.lines_by_inv[dup["invoice_id"]].append(nl)
                self.sym(eid, "INVOICE_LINE", nl["invoice_line_id"])
            if dup["status_code"] == "PAID":
                pay = dict(payment_id=self.next_pk("payments"), invoice_id=dup["invoice_id"],
                           payment_date=ds(pay_date), amount_paid=dup["header_total"], payment_method="EFT",
                           payment_reference=f"EFT-{self.next_pk('payments'):06d}")
                self.add_row("payments", pay, eid)
                self.pays_by_inv[dup["invoice_id"]] = [pay]
                self.sym(eid, "PAYMENT", pay["payment_id"], detail="duplicate paid")
            for pl in pls:
                self.sym(eid, "PO_LINE", pl, detail="billed twice vs received")
            for l in self.lines_by_inv[orig["invoice_id"]]:
                self.sym(eid, "INVOICE_LINE", l["invoice_line_id"],
                         detail="original line: delivery now billed twice, either copy may be flagged")
            self.reserve(("INVOICE", orig["invoice_id"]), ("INVOICE", dup["invoice_id"]),
                         *[("PO_LINE", pl) for pl in pls])
            done += 1
        self.record_summary("DUPLICATE_INVOICE", pop, done)

    # ------------------------------------------------------------ 5a-c. document date-order errors
    def date_order_docs(self, n):
        T, rng = self.T, self.rng
        rec_by_po = {}
        for r in T["receipts"]:
            if r["status_code"] == "POSTED" and r["po_line_id"]:
                rec_by_po.setdefault(self.idx["po_lines"][r["po_line_id"]]["po_id"], []).append(r)
        # a) PO raised after the goods arrived
        cands = [po for po in T["purchase_orders"] if po["po_id"] in rec_by_po
                 and all(self.free(("PO_LINE", r["po_line_id"])) for r in rec_by_po[po["po_id"]])
                 and min(r["received_at"] for r in rec_by_po[po["po_id"]]) <= ds(END - dt.timedelta(days=10))]
        for po in rng.sample(cands, n):
            first = min(r["received_at"] for r in rec_by_po[po["po_id"]])
            old = po["order_date"]
            po["order_date"] = ds(dt.date.fromisoformat(first[:10]) + dt.timedelta(days=rng.randint(1, 8)))
            rs = rec_by_po[po["po_id"]]
            eid = self.root("DATE_ORDER_VIOLATION", "po_dated_after_receipt", "PURCHASE_ORDER", po["po_id"],
                            po["ship_to_base_id"], rs[0]["product_id"], po["supplier_id"], first[:7],
                            detail=f"order_date {po['order_date']} (was {old}); first receipt {first}")
            self.touch("purchase_orders", po, eid)
            for r in rs:
                self.sym(eid, "RECEIPT", r["receipt_id"], detail="received before PO date")
                self.sym(eid, "SHIPMENT", r["shipment_id"], detail="shipped before PO date")
            self.reserve(*[("PO_LINE", r["po_line_id"]) for r in rs], ("PO", po["po_id"]))
        self.record_summary("DATE_ORDER_VIOLATION/po_dated_after_receipt", len(cands), n)
        # b) invoice dated before the delivery it bills
        cands = [(i, self.lines_by_inv[i["invoice_id"]][0]) for i in T["invoices"]
                 if i["invoice_type"] == "INVOICE" and len(self.lines_by_inv.get(i["invoice_id"], [])) == 1
                 and self.free(("INVOICE", i["invoice_id"]))]
        cands = [(i, l) for i, l in cands if self.receipt_for_line(l)]
        for inv, l in rng.sample(cands, n):
            r = self.receipt_for_line(l)
            old = inv["invoice_date"]
            inv["invoice_date"] = ds(dt.date.fromisoformat(r["received_at"][:10]) - dt.timedelta(days=rng.randint(2, 6)))
            eid = self.root("DATE_ORDER_VIOLATION", "invoice_before_receipt", "INVOICE", inv["invoice_id"],
                            r["base_id"], r["product_id"], inv["supplier_id"], r["received_at"][:7],
                            detail=f"invoice_date {inv['invoice_date']} (was {old}); received {r['received_at']}")
            self.touch("invoices", inv, eid)
            self.sym(eid, "INVOICE_LINE", l["invoice_line_id"])
            self.reserve(("INVOICE", inv["invoice_id"]))
        self.record_summary("DATE_ORDER_VIOLATION/invoice_before_receipt", len(cands), n)
        # c) payment dated before the invoice
        cands = [i for i in T["invoices"] if i["invoice_type"] == "INVOICE" and i["status_code"] == "PAID"
                 and len(self.pays_by_inv.get(i["invoice_id"], [])) == 1 and self.free(("INVOICE", i["invoice_id"]))]
        for inv in rng.sample(cands, n):
            p = self.pays_by_inv[inv["invoice_id"]][0]
            old = p["payment_date"]
            p["payment_date"] = ds(dt.date.fromisoformat(inv["invoice_date"]) - dt.timedelta(days=rng.randint(1, 5)))
            r = self.receipt_for_line(self.lines_by_inv[inv["invoice_id"]][0])
            eid = self.root("DATE_ORDER_VIOLATION", "payment_before_invoice", "PAYMENT", p["payment_id"],
                            r["base_id"] if r else None, r["product_id"] if r else None, inv["supplier_id"],
                            p["payment_date"][:7], detail=f"payment {p['payment_date']} (was {old}); "
                                                          f"invoice {inv['invoice_date']}")
            self.touch("payments", p, eid)
            self.sym(eid, "INVOICE", inv["invoice_id"])
            self.reserve(("INVOICE", inv["invoice_id"]))
        self.record_summary("DATE_ORDER_VIOLATION/payment_before_invoice", len(cands), n)

    # ------------------------------------------------------------ 6. missing / truncated manifests
    def manifests(self, n, pop):
        T, rng = self.T, self.rng
        cands = [s for s in T["shipments"] if s["status_code"] == "DELIVERED" and s["shipment_id"] in self.manifest_by_shp
                 and s["shipment_id"] in self.posted_by_shp and self.posted_by_shp[s["shipment_id"]]["po_line_id"]
                 and self.free(("SHIPMENT", s["shipment_id"]),
                               ("PO_LINE", self.posted_by_shp[s["shipment_id"]]["po_line_id"]))]
        done = 0
        for s in rng.sample(cands, min(n, len(cands))):
            m = self.manifest_by_shp[s["shipment_id"]]
            r = self.posted_by_shp[s["shipment_id"]]
            kind = rng.choices(["missing", "truncated_po_ref", "null_quantity", "null_product"],
                               [0.5, 0.2, 0.15, 0.15])[0]
            args = (r["base_id"], r["product_id"], s["supplier_id"], s["ship_date"][:7])
            if kind == "missing":
                eid = self.root("MISSING_TRUNCATED_MANIFEST", kind, "SHIPMENT", s["shipment_id"], *args,
                                detail=f"manifest {m['manifest_number']} never received")
                self.delete_row("manifests", m, eid)
            else:
                eid = self.root("MISSING_TRUNCATED_MANIFEST", kind, "MANIFEST", m["manifest_id"], *args)
                if kind == "truncated_po_ref":
                    old = m["po_number_ref"]
                    m["po_number_ref"] = old[:-rng.choice([2, 3])]
                    self.gt[-1]["detail"] = f"po_number_ref {m['po_number_ref']!r} (full {old!r})"
                elif kind == "null_quantity":
                    m["declared_qty"] = m["declared_uom"] = None
                else:
                    m["product_code_ref"] = m["seal_number"] = None
                self.touch("manifests", m, eid)
                self.sym(eid, "SHIPMENT", s["shipment_id"])
            self.reserve(("SHIPMENT", s["shipment_id"]), ("PO_LINE", r["po_line_id"]))
            done += 1
        self.record_summary("MISSING_TRUNCATED_MANIFEST", pop, done)

    # ------------------------------------------------------------ 8. orphaned loads
    def _load_cands(self):
        out = [l for l in self.T["loading_records"] if l["status_code"] == "COMPLETED" and l["aircraft_tail"] in self.tails
               and self.free(("LOAD", l["load_id"]), ("PM", self.pm(l["base_id"], l["product_id"], l["loaded_at"])))]
        self.rng.shuffle(out)
        return out

    def orphan_loads(self, n, pop):
        rng = self.rng
        stocked = {}
        for b, p in self.pair_cfg:
            stocked.setdefault(b, set()).add(p)
        done = 0
        for l in self._load_cands():
            if done == n:
                break
            b, p = l["base_id"], l["product_id"]
            sid = self.pair_cfg[(b, p)]["supplier_id"]
            if rng.random() < 0.7:
                while True:
                    bad = rng.choice([f"XT-1{rng.randint(30, 99)}", "UNK", "TBD", "XT-", f"XT-{rng.randint(200, 299)}"])
                    if norm_tail(bad) not in self.tails:
                        break
                old = l["aircraft_tail"]
                l["aircraft_tail"] = bad
                eid = self.root("ORPHANED_LOAD", "unregistered_aircraft", "LOAD", l["load_id"], b, p, sid,
                                l["loaded_at"][:7], detail=f"tail {bad!r}; actual {old}")
            else:
                wrong = sorted({1, 2, 3} - stocked[b])[0] if len({1, 2, 3} - stocked[b]) == 1 else \
                    rng.choice(sorted({1, 2, 3} - stocked[b]))
                r_old = self.prod[p]["water_gal_per_conc_gal"]
                l["product_id"] = wrong
                eid = self.root("ORPHANED_LOAD", "product_not_stocked_at_base", "LOAD", l["load_id"], b, wrong, sid,
                                l["loaded_at"][:7], gal=l["mixed_gal_loaded"] / (1 + r_old),
                                detail=f"product keyed {self.prod[wrong]['product_code']}; actual "
                                       f"{self.prod[p]['product_code']}")
                self.sym(eid, "BASE_PRODUCT_PERIOD", key=self.pm(b, p, l["loaded_at"]),
                         detail="consumption missing from the real product's roll-forward")
                self.sym(eid, "BASE_PRODUCT_PERIOD", key=self.pm(b, wrong, l["loaded_at"]),
                         detail="consumption of a product the base does not stock")
            self.touch("loading_records", l, eid)
            self.reserve(("LOAD", l["load_id"]))
            done += 1
        self.record_summary("ORPHANED_LOAD", pop, done)

    # ------------------------------------------------------------ 7b. off-by-digit loads
    def load_digit_errors(self, n, pop):
        done = 0
        for l in self._load_cands():
            if done == n:
                break
            r = self.prod[l["product_id"]]["water_gal_per_conc_gal"]
            old = l["mixed_gal_loaded"]
            l["mixed_gal_loaded"] = old * 10
            b, p = l["base_id"], l["product_id"]
            eid = self.root("OFF_BY_A_DIGIT", "load_x10", "LOAD", l["load_id"], b, p,
                            self.pair_cfg[(b, p)]["supplier_id"], l["loaded_at"][:7], gal=-9 * old / (1 + r),
                            detail=f"{old * 10:.0f} mixed gal into {l['aircraft_tail']}; actual {old:.0f}")
            self.touch("loading_records", l, eid)
            self.sym(eid, "BASE_PRODUCT_PERIOD", key=self.pm(b, p, l["loaded_at"]), detail="roll-forward variance")
            self.sym(eid, "BASE_PRODUCT_FROM", key=f"{b}|{p}|{l['loaded_at'][:7]}",
                     detail="running-balance exceptions on this base+product from this month on")
            self.reserve(("LOAD", l["load_id"]))
            done += 1
        self.record_summary("OFF_BY_DIGIT/load", pop, done)

    # ------------------------------------------------------------ 9. stale / inconsistent status
    def statuses(self):
        T, rng = self.T, self.rng
        made = {}

        def bump(k):
            made[k] = made.get(k, 0) + 1

        def recp(r):
            return (r["base_id"], r["product_id"])

        # invalid raw codes
        invs = [i for i in T["invoices"] if i["status_code"] == "PAID" and self.free(("INVOICE", i["invoice_id"]))]
        for inv, code in zip(rng.sample(invs, 4), ["Paid", "PD", "PAID ", "paid"]):
            inv["status_code"] = code
            eid = self.root("STALE_INCONSISTENT_STATUS", "invalid_code", "INVOICE", inv["invoice_id"],
                            supplier=inv["supplier_id"], period=inv["invoice_date"][:7], detail=f"status {code!r}")
            self.touch("invoices", inv, eid)
            self.reserve(("INVOICE", inv["invoice_id"]))
            bump("invalid_code")
        pos = [p for p in T["purchase_orders"] if p["status_code"] == "CLOSED" and self.free(("PO", p["po_id"]))]
        for po, code in zip(rng.sample(pos, 3), ["Closed", "CLSD", "CLOSED "]):
            po["status_code"] = code
            eid = self.root("STALE_INCONSISTENT_STATUS", "invalid_code", "PURCHASE_ORDER", po["po_id"],
                            po["ship_to_base_id"], supplier=po["supplier_id"], period=po["order_date"][:7],
                            detail=f"status {code!r}")
            self.touch("purchase_orders", po, eid)
            self.reserve(("PO", po["po_id"]))
            bump("invalid_code")
        rcs = [r for r in T["receipts"] if r["status_code"] == "POSTED" and r["po_line_id"]
               and self.free(("RECEIPT", r["receipt_id"]), ("PO_LINE", r["po_line_id"]))]
        for r, code in zip(rng.sample(rcs, 2), ["Posted", "POST"]):
            r["status_code"] = code
            eid = self.root("STALE_INCONSISTENT_STATUS", "invalid_code", "RECEIPT", r["receipt_id"], *recp(r),
                            period=r["received_at"][:7], detail=f"status {code!r}")
            self.touch("receipts", r, eid)
            self.sym(eid, "BASE_PRODUCT_PERIOD", key=self.pm(*recp(r), r["received_at"]),
                     detail="if the code is filtered out, the receipt drops out of the roll-forward")
            self.reserve(("RECEIPT", r["receipt_id"]), ("PO_LINE", r["po_line_id"]))
            bump("invalid_code")
        lds = self._load_cands()
        for l, code in zip(lds[:3], ["Completed", "COMPLETE", "completed"]):
            l["status_code"] = code
            eid = self.root("STALE_INCONSISTENT_STATUS", "invalid_code", "LOAD", l["load_id"], l["base_id"],
                            l["product_id"], period=l["loaded_at"][:7], detail=f"status {code!r}")
            self.touch("loading_records", l, eid)
            self.sym(eid, "BASE_PRODUCT_PERIOD", key=self.pm(l["base_id"], l["product_id"], l["loaded_at"]),
                     detail="if the code is filtered out, the load drops out of the roll-forward")
            self.reserve(("LOAD", l["load_id"]))
            bump("invalid_code")
        # PO closed while a line is still open
        open_lines = {}
        for pl in T["po_lines"]:
            if not pl["receipt_complete"]:
                open_lines.setdefault(pl["po_id"], []).append(pl)
        pos = [p for p in T["purchase_orders"] if p["status_code"] == "OPEN" and p["po_id"] in open_lines
               and self.free(("PO", p["po_id"]))]
        for po in rng.sample(pos, min(3, len(pos))):
            po["status_code"] = "CLOSED"
            eid = self.root("STALE_INCONSISTENT_STATUS", "po_closed_with_open_line", "PURCHASE_ORDER", po["po_id"],
                            po["ship_to_base_id"], supplier=po["supplier_id"], period=po["order_date"][:7],
                            detail="header CLOSED, line receipt_complete = 0")
            self.touch("purchase_orders", po, eid)
            for pl in open_lines[po["po_id"]]:
                self.sym(eid, "PO_LINE", pl["po_line_id"])
            self.reserve(("PO", po["po_id"]))
            bump("po_closed_with_open_line")
        # invoice PAID with no payment / paid but status not updated
        invs = [i for i in T["invoices"] if i["status_code"] == "PAID" and i["invoice_type"] == "INVOICE"
                and len(self.pays_by_inv.get(i["invoice_id"], [])) == 1 and self.free(("INVOICE", i["invoice_id"]))]
        picks = rng.sample(invs, 6)
        for inv in picks[:3]:
            pay = self.pays_by_inv[inv["invoice_id"]][0]
            eid = self.root("STALE_INCONSISTENT_STATUS", "paid_without_payment", "INVOICE", inv["invoice_id"],
                            supplier=inv["supplier_id"], period=inv["invoice_date"][:7], dollar=inv["header_total"],
                            detail="status PAID but no payment exists; vendor balance misreported")
            self.delete_row("payments", pay, eid)
            self.pays_by_inv[inv["invoice_id"]] = []
            self.reserve(("INVOICE", inv["invoice_id"]))
            bump("paid_without_payment")
        for inv in picks[3:]:
            inv["status_code"] = "APPROVED"
            eid = self.root("STALE_INCONSISTENT_STATUS", "paid_but_status_approved", "INVOICE", inv["invoice_id"],
                            supplier=inv["supplier_id"], period=inv["invoice_date"][:7],
                            detail="fully paid but status still APPROVED (risk of paying again)")
            self.touch("invoices", inv, eid)
            self.reserve(("INVOICE", inv["invoice_id"]))
            bump("paid_but_status_approved")
        # aircraft status contradicted by loads
        loads_by_tail = {}
        for l in T["loading_records"]:
            if status_norm(l["status_code"]) == "COMPLETED" and l["aircraft_tail"] in self.tails:
                loads_by_tail.setdefault(l["aircraft_tail"], []).append(l)
        recent = ts(AS_OF - dt.timedelta(days=60))
        acs = [a for a in T["aircraft"] if self.free(("AIRCRAFT", a["aircraft_id"]))
               and sum(1 for l in loads_by_tail.get(a["tail_number"], []) if l["loaded_at"] > recent) >= 3]
        rng.shuffle(acs)
        for a in acs[:3]:
            ls = sorted((l for l in loads_by_tail[a["tail_number"]] if l["loaded_at"] > recent),
                        key=lambda l: l["loaded_at"])
            pivot = dt.datetime.fromisoformat(ls[-3]["loaded_at"]) - dt.timedelta(hours=1)
            a["status_code"], a["status_updated_at"] = "OUT_OF_SERVICE", ts(pivot)
            eid = self.root("STALE_INCONSISTENT_STATUS", "out_of_service_but_loaded", "AIRCRAFT", a["aircraft_id"],
                            a["_home_base"], period=ts(pivot)[:7],
                            detail=f"OUT_OF_SERVICE since {ts(pivot)} yet loaded afterwards")
            self.touch("aircraft", a, eid)
            for l in loads_by_tail[a["tail_number"]]:
                if l["loaded_at"] > ts(pivot):
                    self.sym(eid, "LOAD", l["load_id"], detail="load by an aircraft marked out of service")
            self.reserve(("AIRCRAFT", a["aircraft_id"]))
            bump("out_of_service_but_loaded")
        for a in acs[3:5]:
            when = AS_OF - dt.timedelta(days=rng.randint(120, 300))
            a["status_updated_at"] = ts(when.replace(hour=9, minute=0, second=0))
            eid = self.root("STALE_INCONSISTENT_STATUS", "status_not_updated", "AIRCRAFT", a["aircraft_id"],
                            a["_home_base"], period=a["status_updated_at"][:7],
                            detail=f"status last updated {a['status_updated_at']} despite later loads")
            self.touch("aircraft", a, eid)
            for l in loads_by_tail[a["tail_number"]]:
                if l["loaded_at"] > a["status_updated_at"]:
                    self.sym(eid, "LOAD", l["load_id"], detail="load after the last status update")
            self.reserve(("AIRCRAFT", a["aircraft_id"]))
            bump("status_not_updated")
        for k, v in made.items():
            self.record_summary(f"STALE_INCONSISTENT_STATUS/{k}", None, v)

    # ------------------------------------------------------------ traps that an injection overrode
    def supersede_traps(self):
        hit = {(g["entity_type"], g["entity_id"]) for g in self.gt if g["entity_id"] is not None}
        for t in self.traps:
            if (t["entity_type"], t["entity_id"]) in hit:
                t["role"] = "TRAP_SUPERSEDED"
                t["detail"] += " | superseded: this record was also given an injected error"
