"""Keep worksheet gesture outcomes bounded. The compiler receives no browser data or test bodies."""

from final_controls import fields, flags, require


HISTORY = {
    'undo_toolbar': 'Toolbar Undo after an edit should clear the edited cell.',
    'undo_key': 'Focused grid, Control+z after an edit should clear the edited cell.',
    'redo_toolbar': 'Toolbar Redo after a toolbar undo should restore the edit.',
    'redo_key': 'Focused grid, Control+y after a toolbar undo should restore the edit.',
    'branch_key': 'After undo and a new edit, Redo should stay disabled and Control+y should preserve the new edit.',
}
PASTE = {
    'external': 'External rectangle with a blank overwriting old content. Preserve the adjacent cell.',
    'move': 'Cut and paste within one sheet without replacing the clipboard. Move one value and clear its source.',
    'replaced': 'Cut, then replace clipboard with an external rectangle. Preserve the cut source and paste new data.',
}
BATCH = {
    'below': 'Below minimum in second cell. Show the range error and reject both writes.',
    'above': 'Above maximum in second cell. Show the range error and reject both writes.',
    'lower': 'Second cell at inclusive minimum. Save both values.',
    'upper': 'Second cell at inclusive maximum. Save both values.',
    'history': 'Valid two-cell paste. Undo both changes together, then redo both.',
}
TRANSFERS = {kind + '_' + method: trigger + '. ' + detail for kind, detail in PASTE.items()
             for method, trigger in [('menu', 'Context menu'), ('native', 'Native keyboard paste')]}
CASES = {**HISTORY, **TRANSFERS, **{'batch_' + key: desc for key, desc in BATCH.items()}}
BROWSER = '156.0.8078.4'


def stages(name):
    yield from ('setup', 'refresh')
    if name in HISTORY:
        yield 'command'
        if name == 'branch_key':
            yield 'branch'
    else:
        yield 'paste'
        if name.startswith(('move_', 'replaced_')):
            yield 'cut'
        if name in ('batch_below', 'batch_above'):
            yield 'feedback'
        if name == 'batch_history':
            yield from ('batch', 'undo', 'redo')


def failure(name, row):
    require(type(row) is dict)
    refresh = row.get('blocked') == 'refresh'
    if 'blocked' in row and not refresh:
        fields(row, 'blocked')
        require(row['blocked'] in stages(name))
        return 'Blocked at ' + row['blocked'] + '. Later steps unverified.'
    rejection = name in ('batch_below', 'batch_above')
    fields(row, ('live blocked' if refresh else 'live reloaded') + (' feedback' if rejection else ''))
    problems = []
    if rejection:
        require(type(row['feedback']) is bool)
        if not row['feedback']:
            problems.append('Range error not observed')
    for phase in (('live',) if refresh else ('live', 'reloaded')):
        snapshot = row[phase]
        flags(snapshot, 'source target guard' if name in TRANSFERS else 'target guard')
        failed = [k for k in ('source', 'target', 'guard') if snapshot.get(k) is False]
        if failed:
            problems.append(phase + ' mismatch in ' + ', '.join(failed))
    if refresh:
        problems.append('Blocked at refresh. Persisted data unverified.')
    return '. '.join(problems)


def summary(raw):
    fields(raw, 'browser rows')
    require(raw['browser'] == BROWSER)
    fields(raw['rows'], ' '.join(CASES))
    tests, errors = {}, {}
    for name, description in CASES.items():
        problem = failure(name, raw['rows'][name])
        tests[name] = dict(passed=not problem)
        if problem:
            tests[name]['error'] = name
            errors[name] = description + ' ' + problem
    return dict(exit=int(bool(errors)), total=len(tests), passed=len(tests) - len(errors),
                tests=tests, errors=errors)
