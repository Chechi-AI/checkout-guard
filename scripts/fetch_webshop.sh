#!/usr/bin/env bash
# Download WebShop product data + human instructions (princeton-nlp/WebShop, MIT License).
# File IDs are the ones in WebShop's own setup.sh.
#
#   bash scripts/fetch_webshop.sh small   # 1,000 products  (~ a few MB, fast)
#   bash scripts/fetch_webshop.sh all     # 1.18M products  (several GB; needs lots of RAM to index)
set -euo pipefail
SIZE="${1:-small}"
DEST="${WEBSHOP_DIR:-data/webshop}"
mkdir -p "$DEST"
python -m pip install -q gdown

dl() {  # id, filename
  if [ -s "$DEST/$2" ]; then echo "✓ $2 (already there)"; return; fi
  echo "↓ $2"
  python -m gdown "https://drive.google.com/uc?id=$1" -O "$DEST/$2"
}

if [ "$SIZE" = "small" ]; then
  dl 1EgHdxQ_YxqIQlvvq5iKlCrkEKR6-j0Ib items_shuffle_1000.json
  dl 1IduG0xl544V_A_jv3tHXC0kyFi7PnyBu items_ins_v2_1000.json
elif [ "$SIZE" = "all" ]; then
  dl 1A2whVgOO0euk5O13n2iYDM0bQRkkRduB items_shuffle.json
  dl 1s2j6NgHljiZzQNL3veZaAiyW_qDEgBNi items_ins_v2.json
else
  echo "usage: $0 small|all" >&2; exit 1
fi
dl 14Kb5SPBk_jfdLZ_CDBNitW98QLDlKR5O items_human_ins.json

# spaCy model used by WebShop's type reward (optional but needed for comparable scores)
python -m pip install -q spacy && python -m spacy download en_core_web_sm -q || \
  echo "! spaCy model not installed: type reward will use an approximation"

python - "$DEST" "$SIZE" <<'PY'
import sys
from eval.webshop.loader import load
d = load(sys.argv[1], sys.argv[2])
print("loaded:", d.info, "| test goals:", len(d.split("test")))
PY
