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
SMALL_TASK_SCENARIOS = 40
# Input prices in the project's cost model are 0.04 CNY/M cached and 2 CNY/M uncached.
CACHED_INPUT_FRACTION = .02
REQUEST_TIMEOUT = 600
# Stream responses so the proxy sees data while a long answer is generated (deepseek-harness streams too).
STREAM = os.getenv("ARC_STREAM", "1") != "0"
# A safety ceiling, not a schedule: budgets and step limits end the stages (12306 25d51b12e7e3 hit a
# 240-min deadline on a slow proxy with every page still a stub). The platform states no time limit.
DEADLINE_SECONDS = float(os.getenv("ARC_DEADLINE_MIN", "720")) * 60
# Reasoning effort: low everywhere by default; cirno's low app session matched or beat high at lower cost
# (platform 2026-11-15: 490/514 for 17.5 CNY). ARC_AGENT_REASONING=high restores the thinking app session.
AGENT_REASONING = os.getenv("ARC_AGENT_REASONING", "low")
REASONING = os.getenv("ARC_REASONING", "low")
# 0 (default): no spec stage; one session with a shell designs and writes the whole app (cirno-pi's design).
# 1: the spec, its module split and compiler-owned data code, as before 2026-11-15.
SPEC_STAGE = os.getenv("ARC_SPEC", "0") == "1"
# One session writes every module file and then repairs (cirno's design); 0 restores parallel module codegen.
SINGLE_AGENT = os.getenv("ARC_SINGLE_AGENT", "1") == "1"
# Optional free-mode ablation groups; the default preserves all existing behavior.
WEB_PROFILE = os.getenv('ARC_WEB_PROFILE', 'full')
COMPILE_REPAIR_ROUNDS = int(os.getenv("ARC_COMPILE_ROUNDS", "3"))
# Further rounds only while every round still lowers the error count (43 -> 7 -> 5 -> 1 left one error).
COMPILE_EXTRA_ROUNDS = int(os.getenv("ARC_COMPILE_EXTRA_ROUNDS", "2"))
# Local gateways may report no cache hits; 1 makes the repair budget count the append-only history
# as cached, as the platform does, so local repair loops are not cut short. Never set on the platform.
ASSUME_PREFIX_CACHE = os.getenv("ARC_ASSUME_PREFIX_CACHE", "0") == "1"
COMMAND_TIMEOUT = 900
