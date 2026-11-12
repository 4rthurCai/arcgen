"""Fixed generation settings; the website injects only OPENAI_BASE_URL and OPENAI_API_KEY."""

import os

# The platform injects no model name: it always uses deepseek-flash. ARC_MODEL is only for local testing
# against another OpenAI-compatible endpoint (e.g. deepseek-chat on a school gateway).
MODEL = os.getenv("ARC_MODEL", "deepseek-flash")
# Screenshots go to this model; locally the school gateway's deepseek-chat has no vision, its qwen does.
VISION_MODEL = os.getenv("ARC_VISION_MODEL", "") or MODEL
# Client-side request starts per minute; 0 = unlimited (platform). Local gateways may allow only 10.
REQUESTS_PER_MINUTE = int(os.getenv("ARC_RPM", "0"))
# Model calls are I/O bound, so independent files are generated concurrently.
WORKERS = int(os.getenv("ARC_WORKERS", "8"))
# Compiler checks (tsc, builds, browsers) are CPU bound and run with fewer slots.
CHECK_SLOTS = int(os.getenv("ARC_CHECK_SLOTS", "3"))
MAX_OUTPUT_TOKENS = 64000
REQUEST_TIMEOUT = 600
# Stream responses so the proxy sees data while a long answer is generated (deepseek-harness streams too).
STREAM = os.getenv("ARC_STREAM", "1") != "0"
# Whole-run wall clock budget; repair rounds stop starting new work after it. The platform states no time
# limit (cirno has none; its full runs take 85-92 min). Full prestashop c2dbad5266ca stopped its repair loop at
# 100 min with 22 own failures, a full test run taking 4-7 min, and only 1.33 of its 5.16 CNY budget spent.
# 240 min: at high effort full ctrip 809c8f847104 built for 75 min and its repair stopped at the 180 min deadline
# after 38 steps and 3 full test runs, while those 38 steps cost only about 0.85 CNY. The platform states no limit.
DEADLINE_SECONDS = float(os.getenv("ARC_DEADLINE_MIN", "240")) * 60
# Reasoning effort: the session that writes and repairs the app thinks hard, as cirno's does (dsh provider
# `reasoningEfforts`); spec, vision and test authoring stay low.
AGENT_REASONING = os.getenv("ARC_AGENT_REASONING", "high")
REASONING = os.getenv("ARC_REASONING", "low")
# One session writes every module file and then repairs (cirno's design); 0 restores parallel module codegen.
SINGLE_AGENT = os.getenv("ARC_SINGLE_AGENT", "1") == "1"
COMPILE_REPAIR_ROUNDS = int(os.getenv("ARC_COMPILE_ROUNDS", "3"))
# Further rounds only while every round still lowers the error count (43 -> 7 -> 5 -> 1 left one error).
COMPILE_EXTRA_ROUNDS = int(os.getenv("ARC_COMPILE_EXTRA_ROUNDS", "2"))
# Local gateways may report no cache hits; 1 makes the repair budget count the append-only history
# as cached, as the platform does, so local repair loops are not cut short. Never set on the platform.
ASSUME_PREFIX_CACHE = os.getenv("ARC_ASSUME_PREFIX_CACHE", "0") == "1"
COMMAND_TIMEOUT = 900
