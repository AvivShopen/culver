#!/bin/bash
# usage: serve_model.sh qwen|llama|gemma PORT THREADS     (local open models, processor only)
cd "${BACKBONE_CACHE:-$(dirname "$0")/../.cache}" || exit 1
case $1 in
  qwen)  set -- "$2" "$3" -m qwen/raw-3605803b982c ;;
  llama) set -- "$2" "$3" -m llama/v3-91651317fc95 ;;
  gemma) set -- "$2" "$3" -m gemma/raw-04a43a22e8d2 --mmproj gemma/raw-731199e016ec ;;
esac
port=$1; threads=$2; shift 2
exec env LD_LIBRARY_PATH=llamaenv/lib llamaenv/bin/llama-server "$@" --host 127.0.0.1 --port "$port" -t "$threads" -c 12288 -np 1 --no-webui 2>/dev/null
