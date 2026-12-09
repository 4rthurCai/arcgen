"""End-to-end compilation: requirements -> spec -> scaffold -> modules -> compile repair -> build -> smoke."""

import json
import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from arcgen import acceptance, agent, browser_check, checks, clock, codegen, files, free_scaffold, llm, log, requirements, scaffold
from arcgen import phase_artifacts, spec as specs, vision, web_profile
from arcgen.config import COMPILE_EXTRA_ROUNDS, COMPILE_REPAIR_ROUNDS, DEADLINE_SECONDS, SINGLE_AGENT, SPEC_STAGE
from arcgen.parallel import parallel_map

TEMPLATE = Path(__file__).parent / "template"
_START = time.monotonic()


def remaining() -> float:
    return DEADLINE_SECONDS - (time.monotonic() - _START - llm.network.seconds())


class Report:
    def __init__(self, output: Path) -> None:
        self.path, self.data = output / ".arcgen" / "report.json", {"stages": {}}
        self.stage_started = time.monotonic()

    def stage(self, name: str, **data) -> None:
        now = time.monotonic()
        if 'seconds' in data:
            data['work_seconds'] = data.pop('seconds')  # parallel work must not overwrite stage wall time
        self.data["stages"][name] = {"seconds": round(now - self.stage_started, 1), **data}
        log.info(f"stage {name} done in {now - self.stage_started:.0f}s: {json.dumps(data, ensure_ascii=False)[:300]}")
        self.stage_started = now
        self.save()

    def save(self) -> None:
        self.data["usage"] = llm.usage_summary()
        self.data["elapsed"] = round(time.monotonic() - _START, 1)
        self.data["network_pause_seconds"] = round(llm.network.seconds(), 1)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")


def _mentions(module: dict, message: str) -> bool:
    names = [module["id"], *(page["component"] for page in module.get("pages") or [])]
    return any(re.search(rf"\b{re.escape(name)}\b", message) for name in names)


def _attribute(spec: dict, errors: dict[str, list[str]]) -> dict[str, list[str]]:
    """Map file errors to owning modules; compiler-owned errors go to modules whose names they mention."""
    grouped: dict[str, list[str]] = {}
    for path, messages in errors.items():
        module = codegen.owner_of(spec, path)
        targets = [module] if module else [candidate for candidate in spec["modules"]
            if any(_mentions(candidate, message) for message in messages)]
        for target in targets:
            grouped.setdefault(target["id"], []).extend(messages)
    return grouped


def _repair_round(spec, tree, descriptions, output, grouped: dict[str, list[str]], label: str) -> dict:
    modules = [module for module in spec["modules"] if module["id"] in grouped]

    def one(module):
        problems = "\n".join(grouped[module["id"]][:60])
        return codegen.repair_module(spec, module, tree, descriptions, output, problems, label)

    results = parallel_map(one, modules)
    return {module["id"]: ("failed: " + str(result)[:200]) if isinstance(result, Exception) else result
        for module, result in zip(modules, results)}


def _compile(spec, tree, descriptions, output) -> dict:
    history, errors, before, restored = [], {}, None, []
    for attempt in range(COMPILE_REPAIR_ROUNDS + COMPILE_EXTRA_ROUNDS + 1):
        errors = checks.typecheck(output)
        if before is not None:
            errors, undone = _keep_progress(spec, output, before, errors)
            restored += [f"round {attempt}: {mid}" for mid in undone]
        history.append(_count(errors))
        log.info(f"typecheck round {attempt}: {history[-1]} errors in {len(errors)} files")
        # Past the regular rounds, continue only while the previous round lowered the count.
        improving = len(history) > 1 and history[-1] < history[-2]
        if not errors or remaining() < 300 or attempt == COMPILE_REPAIR_ROUNDS + COMPILE_EXTRA_ROUNDS or (
                attempt >= COMPILE_REPAIR_ROUNDS and not improving):
            break
        grouped = _attribute(spec, errors)
        if not grouped:
            break
        modules = {module["id"]: module for module in spec["modules"]}
        before = (grouped, _count(errors), {mid: files.read(output, codegen.module_paths(spec, modules[mid], output))
            for mid in grouped})
        _repair_round(spec, tree, descriptions, output, grouped, f"compile-fix{attempt + 1}")
    return {"errors_per_round": history, "restored": restored,
        "remaining": {path: messages[:5] for path, messages in errors.items()}}


def _count(errors: dict[str, list[str]]) -> int:
    return sum(len(messages) for messages in errors.values())


def _keep_progress(spec, output, before, errors) -> tuple[dict, list[str]]:
    """Undo a repair that made a module worse (or every repair if the total rose); whole-file rewrites regress."""
    grouped, total, snapshot = before
    after = _attribute(spec, errors)
    worse = list(grouped) if _count(errors) > total else [mid for mid in grouped
        if len(after.get(mid, [])) > len(grouped[mid])]
    if not worse:
        return errors, []
    modules = {module["id"]: module for module in spec["modules"]}
    for mid in worse:
        for path in codegen.module_paths(spec, modules[mid], output):
            if path not in snapshot[mid]:
                (output / path).unlink(missing_ok=True)
        files.write(output, snapshot[mid])
    log.info(f"compile repair made {', '.join(worse)} worse; restored their previous files")
    return checks.typecheck(output), worse


def _guarded(function, *args) -> dict:
    """Run an optional quality stage; its failure is reported but never blocks compile, build or smoke."""
    try:
        return function(*args)
    except Exception as error:  # noqa: BLE001
        log.info(f"{function.__name__} failed: {error}; continuing")
        return {"checker_error": f"{type(error).__name__}: {error}", "counts": {}}


def _build_and_smoke(output, spec, tree) -> dict:
    code, text = checks.build(output)
    return {'build_exit':code, 'build_log':text if code else '',
        **({'page_module_notice': note} if (note := checks.page_module_notice(text)) else {}),
        'smoke':checks.smoke(output, spec, tree) if not code else {}}


def _probe_capture(report, output, tree, context):
    """Capture before early execution; a missing requested recorder prevents the experiment."""
    recorder = getattr(report, 'artifacts', None)
    if recorder is None:
        return {'status': 'unavailable' if os.getenv('ARC_PHASE_ARTIFACTS') == '1' else 'not_requested'}
    report.save()  # Current usage, without falsely completing the modules stage.
    return recorder.capture('before-feedback', tree, report.data, {'build_exit': 0},
        dict(acceptance.suite(output)), suite_eligible=True, context=context)


def _cleanup(output: Path) -> None:
    if os.getenv("ARC_KEEP_BUILD") == "1":
        return
    for relative in ("node_modules", "backend/dist", "frontend/dist", "backend/data", ".arcgen/runtime", ".arcgen/harness",
            ".arcgen/shell", ".scratch"):
        shutil.rmtree(output / relative, ignore_errors=True)


def run(requirements_dir: Path, output: Path, *, build_only=False) -> dict:
    if build_only and (SPEC_STAGE or not SINGLE_AGENT or web_profile.early_probe({'free': True})):
        raise ValueError('Build-only measurement requires a free single-agent profile without an acceptance probe')
    if build_only and output.exists():
        # The local launcher may stage dependencies, but an earlier app or its
        # feedback must not masquerade as a fresh generation measurement.
        private = output / '.arcgen'
        if (any(path.name not in ('node_modules', '.arcgen') for path in output.iterdir())
                or private.exists() and (not private.is_dir()
                    or any(path.name != 'harness' for path in private.iterdir()))):
            raise ValueError('Build-only measurement requires a fresh output directory')
    if build_only:
        acceptance.suite(output).clear()
        acceptance.REPORTS.pop(str(output.resolve()), None)
    output.mkdir(parents=True, exist_ok=True)
    log.configure(output)
    shutil.copytree(TEMPLATE, output, dirs_exist_ok=True)
    shutil.rmtree(output / ".arcgen" / "generated", ignore_errors=True)
    (output / '.arcgen/agent/notes.txt').unlink(missing_ok=True)  # new compilation, not a resumed app session
    # A buildable shell even if everything below fails.
    scaffold.write(output, scaffold.EMPTY_SPEC if SPEC_STAGE else {"free": True, "clock": None})
    report = Report(output)
    if build_only:
        report.data['evaluation_stage'] = 'build-only'
    report.artifacts = phase_artifacts.start(output, requirements_dir)
    if report.artifacts:
        report.data['phase_artifacts'] = str(report.artifacts.directory.relative_to(output.resolve()))
    returned = False
    try:
        _run(requirements_dir, output, report, **({'build_only': True} if build_only else {}))
        returned = True
    finally:
        acceptance.persist(output)
        _cleanup(output)
        report.save()
        if report.artifacts:
            _guarded(lambda: report.artifacts.finish(report.data, state='returned' if returned else 'interrupted'))
    return report.data


SPEC_PAUSE_SECONDS = 60


def _spec(tree, source: str, screenshots: str) -> dict:
    """Without a spec nothing is built, so a failed spec stage gets one fresh try after a pause."""
    try:
        return specs.generate(tree, source, screenshots)
    except llm.ModelError as error:
        if remaining() < 3600:
            raise
        log.record("spec_retry", error=str(error)[:300])
        log.info(f"spec failed ({str(error)[:200]}); one fresh try in {SPEC_PAUSE_SECONDS} s")
        time.sleep(SPEC_PAUSE_SECONDS)
        return specs.generate(tree, source, screenshots)


def _run(requirements_dir: Path, output: Path, report: Report, *, build_only=False) -> None:
    start_usage = llm.usage_summary()
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="background") as background:
        install = background.submit(checks.npm_install, output)
        browser_install = background.submit(_guarded, browser_check.install, output)
        tree = requirements.load(requirements_dir)
        if getattr(report, 'artifacts', None):
            _guarded(lambda: report.artifacts.pin_source(tree))
        references = tree.image_references()
        report.stage("requirements", **requirements.scenario_counts(tree), referenced_images=len(references))
        descriptions = vision.describe(requirements_dir, references, output / ".arcgen" / "vision.json")
        if getattr(report, 'artifacts', None):
            _guarded(lambda: report.artifacts.seal(tree))
        report.stage("vision", images=len(references), described=len(descriptions))
        if SPEC_STAGE:
            spec = _spec(tree, requirements.prompt(tree), vision.summary(descriptions, references))
            spec["clock"] = clock.extract(tree)  # deterministic: the server, the browser and our tests follow it
            (output / ".arcgen" / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            spec = free_scaffold.spec(tree)
        scaffold.write(output, spec)
        report.stage("spec", modules=len(spec["modules"]), tables=len(spec["tables"]), free=not SPEC_STAGE)
        # The endpoint shares its bandwidth between concurrent streams: the spec alone streamed 184 tokens/s, while
        # 24 concurrent module and test requests got 17-28 each (full prestashop 0276b5d1ef3d). Beside the single
        # build session, two test writers at a time (as cirno runs) leave it most of the bandwidth.
        tests = None if build_only else background.submit(acceptance.generate, tree, output, browser_install, descriptions,
            2 if SINGLE_AGENT else None, app_install=install,
            remaining=lambda: remaining() - agent.BUILD_RESERVE_SECONDS)
        session = {}
        if not SPEC_STAGE:  # the session builds with its shell from the first turn
            install_code, install_log = install.result()
            if install_code != 0:  # still write the app: the platform's own install at deploy may succeed
                log.info("npm install failed; building without node_modules (no shell builds or browse)")
        if SINGLE_AGENT or not SPEC_STAGE:
            args = (output, spec, tree, descriptions, remaining, tests)
            if web_profile.early_probe(spec):
                args += (lambda context: _probe_capture(report, output, tree, context),)
            session = _guarded(agent.build, *args)
            report.stage("modules", single_agent=True,
                **{key: value for key, value in session.items() if key not in ("messages", "keep_reasoning", "starter_decision")})
        else:
            modules = codegen.generate_all(spec, tree, descriptions, output)
            failed = [module for module in spec["modules"] if modules[module["id"]]["status"] != "ok"]
            if failed and remaining() > 600:
                retry = parallel_map(lambda module: codegen.generate_module(spec, module, tree, descriptions, output), failed)
                for module, result in zip(failed, retry):
                    if not isinstance(result, Exception):
                        modules[module["id"]] = {"status": "ok", "files": result, "retried": True}
            report.stage("modules", status={key: value["status"] for key, value in modules.items()})
        install_code, install_log = install.result()
        if install_code != 0:  # the mirror may have caught up while the app was written
            install_code, install_log = checks.npm_install(output, waits=())
        if install_code != 0:
            report.stage("install", exit=install_code, log=install_log)
            return
        if SPEC_STAGE and not SINGLE_AGENT:  # the single agent fixes its own type errors (check tool, then the repair loop)
            report.stage("compile", **_compile(spec, tree, descriptions, output))
        built = _build_and_smoke(output, spec, tree)
        report.stage("build", **built)
        if build_only:
            if getattr(report, 'artifacts', None):
                _guarded(lambda: report.artifacts.capture('before-feedback', tree, report.data, built,
                    {}, suite_eligible=False))
            return  # The independent grader receives the frozen app outside this process.
        browser_ready = browser_install.result()
        generated = tests.result()
        report.stage('acceptance_generation', **generated)
        if getattr(report, 'artifacts', None):
            _guarded(lambda: report.artifacts.capture('before-feedback', tree, report.data, built,
                dict(acceptance.suite(output)), suite_eligible=bool(browser_ready.get('ok') and generated.get('listed'))))
        if not browser_ready.get('ok') or not generated.get('listed'):
            report.stage('agent', skipped=True, reason='no executable tests', install=browser_ready)
            return
        initial = acceptance.run(output, tree, 'initial', rebuild=built['build_exit'] != 0,
            timeout=max(1,min(acceptance.SUITE_SECONDS,remaining()-20)))
        if built['build_exit'] == 0 and built.get('page_module_notice'):
            initial['page_module_notice'] = built['page_module_notice']
        report.stage('acceptance_initial', **initial)
        checker = agent.Tools(output, spec, tree, initial, remaining, starter_decision=session.get('starter_decision'))
        evidence = {'checks':_guarded(checker.check)}
        if SPEC_STAGE and built['build_exit'] == 0 and remaining() > 90:  # the probe visits the spec's pages
            evidence['browser'] = _guarded(browser_check.check, output, spec, tree, 'browser-initial', min(120,remaining()-30))
        usage = llm.usage_summary()
        delta = {k: usage[k] - start_usage[k] for k in ('cached_prompt_tokens', 'prompt_tokens', 'completion_tokens')}
        delta['cached_prompt_tokens'] += session.get('assumed_cached_tokens', 0)
        report.stage('agent', **_guarded(agent.run, output, spec, tree, initial, evidence, remaining, session,
            max(0, agent.cost(delta))))
        final = _build_and_smoke(output, spec, tree)
        report.stage('final', **final)
        if getattr(report, 'artifacts', None):
            _guarded(lambda: report.artifacts.capture('after-repair', tree, report.data, final,
                dict(acceptance.suite(output)), suite_eligible=True, feedback_completed=acceptance.completed_report(initial)))
