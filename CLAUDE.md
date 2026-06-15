# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

---

## PROJECT GOAL (never drift from this)

Build an **LLM-based prompt workflow that extracts structured data from invoices**, designed
**for production deployment**. Document type is fixed to the **`katanaml-org/invoices-donut-data-v1`**
dataset (clean synthetic invoices, image + JSON, with **full header + line-item + summary ground
truth** — so we can score header fields *and* line items and reconcile net/vat/gross).

**Approach (locked): Hybrid.** Every image goes through OCR → a cheap **rules** extractor runs
first → an **extraction-quality confidence gate** decides whether to accept it or **escalate to
the LLM** → **validate + bounded auto-repair** → emit canonical JSON with provenance & confidence.

> Full design lives in `docs/DESIGN.md`. Step-by-step build prompts live in
> `docs/IMPLEMENTATION_PROMPTS.md`. Read both before implementing anything.

## REQUIREMENTS (what "done" means)

Functional
- Input: an invoice image (`katanaml` dataset). Output: a validated canonical `Invoice` JSON (see DESIGN.md §5).
- Pipeline order: ingest → OCR (Tesseract) → rules extractor → confidence gate (extraction
  quality) → LLM extractor only when score is low → validation + reconciliation → auto-repair
  loop (bounded) → output envelope (Invoice + path taken + score + provenance + metrics).
- LLM = **Claude Sonnet 4.6 on Amazon Bedrock**, **inference-profile id
  `us.anthropic.claude-sonnet-4-6`** (verified callable; the bare `anthropic.claude-sonnet-4-6`
  rejects on-demand with ValidationException). Region **`us-east-1`** (set `AWS_REGION` in
  `docs/.env`; verified callable in both us-east-1 and us-west-2 via the cross-region `us.` profile).
  Credentials load via
  `load_dotenv("docs/.env")` → AWS chain. Invoke via `AnthropicBedrock` (or boto3 `bedrock-runtime`),
  `temperature=0`, thinking disabled, structured output (`output_config.format`). Must run **offline
  in a MOCK mode** when AWS credentials are unset (so CI / reviewers can run it).
- 100% of outputs validate against the Pydantic schema; unknown fields rejected.

Non-functional / production
- **Modular, layer-separated** directory: `backend/` (pipeline as a library + CLI), `api/`
  (FastAPI wrapping backend), `frontend/` (minimal upload+view UI). Dependency direction is
  strictly `frontend → api → backend`; backend imports neither.
- Swappable OCR (Tesseract now, PaddleOCR/docTR later = new class only).
- Observability (trace id, tokens, latency, path taken), PII masking in logs, cost-awareness
  (rules-first so most docs skip the LLM).
- Typed; unit tests per module + ≥1 end-to-end integration test (green in mock mode).

Acceptance targets
- Header-field accuracy ≥ 95%, line-item accuracy ≥ 90% on a labeled slice (per-field report).
- Numeric reconciliation passes on the eval slice; graceful failure on malformed input.
- One-command runnable demo; 1–2 page design summary (DESIGN.md) covering trade-offs & stubbed-vs-real.

Explicitly out of scope for the demo (stub + describe only): multimodal vision-LLM lane,
born-digital PDF-text path, full human-review UI, cloud OCR, full-dataset run, real-scan noise
(synthetic→real gap). See DESIGN.md §10.

## WORKING DOCS

- `docs/DESIGN.md` — single source of truth for the design. Feed to any new session for full context.
- `docs/IMPLEMENTATION_PROMPTS.md` — ordered, copy-paste prompts to implement each module + progress tracker.

---

## WORKING PRINCIPLES

1. Think Before Coding
Don't assume. Don't hide confusion. Surface tradeoffs.

Before implementing:

State your assumptions explicitly. If uncertain, ask.
If multiple interpretations exist, present them - don't pick silently.
If a simpler approach exists, say so. Push back when warranted.
If something is unclear, stop. Name what's confusing. Ask.
2. Simplicity First
Minimum code that solves the problem. Nothing speculative.

No features beyond what was asked.
No abstractions for single-use code.
No "flexibility" or "configurability" that wasn't requested.
No error handling for impossible scenarios.
If you write 200 lines and it could be 50, rewrite it.
Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

3. Surgical Changes
Touch only what you must. Clean up only your own mess.

When editing existing code:

Don't "improve" adjacent code, comments, or formatting.
Don't refactor things that aren't broken.
Match existing style, even if you'd do it differently.
If you notice unrelated dead code, mention it - don't delete it.
When your changes create orphans:

Remove imports/variables/functions that YOUR changes made unused.
Don't remove pre-existing dead code unless asked.
The test: Every changed line should trace directly to the user's request.

4. Goal-Driven Execution
Define success criteria. Loop until verified.

Transform tasks into verifiable goals:

"Add validation" → "Write tests for invalid inputs, then make them pass"
"Fix the bug" → "Write a test that reproduces it, then make it pass"
"Refactor X" → "Ensure tests pass before and after"
For multi-step tasks, state a brief plan:

1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

These guidelines are working if: fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

5. Always give out the explaination in simple language, don't overcomplicate things.