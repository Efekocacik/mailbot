#!/bin/sh
# Tek tıkla başlatma (macOS/Linux): paketleri kurar, modelleri proje klasöründen çalıştırır, uygulamayı açar.
cd "$(dirname "$0")" || exit 1
[ -x .venv/bin/python3 ] || python3 -m venv .venv || exit 1
.venv/bin/pip install -q -r requirements.txt || exit 1
if ! command -v ollama >/dev/null; then
  echo "Ollama kurulu değil (https://ollama.com/download): uygulama açılır ama taslaklar hazır yedek metin olur."
else
  if ! curl -sf -m 2 http://127.0.0.1:11434/api/version >/dev/null; then
    OLLAMA_MODELS="$PWD/ollama-models" ollama serve >/dev/null 2>&1 &
    server=$!
    trap 'kill $server 2>/dev/null' EXIT INT TERM
    for _ in 1 2 3 4 5 6 7 8 9 10; do curl -sf -m 1 http://127.0.0.1:11434/api/version >/dev/null && break; sleep 1; done
  fi
  for model in qwen3.5:4b bge-m3; do
    ollama show "$model" >/dev/null 2>&1 || ollama pull "$model"
  done
fi
echo "Mail Bot: http://localhost:5050  (durdurmak için Ctrl+C)"
.venv/bin/python3 app.py
