"""Fixed generation settings; the website injects only OPENAI_BASE_URL and OPENAI_API_KEY."""

import os

MODEL = "deepseek-flash"
# Model calls are I/O bound, so independent files are generated concurrently.
WORKERS = int(os.getenv("ARC_WORKERS", "8"))
# Compiler checks (tsc, builds, browsers) are CPU bound and run with fewer slots.
CHECK_SLOTS = int(os.getenv("ARC_CHECK_SLOTS", "3"))
MAX_OUTPUT_TOKENS = 64000
REQUEST_TIMEOUT = 600
# Stream responses so the proxy sees data while a long answer is generated (deepseek-harness streams too).
STREAM = os.getenv("ARC_STREAM", "1") != "0"
# Whole-run wall clock budget; repair rounds stop starting new work after it.
DEADLINE_SECONDS = float(os.getenv("ARC_DEADLINE_MIN", "100")) * 60
COMPILE_REPAIR_ROUNDS = int(os.getenv("ARC_COMPILE_ROUNDS", "3"))
COMMAND_TIMEOUT = 900
