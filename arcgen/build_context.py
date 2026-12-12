"""Whole-app work order: source evidence once, with a compact file/ownership index."""

import re

from arcgen import contract, entry, requirements, scenario_checks, seeds, shortcuts, source_copy, vision
from arcgen.spec import build_order, module_files, widgets_for


_ROLE_NAME = r'[A-Z][\w-]*(?: [A-Z][\w-]*){0,2}'
_ROLE_SEPARATOR = r'(?:,\s*(?:or\s+)?|\s+or\s+)'
_EXCLUSIVE_ROLES = re.compile(
    r'(?:^|(?<=[.!?;])\s+)(?i:only (?:an? )?(?:(?:authenticated|signed-in) )?'
    r'(?:users?|members?|accounts?|operators?) with )'
    + rf'(?P<names>{_ROLE_NAME}(?:,\s*{_ROLE_NAME})*,?\s+or\s+{_ROLE_NAME})'
    + r'(?i:(?: (?P<kind>roles?|permissions?))? (?:may|can) (?!not\b|never\b|be\b))')


def access_context(tree):
    """Two overlapping, non-nested exclusive lists cannot both be minimums on one role ladder."""
    lists = {}
    for node in tree.nodes.values():
        text = ' '.join(requirements.ui_passage(node.text).split())
        for match in _EXCLUSIVE_ROLES.finditer(text):
            roles = frozenset(re.split(_ROLE_SEPARATOR, match['names']))
            # Compare requirements in the same feature; one list must explicitly name roles or permissions.
            lineage = tree.lineage(node.id)
            family = lineage[1] if len(lineage) > 1 else tree.root
            seen = lists.setdefault(family, {})
            for prior, (rid, typed) in seen.items():
                if (typed or match['kind']) and roles & prior and roles - prior and prior - roles:
                    return (f'\nCompare the access rules in {rid} ({", ".join(sorted(prior))}) and '
                            f'{node.id} ({", ".join(sorted(roles))}). If these are exclusive lists on the '
                            'same role hierarchy, a single minimum rank cannot represent both. Check the '
                            'operation, resource and conditions in each clause.')
            if roles not in seen or match['kind']:
                seen[roles] = (node.id, bool(match['kind']))
    return ''


def merge_contracts(tree):
    """Require change integration and revision/conflict semantics in one source paragraph."""
    for node in tree.nodes.values():
        for passage in re.split(r'\n\s*\n', requirements.ui_passage(node.text)):
            if not re.search(r'\bconflicts?\b', passage, re.I):
                continue
            for clause in re.split(r'[.!?;]', passage):
                if (re.search(r'\bmerg(?:e|es|ed|ing)\b.{0,150}\bchanges?\b.{0,100}\b(?:into|between|from)\b',
                              clause, re.I | re.S)
                        and re.search(r'\b(?:revisions?|versions?|snapshots?|commits?|branches|branch)\b', clause, re.I)
                        and not re.search(r"\b(?:do not|never|cannot|does not|must not|example)\b|n't\b", clause, re.I)):
                    yield node
                    break
            else:
                continue
            break


def merge_scenarios(tree):
    return {scenario['id'] for node in merge_contracts(tree) for scenario in node.scenarios
            if any(key == 'then' and re.search(r'\bmerg(?:e|ed|ing)\b', str(value), re.I)
                   for step in scenario.get('steps') or [] for key, value in requirements.step_items(step))}


_RECHECK_ELIGIBILITY = re.compile(
    r'\b(?:re-?(?:calculat|comput|evaluat)(?:e[ds]?|ing)|re-?check(?:s|ed|ing)?) '
    r'(?:[\w-]+ ){0,3}eligibility\b', re.I)


def _history_context(tree):
    """One affirmative source sentence must both retain history and change its validity."""
    history = ''
    for node in tree.nodes.values():
        text = requirements.ui_passage(node.text)
        for clause in re.split(r'[.!;]|\n\s*\n', text):
            if len(clause) > 600 or re.search(
                    r"""\b(?:not|never|without|cannot|example|might|unless|optional)\b|n't\b|[?"“”`{}]""", clause, re.I):
                continue
            if (re.search(r'\b(?:new|next|later) (?:commit|version|revision|snapshot)\b', clause, re.I)
                    and re.search(r'\b(?:stale|outdated|obsolete|superseded|invalidated)\b', clause, re.I)
                    and re.search(r'\b(?:preserv(?:e[ds]?|ing)|(?:retain|keep)(?:s|ing)?|retained|kept)\b', clause, re.I)
                    and re.search(r'\b(?:original|timeline|history)\b', clause, re.I)):
                note = (f'\nCheck retained history in {node.id}. Follow one item across a revision. '
                        'Where positions matter, exercise the action on both the first and a later item. '
                        'Verify each original version and location. '
                        'Check required historical labels and current eligibility separately. '
                        'Reload when persistence is specified.')
                # Prefer the more specific contract even if a simpler history rule came first.
                if _RECHECK_ELIGIBILITY.search(' '.join(clause.split())):
                    return (note + ' Where eligibility gates a write, recheck the current revision on the '
                            'server atomically with that write. Test unchanged input and a revision arriving '
                            'before final confirmation. Try the latter without an intervening manual refresh '
                            'or detail read. Verify the stored outcome in both cases.')
                history = history or note
    return history


def revision_context(tree, *, snapshot_helper=True):
    history = _history_context(tree)
    owners = [node.id for node in merge_contracts(tree)]
    if not owners:
        return history
    totals = ''
    for node in tree.nodes.values():
        for clause in re.split(r'[.!?;]|\n\s*\n', requirements.ui_passage(node.text)):
            if (re.search(r'\b(?:diff|lines?|files?|commit)\b', clause, re.I)
                    and re.search(r'\badditions?\s*(?:/|and)\s*deletions?\b', clause, re.I)
                    and not re.search(r"\b(?:never|not|without|example)\b|n't\b", clause, re.I)):
                totals = (' For line totals, compare the requested snapshots. Count blank lines and '
                          'check the summary against the actual diff, including a final newline.')
                break
        if totals:
            break
    helper = (' For independent atomic values, backend src/lib/snapshot.ts provides '
              'mergeSnapshots(base, destination, incoming, equal=Object.is) on three complete Maps. '
              'It returns {ok:true, merged:Map} or {ok:false, conflicts:keys[]}. '
              'Missing means deleted. For reconstructed objects supply value equality since Object.is '
              'compares references. Handle finer merges and cross-key constraints separately.'
              if snapshot_helper else '')
    return (f'\nReview revision semantics in {", ".join(owners[:4])}. Where a merge must integrate changes, '
            'retain the common starting snapshot. For branching histories, trace each version through its parents. '
            'Compare each side to the common base, including additions and deletions. '
            'Keep destination-only edits and handle incompatible changes per the source. '
            'For incoming-only comparisons, test a destination-only edit. A known empty incoming set '
            'differs from missing history. Check the write outcome as well as the preview. Recheck eligibility '
            'against current versions before committing content and metadata atomically. Read the resulting '
            'destination independently. A success label or a new revision ID alone cannot verify its content.'
            + totals + helper + history)


def _local_moves(tree):
    """Quote a restriction's owner only for an explicit same-scope transfer."""
    for node in tree.nodes.values():
        text = requirements.ui_passage(node.text)
        for sentence in re.split(r'[.!?\n]', text):
            if re.search(r"\b(?:example|not|never|unless|unsupported|disabled|cannot|if)\b|n't\b",
                         sentence, re.I):
                continue
            if (re.search(r'\bcut\b', sentence, re.I) and re.search(r'\bpaste\b', sentence, re.I)
                    and re.search(r'\bonly (?:operations )?within the same [\w-]+\b', sentence, re.I)):
                return (f' Check local moves ({node.id}) across a change of active scope, including while a '
                        'save is pending. Keep clipboard text unchanged. Equal text does not authorize a move. '
                        'Verify copy reads the current selection and neither path clears an unrelated source.')
    return ''


def clipboard_context(tree, *, repair=False):
    for node in tree.nodes.values():
        text = requirements.ui_passage(node.text)
        if not re.search(r'\b(?:external|system|OS) clipboard\b', text, re.I):
            continue
        clauses = [clause for clause in re.split(r'[.;!?\n]', text)
                   if not re.search(r"\b(?:not|never|unsupported|disabled|without|cannot|forbidden|example)\b|n't\b",
                                    clause, re.I)]
        if (any(re.search(r'\b(?:external|system|OS) clipboard\b', c, re.I) for c in clauses)
                and any(re.search(r'\bpast(?:e|es|ing)\b', c, re.I) for c in clauses)):
            if repair:
                return (f'\nWhere external paste is required ({node.id}), check supported paths. If internal '
                    'copy or cut is supported, replace the clipboard afterwards. In browse, use clipboard-text '
                    'with a JSON string before a menu action or press. Test each supported path separately. '
                    'Verify the new external payload '
                    'is applied once to the active target. Check source and destination after any required '
                    'persistence step. A stale cut must never clear unrelated data.' + _local_moves(tree))
            return ('\nOn surfaces accepting OS clipboard data, consume keyboard paste once through the native '
                'paste handler. ClipboardEvent.clipboardData and its formats determine the current payload; '
                'cached internal data or equal plain text alone cannot establish ownership after external '
                'replacement. Do not also commit from Ctrl/Meta+V keydown. Only an independently owned '
                'internal-only shortcut may commit early and synchronously preventDefault on its handled branch. '
                'Keep ordinary inputs, contenteditable, composition and already-handled events with their editor. '
                'Menu paste reads current clipboard data, including required structured formats, before using '
                'the same business operation; a failed read must not reuse stale data.' + _local_moves(tree))
    return ''


def render(spec, tree, descriptions):
    """One engineer sees the entire source; module boundaries need no repeated ancestor text."""
    orders, mounts = [], []
    for module in build_order(spec):
        orders.append(f"Module {module['id']}: requirements {', '.join(module.get('requirements') or []) or '(none)'}")
        orders.extend(f'- {path}' for path in sorted(module_files(module, spec),
            key=lambda path: not path.endswith('/Layout.tsx')))
        orders.append(f"Helpers: frontend/src/components/{module['id']}/")
        for widget in widgets_for(spec, module):
            mounts.append(f"- {widget['host']}: mount {widget['component']} from "
                f"frontend/src/components/{module['id']}/{widget['component']}.tsx on "
                f"{widget['page']} ({widget['route']}): {widget.get('purpose', '')}")

    return ('Build every module in the global spec. Requirements below are shared source evidence, not '
        'separate copies to implement per module. A module assigned a parent requirement also implements '
        'its descendants. Page-specific ui bindings and layout_ui in the spec determine control ownership; '
        'foreign requirement text does not transfer forms or business UI to Layout. The spec also fixes '
        'endpoints and url_state writers/readers.\n\n'
        'Source requirements (complete, including every scenario):\n' + requirements.prompt(tree)
        + '\nExact role/name index (IDs used by the spec page ui bindings):\n'
        + contract.checklist(tree, {}, list(contract.index(tree).values()))
        + '\n\nSource-wide conventions:\n' + contract.shared_context(tree)
        + entry.instructions(tree) + access_context(tree) + clipboard_context(tree) + revision_context(tree)
        + shortcuts.context(tree)
        + scenario_checks.instructions(scenario_checks.from_tree(tree))
        + '\n\nReference screenshots (one description per image; requirement references identify its scope):\n'
        + (vision.summary(descriptions, tree.image_references()) or '(none)')
        + '\n\nModule file ownership (write every listed file, in this order):\n' + '\n'.join(orders)
        + '\n\nWidget mounts (default exports, no props; render once in the owning page region):\n'
        + ('\n'.join(mounts) or '(none)'))


def render_free(tree, descriptions):
    """Without a spec: the source, its role/name index and the screenshot facts, nothing about modules."""
    seed_refs = {}
    source = requirements.prompt(tree, seed_refs=seed_refs)
    inputs = requirements.scenario_file_inputs(s for n in tree.nodes.values() for s in n.scenarios)
    has_upload = inputs or any(re.search(r'\b(?:uploads?|imports?)\b', n.text, re.I)
                               and re.search(r'\bfiles?\b', n.text, re.I) for n in tree.nodes.values())
    upload = ('\nTo verify a UTF-8 file through the UI, use browse: '
              'upload <field label> = {"scenario":"<source scenario ID>","name":"<filename>","type":"<MIME type>"}. '
              'For a source that describes the contents without supplying exact bytes, replace "scenario" with '
              '"text" containing a representative input. Include existing values in the file before importing.' if has_upload else '')
    return ('Build the application this source describes. Requirements are complete, including every scenario.\n'
        + source
        + '\nRequired UI by source ID, role and exact name:\n'
        + contract.checklist(tree, {}, list(contract.index(tree).values()), compact=True)
        + '\n\nSource-wide conventions:\n' + contract.shared_context(tree)
        + '\n' + source_copy.instructions(source_copy.catalog(tree))
        + entry.instructions(tree) + access_context(tree) + clipboard_context(tree) + revision_context(tree)
        + shortcuts.context(tree)
        + upload + scenario_checks.instructions(scenario_checks.from_tree(tree))
        + ''.join('\n\n' + part for part in [seeds.render(tree, seed_refs=seed_refs)] if part)
        + '\n\nReference screenshots (one description per image; requirement references identify its scope):\n'
        + (vision.summary(descriptions, tree.image_references()) or '(none)'))
