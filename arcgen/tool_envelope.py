"""Validate call/result pairing before any operation from a completed reply runs."""


def problem(message):
    """Return a value-free diagnostic; argument JSON is checked per call later."""
    if message.get('role') != 'assistant':
        return 'response role is not assistant'
    calls = message.get('tool_calls', [])
    if not isinstance(calls, list):
        return 'tool_calls is not a list'
    seen = set()
    for index, call in enumerate(calls, 1):
        prefix = f'tool call {index}: '
        if not isinstance(call, dict):
            return prefix + 'call is not an object'
        identity = call.get('id')
        if not isinstance(identity, str) or not identity.strip():
            return prefix + 'ID is not a nonempty string'
        if identity in seen:
            return prefix + 'ID repeats within this response'
        seen.add(identity)
        if call.get('type') != 'function':
            return prefix + 'type is not function'
        function = call.get('function')
        if not isinstance(function, dict):
            return prefix + 'function is not an object'
        name = function.get('name')
        if not isinstance(name, str) or not name.strip():
            return prefix + 'function name is not a nonempty string'
        if not isinstance(function.get('arguments'), str):
            return prefix + 'arguments is not a string'
    return ''
