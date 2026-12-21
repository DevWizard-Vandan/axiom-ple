"""Competition WebSocket entry point."""
import os
import taskbridge
from harness import solve

if __name__ == "__main__":
    for name in ("MODEL_NAME", "MODEL_BASE_URL", "MODEL_API_KEY"):
        if not os.environ.get(name):
            raise SystemExit(f"Missing evaluator configuration: {name}")
    taskbridge.run(solve)
