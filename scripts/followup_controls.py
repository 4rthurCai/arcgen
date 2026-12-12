"""Validate observations in the parent. Only fixed diagnostics and finite facts leave it."""

from final_controls import fields, flags, http, require


def summary(raw):
    fields(raw, 'access issues review standard selected saved rejected')
    tests, errors = {}, {}

    def check(name, ok, detail):
        tests[name] = dict(passed=ok)
        if not ok:
            tests[name]['error'] = name
            errors[name] = detail

    access = raw['access']
    fields(access, 'owner guest')
    require(http(access['owner']) and http(access['guest']))
    check('visibility', access['owner'] == 200 and access['guest'] in (401, 403, 404),
          f"Private sibling read HTTP owner={access['owner']}, guest={access['guest']}.")
    review = raw['review']
    flags(review, 'parent direct reload')
    require(review['parent'] or not (review['direct'] or review['reload']))
    check('parent', all(review.values()),
          f"Guest opening a public change through its repository and list saw the title={review['parent']}, "
          f"same address in a second tab={review['direct']}, reload={review['reload']}.")
    issues = raw['issues']
    fields(issues, 'home title number')
    require(issues['home'] is None or type(issues['home']) is bool)
    require(type(issues['title']) is bool and type(issues['number']) is bool)
    # The original app has an optional shortcut. It is not a required global list.
    note = (" A separate existing home link failed to open its issue. Check the link's owner and destination."
            if issues['home'] is False else "")
    check('title', issues['title'], "The repository issue title did not open its matching detail." + note)
    check('number', issues['number'],
          f"From the same repository issue list the title opened the matching detail={issues['title']}. "
          "Activating the displayed issue number did not reach that detail." + note)

    for name, scope in [('standard', 'default'), ('selected', 'nondefault')]:
        row = raw[name]
        flags(row, 'initial query result switched opened crossed')
        require(not row['opened'] or row['result'])
        require(not row['switched'] or not row['result'])
        check(name, row['initial'] and row['result'] and row['opened'] and not row['crossed'],
              f"Same term, different files in two branches. Starting on {scope} branch, "
              f"correct initial file and content={row['initial']}. Reselecting Code and reloading "
              f"kept query={row['query']}, matching file and content={row['result']}, "
              f"replaced with sibling={row['switched']}, unrelated repository match={row['crossed']}, "
              f"opened expected file and retained it on reload={row['opened']}. Verify the intended search scope.")

    for name, action in [('saved', 'successful update'), ('rejected', 'omitted current password')]:
        row = raw[name]
        flags(row, 'feedback active offered submitted')
        via = 'published entry' if row['offered'] else 'previous form address only'
        check(name, row['feedback'] and row['offered'] and row['submitted'] and (name == 'saved' or row['active']),
              f"Password settings ({action}) gave expected feedback={row['feedback']}. "
              f"Returned to the original account-access page without logout. Account menu present={row['active']}, "
              f"Sign in entry available including that menu={row['offered']}. "
              f"Expected credential accepted via {via}={row['submitted']}. Preserve the specified action order.")
    return dict(exit=int(bool(errors)), passed=len(tests) - len(errors), total=len(tests), tests=tests, errors=errors)
