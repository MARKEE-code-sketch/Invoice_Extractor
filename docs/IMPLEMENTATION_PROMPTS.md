# IMPLEMENTATION PROMPTS

> Structured, copy-paste prompts to build the system one module at a time, in order.
> Each prompt is self-contained: paste it into a fresh session (with `CLAUDE.md` and
> `docs/DESIGN.md` present in the repo) and it will produce one verifiable increment.
>
> **Rules that apply to every prompt** (already in `CLAUDE.md`, repeated for safety):
> - Build only what the prompt asks. No speculative abstraction.
> - State assumptions; ask if unclear; surface tradeoffs.
> - Finish each step by running the stated verification and reporting the result.
>
> Build order respects dependencies: schema → ingestion → OCR → rules → confidence
> gate → LLM → validation/repair → orchestrator → observability → eval → CLI → API → frontend.

---

## Prompt 0 — Backend scaffold & config

```
Read CLAUDE.md and docs/DESIGN.md first.

Create the backend package skeleton under backend/ exactly as laid out in DESIGN.md §4:
- backend/pyproject.toml: package name "invoice-extractor", Python >=3.11,
  dependencies [pydantic, pydantic-settings, pdfplumber, pillow, python-dotenv]; optional
  extras ocr=[pytesseract], llm=["anthropic[bedrock]"], dev=[pytest, pytest-asyncio];
  console script invoice-extract = invoice_extractor.cli:main; package dir src/.
- Empty package modules matching the DESIGN.md tree (config, schema, ingestion, ocr,
  extraction, routing, validation, observability, eval, cli).
- backend/src/invoice_extractor/config/: a pydantic-settings Settings class. Call
  load_dotenv() at import (look for docs/.env — credentials live there) BEFORE reading env.
  Read: AWS_REGION (default "us-east-1"), CLAUDE_MODEL (default
  "us.anthropic.claude-sonnet-4-6" — the cross-region INFERENCE PROFILE id; the bare
  "anthropic.claude-sonnet-4-6" 400s on on-demand), CONFIDENCE_THRESHOLD (float, default
  0.7), MAX_REPAIR_ATTEMPTS (int, default 2), OCR_ENGINE (default "tesseract"). LLM mock
  mode is ON when AWS credentials are not resolvable (no AWS_ACCESS_KEY_ID / profile /
  role); expose a boolean `llm_mock` computed property for this.

Verify: `pip install -e backend[dev]` succeeds; `invoice-extract --help` runs
(even if it just prints usage); `python -c "from invoice_extractor.config import Settings; Settings()"` works.
```

## Prompt 1 — Canonical schema

```
Read CLAUDE.md and docs/DESIGN.md (§5, §6).

In backend/src/invoice_extractor/schema/, implement the canonical Pydantic models from
DESIGN.md §5: Invoice, LineItem (description, quantity?, unit_price?, amount?, vat?, gross?),
Party. Use Pydantic v2, model_config extra="forbid" on every model (reject unknown fields →
catch hallucinations). All business fields optional except LineItem.description. Money fields
are float|None; vat may stay a str like "10%".

Also add value normalizers (DESIGN.md §6) as pure functions in the same module. NOTE the
dataset uses EUROPEAN locale (comma = decimal separator) and $-prefixed totals:
- normalize_number("7,50") -> 7.5 ; "1,00" -> 1.0 ; "$7,50" -> 7.5 ; "" / None -> None
- normalize_quantity("1,00") -> 1.0 (also tolerate "1 x" -> 1.0 for robustness)
- normalize_date("10/15/2012") -> "2012-10-15" (US M/D/Y); keep raw if unparseable

Verify: write tests/test_schema.py covering the real cases above plus extra-field rejection.
Run `pytest backend/tests/test_schema.py -q` — all pass.
```

## Prompt 2 — Ingestion

```
Read CLAUDE.md and docs/DESIGN.md.

In backend/src/invoice_extractor/ingestion/: implement loading an invoice image
(png/jpg/tiff) into a normalized in-memory representation (PIL image + metadata:
path, page count=1). Reserve a documented stub function for the future born-digital
PDF-text path (DESIGN.md §10) — do NOT implement PDF text extraction now, just leave
a clearly-marked NotImplemented stub with a docstring explaining when it'll be used.

Verify: tests/test_ingestion.py loads a sample image (use a tiny generated PIL image
fixture, no external data needed) and asserts metadata. `pytest backend/tests/test_ingestion.py -q`.
```

## Prompt 3 — OCR layer (swappable, Tesseract)

```
Read CLAUDE.md and docs/DESIGN.md.

In backend/src/invoice_extractor/ocr/: define an OCREngine Protocol/ABC with a method
run(image) -> OCRResult, where OCRResult holds: full_text, words (each: text, bbox
[x0,y0,x1,y1], confidence 0-1). Implement TesseractEngine using pytesseract
(image_to_data) mapping its output into OCRResult. If the tesseract binary is missing,
raise a clear, actionable error naming `brew install tesseract`.

Keep the engine pluggable so PaddleOCR/docTR can be added later as new classes only.

Verify: tests/test_ocr.py uses a generated PIL image containing known text (render with
PIL.ImageDraw) and asserts the text is recovered and confidences are in [0,1]. Skip the
test gracefully if tesseract binary is absent (pytest.importorskip / shutil.which guard).
`pytest backend/tests/test_ocr.py -q`.
```

## Prompt 4 — Rules extractor (cheap first pass)

```
Read CLAUDE.md and docs/DESIGN.md (§3, §6).

In backend/src/invoice_extractor/extraction/rules.py: implement extract_rules(ocr_result)
-> Invoice. Use regex + simple layout heuristics over OCR words/bboxes to find:
invoice_number, dates, currency, totals (subtotal/tax/total), and line items
(label-anchored: find a "Total"/"Subtotal"/"Tax" label, grab the nearest number to its
right/below). Apply the §6 normalizers. Return a best-effort Invoice (fields left None
when not confidently found). No LLM here.

Verify: tests/test_rules.py feeds a hand-built OCRResult resembling a simple invoice
layout and asserts the key fields are extracted. `pytest backend/tests/test_rules.py -q`.
```

## Prompt 5 — Confidence gate (extraction-quality scoring)

```
Read CLAUDE.md and docs/DESIGN.md (§3 confidence gate, §7).

In backend/src/invoice_extractor/routing/: implement score_extraction(invoice) -> float
in [0,1], measuring EXTRACTION QUALITY (not OCR confidence): required fields present
(invoice_number, total, ≥1 line item), and reconciliation closeness
(sum(line amounts) vs subtotal; subtotal+tax vs total). Define a should_escalate(invoice,
threshold) helper comparing the score to CONFIDENCE_THRESHOLD from config.

Verify: tests/test_confidence.py — a complete, reconciling Invoice scores high
(no escalation); a sparse/non-reconciling one scores low (escalate). `pytest ...`.
```

## Prompt 6 — LLM extractor (Claude Sonnet 4.6 on Bedrock, structured output + mock)

```
Read CLAUDE.md and docs/DESIGN.md. The claude-api skill has been consulted; the exact
contract is below — do NOT guess SDK shapes beyond this. Re-consult claude-api only if a
binding here fails.

Target: Claude Sonnet 4.6 on Amazon Bedrock. (Connectivity already verified end-to-end
against this account: region us-east-1, inference profile us.anthropic.claude-sonnet-4-6,
temperature=0 accepted, returns a valid reply.)
- Client: `from anthropic import AnthropicBedrock` (needs `anthropic[bedrock]`).
  Construct AnthropicBedrock(aws_region=settings.aws_region); it resolves AWS creds from
  the standard chain (env / profile / role) — load_dotenv already ran in config. Do NOT
  pass an API key.
- Model id: settings.claude_model = "us.anthropic.claude-sonnet-4-6" (the cross-region
  INFERENCE PROFILE — the bare "anthropic.claude-sonnet-4-6" raises ValidationException
  "on-demand throughput isn't supported; use an inference profile").
- Call: client.messages.create(model=..., max_tokens=4096, temperature=0,
  thinking={"type": "disabled"}, output_config={"format": {"type": "json_schema",
  "schema": <Invoice JSON schema>}}, messages=[{"role": "user", "content": prompt}]).
  The first text block of the response is valid JSON matching the schema → parse with
  json.loads and validate via Invoice(**data).
- Sonnet 4.6 accepts temperature=0 (sampling-param removal only affects Opus 4.7+/Fable).

In backend/src/invoice_extractor/extraction/llm.py: implement extract_llm(ocr_text,
errors=None) -> Invoice. Build the JSON schema from the Invoice model
(Invoice.model_json_schema()). The optional `errors` arg carries validation errors for
the auto-repair retry (§7) — append them to the prompt asking the model to fix them.
When settings.llm_mock is True (no AWS creds), run in MOCK mode: return a deterministic
canned Invoice parsed from the OCR text via a trivial heuristic, so the whole pipeline
runs offline/CI.

Verify: tests/test_llm.py runs in mock mode (no creds) and asserts a schema-valid Invoice
is returned; assert temperature=0, thinking disabled, and the Bedrock model id are wired
(inspect the request via a monkeypatched AnthropicBedrock client). `pytest backend/tests/test_llm.py -q`.
```

## Prompt 7 — Validation & auto-repair loop

```
Read CLAUDE.md and docs/DESIGN.md (§7).

In backend/src/invoice_extractor/validation/: implement validate(invoice) -> list[error]
(schema already enforced by Pydantic; add business-rule reconciliation checks with a
rounding tolerance). Implement repair_loop(ocr_text, invoice, extract_llm_fn, max_attempts)
that, while validation fails and attempts remain, calls the LLM extractor with the errors
and re-validates. Returns the best Invoice plus a status (clean / repaired / needs_review).

Verify: tests/test_validation.py — a reconciling invoice passes with no repair; a broken
one triggers repair (use a fake extract_llm_fn that returns a fixed invoice) and reports
needs_review when still failing after max_attempts. `pytest ...`.
```

## Prompt 8 — Orchestrator (wires the flow)

```
Read CLAUDE.md and docs/DESIGN.md (§3 the core flow).

In backend/src/invoice_extractor/routing/: implement extract_invoice(file_path) ->
ExtractionEnvelope. It runs the full DESIGN.md §3 flow: ingest → OCR → rules →
confidence gate → (LLM if low) → validation + repair loop → envelope. The envelope
holds: the validated Invoice, path_taken ("rules"|"llm"|"repaired"), score, status,
and provenance/metrics placeholders. No new behavior — only composition of prior modules.

Verify: tests/test_orchestrator.py runs end-to-end in mock mode on a generated image
fixture and asserts a valid envelope with a populated Invoice. `pytest backend/tests -q`
(full suite green).
```

## Prompt 9 — Observability

```
Read CLAUDE.md and docs/DESIGN.md (§8).

In backend/src/invoice_extractor/observability/: add structured logging (one structured
record per stage), a per-document trace id, and capture of tokens (LLM calls), latency
per stage, and path taken. Provide a simple metrics summary the CLI/eval can print.
PII: provide a mask() helper and use it so identifying numbers are masked in logs.

Verify: tests/test_observability.py asserts a trace id is attached and a masked field
does not leak its raw value into a captured log record. `pytest ...`.
```

## Prompt 10 — Eval harness

```
Read CLAUDE.md and docs/DESIGN.md (§5 mapping table, §9). Requires katanaml data under data/.

In backend/src/invoice_extractor/eval/: implement an evaluator that, given a folder of
invoice images + their ground-truth JSON (gt_parse: header/items/summary), maps the
ground truth onto the canonical Invoice via the DESIGN.md §5 table, runs the pipeline, and
computes FIELD-LEVEL precision/recall/accuracy per header field, LINE-ITEM match rate
(match items by description, then compare qty/unit_price/amount), and reconciliation pass
rate. Output a readable report (table) + machine-readable JSON. Normalize with the §6
normalizers so "7,50" == 7.5 when comparing to ground truth.

Verify: a tiny fixture pair (1-2 synthetic image+gt) under tests/fixtures produces a
report with sensible numbers. `invoice-extract eval data/` documented in README.
`pytest backend/tests/test_eval.py -q`.
```

## Prompt 11 — CLI

```
Read CLAUDE.md and docs/DESIGN.md.

In backend/src/invoice_extractor/cli.py: implement `invoice-extract <image>` → prints the
extracted Invoice JSON + path taken + score; and `invoice-extract eval <folder>` → runs
the eval harness. Keep it thin — just argument parsing over the orchestrator and evaluator.

Verify: `invoice-extract <fixture image>` prints valid JSON in mock mode.
`pytest backend/tests/test_cli.py -q`.
```

## Prompt 12 — API layer (FastAPI)

```
Read CLAUDE.md and docs/DESIGN.md (§4 layer contract: api wraps backend, never the reverse).

In api/: a FastAPI app exposing POST /extract (multipart file upload) -> ExtractionEnvelope
JSON, and GET /health. Import and call the backend orchestrator; add NO extraction logic
in the API layer. Document run command (uvicorn) in README.

Verify: tests/test_api.py uses FastAPI TestClient to POST a fixture image and asserts a
200 with a valid envelope (mock LLM). `pytest api/tests -q`.
```

## Prompt 13 — Frontend (minimal)

```
Read CLAUDE.md and docs/DESIGN.md (§4).

In frontend/: a minimal UI (single page) that uploads an invoice image to the API and
renders the returned Invoice JSON, the path taken, the confidence score, and per-field
provenance. Keep it minimal — no framework sprawl. Document run command in README.

Verify: manual — upload a sample image, see structured fields. Note in README.
```

## Prompt 14 — README & final wiring

```
Read CLAUDE.md and docs/DESIGN.md.

Write README.md: one-command setup, how to run CLI / API / frontend, how to run tests,
how to point at the dataset, what runs offline (mock) vs needs AWS creds and
tesseract. Add a short "Architecture" section linking docs/DESIGN.md and a
"stubbed vs real" table (DESIGN.md §10). Add .gitignore (data/, venv, __pycache__).

Verify: a fresh clone can run the mock-mode demo following only the README.
```

---

## Progress tracker

| # | Module | Status |
|---|---|---|
| 0 | Backend scaffold & config | ☑ |
| 1 | Canonical schema | ☑ |
| 2 | Ingestion | ☑ |
| 3 | OCR (Tesseract, swappable) | ☑ |
| 4 | Rules extractor | ☑ |
| 5 | Confidence gate | ☑ |
| 6 | LLM extractor (+mock) | ☑ |
| 7 | Validation & auto-repair | ☑ |
| 8 | Orchestrator | ☑ |
| 9 | Observability | ☑ |
| 10 | Eval harness | ☑ |
| 11 | CLI | ☑ |
| 12 | API (FastAPI) | ☑ |
| 13 | Frontend | ☑ |
| 14 | README & wiring | ☑ |
