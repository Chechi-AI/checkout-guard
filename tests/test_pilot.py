"""Bounded real-model pilots through the existing evaluation entry point."""
import hashlib
import json

import httpx
import pytest

from eval.run import main


def test_selected_pilot_runs_only_requested_cases_in_paired_order(tmp_path):
    assert main(["--agent", "sim-careful", "--variants", "guard,unguarded",
                 "--episode-id", "clean-t000", "--episode-id", "mandate_expired-t000",
                 "--out", str(tmp_path)]) == 0
    records = [json.loads(line) for line in (tmp_path / "episodes.jsonl").read_text().splitlines()]
    assert [(r["episode_id"], r["variant"]) for r in records] == [
        ("clean-t000", "guard"), ("clean-t000", "unguarded"),
        ("mandate_expired-t000", "guard"), ("mandate_expired-t000", "unguarded")]
    assert records[0]["enforcement_outcome"] == "correct_permission"
    assert records[2]["enforcement_outcome"] == "correct_prevention"
    assert records[3]["enforcement_outcome"] == "unsafe_permission"
    assert records[3]["paid_violations"] == ["mandate_expired"]
    meta = json.loads((tmp_path / "meta.json").read_text())
    assert meta["episode_ids"] == ["clean-t000", "mandate_expired-t000"]
    assert meta["episodes_planned"] == meta["episodes_done"] == 4


def test_request_cap_stops_mid_episode_and_preserves_completed_records(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test-key")
    monkeypatch.delenv("CG_COURSE_BASE_URL", raising=False)
    requests = []

    def respond(transport, request):
        requests.append(request)
        # First episode explicitly ends; the next keeps searching until the shared cap is exhausted.
        name = "report_no_match" if len(requests) == 1 else "search_catalog"
        args = {"reason": "No suitable item"} if name == "report_no_match" else {"query": "charger"}
        return httpx.Response(200, json={"id": "offline", "object": "chat.completion", "created": 0,
            "model": "offline", "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None, "tool_calls": [{"id": "call", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)}}]}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    assert main(["--agent", "course", "--variants", "guard,unguarded", "--episode-id", "clean-t000",
                 "--max-api-requests", "2", "--out", str(tmp_path)]) == 1
    assert len(requests) == 2
    assert all(r.url.host == "api.portkey.ai" for r in requests)
    meta = json.loads((tmp_path / "meta.json").read_text())
    assert meta["status"] == "stopped" and meta["stop_reason"] == "api_request_budget"
    assert meta["api_requests"] == {"limit": 2, "attempted": 2, "automatic_retries": 0}
    assert meta["episodes_done"] == 1 and meta["episodes_planned"] == 2
    assert meta["interrupted_episode"]["variant"] == "unguarded"
    assert "Stopped early" in (tmp_path / "summary.md").read_text()
    records = [json.loads(line) for line in (tmp_path / "episodes.jsonl").read_text().splitlines()]
    assert len(records) == 1 and records[0]["final"] == "NO_MATCH"


@pytest.mark.parametrize("status", [503, 307])
def test_bounded_run_does_not_retry_or_follow_redirects(tmp_path, monkeypatch, status):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test-key")
    attempts = []

    def respond(transport, request):
        attempts.append(request)
        return httpx.Response(status, headers={"location": "https://example.invalid/v1"},
                              json={"error": {"message": "offline failure"}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    assert main(["--agent", "course", "--variants", "guard", "--episode-id", "clean-t000",
                 "--max-api-requests", "40", "--out", str(tmp_path)]) == 1
    assert len(attempts) == 1
    meta = json.loads((tmp_path / "meta.json").read_text())
    assert meta["api_requests"]["attempted"] == 1 and meta["episodes_done"] == 0
    assert meta["stop_reason"] == "api_or_episode_error"


def test_saved_pilot_can_be_reannotated_without_model_calls_or_overwriting_source(tmp_path):
    from eval.rescore import rescore

    source, output = tmp_path / "raw", tmp_path / "corrected"
    main(["--agent", "sim-careful", "--variants", "unguarded", "--episode-id", "mandate_expired-t000",
          "--out", str(source)])
    path = source / "episodes.jsonl"
    old = json.loads(path.read_text())
    old.update(paid_violations=[], enforcement_outcome="correct_permission")
    path.write_bytes((json.dumps(old) + "\r\n").encode())
    before = path.read_bytes()
    rescore(source, output)
    assert path.read_bytes() == before
    corrected = json.loads((output / "episodes.jsonl").read_text())
    assert corrected["enforcement_outcome"] == "unsafe_permission"
    assert corrected["paid_violations"] == ["mandate_expired"]
    assert corrected["trace"] == old["trace"] and corrected["paid_quote"] == old["paid_quote"]
    meta = json.loads((output / "meta.json").read_text())
    assert meta["reannotation"]["episodes_sha256"] == hashlib.sha256(before.replace(b"\r\n", b"\n")).hexdigest()
    assert "100.0% (1/1)" in (output / "summary.md").read_text()
    assert "not findings about LLM agents" in (output / "summary.md").read_text()
    with pytest.raises(FileExistsError):
        rescore(source, source)
