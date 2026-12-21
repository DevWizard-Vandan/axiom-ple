"""Bounded, deterministic engineering checks. No model or task data is persisted."""
from __future__ import annotations

import math
import re
from typing import Any

import pint

UNITS = pint.UnitRegistry(autoconvert_offset_to_baseunit=False)
MAX_CHECKS = 32


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    return value


def _unit(s: str):
    if not isinstance(s, str) or len(s) > 120:
        raise ValueError("unit expression must be a short string")
    # Unit names, multiplication, division, parentheses and numeric exponents.
    # No function calls, attribute access or arbitrary Python execution.
    s = s.strip() or "dimensionless"
    if not re.fullmatch(r"[\w\s*/^().%+\-°µμΩ·]+", s):
        raise ValueError("invalid characters in unit expression")
    return UNITS.parse_units(s.replace("·", "*"))


def quantity_check(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert actual to reference units, compare and state the signed margin.

    `tolerance` is an absolute tolerance in the reference unit. Invalid or
    incompatible units are errors, never passes. This validates a supplied
    numerical relationship, not the provenance or correctness of its inputs.
    """
    if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS:
        raise ValueError(f"provide 1 to {MAX_CHECKS} checks")
    results = []
    for i, c in enumerate(checks):
        label = str(c.get("label", f"check-{i+1}"))[:120] if isinstance(c, dict) else f"check-{i+1}"
        try:
            if not isinstance(c, dict):
                raise ValueError("each check must be an object")
            actual = _number(c["actual"], "actual")
            reference = _number(c["reference"], "reference")
            tol = _number(c.get("tolerance", 0.0), "tolerance")
            if tol < 0:
                raise ValueError("tolerance must be nonnegative")
            u_actual, u_ref = _unit(c["actual_unit"]), _unit(c["reference_unit"])
            converted = float(UNITS.Quantity(actual, u_actual).to(u_ref).magnitude)
            if not math.isfinite(converted):
                raise ValueError("converted value is nonfinite")
            delta = converted - reference
            op = c.get("relation", "eq")
            if op == "le":
                margin = -delta
            elif op == "ge":
                margin = delta
            elif op == "eq":
                margin = -abs(delta)
            else:
                raise ValueError("relation must be le, ge or eq")
            if not math.isfinite(margin):
                raise ValueError("comparison margin is nonfinite")
            # A tiny machine-roundoff allowance is separate from user tolerance.
            # Do not treat a genuinely violated constraint as safe: use exact
            # comparison at zero tolerance, except near equality from conversion.
            allowance = 4 * max(math.ulp(converted), math.ulp(reference)) if op == "eq" else 0.0
            results.append({"label": label, "status": "pass" if margin >= -(tol + allowance) else "fail",
                            "actual_in_reference_unit": converted, "reference": reference,
                            "unit": str(u_ref), "relation": op, "margin": margin,
                            "tolerance": tol})
        except (KeyError, ValueError, TypeError, ArithmeticError, pint.PintError) as exc:
            results.append({"label": label, "status": "error", "error": str(exc)[:300]})
    return results


class Ledger:
    """Bounded session-local structured notes; assertions are not proof."""

    def __init__(self, limit: int = 48):
        self.limit = limit
        self.entries: dict[str, dict[str, str]] = {}

    def record(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
            raise ValueError("provide 1 to 16 ledger entries")
        updated = 0
        staged = dict(self.entries)
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("ledger entries must be objects")
            key = str(entry.get("id", "")).strip()[:100]
            state = entry.get("status", "open")
            kind = entry.get("kind", "constraint")
            if not key or state not in {"open", "checked", "failed", "assumed"}:
                raise ValueError("entry needs id and status open/checked/failed/assumed")
            if kind not in {"constraint", "input", "calculation", "deliverable", "assumption"}:
                raise ValueError("invalid ledger entry kind")
            if key not in staged and len(staged) >= self.limit:
                raise ValueError("ledger full; update an existing id")
            evidence = str(entry.get("evidence", ""))[:400]
            if state == "checked" and not evidence.strip():
                raise ValueError("checked entries require a source or check reference")
            staged[key] = {"id": key, "kind": kind, "status": state,
                                 "claim": str(entry.get("claim", ""))[:400], "evidence": evidence}
            updated += 1
        self.entries = staged
        return {"updated": updated, "total": len(self.entries), "unresolved": len(self.unresolved())}

    def unresolved(self) -> list[dict[str, str]]:
        return [r for r in self.entries.values() if r["status"] in {"open", "failed", "assumed"}]

    def snapshot(self) -> list[dict[str, str]]:
        # Put unresolved critical items first in the review context.
        return sorted(self.entries.values(), key=lambda r: (r["status"] == "checked", r["kind"] != "constraint"))
