#!/usr/bin/env bash
# One-command setup for the invoice extractor (macOS).
# Usage:  ./setup.sh
set -euo pipefail
cd "$(dirname "$0")"

echo "==> Installing system dependencies (Tesseract OCR) via Homebrew..."
if command -v brew >/dev/null 2>&1; then
  brew bundle --file=Brewfile
else
  echo "    Homebrew not found. Install it from https://brew.sh, then re-run, or"
  echo "    install Tesseract another way and ensure 'tesseract' is on PATH."
fi

echo "==> Creating virtualenv (.venv) and installing Python deps..."
python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --quiet --upgrade pip
pip install -e "backend[dev,ocr,llm]"
pip install -r api/requirements.txt

echo ""
echo "==> Done. Verify:"
echo "    tesseract --version            # OCR engine present"
echo "    pytest backend/tests api/tests -q   # all tests"
echo ""
echo "Run the demo (two terminals, repo root):"
echo "    source .venv/bin/activate && uvicorn api.app:app --reload   # API on :8000"
echo "    cd frontend && python3 -m http.server 5500                  # open http://localhost:5500"
