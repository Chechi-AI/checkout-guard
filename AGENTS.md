# Repository Guidelines

## Project Structure & Architecture

`checkout_guard/agent/` contains the ReAct loop, model adapters, and shopping tools. `checkout_guard/core/` owns mandates, verification, payment execution, and session state. `storefront/` supplies synthetic merchants; `static/` holds UI assets served by `server.py`. `eval/` contains scenarios, the independent oracle, and reporting. Tests live in `tests/`, fixtures in `tests/conftest.py`, task data in `data/`, and local outputs in `results/`.

Before changing workflow, safeguards, or evaluation, read `README.md` and `docs/specs/checkout-guard-refactor.md`. Preserve the single agent, one repair round, explicit approval before signing, and deterministic payment authorization. Keep the evaluation oracle independent of the verifier. WebShop expansion is deferred.

## Development Commands

Use Python 3.11+ and an activated virtual environment.

- `python -m pip install -r requirements.txt`: install runtime and test dependencies.
- `python -m pytest -q`: run the full offline regression suite.
- `python scripts/demo.py`: demonstrate clean and blocked purchases offline.
- `uvicorn checkout_guard.server:app --reload`: serve the local UI.
- `python -m eval.run --agent sim-careful`: validate the evaluation pipeline offline; simulated results are not model findings.

## Coding Style & Naming

Follow existing Python style: four-space indentation, type annotations, `snake_case` functions/modules, `PascalCase` classes, and uppercase constants. Keep authorization rules in core modules and model behavior in agent modules. No formatter or linter is configured. Write repository documentation in English.

## Testing Guidelines

Use pytest with `test_*.py` files and `test_*` functions. Prefer complete workflow/episode tests asserting cart contents, final states, charge counts, and emitted records. Use executor tests for tightly controlled payment faults. Run focused tests while developing, then the full offline suite before submitting. No numeric coverage threshold is configured.

## Commit & Pull Request Guidelines

Follow recent history: imperative subjects using `feat:` or `fix:`, optionally scoped, such as `fix(eval): reduce fault scenarios`. Reference related issues. PRs should explain the behavior change, affected spec requirements, preserved policy meanings, and validation results; include screenshots for visible UI changes.

## Security & API Configuration

Keep keys in untracked `.env`; load it explicitly before CLI calls. Real model calls must use Portkey settings: `OPENAI_API_KEY`, `CG_COURSE_BASE_URL`, and `--agent $env:CG_AGENT`. Never print or commit keys. Ask before runs exceeding roughly 50 episodes: `--limit` applies per suite. Use mock or test-only payments.
