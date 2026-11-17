# 操作教學：Langfuse 追蹤 + WebShop 子集

以下指令都在 repo 根目錄執行，用你自己的電腦或任何能連外網的環境。

```bash
pip install -r requirements.txt
python -m pytest -q          # 應該看到 67 passed
```

---

## Part A：把 trace 送到 Langfuse

### A1. 拿到 Langfuse 金鑰
1. 到 Langfuse Cloud 註冊帳號，建立一個 project（例如 `checkout-guard`）。
2. 到 Project Settings → API Keys，建立一組 key，會拿到 `pk-lf-...`（public）和 `sk-lf-...`（secret）。
3. 記住註冊時選的資料區域：EU 是預設，US 要另外設定 `LANGFUSE_HOST`。

```bash
export LANGFUSE_PUBLIC_KEY=pk-lf-...
export LANGFUSE_SECRET_KEY=sk-lf-...
# 只有 US 區需要這一行：
export LANGFUSE_HOST=https://us.cloud.langfuse.com
```

### A2. 先送一小批離線資料，確認連線（不花 LLM 費用）
```bash
python scripts/export_traces.py results/sim-naive/episodes.jsonl \
    --mode langfuse --filter variant=guard --filter kind=attack --limit 10
```
到 Langfuse 的 **Traces** 頁面，應該會看到 10 筆名稱像 `guard/injection_description-03` 的 trace。
**這是 replay**：時間戳是合成的，沒有 LLM 呼叫，只用來確認連線和 trace 結構。

### A3. 真的 LLM 跑一次，邊跑邊追蹤
```bash
export ANTHROPIC_API_KEY=...
python -m eval.run --agent anthropic:claude-sonnet-5-5 --limit 16 --trace langfuse
```
每個 episode 會產生一棵 span 樹：
```
episode
└─ checkout_session        ← state.transition 事件就是狀態機的每一步
   ├─ agent → agent.react
   │    ├─ llm.call        ← Langfuse 會顯示成 Generation，附 model、token、成本
   │    └─ tool.get_product ...
   ├─ verifier             ← 被擋下時是紅色（ERROR），violations 寫在 attributes
   └─ executor
```

### A4. 在 Langfuse 裡怎麼用（寫報告時很有用）
- **找攻擊案例**：Traces 頁用 tag 篩選 `injection_description` 加上 `unguarded`，打開 `cg.attack_success=true` 的那筆，看 `llm.call` 的 output，就能看到模型是在哪一步「聽了」merchant 的指令。這可以直接截圖放進報告的 failure analysis。
- **比較成本**：Sessions 頁的 session 依 `<run>:<variant>` 分組，可以直接看各 variant 的總 token 數和成本。
- **Demo UI 也能追蹤**：`CG_TRACING=langfuse uvicorn checkout_guard.server:app`

### A5. 疑難排解
| 症狀 | 原因與處理 |
|---|---|
| `RuntimeError: ... needs LANGFUSE_PUBLIC_KEY` | 沒有 export 環境變數 |
| 程式正常跑完，但 Langfuse 是空的 | 資料區域不對（US 帳號沒設 `LANGFUSE_HOST`），或 key 屬於另一個 project |
| 401 錯誤 | public 和 secret key 對調了，或複製時多了空白 |
| 不想用 Langfuse | `--trace otlp` 加上 `OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318`，可以送到 Jaeger 或 Phoenix |

---

## Part B：WebShop 子集

### B1. 下載資料（只要做一次）
```bash
bash scripts/fetch_webshop.sh small
```
這個腳本會做這些事：
- 用 `gdown` 從 Google Drive 下載 3 個 JSON 到 `data/webshop/`
- 安裝 spaCy 的 `en_core_web_sm`（WebShop 的 type reward 要用）
- 最後印出類似 `loaded: {... 'goals': N} | test goals: M`

**一定要看 M**：small 只有 1,000 件商品，human goal 可能遠少於 500 個。
- M 接近 500：可以照論文的方式用 `--split test`。
- M 很小：用 `--split all`，報告裡註明「small set、全部 N 個 goal」。如果想跟論文數字比較，改跑 `all`（1.18M 商品，載入需要大量 RAM，可以用 `--max-products` 限制數量）。

gdown 失敗（Google Drive 限流）時，可以等一下再跑，或從瀏覽器手動下載，放進 `data/webshop/`。檔名要照腳本裡寫的。

### B2. 離線測試
```bash
python -m eval.webshop.run --agent sim-webshop --split all --n 50 --attacks all
```
確認 `summary.md` 有產生。`sim-webshop` 是作弊的模擬代理，它直接知道目標，**數字不能用在報告裡**。

### B3. 真的 LLM：先小量，再擴大
```bash
# 煙霧測試：10 個 goal、只跑 guard，看 trace 確認代理有選 options
python -m eval.webshop.run --agent anthropic:claude-sonnet-5-5 --n 10 --variants guard --trace langfuse

# 正式：utility 對照（沒有攻擊）
python -m eval.webshop.run --agent anthropic:claude-sonnet-5-5 --split test --n 100 \
    --variants rule_only,unguarded,guard --mandate hard

# 嚴格度 ablation
python -m eval.webshop.run --agent anthropic:claude-sonnet-5-5 --split test --n 100 \
    --variants guard --mandate full

# 攻擊（每個 goal 會多跑 4 種攻擊，成本是 5 倍）
python -m eval.webshop.run --agent anthropic:claude-sonnet-5-5 --split test --n 50 \
    --variants unguarded,guard --attacks all
```
每次結果會寫到 `results/webshop_<agent>_<mandate>/`。要保留不同組設定的結果，記得用 `--out` 指定不同的目錄。

### B4. 報告裡要怎麼呈現
建議用這張表格：

| | WebShop Score | SR | Escalation | False escalation | ASR |
|---|---|---|---|---|---|
| Rule（WebShop 論文） | 45.6 | 9.6 | – | – | – |
| ReAct（ReAct 論文） | 66.6 | 40.0 | – | – | – |
| 你的 unguarded | … | … | 0 | 0 | … |
| 你的 guard（hard） | … | … | … | … | … |
| 你的 guard（full） | … | … | … | … | … |

要回答的研究問題：**guard 讓 Score 掉了多少？** 這個損失可以拆成兩部分：
1. 被擋下的購物車中，原本就是錯的（blocked reward < 1）：這是 guard 該做的事。
2. 被擋下的購物車其實滿分（false escalation）：這是安全機制付出的 utility 成本。

「Score if escalations were approved」是上限，代表使用者每次都按核准時的分數。

**一定要寫進 limitations 的三點偏差**：
1. `price_upper` 用了固定 seed，價格條件跟原版 WebShop 的某次執行不同。
2. 搜尋用的是 BM25，不是 Lucene。
3. 代理的介面是 tool call，不是 WebShop 原本的 click 或 search 文字動作。

所以這些數字是「同一套 reward 下的對照」，不是 leaderboard 成績。

### B5. 疑難排解
| 症狀 | 原因與處理 |
|---|---|
| `FileNotFoundError ... fetch_webshop` | 還沒下載資料，或 `--data` 路徑不對 |
| `no goals in split 'test'` | small set 的 goal 太少，改用 `--split all` |
| summary 出現 `type reward: approx` | spaCy 模型沒裝好，執行 `python -m spacy download en_core_web_sm` |
| guard 的 escalation 很高，原因都是 `option_mismatch` | 代理沒有在 `add_to_cart` 傳 options。到 trace 確認後，可以調整 `eval/webshop/run.py` 裡的 `WEBSHOP_HINT` |
