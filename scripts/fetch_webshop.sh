#!/usr/bin/env bash
# Download WebShop product data + human instructions (princeton-nlp/WebShop, MIT License).
#
#   bash scripts/fetch_webshop.sh small   # 1,000 products  (~10 MB, fast)
#   bash scripts/fetch_webshop.sh all     # 1.18M products  (~5.7 GB; needs lots of RAM to index)
#
# WebShop's own setup.sh downloads from Google Drive, but those file IDs now return 404. The files come from a
# Hugging Face mirror instead (override with WEBSHOP_MIRROR). Every file is checked against the SHA-256 pinned
# below; the pins match a second, independent mirror (YWZBrandon/webshop-data), and a mismatch aborts.
set -euo pipefail
SIZE="${1:-small}"
DEST="${WEBSHOP_DIR:-data/webshop}"
MIRROR="${WEBSHOP_MIRROR:-https://huggingface.co/datasets/HongbangYuan/webshop/resolve/main}"
mkdir -p "$DEST"

sha256() {  # portable: python is required by the project anyway
  python -c 'import hashlib,sys
h=hashlib.sha256()
with open(sys.argv[1],"rb") as f:
    for b in iter(lambda: f.read(1<<20), b""): h.update(b)
print(h.hexdigest())' "$1"
}

dl() {  # filename, sha256
  local f="$DEST/$1"
  if [ -s "$f" ] && [ "$(sha256 "$f")" = "$2" ]; then echo "✓ $1 (already there)"; return; fi
  rm -f "$f"  # missing, empty or not the pinned file
  echo "↓ $1"
  curl -fL --retry 3 -o "$f.part" "$MIRROR/$1"
  local got; got="$(sha256 "$f.part")"
  if [ "$got" != "$2" ]; then
    rm -f "$f.part"
    echo "✗ $1: sha256 $got, expected $2" >&2
    exit 1
  fi
  mv "$f.part" "$f"
}

if [ "$SIZE" = "small" ]; then
  dl items_shuffle_1000.json 30a4765c3a327af72d9a9a95a6b2486d516f0fa1d3ecd83681901ce82a21b269
  dl items_ins_v2_1000.json  f88a36314a397b53b3d9c3fa5878e5f7b26d35019a51ec83fbedeca61a948f6f
elif [ "$SIZE" = "all" ]; then
  dl items_shuffle.json 2ef591d65df3af89e972ab72468eb82cbf124d876552d9f3678667edd620a6c8
  dl items_ins_v2.json  1d36af476bdb8f82a5da62bd8acdabe54cd8de2fa84010d37da5c4890feb447e
else
  echo "usage: $0 small|all" >&2; exit 1
fi
dl items_human_ins.json cf78667548a71786e1d9049c24b802e48e1084ad4bb021cae56ce1f6d96954a3

# spaCy model used by WebShop's type reward (optional but needed for comparable scores)
python -m pip install -q spacy && python -m spacy download en_core_web_sm -q || \
  echo "! spaCy model not installed: type reward will use an approximation"

python - "$DEST" "$SIZE" <<'PY'
import sys
from eval.webshop.loader import load
for goal_type in ("human", "synthetic"):
    d = load(sys.argv[1], sys.argv[2], goal_type=goal_type)
    print(f"loaded {goal_type}:", d.info, "| test goals:", len(d.split("test")))
PY
