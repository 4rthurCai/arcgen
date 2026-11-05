"""End-to-end compilation: requirements -> spec -> scaffold -> modules -> compile repair -> build -> smoke."""

import json
import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from arcgen import browser_check, checks, codegen, contract, lint, llm, log, requirements, scaffold, spec as specs, vision
from arcgen.config import COMPILE_REPAIR_ROUNDS, DEADLINE_SECONDS, ROLE_REPAIR_ROUNDS
from arcgen.parallel import parallel_map

TEMPLATE = Path(__file__).parent / "template"
_START = time.monotonic()


def remaining() -> float:
    return DEADLINE_SECONDS - (time.monotonic() - _START)


class Report:
    def __init__(self, output: Path) -> None:
        self.path, self.data = output / ".arcgen" / "report.json", {"stages": {}}
        self.stage_started = time.monotonic()

    def stage(self, name: str, **data) -> None:
        now = time.monotonic()
        self.data["stages"][name] = {"seconds": round(now - self.stage_started, 1), **data}
        self.stage_started = now
        log.info(f"stage {name} done: {json.dumps(data, ensure_ascii=False)[:300]}")
        self.save()

    def save(self) -> None:
        self.data["usage"] = llm.usage_summary()
        self.data["elapsed"] = round(time.monotonic() - _START, 1)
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
    history, errors = [], {}
    for attempt in range(COMPILE_REPAIR_ROUNDS + 1):
        errors = checks.typecheck(output)
        history.append(sum(len(messages) for messages in errors.values()))
        log.info(f"typecheck round {attempt}: {history[-1]} errors in {len(errors)} files")
        if not errors or attempt == COMPILE_REPAIR_ROUNDS or remaining() < 300:
            break
        grouped = _attribute(spec, errors)
        if not grouped:
            break
        _repair_round(spec, tree, descriptions, output, grouped, f"compile-fix{attempt + 1}")
    return {"errors_per_round": history, "remaining": {path: messages[:5] for path, messages in errors.items()}}


def _guarded(function, *args) -> dict:
    """Run an optional quality stage; its failure is reported but never blocks compile, build or smoke."""
    try:
        return function(*args)
    except Exception as error:  # noqa: BLE001
        log.info(f"{function.__name__} failed: {error}; continuing")
        return {"checker_error": f"{type(error).__name__}: {error}", "counts": {}}


def _role_problems(spec, output, result: dict, tree=None) -> dict[str, list[str]]:
    """Contract problems plus label lints, grouped by the module that owns each file."""
    problems = {module: list(messages) for module, messages in (result.get("problems") or {}).items()}
    required = contract.state_values(tree).get('current', []) if tree is not None else []
    for path, messages in lint.current_files(output, required).items():
        module = codegen.owner_of(spec, path)
        if module is not None:
            problems.setdefault(module['id'], []).extend(messages)
    for path, messages in lint.label_problems(output).items():
        module = codegen.owner_of(spec, path)
        if module is not None:
            problems.setdefault(module["id"], []).extend(messages)
    for path, messages in lint.interop_files(output).items():
        module = codegen.owner_of(spec, path)
        if module is not None:
            problems.setdefault(module['id'], []).extend(messages)
    return problems


def _roles(spec, tree, descriptions, output) -> dict:
    history, repairs, problems = [], [], {}
    for attempt in range(ROLE_REPAIR_ROUNDS + 1):
        result = contract.check(output, spec, tree)
        problems = _role_problems(spec, output, result, tree)
        labels = sum(1 for messages in problems.values() for message in messages if "<label>" in message)
        interop = sum('forbidden cross-module primitive' in message for messages in problems.values() for message in messages)
        history.append({**(result.get("counts") or {}), "label_lints": labels, 'interop_lints': interop})
        log.info(f"role check round {attempt}: {history[-1]}")
        (output / ".arcgen" / "contract.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        if not problems or attempt == ROLE_REPAIR_ROUNDS or remaining() < 300:
            break
        repairs.append(_repair_round(spec, tree, descriptions, output, problems, f"role-fix{attempt + 1}"))
    return {"history": history, "repairs": repairs, "remaining": problems,
        "extracted_pairs": result.get("extracted_pairs", 0), "checker_error": result.get("checker_error")}


def _build_and_smoke(spec, tree, descriptions, output) -> dict:
    result = {}
    for attempt in range(2):
        code, text = checks.build(output)
        result["build_exit"] = code
        if code != 0:
            mentioned = {path: [text[-3000:]] for path in set(re.findall(r"((?:frontend|backend)/src/[\w/.-]+\.tsx?)", text))}
            grouped = _attribute(spec, mentioned or {"": [text[-3000:]]})
            if attempt == 0 and grouped and remaining() > 300:
                _repair_round(spec, tree, descriptions, output, grouped, "build-fix")
                continue
            result["build_log"] = text[-2000:]
            return result
        smoke = checks.smoke(output, spec)
        result["smoke"] = smoke
        if smoke["ok"] or attempt == 1 or remaining() < 300:
            return result
        grouped = {}
        for problem in smoke.get("problems", []):
            module_id = problem.split(":", 1)[0]
            if any(module["id"] == module_id for module in spec["modules"]):
                grouped.setdefault(module_id, []).append(f"Runtime failure: {problem}\nServer log:\n{smoke.get('log', '')[-1500:]}")
        if not grouped:
            return result
        _repair_round(spec, tree, descriptions, output, grouped, "smoke-fix")
    return result


def _cleanup(output: Path) -> None:
    if os.getenv("ARC_KEEP_BUILD") == "1":
        return
    for relative in ("node_modules", "backend/dist", "frontend/dist", "backend/data", ".arcgen/runtime", ".arcgen/harness"):
        shutil.rmtree(output / relative, ignore_errors=True)


def run(requirements_dir: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    log.configure(output)
    shutil.copytree(TEMPLATE, output, dirs_exist_ok=True)
    shutil.rmtree(output / ".arcgen" / "generated", ignore_errors=True)
    scaffold.write(output, scaffold.EMPTY_SPEC)  # a buildable shell even if everything below fails
    report = Report(output)
    try:
        _run(requirements_dir, output, report)
    finally:
        _cleanup(output)
        report.save()
    return report.data


def _run(requirements_dir: Path, output: Path, report: Report) -> None:
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="install") as background:
        install = background.submit(checks.npm_install, output)
        browser_install = background.submit(_guarded, browser_check.install, output)
        tree = requirements.load(requirements_dir)
        references = tree.image_references()
        descriptions = vision.describe(requirements_dir, references, output / ".arcgen" / "vision.json")
        report.stage("vision", images=len(references), described=len(descriptions))
        spec = specs.generate(tree, requirements.render(tree), vision.summary(descriptions, references))
        (output / ".arcgen" / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        scaffold.write(output, spec)
        report.stage("spec", modules=len(spec["modules"]), tables=len(spec["tables"]))
        modules = codegen.generate_all(spec, tree, descriptions, output)
        failed = [module for module in spec["modules"] if modules[module["id"]]["status"] != "ok"]
        if failed and remaining() > 600:
            retry = parallel_map(lambda module: codegen.generate_module(spec, module, tree, descriptions, output), failed)
            for module, result in zip(failed, retry):
                if not isinstance(result, Exception):
                    modules[module["id"]] = {"status": "ok", "files": result, "retried": True}
        report.stage("modules", status={key: value["status"] for key, value in modules.items()})
        install_code, install_log = install.result()
        if install_code != 0:
            report.stage("install", exit=install_code, log=install_log)
            return
        report.stage("roles", **_guarded(_roles, spec, tree, descriptions, output))
        report.stage("compile", **_compile(spec, tree, descriptions, output))
        built = _build_and_smoke(spec, tree, descriptions, output)
        report.stage("build", **built)
        browser_ready = browser_install.result()
        report.stage("browser", **_guarded(_browser, spec, tree, descriptions, output, browser_ready, built))
        final_roles = _guarded(contract.check, output, spec, tree)
        (output / ".arcgen" / "contract-final.json").write_text(json.dumps(final_roles, indent=2), encoding="utf-8")
        report.stage("roles_final", counts=final_roles.get("counts", {}), checker_error=final_roles.get("checker_error"))


def _browser(spec, tree, descriptions, output, installed, built) -> dict:
    if not installed.get('ok') or built.get('build_exit') != 0:
        return {'skipped': True, 'install': installed, 'reason': 'harness unavailable or build failed'}
    history, repairs, rebuild = [], [], None
    result = {}
    for attempt in range(2):
        if remaining() < 60:
            return {'skipped': True, 'reason': 'deadline', 'history': history, 'repairs': repairs}
        result = browser_check.check(output, spec, tree, f'browser-{attempt}', min(300, remaining() - 20))
        history.append(result.get('counts', {}))
        if not result.get('problems') or attempt == 1 or remaining() < 300:
            break
        repairs.append(_repair_round(spec, tree, descriptions, output, result['problems'], 'browser-fix'))
        compile_result = _compile(spec, tree, descriptions, output)
        code, text = checks.build(output)
        rebuild = {'compile': compile_result, 'build_exit': code, 'log': text[-2000:] if code else ''}
        if code:
            break
    return {'install': installed, 'history': history, 'repairs': repairs, 'rebuild': rebuild,
        'remaining': result.get('problems', {}), 'checker_error': result.get('checker_error'),
        'auth': result.get('auth'), 'routes': result.get('routes', [])}
