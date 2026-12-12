"""Validate synthetic observations. Only closed-vocabulary failures reach repair."""

from final_controls import fields, flags, require


def stage(value, allowed):
    require(value is None or (type(value) is str and value in allowed.split()))


def optional(preview, signout):
    # These optional snapshots never grant credit or imply a required home layout.
    if preview is not None:
        fields(preview, 'distinguishable titleLinks')
        visible, count = preview['distinguishable'], preview['titleLinks']
        require(visible is None or type(visible) is bool)
        require(type(count) is int and 0 <= count <= 10000)
    if signout is not None:
        flags(signout, 'pending after inData')


def summary(raw):
    fields(raw, 'direction direct first second access preview signout')
    fields(raw['direct'], 'first second')
    direction = raw['direction']
    fields(direction, 'standard named forward reverse updated')
    a = raw['access']
    fields(a, 'enabled readOnly otherEnabled writable outcome unchanged sibling')
    require(all(a[k] is None or type(a[k]) is bool for k in ('enabled', 'readOnly', 'otherEnabled')))
    require(all(type(a[k]) is bool for k in ('writable', 'unchanged', 'sibling')))
    require(a['outcome'] in ('denied', 'accepted', 'unexpected'))
    optional(raw['preview'], raw['signout'])

    tests, errors = {}, {}

    def check(key, ok, detail):
        tests[key] = dict(passed=ok)
        if not ok:
            tests[key]['error'] = key
            errors[key] = detail

    for side in ('first', 'second'):
        route, write = raw['direct'][side], raw[side]
        stage(route, 'parent discover click identity direct return')
        stage(write, 'parent discover click identity unexpected line offer submit reload sibling saved')
        pair = 'Same public repository name, pull title and number under two owners.'
        check('route-' + side, route is None,
              f'{pair} Guest search, owner list, files, new tab and return. '
              f'First unverified step for {side} owner: {route}.')
        check('publish-' + side, write is None,
              f'{pair} Non-author with Write, {side} owner. Add a single comment on the last line '
              f'of a newly added file longer than a short preview. Verify reload, author, published state, '
              f'path, line, text, revision and unchanged sibling. First failed check: {write}.')

    standard, named = direction['standard'], direction['named']
    stage(standard, 'list open select ready')
    stage(named, 'scope find ready')
    check('list-entry', standard is None,
          'From Pull requests, New pull request. Select Base and Compare then Compare changes. '
          f'Check source file, commit and create action. First unverified step: {standard}.')
    check('named-entry', named is None,
          'Contributor with one prepared comparison. Look for a Compare link or button in repository, '
          'pull list or matching overview row. Verify owner, incoming file, commit and create action. '
          f'The branch selector alone does not demonstrate this entry. Furthest attempted stage: {named}.')
    for key, context in [('forward', 'Both sides diverged from a common revision'),
                         ('reverse', 'Same branches with source and target exchanged'),
                         ('updated', 'Original pair after a further source commit')]:
        row = direction[key]
        fields(row, 'current commits files ui')
        stage(row['ui'], 'list record commits files')
        require(all(type(row[k]) is bool for k in ('current', 'commits', 'files')))
        check(key, row['ui'] is None and row['current'] and row['commits'] and row['files'],
              f"{context}. Pull request detail and tabs. Current source tip matches={row['current']}, "
              f"incoming-only commits match={row['commits']}, incoming-only files match={row['files']}. "
              f"First unverified UI step: {row['ui']}.")
    check('permission-ui', all(a[k] for k in ('enabled', 'readOnly', 'otherEnabled')),
          f"None means navigation failed. Line comment available with Write={a['enabled']}, unavailable after downgrade "
          f"to Read={a['readOnly']}, still available under the other owner={a['otherEnabled']}.")
    check('permission-write', a['writable'] and a['outcome'] == 'denied' and a['unchanged'] and a['sibling'],
          f"Line comment saved with Write={a['writable']}, after downgrade to Read={a['outcome']}, "
          f"original comments unchanged={a['unchanged']}, other owner's comments unchanged={a['sibling']}.")
    return dict(exit=int(bool(errors)), passed=len(tests) - len(errors), total=len(tests), tests=tests, errors=errors)
