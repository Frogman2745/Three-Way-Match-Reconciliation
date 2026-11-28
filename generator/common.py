"""Shared constants and helpers for the fictional retardant-operations generator.

BLIND-AUDIT RULE: do not read anything in generator/ or ground_truth/ until your
audit (Instruction 4) is finished. These files describe exactly what was injected.
"""
import datetime as dt
import math
import re
from decimal import Decimal, ROUND_HALF_UP

SEED = 20250401

START = dt.date(2025, 4, 1)
END = dt.date(2026, 9, 30)
AS_OF = dt.datetime(2026, 9, 30, 23, 59, 59)

# Seasonal load multiplier by calendar month (summer ~5x winter).
MONTH_MULT = {1: .20, 2: .20, 3: .25, 4: .40, 5: .60, 6: 1.0,
              7: 1.0, 8: 1.0, 9: .90, 10: .70, 11: .35, 12: .20}

# Approved review thresholds (docs/02_data_model.md section 7).
QTY_TOL_PCT = 0.005
QTY_TOL_ABS_GAL = 5.0
PRICE_TOL = 0.01
RF_TOL_PCT = 0.01

# Simulation guard: a load only happens if this much concentrate stays in the tank.
SAFETY_STOCK_GAL = 300.0


def ts(x: dt.datetime) -> str:
    return x.strftime("%Y-%m-%d %H:%M:%S")


def ds(x) -> str:
    return x.strftime("%Y-%m-%d")


def month_key(x) -> str:
    return x.strftime("%Y-%m")


def month_end(d: dt.date) -> dt.date:
    first_next = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return first_next - dt.timedelta(days=1)


def days_in_month(d: dt.date) -> int:
    return month_end(d).day


def daterange(a: dt.date, b: dt.date):
    d = a
    while d <= b:
        yield d
        d += dt.timedelta(days=1)


def poisson(rng, lam: float) -> int:
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def money(x: float) -> float:
    """Round half-up to cents (what an AP system does), avoiding float repr surprises."""
    return float(Decimal(repr(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def round4(x: float) -> float:
    return float(Decimal(repr(x)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def norm_ref(s) -> str:
    """Reference normalisation: upper case, alphanumerics only."""
    return "".join(ch for ch in (s or "").upper() if ch.isalnum())


_TAIL = re.compile(r"^XT-?(\d{3})$")


def norm_tail(s) -> str:
    t = (s or "").upper().replace(" ", "").strip()
    m = _TAIL.match(t)
    return f"XT-{m.group(1)}" if m else t


# Status semantics: legacy/misspelled codes mapped to what they MEAN.
# The data keeps the raw value; only the oracle uses this mapping.
STATUS_MEANING = {
    "PD": "PAID", "CLSD": "CLOSED", "POST": "POSTED", "COMPLETE": "COMPLETED",
}


def status_norm(s) -> str:
    t = (s or "").strip().upper()
    return STATUS_MEANING.get(t, t)


def to_gal(qty, uom, lb_per_gal):
    if qty is None or uom is None:
        return None
    return qty if uom == "GAL" else qty / lb_per_gal


def qty_tolerance_gal(reference_gal: float) -> float:
    return max(QTY_TOL_PCT * abs(reference_gal), QTY_TOL_ABS_GAL)
