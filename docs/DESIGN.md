# DESIGN — Invoice Extraction Workflow (katanaml invoices)

> This document is the single source of truth for the system design. Feed it to any
> new session to restore full context. It is written to be read top-to-bottom by
> someone who has never seen this project.

---

## 1. Problem statement

Design a financial-document extraction workflow. Pick one representative public-domain
document, and build an **LLM-based prompt workflow** that extracts **structured data**
from it. Design and develop it **with production deployment in mind**.

## 2. Decisions locked (and why)

| Decision | Choice | Why |
|---|---|---|
| Document type | **Invoices** | Universal, clear schema, abundant public data |
| Dataset | **`katanaml-org/invoices-donut-data-v1`** (Hugging Face) | Clean synthetic invoices (image + JSON), formal-invoice layout, **with full header + line-item + summary ground truth** → can score everything incl. line items, and reconcile (net+vat=gross). Chosen over FATURA (no line-item labels) and CORD (crumpled receipt scans, OCR-hostile). |
| Input nature | **Image-only** | Dataset ships as images, so **OCR is a mandatory first stage** for every doc |
| Strategy | **Hybrid: OCR → rules first → LLM on low confidence** | Cheapest path that works; escalate only when needed |
| Confidence gate | **Extraction quality** (not raw OCR confidence) | Clean OCR text still defeats rules across layout variety; gate on "did we get valid fields that reconcile" |
| First-pass extractor | **Rules/regex + layout over OCR output** | Cheap, deterministic, no LLM cost on easy docs |
| LLM | **Claude Sonnet 4.6 on Amazon Bedrock**, inference profile **`us.anthropic.claude-sonnet-4-6`** (region `us-east-1`), offline **mock mode** | Bedrock = AWS-native auth/billing; Sonnet = best speed/cost for extraction (OCR quality, not the LLM, is the dominant error source — bigger model buys little; keep Opus as an eval-gated escalation only). Bare `anthropic.claude-sonnet-4-6` rejects on-demand → must use the `us.` cross-region inference profile (verified callable). Runs in CI / on a reviewer laptop with no AWS creds (mock); real Bedrock call when creds present. `temperature=0` valid on Sonnet 4.6 (sampling-param removal only affects Opus 4.7+/Fable). |
| OCR engine | **Tesseract**, behind a swappable interface | Lightest reliable install on macOS; PaddleOCR/docTR swap = one file |
| Multimodal vision LLM | **Stubbed / described only** | Named as the next escalation lane, not built for the demo |

## 3. The core flow

```
invoice image
     │
     ▼
[ Ingestion ]  load image (and PDF-text path reserved for future born-digital docs)
     │
     ▼
[ OCR ]  Tesseract → text + word bboxes + per-word confidence
     │
     ▼
[ Rules extractor ]  regex + layout over OCR output → candidate Invoice (cheap, no LLM)
     │
     ▼
[ Confidence gate ]  score EXTRACTION QUALITY:
     │                 - required fields present? (invoice#, total, ≥1 line item)
     │                 - do line items reconcile to total?
     │                 - parse/format sane?
     ├── score HIGH ──► accept rules result
     │
     └── score LOW  ──► [ LLM extractor ]  OCR text → Claude (structured output) → Invoice
     │
     ▼
[ Validation ]  Pydantic schema + business rules (reconciliation)
     │                 └── on failure → bounded auto-repair loop (feed errors back to LLM, max N retries)
     │
     ▼
[ Output ]  validated Invoice JSON + provenance (bbox/page) + confidence + which path was used
     │
     └── still failing after retries ──► human-review queue (future)
```

**One-line summary:** OCR every doc → try cheap rules → if the result isn't trustworthy,
escalate to the LLM → validate and repair → emit canonical JSON.

## 4. Modular directory structure (layer-separated)

Layers are physically separated so each can be built, tested, and swapped independently.

```
invoice-extractor/
├── CLAUDE.md                     # goals, requirements, working principles (always loaded)
├── README.md                     # how to install & run (one-command demo)
├── docs/
│   ├── DESIGN.md                 # this file — full design context
│   └── IMPLEMENTATION_PROMPTS.md # copy-paste prompts to build each module
│
├── backend/                      # ── BACKEND LAYER (the pipeline) ──
│   ├── pyproject.toml            # package config, deps, console script
│   ├── src/invoice_extractor/
│   │   ├── config/               # settings (env-driven: API key, thresholds, model id)
│   │   ├── schema/               # canonical Pydantic models (Invoice, LineItem, Party)
│   │   ├── ingestion/            # load image / (future) PDF-text extraction
│   │   ├── ocr/                  # OCR interface + Tesseract implementation (swappable)
│   │   ├── extraction/
│   │   │   ├── rules.py          # cheap first-pass: regex + layout over OCR
│   │   │   └── llm.py            # Claude extractor (structured output) + mock mode
│   │   ├── routing/              # confidence gate + orchestrator (decides rules vs LLM)
│   │   ├── validation/           # schema validation + reconciliation + auto-repair loop
│   │   ├── observability/        # structured logging, trace id, token/cost/latency metrics
│   │   ├── eval/                 # field-level + line-item precision/recall vs dataset ground truth
│   │   └── cli.py                # `invoice-extract <file>` entrypoint
│   └── tests/                    # unit + ≥1 integration test (run offline via mock LLM)
│
├── api/                          # ── API LAYER ──
│   └── (FastAPI service exposing POST /extract → JSON; wraps backend pipeline)
│
├── frontend/                     # ── FRONTEND LAYER ──
│   └── (minimal UI: upload an invoice → view extracted JSON + provenance)
│
└── data/                         # katanaml invoice samples (gitignored)
    ├── images/                    # *.jpg
    └── ground_truth/              # *.json (gt_parse: header/items/summary)
```

**Layer contract:** `frontend → api → backend`. The backend never imports api/frontend.
The backend pipeline is usable as a library, a CLI, and behind the API — same code path.

## 5. Canonical schema (target output)

One shape that the whole system speaks. Missing fields allowed (real invoices omit
things); unknown fields rejected (catches LLM hallucination via Pydantic `extra="forbid"`).

```
Invoice
├── invoice_number: str?
├── issue_date: str?         (ISO 8601)
├── due_date: str?           (ISO 8601)
├── currency: str?           (ISO 4217)
├── seller:  Party  { name?, address?, tax_id? }
├── buyer:   Party  { name?, address?, tax_id? }
├── line_items: [ LineItem { description, quantity?, unit_price?, amount?, vat?, gross? } ]
├── subtotal: float?         (sum of line net amounts)
├── tax: float?              (total VAT)
└── total: float?            (gross total)
```

Each extracted field also carries **provenance** (source bbox/page) and a **confidence**
score in the output envelope (kept alongside, not inside, the clean Invoice object).

### Dataset → canonical mapping (`katanaml` `gt_parse`)

The dataset ground truth nests under `gt_parse` with three blocks. The eval harness maps it
onto the canonical `Invoice` to compare against pipeline output:

| `gt_parse` path | Canonical field |
|---|---|
| `header.invoice_no` | `invoice_number` |
| `header.invoice_date` | `issue_date` |
| `header.seller`, `header.seller_tax_id` | `seller.name` (+ `.tax_id`) |
| `header.client`, `header.client_tax_id` | `buyer.name` (+ `.tax_id`) |
| `items[].item_desc` | `line_items[].description` |
| `items[].item_qty` | `line_items[].quantity` |
| `items[].item_net_price` | `line_items[].unit_price` |
| `items[].item_net_worth` | `line_items[].amount` (net) |
| `items[].item_vat` | `line_items[].vat` (e.g. "10%") |
| `items[].item_gross_worth` | `line_items[].gross` |
| `summary.total_net_worth` | `subtotal` |
| `summary.total_vat` | `tax` |
| `summary.total_gross_worth` | `total` |

`header.iban` has no canonical home → ignored (don't fail; just not scored).

## 6. Data normalization rules (learned from the real `katanaml` data)

- Numbers use **European locale**: comma is the decimal sep → `"7,50"` → `7.50`, `"1,00"` → `1.0`.
- Currency symbols attached → strip: `"$7,50"` → `7.50`; capture the symbol as `currency` when present.
- VAT as percent string → keep as-is on the line (`"10%"`); use it to check `net * (1+vat) ≈ gross`.
- Dates like `"10/15/2012"` (US M/D/Y) → normalize to ISO 8601 where parseable; keep raw if not.

## 7. Validation & auto-repair

1. **Schema validation** — Pydantic. 100% of outputs must validate or be rejected.
2. **Business rules** — reconciliation (tolerance for rounding): `sum(line_item.amount) ≈ subtotal`;
   `subtotal + tax ≈ total`; per line `net * (1 + vat%) ≈ gross`. (All three are checkable because
   the dataset provides net, vat, and gross per line.)
3. **Auto-repair loop** — on validation/reconciliation failure, feed the specific errors
   back to the LLM and retry, **bounded to N attempts** (default 2). After that → human queue.

## 8. Production considerations (must be demonstrated or explicitly stubbed)

| Concern | How it's addressed |
|---|---|
| **Cost** | Rules-first means most docs never hit the LLM. OCR ≈ $0 local; LLM only on hard docs. Report $/doc. |
| **Determinism** | `temperature=0`, thinking disabled, structured output (`output_config.format`), pinned Bedrock inference profile `us.anthropic.claude-sonnet-4-6` |
| **Observability** | Structured logs per stage; trace id per doc; record tokens, latency (p50/p95), path taken |
| **Provenance** | OCR bboxes carried through so every field points to where it came from |
| **Eval** | Field-level + line-item precision/recall vs dataset ground truth; regression-runnable |
| **PII/security** | Mask identifying numbers in logs; no raw PII persisted; config-driven |
| **Human-in-the-loop** | Low-confidence / repair-exhausted docs routed to a review queue (interface defined; UI future) |
| **Scaling** | Stateless pipeline → horizontally scalable behind the API; batch mode for bulk eval |

## 9. Acceptance targets (how it's judged)

- Header-field accuracy ≥ 95%, line-item accuracy ≥ 90% on a labeled slice, reported per field
  (now measurable — the dataset has line-item ground truth).
- 100% schema validation; zero hallucinated fields.
- Numeric reconciliation passes on the eval slice (net/vat/gross and totals).
- Handles invoices with differing item counts / layouts without prompt rewrites; graceful failure on malformed input.
- One-command runnable demo; typed; unit + ≥1 integration test; runs offline via mock LLM.
- 1–2 page design summary (this doc) stating assumptions, trade-offs, stubbed-vs-real.

## 10. Explicitly out of scope for the demo (stubbed / future)

- Multimodal vision-LLM escalation lane (described, not built).
- Born-digital PDF-text path (structure reserved; dataset is image-only).
- Full human-review UI (interface defined; not implemented).
- Cloud OCR (Textract/Google/Azure) — named as production swap, not wired.
- Full-dataset run — demo uses a small slice. **Synthetic→real gap:** the dataset is
  template-generated (clean), so real-world scan noise (skew, crumple, fading — see CORD)
  is out of scope; called out as the known generalization limitation.
