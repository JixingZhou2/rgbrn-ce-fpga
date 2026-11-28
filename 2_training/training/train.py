"""Thin CLI alias for the unchanged receiver fine-tuning algorithm.

Supply all paths explicitly. The paper configuration uses the bundled warm-start
checkpoint; training from random initialization is a different experiment.
"""
from paper_experiments.receiver_training import main

if __name__ == "__main__":
    raise SystemExit(75 if main().get("status") == "paused" else 0)
