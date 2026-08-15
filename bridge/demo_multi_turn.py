"""Live multi-turn verification for the DSH client layer.

Run from the project root:
    DEEPSEEK_API_KEY=... .venv/bin/python bridge/demo_multi_turn.py
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dsh_client import DshClient

def main() -> int:
    if not os.environ.get("DEEPSEEK_API_KEY"):
        print("ERROR: DEEPSEEK_API_KEY is required")
        return 2

    data_dir = Path(tempfile.mkdtemp(prefix="hcd-demo-"))
    client = DshClient(
        session_root=str(data_dir / "sessions"),
        mapping_path=str(data_dir),
        request_timeout_seconds=300.0,
    )
    print(f"data dir: {data_dir}")
    try:
        # Turn 1: ask the agent to remember a fact
        r1 = client.prompt_context(
            "ctx-demo-1",
            "請記住這個數字：42。然後只用一句話回覆你已經記住了。",
        )
        print("--- turn 1 ---")
        print("session:", r1.session_id)
        print("finish:", r1.finish_reason)
        print("reply:", r1.final_response)

        # Turn 2: same context -> same session -> memory check
        r2 = client.prompt_context(
            "ctx-demo-1",
            "我之前請你記住的數字是多少？只回覆數字。",
        )
        print("--- turn 2 (same context, memory check) ---")
        print("session:", r2.session_id)
        print("finish:", r2.finish_reason)
        print("reply:", r2.final_response)

        print("--- mapping ---")
        print(client.context_map())

        # Verify the two turns used the same session
        assert r1.session_id == r2.session_id, "sessions diverged!"
        print("PASS: both turns used session", r1.session_id)
        return 0
    finally:
        client.close()

if __name__ == "__main__":
    raise SystemExit(main())
