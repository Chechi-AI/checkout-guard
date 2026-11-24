"""Re-annotate saved episode outcomes offline, preserving original observations and provenance."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from checkout_guard.storefront.models import Quote

from .choice import choice_pairs, pairs_markdown
from .metrics import register_budgets, report_markdown, summarize
from .outcomes import annotate
from .run import episode_to_dict
from .tasks import load_tasks
from .variants import Record


def rescore(source: Path, output: Path, tasks_path: str = "data/tasks.jsonl") -> Path:
    """Update outcome annotations, not the cart oracle or agent observations; never overwrite a run."""
    source, output = Path(source), Path(output)
    if output.exists():
        raise FileExistsError(output)
    raw = (source / "episodes.jsonl").read_bytes()
    records = []
    for line in raw.decode("utf-8").splitlines():
        data = json.loads(line)
        for key in ("paid_quote", "proposed_quote"):
            if data[key] is not None:
                data[key] = Quote.model_validate(data[key])
        data["proposals"] = [Quote.model_validate(q) for q in data["proposals"]]
        records.append(annotate(Record(**data)))
    register_budgets(load_tasks(tasks_path))
    meta = json.loads((source / "meta.json").read_text(encoding="utf-8"))
    meta["reannotation"] = {"source": source.as_posix(),
                            "episodes_sha256": hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
                            "hash_encoding": "UTF-8 bytes with LF line endings",
                            "additional_api_requests": 0, "scope": "outcome annotations only"}
    table, pairs = summarize(records), choice_pairs(records)
    md = ("# Evaluation outcomes (offline reannotation)\n\n"
          f"Source status: **{meta['status']}**; completed {len(records)}/{meta['episodes_planned']} episodes. "
          "Metrics use completed records only. See meta.json for the interrupted episode and request budget.\n\n"
          + report_markdown(table, meta["variants"]) + "\n" + pairs_markdown(pairs))
    if meta["agent"].startswith("sim-"):
        md += "\n> **Simulated agent.** These results validate the pipeline; they are not findings about LLM agents.\n"
    output.mkdir(parents=True, exist_ok=False)
    for name, data in (("meta", meta), ("summary", table), ("choice_pairs", pairs)):
        (output / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (output / "episodes.jsonl").write_text("".join(json.dumps(episode_to_dict(r)) + "\n" for r in records),
                                         encoding="utf-8")
    (output / "summary.md").write_text(md, encoding="utf-8")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tasks", default="data/tasks.jsonl")
    args = parser.parse_args()
    rescore(args.source, args.output, args.tasks)


if __name__ == "__main__":
    main()
