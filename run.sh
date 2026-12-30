#!/usr/bin/env bash
# One command to try the epistemic model on a fresh machine:
#   ./run.sh              chat with Wikipedia evidence checking and the reasoning trace on
#   ./run.sh --offline    chat without the Wikipedia lookup
#   ./run.sh --web        local demo UI on http://127.0.0.1:7860
#   ./run.sh --v2         source-weighted v2 agent (terminal)
#   ./run.sh --v3         voting v3 agent (terminal)
#
# On first run it downloads (all free, no sign-up):
#   - a prebuilt llama.cpp CPU release for Linux/macOS x64 or arm64 (about 30 to 60 MB) into bin/
#   - Qwen2.5-1.5B-Instruct, 4-bit GGUF (about 1.1 GB) into models/
# Needs: bash, curl, tar or unzip, and Python 3.9+ with `requests`.
set -euo pipefail
cd "$(dirname "$0")"

LLAMA_TAG="b13090"
MODEL_FILE="${EPI_MODEL:-models/qwen2.5-1.5b-instruct-q4_k_m.gguf}"
MODEL_URL="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
PORT="${EPI_PORT:-8089}"
THREADS="${EPI_THREADS:-$( (command -v nproc >/dev/null && nproc) || sysctl -n hw.ncpu || echo 4)}"

mkdir -p models bin
SERVER="$(find bin -type f -name llama-server | head -1 || true)"

if [ -z "$SERVER" ]; then
  os="$(uname -s)"; arch="$(uname -m)"
  case "$os-$arch" in
    Linux-x86_64)  asset="llama-${LLAMA_TAG}-bin-ubuntu-x64.tar.gz" ;;
    Linux-aarch64) asset="llama-${LLAMA_TAG}-bin-ubuntu-arm64.tar.gz" ;;
    Darwin-arm64)  asset="llama-${LLAMA_TAG}-bin-macos-arm64.tar.gz" ;;
    Darwin-x86_64) asset="llama-${LLAMA_TAG}-bin-macos-x64.tar.gz" ;;
    *) echo "No prebuilt llama.cpp for $os $arch. Install llama.cpp yourself and put llama-server under bin/." >&2; exit 1 ;;
  esac
  echo "Downloading llama.cpp ${LLAMA_TAG} ($asset)..."
  curl -sSL -o "bin/${asset}" "https://github.com/ggml-org/llama.cpp/releases/download/${LLAMA_TAG}/${asset}"
  tar -xzf "bin/${asset}" -C bin
  rm -f "bin/${asset}"
  SERVER="$(find bin -type f -name llama-server | head -1)"
  chmod +x "$SERVER"
fi

if [ ! -f "$MODEL_FILE" ]; then
  echo "Downloading Qwen2.5-1.5B-Instruct (Q4_K_M, about 1.1 GB)..."
  curl -L --fail -C - -o "${MODEL_FILE}.part" "$MODEL_URL"
  mv "${MODEL_FILE}.part" "$MODEL_FILE"
fi

if ! python3 -c "import requests" 2>/dev/null; then
  echo "Installing Python dependency: requests"
  python3 -m pip install -q -r requirements.txt || python3 -m pip install -q --user -r requirements.txt
fi

if ! curl -s "localhost:${PORT}/health" >/dev/null; then
  echo "Starting llama-server on port ${PORT}..."
  export LD_LIBRARY_PATH="$(dirname "$SERVER"):${LD_LIBRARY_PATH:-}"
  nohup "$SERVER" -m "$MODEL_FILE" -c 4096 -t "$THREADS" --port "$PORT" --parallel 1 > server.log 2>&1 &
  for _ in $(seq 1 120); do
    curl -s "localhost:${PORT}/health" | grep -q ok && break
    sleep 1
  done
fi

export EPI_LLM_URL="http://127.0.0.1:${PORT}"
mode="${1:-}"
if [ "$mode" = "--offline" ]; then shift; python3 chat.py --trace "$@";
elif [ "$mode" = "--web" ]; then shift; python3 web.py "$@";
elif [ "$mode" = "--v2" ]; then shift; python3 chat.py --v2 --evidence --trace "$@";
elif [ "$mode" = "--v3" ]; then shift; python3 chat.py --v3 --evidence --trace "$@";
else python3 chat.py --evidence --trace "$@"; fi
