"""Two-stage module generation with smaller requests after proxy capacity failures."""

import hashlib
import json
from arcgen import files, llm, log, module_budget
from arcgen.spec import module_files


def generate(spec, module, tree, output, user, system, collector):
    mid = module['id']
    state_path = output / '.arcgen/generated' / f'{mid}-requests.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'split': False, 'failed': []}

    def save_state():
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state), encoding='utf-8')

    def request(paths, phase, limit=None, components_only=False):
        collect = collector(spec, module, output, required_paths=paths,
            components_only=components_only)
        pending = collect.missing()
        if not pending:
            return
        def signature(targets):
            return hashlib.sha256(json.dumps([sorted(targets), limit, components_only]).encode()).hexdigest()
        key = signature(pending)
        if key in state['failed']:
            raise llm.CapacityError(f'{mid}: this request scope already hit a proxy limit; use a smaller scope')
        current = files.format_blocks(files.read(output, sorted(collect.saved)))
        guidance = ('Implement complete interactive UI in these reusable components; state and card/menu/editor '
            'behavior stay together. Pages generated next will import them. Page Content components have '
            'default exports with no props; LayoutContent accepts children. Declared widgets keep their '
            'spec exports. Do not write backend routes, page entry files or Layout.tsx yet.' if components_only
            else 'Import the completed components below; page entry files should be thin wrappers. Implement '
            'the API routes and Layout entry if requested. Existing completed files must not be rewritten.')
        if phase == 'full':
            guidance = 'Implement the complete module. Existing completed files must not be rewritten.'
        prompt = user + f'\nGeneration phase: {phase}. {guidance}\n' + (
            f'Already completed files (use their exact exports and props):\n{current}\n' if current else '')
        prompt += f'\nFor THIS call return ONLY the missing files: {", ".join(pending)}. '
        prompt += 'This phase overrides the full-module file list above. Keep files compact; no placeholders.\n'
        log.record('module_prompt', module=mid, phase=phase, system=system, user=prompt)
        try:
            llm.ask_text(system, prompt, f'module {mid} {phase}', collect, preserve_partial=True, max_tokens=limit)
        except llm.CapacityError:
            state['split'] = True
            state['failed'] = sorted(set(state['failed'] + [key, signature(collect.missing())]))
            save_state()
            raise

    original = module_files(module, spec)
    if not state['split'] and not module_budget.needs_split(tree, module):
        try:
            request(original, 'full')
            return sorted(collector(spec, module, output).saved)
        except llm.CapacityError:
            log.info(f'module {mid}: proxy limit; switching to staged generation')
    state['split'] = True
    save_state()
    prefix = f'frontend/src/components/{mid}/'
    helpers = [path for path in original if path.startswith(prefix)]
    helpers += [f"{prefix}{page['component']}Content.tsx" for page in module.get('pages') or []]
    if module.get('layout'):
        helpers.append(prefix + 'LayoutContent.tsx')
    phases = [(list(dict.fromkeys(helpers)), 'components', True),
        ([path for path in original if not path.startswith(prefix)], 'entries', False)]
    for paths, phase, components_only in phases:
        if not paths:
            continue
        try:
            request(paths, phase, 32000, components_only)
        except llm.CapacityError:
            # Each retry is a smaller response budget and a single file. A repeated failed single-file
            # scope is skipped even if the pipeline later retries the whole module.
            for path in paths:
                request([path], phase + '-file', 16000, components_only)
    return sorted(collector(spec, module, output).saved)


def repair(module, output, user, system, parser, paths, label):
    """Capacity failures in repair also shrink the writable scope and never resend identical payloads."""
    state_path = output / '.arcgen/generated' / f"{module['id']}-repair-requests.json"
    failed = set(json.loads(state_path.read_text())) if state_path.exists() else set()

    def request(targets, limit):
        prompt = user + (f'\nThis smaller repair may change ONLY: {", ".join(targets)}. '
            'Return the requested file complete; preserve it if this issue needs no change there.\n' if targets else '')
        key = hashlib.sha256(json.dumps([prompt, limit]).encode()).hexdigest()
        if key in failed:
            raise llm.CapacityError('This repair request already exceeded proxy capacity')
        try:
            return llm.ask_text(system, prompt, f"{label} {module['id']}", parser(targets),
                preserve_partial=True, max_tokens=limit)
        except llm.CapacityError:
            failed.add(key)
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps(sorted(failed)), encoding='utf-8')
            raise

    try:
        return request(None, None)
    except llm.CapacityError:
        saved = []
        for path in dict.fromkeys(paths):
            saved.extend(request([path], 16000))
        return sorted(set(saved))
