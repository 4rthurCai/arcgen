"""Normalise generated JSX forms the same way for every module.

- noValidate: a `required` or `type="email"` input makes the browser block the submit with its own bubble, so the
  exact validation text the requirement names ("Email cannot be empty") never renders (Lite stackoverflow
  SCN-REQ-2.1-02). With noValidate the submit handler always runs and shows the app's own message.
- role="textbox" on password inputs: HTML gives <input type="password"> no role, but every task's source declares
  password fields as "Password"(role=textbox). Graders that locate them by role found nothing, so every sign-in
  helper timed out (full ctrip 44ed95c7fa57: about 70 of 82 failures)."""

import re

FORM = re.compile(r"<form(?=[\s>])")
INPUT = re.compile(r"<input(?=[\s/>])")
PASSWORD_TYPE = re.compile(r"""\btype=(?:["']password["']|\{[^{}]*["']password["'][^{}]*\})""")
ROLE = re.compile(r"\brole=")


def _tag_end(body: str, start: int) -> int:
    """Index just past the `>` closing the JSX opening tag at `start`, skipping `{...}` and quoted values."""
    depth, quote, index = 0, "", start
    while index < len(body):
        char = body[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'`":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == ">" and depth == 0:
            return index + 1
        index += 1
    return len(body)


def add_password_role(body: str) -> str:
    """Return `body` with role="textbox" on every <input> whose type is or may be "password" and has no role."""
    parts, last = [], 0
    for match in INPUT.finditer(body):
        if match.start() < last:
            continue
        end = _tag_end(body, match.end())
        tag = body[match.start():end]
        if PASSWORD_TYPE.search(tag) and not ROLE.search(tag):
            parts.append(body[last:match.end()] + ' role="textbox"')
            last = match.end()
    return "".join(parts) + body[last:]


def add_no_validate(path: str, body: str) -> str:
    """Return `body` with noValidate on every JSX <form> and textbox roles on password inputs."""
    if not (path.startswith("frontend/") and path.endswith((".tsx", ".jsx"))):
        return body
    body = add_password_role(body)
    return body if "noValidate" in body else FORM.sub("<form noValidate", body)
