"""Reversible free-mode experiment groups. Full behavior remains the default."""

from arcgen import config

PROFILES = ('full', 'core-guidance', 'core-feedback', 'core', 'full-early')
OPTIONAL_HOOKS = {'dialog_feedback', 'edited_routes', 'route_semantics'}

CORE_RULES = """Implement the complete UI and backend described by the supplied requirements and reference images.
Keep the source's spelling, formatting, roles, accessible names and ownership. Derive business behavior,
allowed actions, rejection conditions and observable results from that source. Check representative flows
through the real UI and inspect the affected records rather than relying on a success message alone.
Available compiler-owned UI helpers (import from src/lib, do not rewrite them):
- ChoiceField from src/lib/choice accepts options (strings or {value,label,disabled?}), value or defaultValue,
  onValueChange, and required. It is a labeled select-only field; use native for an explicitly native picker.
  Editable comboboxes need text input. Forms default to noValidate, so application handlers validate values;
  explicit browser validation needs required and noValidate={false}.
- ModalDialog from src/lib/dialog.tsx is mounted while open, named by aria-label or aria-labelledby,
  and closes through onClose. Prevent onCancel for a required close confirmation. Modeless surfaces stay modeless.
Use complete code and the installed dependencies. Resolve ambiguity against the original source."""

CORE_DATA_PLAN = """2. Derive the schema, startup data, relationships and state transitions from the source.
   Implement its validation, permissions and observable effects at the appropriate scope.
"""


def name(spec=None):
    selected = config.WEB_PROFILE
    if selected not in PROFILES:
        raise ValueError('ARC_WEB_PROFILE must be one of: ' + ', '.join(PROFILES))
    free = bool(spec.get('free')) if spec is not None else not config.SPEC_STAGE
    return selected if free else 'full'


def guidance(spec=None):
    return name(spec) not in ('core-guidance', 'core')


def feedback(spec=None):
    return name(spec) not in ('core-feedback', 'core')


def early_probe(spec=None):
    return name(spec) == 'full-early'
