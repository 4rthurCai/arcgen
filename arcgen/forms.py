"""Turn off native browser validation on generated forms.

A `required` or `type="email"` input makes the browser block the submit with its own bubble, so the
exact validation text the requirement names ("Email cannot be empty") never renders (Lite stackoverflow
SCN-REQ-2.1-02). With noValidate the submit handler always runs and shows the app's own message."""

import re

FORM = re.compile(r"<form(?=[\s>])")


def add_no_validate(path: str, body: str) -> str:
    """Return `body` with noValidate on every JSX <form>; files that already mention it are left alone."""
    if not (path.startswith("frontend/") and path.endswith((".tsx", ".jsx"))) or "noValidate" in body:
        return body
    return FORM.sub("<form noValidate", body)
