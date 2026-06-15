"""Eval harness — accuracy vs dataset ground truth (DESIGN.md §5 mapping, §9 targets).

Maps the katanaml `gt_parse` onto our canonical Invoice, runs the pipeline over a
folder of image+gt pairs, and reports per-field accuracy, line-item match rate, and
reconciliation pass rate.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..ocr import OCREngine
from ..routing import extract_invoice
from ..schema import (
    Invoice,
    LineItem,
    Party,
    normalize_date,
    normalize_number,
    normalize_quantity,
)
from ..validation import validate

# Header fields scored for per-field accuracy.
_HEADER_FIELDS = ("invoice_number", "issue_date", "seller_name", "buyer_name",
                  "subtotal", "tax", "total")


def map_ground_truth(gt_parse: dict) -> Invoice:
    """Map the dataset's nested gt_parse (header/items/summary) to a canonical Invoice."""
    header = gt_parse.get("header", {})
    summary = gt_parse.get("summary", {})
    items = gt_parse.get("items", [])

    line_items = [
        LineItem(
            description=str(it.get("item_desc", "")).strip(),
            quantity=normalize_quantity(it.get("item_qty")),
            unit_price=normalize_number(it.get("item_net_price")),
            amount=normalize_number(it.get("item_net_worth")),
            vat=it.get("item_vat"),
            gross=normalize_number(it.get("item_gross_worth")),
        )
        for it in items
    ]

    return Invoice(
        invoice_number=header.get("invoice_no"),
        issue_date=normalize_date(header.get("invoice_date")),
        seller=Party(name=header.get("seller"), tax_id=header.get("seller_tax_id")),
        buyer=Party(name=header.get("client"), tax_id=header.get("client_tax_id")),
        line_items=line_items,
        subtotal=normalize_number(summary.get("total_net_worth")),
        tax=normalize_number(summary.get("total_vat")),
        total=normalize_number(summary.get("total_gross_worth")),
    )


def _str_eq(a: str | None, b: str | None) -> bool:
    return (a or "").strip().lower() == (b or "").strip().lower()


def _name_match(pred: str | None, truth: str | None) -> bool:
    """Seller/buyer match by containment, not exact equality.

    The dataset packs the whole party block (company name + full address) into one
    ground-truth string, e.g. "Bradley-Andrade 9879 Elizabeth Common ...". We extract
    just the company name. Count it correct when the extracted name appears within the
    GT block (or vice-versa) — exact equality would score a correct name as wrong.
    """
    p = (pred or "").strip().lower()
    t = (truth or "").strip().lower()
    if not p or not t:
        return False
    return p in t or t in p


def _num_eq(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= 0.02 * max(1.0, abs(b))


def _present(v) -> bool:
    """True if a predicted/GT value is actually present (non-empty)."""
    if v is None:
        return False
    if isinstance(v, str):
        return bool(v.strip())
    return True


def _confusion(pred, truth, eq) -> str:
    """Classify one field for precision/recall/F1.

    TP: GT present and prediction matches it.
    FP: prediction present but GT absent (HALLUCINATION), or value mismatch.
    FN: GT present but prediction absent.
    TN: both absent (correctly produced nothing — not counted in P/R).
    """
    p, t = _present(pred), _present(truth)
    if p and t:
        return "TP" if eq(pred, truth) else "FP"
    if p and not t:
        return "FP"  # predicted a value the document doesn't have → hallucination
    if not p and t:
        return "FN"
    return "TN"


def compare(predicted: Invoice, truth: Invoice) -> dict:
    """Compare a predicted Invoice against ground truth — only where the GT has a value.

    GROUND-TRUTH-AWARE: a field is scored only when the dataset actually provides it.
    If the ground truth leaves a field null (e.g. no unit_price column on the document),
    it's recorded as None ("not applicable") and excluded from accuracy — we never
    penalize the model for not producing a value the document doesn't contain. Each
    `fields` entry is True (match), False (mismatch), or None (GT absent → skip).
    """
    def score_str(p, t):
        return None if not t else _str_eq(p, t)

    def score_num(p, t):
        return None if t is None else _num_eq(p, t)

    fields = {
        "invoice_number": score_str(predicted.invoice_number, truth.invoice_number),
        "issue_date": score_str(predicted.issue_date, truth.issue_date),
        "seller_name": None if not truth.seller.name
        else _name_match(predicted.seller.name, truth.seller.name),
        "buyer_name": None if not truth.buyer.name
        else _name_match(predicted.buyer.name, truth.buyer.name),
        "subtotal": score_num(predicted.subtotal, truth.subtotal),
        "tax": score_num(predicted.tax, truth.tax),
        "total": score_num(predicted.total, truth.total),
    }

    # Per-field confusion outcome for precision/recall/F1 (standard KIE metric).
    # Unlike `fields` (accuracy, which skips GT-absent fields), this also scores the
    # GT-absent case: a value predicted where the GT has none is a FALSE POSITIVE —
    # i.e. a hallucination. That's how the metric catches an invented seller name.
    confusion = {
        "invoice_number": _confusion(predicted.invoice_number, truth.invoice_number, _str_eq),
        "issue_date": _confusion(predicted.issue_date, truth.issue_date, _str_eq),
        "seller_name": _confusion(predicted.seller.name, truth.seller.name, _name_match),
        "buyer_name": _confusion(predicted.buyer.name, truth.buyer.name, _name_match),
        "subtotal": _confusion(predicted.subtotal, truth.subtotal, _num_eq),
        "tax": _confusion(predicted.tax, truth.tax, _num_eq),
        "total": _confusion(predicted.total, truth.total, _num_eq),
    }

    # Line items: match each GT row to a predicted row by description (containment, to
    # tolerate OCR/phrasing drift), then check only the sub-fields the GT provides.
    remaining = list(predicted.line_items)
    matched = 0
    for t in truth.line_items:
        t_desc = (t.description or "").strip().lower()
        p = next(
            (li for li in remaining
             if t_desc and (t_desc in (li.description or "").strip().lower()
                            or (li.description or "").strip().lower() in t_desc)),
            None,
        )
        if not p:
            continue
        remaining.remove(p)  # one prediction per GT row
        checks = [
            score_num(p.quantity, t.quantity),
            score_num(p.unit_price, t.unit_price),
            score_num(p.amount, t.amount),
        ]
        if all(c is not False for c in checks):  # all present-in-GT sub-fields agree
            matched += 1
    line_item_rate = matched / len(truth.line_items) if truth.line_items else 1.0

    return {
        "fields": fields,
        "confusion": confusion,
        "line_item_rate": line_item_rate,
        "reconciles": not validate(predicted),
    }


def evaluate(folder: str | Path, ocr_engine: OCREngine | None = None) -> dict:
    """Run the pipeline over image+gt pairs under ``folder`` and aggregate accuracy.

    Layout: ``folder/ground_truth/*.json`` (each with a ``gt_parse`` key) and a matching
    ``folder/images/<stem>.*`` image. Returns per-field accuracy, mean line-item rate,
    and reconciliation pass rate.
    """
    folder = Path(folder)
    gt_dir = folder / "ground_truth"
    img_dir = folder / "images"

    field_hits = {f: 0 for f in _HEADER_FIELDS}      # times the field matched
    field_scored = {f: 0 for f in _HEADER_FIELDS}    # times the field was applicable (GT present)
    counts = {f: {"TP": 0, "FP": 0, "FN": 0, "TN": 0} for f in _HEADER_FIELDS}
    line_rates: list[float] = []
    reconciles = 0
    escalated = 0  # how many docs the gate sent to Tier 2
    n = 0

    for gt_path in sorted(gt_dir.glob("*.json")):
        image = next(img_dir.glob(f"{gt_path.stem}.*"), None)
        if image is None:
            continue
        gt_parse = json.loads(gt_path.read_text()).get("gt_parse", {})
        truth = map_ground_truth(gt_parse)

        env = extract_invoice(str(image), ocr_engine=ocr_engine)
        result = compare(env.invoice, truth)

        for f, ok in result["fields"].items():
            if ok is None:  # GT didn't provide this field → not applicable, skip
                continue
            field_scored[f] += 1
            field_hits[f] += int(ok)
        for f, outcome in result["confusion"].items():
            counts[f][outcome] += 1
        line_rates.append(result["line_item_rate"])
        reconciles += int(result["reconciles"])
        escalated += int(env.path_taken != "tier1-text")
        n += 1

    def prf(c: dict) -> dict:
        tp, fp, fn = c["TP"], c["FP"], c["FN"]
        precision = tp / (tp + fp) if (tp + fp) else None
        recall = tp / (tp + fn) if (tp + fn) else None
        f1 = (2 * precision * recall / (precision + recall)
              if precision and recall else (0.0 if (tp + fp + fn) else None))
        return {"precision": precision, "recall": recall, "f1": f1, **c}

    per_field_prf = {f: prf(counts[f]) for f in _HEADER_FIELDS}
    # Micro-averaged F1 across all header fields (the standard headline KIE number).
    tot = {k: sum(counts[f][k] for f in _HEADER_FIELDS) for k in ("TP", "FP", "FN", "TN")}
    micro = prf(tot)

    return {
        "n": n,
        # accuracy = hits / times-applicable (not / n), so unscored fields don't drag it down
        "field_accuracy": {
            f: (field_hits[f] / field_scored[f] if field_scored[f] else None)
            for f in _HEADER_FIELDS
        },
        "field_scored": field_scored,
        "field_prf": per_field_prf,
        "micro_f1": micro["f1"],
        "micro_precision": micro["precision"],
        "micro_recall": micro["recall"],
        "hallucinations": tot["FP"],  # values predicted where GT had none (or wrong)
        "line_item_rate": (sum(line_rates) / len(line_rates) if line_rates else 0.0),
        "reconciliation_pass_rate": (reconciles / n if n else 0.0),
        "escalation_rate": (escalated / n if n else 0.0),
    }


def _pct(x) -> str:
    return "  n/a" if x is None else f"{x * 100:5.1f}%"


def format_report(result: dict) -> str:
    """Render an eval result dict as a readable text table."""
    prf = result.get("field_prf", {})
    lines = [f"Evaluated {result['n']} document(s)", "",
             "Per-field  precision / recall / F1  (TP/FP/FN):"]
    for f in result["field_accuracy"]:
        c = prf.get(f, {})
        lines.append(
            f"  {f:<16} {_pct(c.get('precision'))} / {_pct(c.get('recall'))} / "
            f"{_pct(c.get('f1'))}   ({c.get('TP',0)}/{c.get('FP',0)}/{c.get('FN',0)})"
        )
    lines.append("")
    lines.append(f"Micro-avg F1 (header):    {_pct(result.get('micro_f1'))}")
    lines.append(f"Hallucinations (FP):      {result.get('hallucinations', 0)}")
    lines.append(f"Line-item match rate:     {_pct(result['line_item_rate'])}")
    lines.append(f"Reconciliation pass rate: {_pct(result['reconciliation_pass_rate'])}")
    lines.append(f"Escalation rate (→Tier 2):{_pct(result['escalation_rate'])}")
    return "\n".join(lines)


__all__ = ["map_ground_truth", "compare", "evaluate", "format_report"]
