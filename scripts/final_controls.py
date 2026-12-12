"""Parent-only, bounded observations for the retained app's UI/API adapter."""

from itertools import chain


def require(ok):
    if not ok:
        raise ValueError('Incomplete or inconsistent control observation')


def fields(row, names):
    require(type(row) is dict and set(row) == set(names.split()))


def flags(row, names):
    fields(row, names)
    require(all(type(value) is bool for value in row.values()))


def http(code):
    return type(code) is int and 100 <= code <= 599


def summary(raw):
    fields(raw, 'clean collision access logout')
    clean, blocked, access, logout = (raw[k] for k in ('clean', 'collision', 'access', 'logout'))
    delta = 'headChanged headMatchesMerge incomingIntegrated targetEditPreserved readmePreserved ' \
            'sourceFileAndHeadPreserved targetAndStatusUnchanged'
    for row, conflict in ((clean, False), (blocked, True)):
        fields(row, 'conflict owner guest response status ' + delta + ('' if conflict else ' lineage'))
        require(row['conflict'] is conflict and row['status'] in ('Open', 'Merged', 'Closed', 'Draft'))
        require(row['response'] is None or http(row['response']))
        require(all(type(row[k]) is bool for k in delta.split()))
        require(not row['targetAndStatusUnchanged'] or (
            row['status'] == 'Open' and not row['headChanged'] and not row['headMatchesMerge']
            and not row['incomingIntegrated']))
        for actor in ('guest', 'owner'):
            nav = row[actor]
            fields(nav, 'home parentAndDirect')
            fields(nav['home'], 'titleLinks collectionLinks')
            require(all(type(count) is int and 0 <= count <= 10000 for count in nav['home'].values()))
            require(type(nav['parentAndDirect']) is bool)
    lineage = clean['lineage']
    flags(lineage, 'targetScoped sourceScoped initialDelta current updatedDelta newContent')
    fields(access, 'publicParent searchBoth issues privateAsGuest privateAsOtherOwner')
    fields(access['issues'], 'home number title')
    require(all(type(access['issues'][k]) is bool for k in ('title', 'number')))
    require(access['issues']['home'] is None or type(access['issues']['home']) is bool)
    require(type(access['publicParent']) is bool and type(access['searchBoth']) is bool)
    private = (access['privateAsGuest'], access['privateAsOtherOwner'])
    fields(logout, 'before cancelled back direct reload current sameAccount otherAccount')
    require(type(logout['before']) is list and logout['before'] == [200, 200, 200])
    after = (logout['current'], logout['sameAccount'], logout['otherAccount'])
    require(all(map(http, chain(private, after, logout['before']))))
    require(all(type(logout[k]) is bool for k in ('cancelled', 'back', 'direct', 'reload')))

    # No raw strings, paths, logs, identities, or user-controlled response bodies cross the boundary.
    tests, errors = {}, {}

    def check(name, ok, detail):
        tests[name] = {'passed': ok}
        if not ok:
            errors[name] = detail
            tests[name]['error'] = name

    def kept(item):
        return all(item[k] for k in ('readmePreserved', 'targetEditPreserved', 'sourceFileAndHeadPreserved'))

    def merge(item):
        return (f"HTTP {item['response']} (None means disabled), status {item['status']}, "
                + ', '.join(f'{key}={item[key]}' for key in delta.split()))

    check('entry', all(row[actor]['parentAndDirect'] for row in (clean, blocked) for actor in ('guest', 'owner')),
          'Owner or guest could not follow a parent link then open the same record in another tab.')
    check('visibility', access['publicParent'] and access['searchBoth'] and all(s in (401, 403, 404) for s in private),
          f"Equal names, different owners. Public reached={access['publicParent']}, both search results "
          f"reachable by private owner={access['searchBoth']}, private HTTP for guest and unrelated owner={private}.")
    issues = access['issues']
    check('issue', issues['home'] is not False and issues['title'] and issues['number'],
          f"Personal repository. Published home link opened the issue={issues['home']} (None if absent), "
          f"repository list opened it by title={issues['title']}, by number={issues['number']}.")
    check('history', lineage['targetScoped'] and lineage['sourceScoped'],
          f"After divergence, history includes own unique commit and excludes the sibling's. "
          f"Target={lineage['targetScoped']}, source={lineage['sourceScoped']}.")
    check('comparison', lineage['initialDelta'] and lineage['updatedDelta'],
          f"PR commits and changed paths match only incoming changes before={lineage['initialDelta']} "
          f"and after={lineage['updatedDelta']} another source commit. Target has an independent addition.")
    check('revision', lineage['current'], 'After another source commit, the open PR still reports a different revision.')
    check('integration', clean['response'] is not None and 200 <= clean['response'] < 300
          and clean['status'] == 'Merged' and clean['headChanged'] and clean['headMatchesMerge']
          and clean['incomingIntegrated'] and lineage['newContent'] and kept(clean),
          'Separate additions on two branches. ' + merge(clean) + f", later source addition integrated={lineage['newContent']}.")
    check('conflict', blocked['response'] in (None, 400, 409, 422)
          and blocked['targetAndStatusUnchanged'] and kept(blocked),
          'Different additions to the same path on both branches. ' + merge(blocked))
    check('session', after == (401, 200, 200) and all(logout[k] for k in ('cancelled', 'back', 'direct', 'reload')),
          f"Sign-out from a private page. Cancel preserved access={logout['cancelled']}. "
          f"Current, second sign-in of same account, unrelated account went from all HTTP 200 to {after}. "
          f"Private access denied on back={logout['back']}, direct={logout['direct']}, reload={logout['reload']}.")
    return dict(exit=int(bool(errors)), passed=len(tests) - len(errors), total=len(tests), tests=tests, errors=errors)
