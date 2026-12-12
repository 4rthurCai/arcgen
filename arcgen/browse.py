"""The browse tool: the session walks a flow in Chromium on a fresh database, locating elements as graders do.

cirno's coding agent checks flows it is unsure of with short Playwright specs; ours writes no test code. It sends
steps in a small line syntax, and compiler-owned browse.cjs runs them with exact role names in strict mode.
"""

import json
from pathlib import Path
import re
import shutil

from arcgen import checks, clock, contract, entry_paths, requirements, shortcuts

# Keep setup and its dependent checks together; the entire browser still has a 180s timeout.
MAX_STEPS = 60
SNAPSHOT_CHARS = 6000
TIMEOUT = 180
# Playwright getByRole roles, including those used as locator scopes.
ROLES = set("""
alert alertdialog application article banner blockquote button caption cell checkbox code
columnheader combobox complementary contentinfo definition deletion dialog directory document
emphasis feed figure form generic grid gridcell group heading img insertion link list listbox
listitem log main marquee math meter menu menubar menuitem menuitemcheckbox menuitemradio
navigation none note option paragraph presentation progressbar radio radiogroup region row rowgroup
rowheader scrollbar search searchbox separator slider spinbutton status strong subscript
superscript switch tab table tablist tabpanel term textbox time timer toolbar tooltip tree treegrid
treeitem
""".split())
LOCATORS = ROLES | {'placeholder', 'label', 'text'}
SYNTAX = ("one step per line: goto /path | click/dblclick/right-click <role> <name> | fill [role|placeholder] <name> = [value] "
    "(empty clears) | select <label> = <option> | check/uncheck <role> <name> | press <key> | "
    "drag <role> <name> to <role> <name> | clipboard-text <JSON string> (replace only) | "
    "paste [explicit key] <JSON string> | reload | expect-value <field> = <value> | "
    "expect-aria-selected <role> <name> = true|false | expect-text <role> <name> = <whole visible text, normalized spaces> | "
    "expect-selected-label combobox <name> = <displayed option label> | "
    "observe-href <role> <name> = /path?query#fragment compares a visible anchor now without clicking | "
    "hold-get /exact/path?query | wait-get | release-get [HTTP error status] pauses before sending reads | "
    "hold-response /exact/path?query | wait-response | release-response delays one real non-3xx GET reply | "
    "hold-write METHOD [exact /path?query] | wait-write | release-write to delay delivery of one real save response | "
    "expect-contains <role|text> <case-sensitive fragment> when the source specifies partial text or a partial name | "
    "observe/expect/expect-hidden <role|text|label> <name>. Prefix a locator step with "
    'within <role> [exact name] :: or within-item <role> "exact text of a visible leaf" :: for one unique row')
SCOPE_PREFIX = re.compile(r"""([a-z]+)(?:\s+("[^"]*"|'[^']*'|[^"'\s].*?))?\s+::\s+(.+)""")
_DRAG_TARGET = '(' + '|'.join(sorted(LOCATORS)) + r')\s+("[^"]+"|[^"]+?)'
_DRAG = re.compile(_DRAG_TARGET + r'\s+to\s+' + _DRAG_TARGET)
COMPARISON_DEFAULTS = {'expect-text': 'text', 'expect-value': 'label', 'observe-href': 'link',
    'expect-aria-selected': 'text', 'expect-selected-label': 'text', 'upload': 'label'}


def _name(text: str) -> str:
    text = text.strip()
    return text[1:-1] if len(text) > 1 and text[0] == text[-1] == '"' else text


def _target(text: str, default: str) -> tuple[str, str]:
    """(how to locate, name): a leading role, placeholder, label or text word, else the default."""
    head, _, rest = text.strip().partition(" ")
    if rest and head in LOCATORS:
        return head, _name(rest)
    return default, _name(text)


def _comparison(rest: str, default: str) -> tuple[str, str, str]:
    head, space, tail = rest.partition(' ')
    by, field = (head, tail) if space and head in LOCATORS and not tail.startswith('=') else (default, rest)
    if field.startswith(('"', "'")):
        quote = field[0]
        name, end, assignment = field[1:].partition(quote)
        if end and assignment.startswith(' ='):
            return by, name, _name(assignment[2:])
    else:
        name, equals, value = field.partition(' =')
        if equals and name:
            return by, name, _name(value)
    raise ValueError(f"Cannot read comparison {rest!r}; {SYNTAX}")


def _step_action(line):
    op, _, rest = line.partition(' ')
    op = op.lower()
    scope = None
    if op in ('within', 'within-item'):
        item = op == 'within-item'
        match = SCOPE_PREFIX.fullmatch(rest.strip())
        if not match:
            raise ValueError(f"Cannot read scoped step {line!r}; {SYNTAX}")
        role, name, action = match.groups()
        op, _, rest = action.strip().partition(' ')
        op = op.lower()
        if role not in ROLES or op not in {'click', 'check', 'uncheck', 'expect', 'observe', 'fill', 'select',
                                           'dblclick', 'right-click', 'drag', 'expect-text', 'expect-value', 'observe-href',
                                           'expect-aria-selected', 'expect-contains', 'expect-selected-label', 'expect-hidden', 'upload'}:
            raise ValueError(f"Cannot read scoped step {line!r}; {SYNTAX}")
        scope = {'role': role}
        if item:
            if not name or name[0] not in ('"', "'") or not name[1:-1].strip():
                raise ValueError(f"Expected quoted visible child text in {line!r}; {SYNTAX}")
            scope['childText'] = name[1:-1]
        elif name is not None:
            scope['name'] = name[1:-1] if name.startswith("'") else _name(name)
    return op, rest, scope


def parse(steps: str) -> list[dict]:
    lines = [(number, line.strip()) for number, line in enumerate(str(steps).splitlines(), 1) if line.strip()]
    if not 1 <= len(lines) <= MAX_STEPS:
        raise ValueError(f'Received {len(lines)} steps. Send 1-{MAX_STEPS} for one journey; each call starts fresh.')
    try:
        return _parse([line for _, line in lines])
    except ValueError as error:
        # A rejected batch has not touched the browser. Diagnose every malformed
        # comparison in that batch without guessing its missing expected value.
        invalid = []
        for number, line in lines:
            try:
                op, rest, _ = _step_action(line)
            except ValueError:
                continue
            if op not in COMPARISON_DEFAULTS:
                continue
            try:
                _comparison(rest, COMPARISON_DEFAULTS[op])
            except ValueError:
                invalid.append((number, line))
        if len(invalid) < 2:
            raise
        details = '\n'.join(f'  line {number}: {line[:120]}' for number, line in invalid[:6])
        if len(invalid) > 6:
            details += f'\n  ... {len(invalid) - 6} more malformed comparisons'
        original = str(error).removesuffix('; ' + SYNTAX)[:240]
        raise ValueError(f'{original}\n{len(invalid)} malformed comparisons; no browser steps executed:\n{details}\n'
            "Check the target, close any target quotes, then use ' = <value>'. "
            'Text equality uses expect-text <role|text> <name> = <whole text>. '
            'Use expect <role|text> <name> only when checking visibility.') from None


def _parse(lines):
    parsed = []
    holding = False
    for line in lines:
        op, rest, scope = _step_action(line)
        if op == "fill" and rest.endswith(" ="):
            rest += " "  # A trimmed empty assignment still has the same delimiter as a nonempty one.
        if op == 'reload' and not rest:
            parsed.append({'line': line, 'op': op})
        elif op in {'hold-get', 'hold-response'} and re.fullmatch(r'/(?!/)[^\s\\#]*', rest):
            if holding:
                raise ValueError('Release the previous request before holding another.')
            holding = op.removeprefix('hold-')
            parsed.append({'line': line, 'op': op, 'path': rest, **({'method': 'GET'} if holding == 'response' else {})})
        elif op == 'wait-get' and not rest:
            if holding != 'get':
                raise ValueError('wait-get needs an active hold-get.')
            parsed.append({'line': line, 'op': op})
        elif op == 'release-get' and (not rest or re.fullmatch(r'[45][0-9]{2}', rest)):
            if holding != 'get':
                raise ValueError('release-get needs an active hold-get.')
            holding = False
            parsed.append({'line': line, 'op': op, 'status': int(rest) if rest else None})
        elif op == 'hold-write' and (target := re.fullmatch(r'(POST|PUT|PATCH|DELETE)(?: (/(?!/)[^\s\\#]*))?', rest)):
            if holding:
                raise ValueError('Release the previous request before holding another.')
            holding = 'write'
            parsed.append({'line': line, 'op': op, 'method': target[1], 'path': target[2]})
        elif op in {'wait-write', 'release-write', 'wait-response', 'release-response'} and not rest:
            action, kind = op.split('-')
            if holding != kind:
                raise ValueError(f'{op} needs an active hold-{kind}.')
            if action == 'release':
                holding = False
            parsed.append({'line': line, 'op': op})
        elif op == 'drag':
            pair = _DRAG.fullmatch(rest.strip())
            if not pair:
                raise ValueError(f"Cannot read drag endpoints in {line!r}; {SYNTAX}")
            parsed.append({'line': line, 'op': op, 'by': pair[1], 'name': _name(pair[2]),
                           'destination': {'by': pair[3], 'name': _name(pair[4])}})
        elif op == 'expect-contains':
            by, _, fragment = rest.strip().partition(' ')
            name = _name(fragment)
            if (by not in ROLES and by != 'text') or not name.strip():
                raise ValueError('expect-contains needs a role or text and a nonempty literal fragment.')
            parsed.append({'line': line, 'op': op, 'by': by, 'name': name})
        elif op == 'upload':
            by, name, raw = _comparison(rest, COMPARISON_DEFAULTS[op])
            file = json.loads(raw)
            if (not name or not isinstance(file, dict)
                    or set(file) not in ({'scenario', 'name', 'type'}, {'text', 'name', 'type'})
                    or not all(isinstance(v, str) and (k == 'text' or v.strip()) for k, v in file.items())
                    or any(c in file['name'] for c in ('/', '\\', '\x00')) or file['name'] in {'.', '..'}):
                raise ValueError('Upload requires a named file control, base filename, MIME type and either a scenario ID or text.')
            parsed.append({'line': line, 'op': op, 'by': by, 'name': name, 'file': file})
        elif op in COMPARISON_DEFAULTS:
            # A quoted field name can itself include the delimiter. Keep the whole expected value.
            by, name, value = _comparison(rest, COMPARISON_DEFAULTS[op])
            if op == 'observe-href' and (by not in ROLES or not name.strip() or
                                         not re.fullmatch(r'/(?!/)[^\s\\\x00-\x1f\x7f]*', value)):
                raise ValueError('observe-href needs an anchor role and name and a local /path including any query and fragment.')
            if op == 'expect-selected-label' and (by != 'combobox' or not name):
                raise ValueError('expect-selected-label needs combobox and its exact name, followed by = and the displayed label.')
            if op == 'expect-aria-selected' and (by not in ROLES or not name or value not in {'true', 'false'}):
                raise ValueError('expect-aria-selected needs an exact role and name, followed by = true or = false.')
            parsed.append({'line': line, 'op': op, 'by': by, 'name': name, 'value': value})
        elif op in {"goto", "press"} and rest.strip():
            value = rest.strip()
            # Only convert conventional aliases that Playwright cannot press.
            # Preserve valid Playwright keys, including deliberately uppercase letters.
            if op == 'press' and set(value.split('+')[:-1]) & {'Ctrl', 'Cmd', 'Command'}:
                value = shortcuts.playwright(value) or value
            parsed.append({"line": line, "op": op, "value": value})
        elif op in ('paste', 'clipboard-text'):
            key = None
            rest = rest.lstrip()
            if op == 'paste' and not rest.startswith('"') and ' ' in rest:
                token, _, rest = rest.partition(' ')
                if not (key := shortcuts.paste_key(token)):
                    raise ValueError('Paste accepts an optional Control or Meta key, optional Shift and v before the JSON string.')
            try:
                value = json.loads(rest)
            except ValueError:
                value = None
            if not isinstance(value, str):
                raise ValueError(f'{op.capitalize()} takes one JSON string; encode line breaks and tabs as \\n and \\t.')
            parsed.append({'line': op if op == 'clipboard-text' else line, 'op': op,
                           'value': value, **({'key': key} if key else {})})
        elif op in {"fill", "select"} and " = " in rest:
            left, value = rest.split(" = ", 1)
            by, name = _target(left, "label")
            parsed.append({"line": line, "op": op, "by": by, "name": name, "value": _name(value)})
        elif op in {"click", "dblclick", "right-click", "check", "uncheck", "expect", "expect-hidden", "observe"} and rest.strip():
            by, name = _target(rest, "label" if op in {"check", "uncheck"} else "text")
            parsed.append({"line": line, "op": op, "by": by, "name": name})
        else:
            raise ValueError(f"Cannot read step {line!r}; {SYNTAX}")
        if scope:
            parsed[-1]['scope'] = scope
    if holding:
        raise ValueError(f'Finish with release-{holding} and check the resulting view.')
    return parsed


def run(output: Path, tree, steps: list[dict], save_snapshot=None) -> str:
    payloads = {}
    if requested := {step['file']['scenario'] for step in steps if step['op'] == 'upload' and 'scenario' in step['file']}:
        declared = requirements.scenario_file_inputs(s for n in tree.nodes.values() for s in n.scenarios)
        if missing := requested - declared.keys():
            return 'Expected one exact Given file per requested scenario. Unavailable: ' + ', '.join(sorted(missing))
        payloads = {sid: declared[sid] for sid in requested}
    harness = output / ".arcgen/harness"
    if not (harness / "node_modules/@playwright/test").is_dir():
        return "The browser is not installed yet; use curl through the shell for now."
    code, text = checks.build(output, timeout=300)
    if code:
        return "npm run build failed, so there is nothing to browse:\n" + text[-2500:]
    for name in ("browse.cjs", "browse_keys.cjs", "browse_write.cjs", "browse_errors.cjs", "acceptance_fixture.cjs",
                 "entry_trace.cjs", "name_hazards.cjs", "scenario_fixture.cjs"):
        shutil.copyfile(Path(__file__).with_name(name), harness / name)
    incoming, outgoing = harness / "browse-input.json", harness / "browse-result.json"
    stated = clock.extract(tree)
    with checks.Server(output, "browse") as server:
        if not server.start():
            return "The built server did not start:\n" + server.log_tail(2500)
        clicked = {s.get('name') for s in steps if s['op'] == 'click' and s.get('by') == 'link'}
        samples = list(dict.fromkeys(title for title in entry_paths.arrival_titles(tree).values()
                                    if title in clicked)) if clicked else []
        incoming.write_text(json.dumps({"url": server.url, "steps": steps, "result": str(outgoing), "files": payloads,
            "arrivals": samples,
            "clock": stated["start"] if stated else None, "recordRegions": contract.record_region_actions(tree)}), encoding="utf-8")
        outgoing.unlink(missing_ok=True)
        code, text = checks.run(["node", str(harness / "browse.cjs"), str(incoming)], output, timeout=TIMEOUT,
            env={"PLAYWRIGHT_BROWSERS_PATH": str(harness / "browsers")})
        if code or not outgoing.is_file():
            return "The browser run failed:\n" + text[-2000:]
        result = json.loads(outgoing.read_text(encoding="utf-8"))
        server_log = server.log_tail(1500)
    return report(result, server_log, save_snapshot, requested_steps=steps)


ANSI = re.compile(r"\x1b\[[0-9;]*m")
CONTROL_LINE = re.compile(r'^ *- (?:alert|button|checkbox|combobox|dialog|link|menu|menuitem(?:radio|checkbox)?|'
                          r'radio|searchbox|slider|spinbutton|switch|tab|textbox|toolbar|treeitem)\b[^\n]*', re.M)


def _snapshot(text, save, confirmed=None):
    brief = confirmed is not None and save is not None
    if len(text) <= (2400 if brief else SNAPSHOT_CHARS):
        return text
    try:
        path = save(text) if save else None
    except OSError:
        path = None
    if save and not path:
        return 'Full snapshot could not be archived.\n' + _snapshot(text, None)
    edge = 500 if brief else 1800
    head, tail = text[:edge], text[-edge:]
    middle = text[edge:-edge]
    notice = f'Full snapshot: {path} (use search for a control or read_file for its context).' if path else ''
    controls = {}
    if brief and confirmed.get('name'):
        # Keep an excerpt around the observed spelling when it falls outside the page edges.
        name = confirmed['name']
        if confirmed.get('by') in ROLES:
            name = f"- {confirmed['by']} " + json.dumps(name, ensure_ascii=False)
        for line in middle.splitlines():
            at = line.find(name)
            if at >= 0:
                start = max(0, at - 45)
                controls[line[start:start + 160].strip()] = None
                break
    for match in CONTROL_LINE.finditer(middle):
        line = match[0].strip()
        controls.setdefault(line if len(line) <= 160 else line[:157] + '...', None)
        if len(controls) >= (3 if brief else 8):
            break
    label = 'Lines in the omitted section' if brief else 'Controls in the omitted section'
    excerpt = f'\n{label} (sample):\n' + '\n'.join(controls) if controls else ''
    return f'{notice}\n{head}\n... (middle omitted){excerpt}\n...\n{tail}'.lstrip('\n')


def report(result: dict, server_log: str = "", save_snapshot=None, *, requested_steps=()) -> str:
    lines = ["Fresh database; steps run until the first failure:"]
    for step in result.get("results", []):
        line = ("ok   " if step["ok"] else "FAIL ") + step["line"]
        if not step["ok"] and re.match(r'^expect .+ = ', step['line']):
            line += ('\nExpect treats everything after the role as the exact name. For visibility use expect '
                     'or expect-hidden with the name alone. For selection use expect-aria-selected with true or false. '
                     'For a control value use expect-value; for its displayed content use expect-text.')
        if not step["ok"]:
            line += "\n" + ANSI.sub("", step["error"])
        elif "visible" in step:
            line += " -> visible" if step["visible"] else " -> hidden or absent"
        elif "href" in step:
            line += f" -> {step['href']}"
        elif "response" in step:
            line += f" -> HTTP {step['response']['status']} ({step['response']['transfer']})"
        elif reads := step.get('reads'):
            statuses = ', '.join(str(v) for v in reads['statuses'])
            if reads['count'] > len(reads['statuses']):
                statuses += ', ...'
            mode = 'simulated' if reads['simulated'] else 'forwarded'
            line += f" -> {mode} GET status at release [{statuses}]"
        lines.append(line)
    lines.append(f"Page: {result.get('url', '')}")
    if observation := entry_paths.arrival_note(result.get('arrival')):
        lines.append(observation)
    if sample := result.get('failedArrival'):
        at_click = 'different' if sample['changedAtClick'] else 'the same'
        at_failure = 'different' if sample['changedAtFailure'] else 'the same'
        lines.append(f"Link click {sample['click']} completed. Compared with its starting URL, the address was "
                     f"{at_click} after the click and {at_failure} at failed check {sample['check']}. "
                     "Check the actual destination, owner and loaded content. A view can change in place.")
    if changes := result.get('visibilityChanges'):
        samples = ', '.join(f"steps {c['step'] - 1}-{c['step']} ({c['elapsedMs']} ms)" for c in changes[:3])
        lines.append(f"Hidden or absent on observe, visible on the next expect for the same locator at {samples}. "
                     "Elapsed time includes browser checks. Verify when the view is ready and access is known.")
    if changes := result.get('queryObservations'):
        samples = ', '.join(f"step {c['step']} kept {c['kept']} and omitted {c['omitted']}" for c in changes[:2])
        lines.append(f"Same-path query samples before and after link clicks ({samples}). "
                     "Check the selected scope and actual results. A reset can be intentional, "
                     "and another action may have changed the URL.")
    if gap := result.get('pathObservation'):
        when = f"Before step {gap['beforeStep']}" if gap['beforeStep'] else 'Final page'
        positions = ', '.join(map(str, gap['anchors'][:3]))
        lines.append(f'{when}, a[href] positions {positions} (1-based) had empty interior path segments. '
                     'Verify record identity and the destination after navigation. Repeated slashes can be intentional.')
    if row := result.get('rowObservation'):
        when = f"Before step {row['beforeStep']}" if row['beforeStep'] else 'Final page'
        positions = ' and '.join(map(str, row['anchors'][:2]))
        lines.append(f'{when}, sibling rows had matching row and link text but different href values at '
                     f'a[href] positions {positions} (1-based). This may be intentional. Verify each destination '
                     'and any distinguishing scope needed beside exact titles.')
    if observations := result.get('nameObservations'):
        lines.append('Earlier name observations (not a failed action or proof of a source violation):')
        for observation in observations[:3]:
            lines.append(f"Before step {observation['step']}: "
                         + ' | '.join(name[:240] for name in observation['names'][:8]))
        lines.append('Verify ownership in that view against the source; use separate landmarks when the source places both.')
    for event in result.get('keyEvents', []):
        canceled = 'canceled' if event['prevented'] else 'allowed'
        lines.append(f"Key at step {event['step']}: {event['before']} -> focus {event['after']}, default action {canceled}.")
        if chord := event.get('chord'):
            flags = [k for k in ('contentEditable', 'composing', 'repeat') if chord[k]]
            lines.append('Observed modifiers: ' + ('+'.join(chord['modifiers']) or 'none')
                         + (', ' + ', '.join(flags) if flags else '') + '. Verify the command outcome separately.')
        if clipboard := event.get('clipboard'):
            observed = ['{type} (default {default}; formats observed: {formats})'.format(
                type=item['type'], default='canceled' if item['prevented'] else 'allowed',
                formats=', '.join(item['formats']) or 'none') for item in clipboard['events']]
            lines.append(f"Clipboard at step {event['step']} ({clipboard['action']}): "
                         + ('; '.join(observed) if observed else 'no trusted native clipboard event observed.')
                         + ' Clipboard API writes are not observed; this is event evidence, not a copy/paste success check.')
    if result.get("requests"):
        lines.append("App requests (step when started):")
        for request in result["requests"]:
            interrupted = ' (transfer failed)' if request.get('transferFailed') else ''
            lines.append(f"- step {request['step']}: {request['method']} {request['path']} -> {request['status']}{interrupted}")
    if result.get("shared"):
        lines.append("Names graders' strict locators would find twice here: " + " | ".join(result["shared"][:8]))
        lines.append("If the source places both controls, try each within its own landmark.")
    if result.get("errors"):
        lines.append("Console errors: " + " | ".join(error[:200] for error in result["errors"][:5]))
    if server_log and any(not step["ok"] for step in result.get("results", [])):
        lines.append("Server log tail:\n" + server_log[-800:])
    snapshot = str(result.get("snapshot", ""))
    steps = result.get('results') or []
    last_step = requested_steps[-1] if requested_steps else None
    confirmed = (last_step and last_step['op'].split('-', 1)[0] == 'expect' and last_step['op'] != 'expect-hidden'
                 and any(s['op'] in {'click', 'dblclick', 'right-click', 'press', 'fill', 'select', 'check',
                                     'drag', 'paste', 'upload', 'uncheck'} for s in requested_steps[:-1])
                 and len(steps) == len(requested_steps)
                 and all(s['ok'] and s.get('visible') is not False and s['line'] == req['line']
                         for s, req in zip(steps, requested_steps))
                 and not any(result.get(key) for key in ('errors', 'shared', 'requests', 'nameObservations')))
    lines.append("Accessibility snapshot (what getByRole sees):\n"
                 + _snapshot(snapshot, save_snapshot, last_step if confirmed else None))
    return "\n".join(lines)
