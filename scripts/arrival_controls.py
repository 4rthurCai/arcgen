"""Validate local observations and give the repair session only bounded behavioral evidence."""

from final_controls import fields, flags, http, require


def validate(raw):
    """Only fixed observations. Missing prerequisites cannot become successes."""
    fields(raw, 'selection revision first later unchanged advanced')
    flags(raw['selection'], 'oldHidden actionBlocked fresh sameBlocked rejected clean created '
                            'selected preview saved unrelated')
    flags(raw['revision'], 'read isolated otherClear authorOffered readerOffered reviewerOffered requested removed '
                           'before after retained stale blocked')
    for key in ('first', 'later'):
        item = raw[key]
        fields(item, 'offered published retained outdated position originalVersion')
        require(type(item['offered']) is bool)
        require(not item['outdated'] or item['retained'])
        for field, value in item.items():
            if field == 'offered':
                continue
            if not item['offered']:
                require(value is None)
            elif field == 'originalVersion':
                require(value is None or type(value) is bool)
            else:
                require(type(value) is bool)
    for key in ('unchanged', 'advanced'):
        row = raw[key]
        require(type(row) is dict and http(row.get('status')))
        flags({k: v for k, v in row.items() if k != 'status'},
              'initiallyBlocked approved approvalDenied feedback open merged visible targetUnchanged mergeRecorded '
              'firstIntegrated laterIntegrated sourcePreserved')
        require(not (row['open'] and row['merged']))
        require(not row['feedback'] or row['approvalDenied'])
        require(not row['approvalDenied'] or row['status'] in (400, 409, 422))
        require(not row['targetUnchanged'] or not (row['firstIntegrated'] or row['laterIntegrated']
                                                   or row['mergeRecorded']))
    return raw


def summary(raw):
    validate(raw)
    tests, errors = {}, {}

    def check(name, ok, detail):
        tests[name] = dict(passed=ok)
        if not ok:
            tests[name]['error'] = name
            errors[name] = detail

    selection, revision = raw['selection'], raw['revision']
    # A marked prior preview can be legitimate while reloading. Observe it separately.
    check('preview', selection['actionBlocked'] and selection['fresh'],
          f"After changing the source, while the new comparison was pending, "
          f"old file hidden={selection['oldHidden']}, creation unavailable={selection['actionBlocked']}. "
          f"After the new file appeared, old file absent={selection['fresh']}.")
    check('creation', all(selection[k] for k in ('sameBlocked', 'rejected', 'clean', 'created')),
          f"Identical inputs blocked={selection['sameBlocked']}. Blank title showed validation on form="
          f"{selection['rejected']}, list empty={selection['clean']}. After correction, exactly one "
          f"record with expected author and branches on reload={selection['created']}.")
    check('selection', all(selection[k] for k in ('selected', 'preview', 'saved', 'unrelated')),
          f"After changing the default, explicitly chose the former default as destination. "
          f"Choice retained={selection['selected']}, both expected files in preview={selection['preview']}, "
          f"correct pair after saving and reloading={selection['saved']}, older record intact={selection['unrelated']}.")
    check('scope', revision['read'] and revision['isolated'] and revision['otherClear'],
          f"Same repository name, title and number under two owners. Entered via search and parent list. "
          f"Reviewer saw the right files={revision['read']}. Other record free of requests during assignment="
          f"{revision['otherClear']}, still independent after removal and later changes={revision['isolated']}.")
    check('options', revision['reviewerOffered'] and not revision['authorOffered'] and not revision['readerOffered'],
          f"With a common search prefix, selectable reviewers included a writer={revision['reviewerOffered']}, "
          f"the author={revision['authorOffered']}, unrelated reader={revision['readerOffered']}. "
          "Check eligibility to review separately from permission to request.")
    check('request', revision['requested'] and revision['removed'] and revision['retained'],
          f"Request survived reload={revision['requested']}, removed on reload={revision['removed']}, "
          f"prior submitted decision preserved={revision['retained']}.")
    check('decision', all(revision[k] for k in ('before', 'after', 'stale', 'blocked')),
          f"Approval required. Initially disabled={revision['before']}, enabled after approval={revision['after']}. "
          f"After another change and reload, prior decision shown as stale on updated version={revision['stale']}, "
          f"disabled and ineligible={revision['blocked']}.")
    for key, position in [('first', 'first line of the first file'), ('later', 'second line of another file')]:
        note = raw[key]
        if not note['offered']:
            check(key, False, f"A writer had no active comment action on the {position}. Later steps unobserved.")
            continue
        version = 'unverified' if note['originalVersion'] is None else str(note['originalVersion'])
        check(key, all(note.values()),
              f"Comment on the {position}. Saved at the selected line after reload={note['published']}. "
              f"After another revision, still visible in file={note['retained']}, marked outdated={note['outdated']}, "
              f"stored path and line correct={note['position']}, original version={version}.")
    for key in ('unchanged', 'advanced'):
        row = raw[key]
        common = row['initiallyBlocked'] and row['approved'] and row['visible'] and row['sourcePreserved']
        if key == 'unchanged':
            setup = 'Source unchanged.'
            ok = (200 <= row['status'] < 300 and row['merged'] and row['mergeRecorded']
                  and row['firstIntegrated'] and not row['laterIntegrated'])
        else:
            setup = 'Another writer advanced the source while confirmation stayed open. No detail refresh.'
            ok = row['approvalDenied'] and row['feedback'] and row['open'] and row['targetUnchanged']
        check(key, common and ok,
              f"Approval required. {setup} Initially disabled={row['initiallyBlocked']}, "
              f"enabled after approval={row['approved']}. Confirmation HTTP {row['status']}, "
              f"approval rejection={row['approvalDenied']}, reason displayed={row['feedback']}, "
              f"reloaded status visible={row['visible']}, open={row['open']}, merged={row['merged']}. "
              f"Target intact={row['targetUnchanged']}, new head matches recorded merge and both parents="
              f"{row['mergeRecorded']}, reviewed file integrated={row['firstIntegrated']}, "
              f"later file integrated={row['laterIntegrated']}, source preserved={row['sourcePreserved']}.")
    return dict(exit=int(bool(errors)), passed=len(tests) - len(errors), total=len(tests), tests=tests, errors=errors)
