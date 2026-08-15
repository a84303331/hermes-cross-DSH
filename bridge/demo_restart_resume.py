"""Verify graceful degradation across a runtime restart.

DSH cannot resume persisted sessions after a restart (persisted-log vs
live-session id-collision guard, by design), so the client bumps its runtime
generation: stale mappings are dropped and the same context maps to a fresh
session. Expectation: turn 2 completes (no error) in a NEW session, without
the old memory.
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

    data_dir = Path(tempfile.mkdtemp(prefix="hcd-restart-"))
    print(f"data dir: {data_dir}")

    c1 = DshClient(session_root=str(data_dir / "sessions"), mapping_path=str(data_dir),
                   request_timeout_seconds=300.0)
    r1 = c1.prompt_context("ctx-r1", "請記住這個數字：7。然後回覆「已記住」。")
    print("T1 session:", r1.session_id, "| reply:", r1.final_response)
    c1.close()
    print("runtime closed")

    c2 = DshClient(session_root=str(data_dir / "sessions"), mapping_path=str(data_dir),
                   request_timeout_seconds=300.0)
    r2 = c2.prompt_context("ctx-r1", "你好，請自我介紹一句。")
    print("T2 session:", r2.session_id, "| reason:", r2.finish_reason, "| reply:", r2.final_response)
    c2.close()

    ok = (
        r2.finish_reason == "completed"
        and r2.session_id != r1.session_id
        and bool(r2.final_response.strip())
    )
    print("---")
    if ok:
        print("PASS: restart degraded gracefully (new session, no error, no stale memory)")
        return 0
    print("FAIL: unexpected restart behavior")
    return 1

if __name__ == "__main__":
    raise SystemExit(main())
