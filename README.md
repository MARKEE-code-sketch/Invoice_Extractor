# Invoice Extractor

An LLM-based workflow that extracts **structured data from invoice images**, built for
production deployment. It is tuned for the **`katanaml-org/invoices-donut-data-v1`** invoice
format (a consistent header + line-item-table layout), not arbitrary invoices. It uses a
**two-tier** strategy:

1. **OCR** (Tesseract) reads the page.
2. **Tier 1** — a cheap text model (**Qwen2.5-7B-Instruct** via Hugging Face Inference
   Providers) turns the OCR text into a canonical `Invoice`.
3. **Confidence gate** — if required fields are missing *or* the numbers don't reconcile,
   escalate.
4. **Tier 2 (vision fallback)** — **Claude Sonnet 4.6 on Amazon Bedrock** reads the **image
   directly**, recovering fields that OCR garbled.
5. **Validation + bounded auto-repair** → a canonical `Invoice` JSON with provenance,
   confidence, and per-stage metrics.

Every field is reconciled (line items sum to subtotal, subtotal + tax = total) before you see it.

Full design: [`docs/DESIGN.md`](docs/DESIGN.md). Build steps: [`docs/IMPLEMENTATION_PROMPTS.md`](docs/IMPLEMENTATION_PROMPTS.md).

Layers are physically separated and the dependency direction is strict: **`frontend → api → backend`**.

```
backend/   pipeline as a library + CLI (invoice_extractor package)
api/       FastAPI service wrapping the backend
frontend/  single static page: upload an image, view the extracted JSON
data/      katanaml invoice samples (gitignored): images/ + ground_truth/
```

## Setup

**One command (macOS):**

```bash
./setup.sh
```

This installs the Tesseract OCR engine (via Homebrew + `Brewfile`), creates `.venv`, and
installs all Python dependencies.

<details>
<summary>Or do it manually</summary>

```bash
# System dependency: Tesseract OCR engine (a binary, not a pip package)
brew bundle             # reads Brewfile  (or: brew install tesseract)

# Python deps
python3 -m venv .venv
source .venv/bin/activate
pip install -e "backend[dev,ocr,llm]"   # backend + OCR + LLM + dev/test extras
pip install -r api/requirements.txt      # API layer
```
</details>

> **Why Tesseract isn't in `requirements.txt`:** it's a system binary (like `git`), not a
> Python package, so pip can't install it. The test suite and mock demo run **without** it;
> it's only needed to OCR real images. Verify with `tesseract --version`.

### Credentials (only for real extraction — mock mode needs none)

Real extraction calls two hosted models. Put both in `docs/.env`:

```bash
# Tier 1 — Hugging Face Inference Providers (free tier ≈ $0.10/month)
HF_TOKEN=hf_...        # create at huggingface.co/settings/tokens
                       #   with "Make calls to Inference Providers" permission

# Tier 2 — Claude Sonnet 4.6 on Amazon Bedrock (vision fallback)
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_REGION=us-east-1
```

The everyday demo and the whole test suite run in **mock mode** with no credentials at all.

## Run

**CLI**

```bash
# Extract one invoice image -> prints Invoice JSON + path taken (tier1-text / tier2-vision)
# + score + status + metrics
invoice-extract path/to/invoice.png

# Accuracy report over a dataset folder (expects images/ and ground_truth/ inside)
invoice-extract eval data/
```

**API** (from the repo root)

```bash
uvicorn api.app:app --reload          # serves on http://localhost:8000
# GET  /health   -> {"status":"ok"}
# POST /extract  -> multipart file upload, returns the extraction envelope JSON
```

**Frontend**

```bash
cd frontend && python3 -m http.server 5500
# open http://localhost:5500 in a browser (API must be running on :8000)
```

## Tests

```bash
pytest backend/tests api/tests -q     # all run offline (both tiers mocked); OCR test skips without tesseract
```

A real Hugging Face Tier-1 call is covered by a separate test, **guarded** so a normal run
never spends your HF credit. Run it explicitly:

```bash
RUN_HF_TEST=1 LLM_MOCK=false pytest backend/tests/test_hf_live.py -q
```

## Mock vs. real (offline by default)

Both tiers run in **mock mode by default** — free, offline, deterministic — so tests, CI, and
the everyday demo need no credentials or network. The `LLM_MOCK` env var controls it:

| `LLM_MOCK`     | Behavior                                                                          |
| -------------- | --------------------------------------------------------------------------------- |
| unset / `true` | **Mock** — both tiers return a deterministic Invoice from the OCR text, offline.  |
| `false`        | **Real** — Tier 1 calls HF (Qwen), Tier 2 calls Claude vision on Bedrock.         |

Real run (credentials load from `docs/.env`):

```bash
LLM_MOCK=false invoice-extract path/to/invoice.png      # CLI
LLM_MOCK=false uvicorn api.app:app --reload             # API for the frontend demo
```

Models are config-driven: `HF_MODEL` (default `Qwen/Qwen2.5-7B-Instruct:together`) for Tier 1,
`CLAUDE_MODEL` (default the cross-region inference profile `us.anthropic.claude-sonnet-4-6`) for
Tier 2, and `AWS_REGION` (default `us-east-1`).

> **Cost note:** on messy real scans Tier 1 often fails the gate and escalates, so a single
> upload can make *two* paid calls (HF + Claude vision). The HF free tier is only ~$0.10/month —
> keep `LLM_MOCK` on for development and flip it off only for real demos.

## Dataset

Place the **`katanaml-org/invoices-donut-data-v1`** slice under `data/`:

```
data/
├── images/         <stem>.jpg | .png
└── ground_truth/   <stem>.json   (each with a "gt_parse": {header, items, summary})
```

`invoice-extract eval data/` maps each `gt_parse` onto the canonical `Invoice`
(see DESIGN §5), runs the pipeline, and reports per-field accuracy, line-item match rate, and
reconciliation pass rate.

## Architecture

![Invoice Extractor — System Architecture](docs/images/architecture.jpg)

The flow: **User → Frontend → FastAPI → OCR (Tesseract) → Tier 1 (Qwen 2.5-7B text) →
Confidence Gate**. On **PASS** the result goes straight to **Validation & Auto-Repair**; on
**FAIL** it escalates to **Tier 2 (Claude Sonnet on Amazon Bedrock)**, which reads the image
directly. Either path ends at validation, which emits the final **Invoice JSON**.

See [`docs/DESIGN.md`](docs/DESIGN.md) for the full design, the canonical schema, normalization
rules, and trade-offs.

### Stubbed vs. real (DESIGN §10)

| Concern                              | Status in this demo                                   |
| ------------------------------------ | ----------------------------------------------------- |
| OCR (Tesseract), confidence gate     | **Real** — fully implemented, swappable OCR engine.   |
| Tier 1 — text LLM (HF Qwen2.5-7B)    | **Real**, with an offline mock default.               |
| Tier 2 — Claude vision (Bedrock)     | **Real** — reads the image directly; offline mock.    |
| Validation + bounded auto-repair     | **Real**.                                             |
| Eval harness (field + line item)     | **Real** (run on a labeled slice).                    |
| Born-digital PDF-text path           | **Stubbed** — `ingestion.load_pdf_text` reserved.     |
| Human-review queue / UI              | **Interface defined**, UI not built.                  |
| Cloud OCR (Textract/Google)          | **Described** — production swap, not wired.           |
| Cloud deployment                     | **Not yet** — local-only; GPU-free path planned.      |
| Full-dataset run                     | **Out of scope** — demo uses a small slice.           |
