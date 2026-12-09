"""Lifecycle hooks of the app session, modelled on Claude Code, pi, Gemini CLI and opencode.

Events, each scoped to the build or repair phase:
- before_model: a note added before the next model request.
- before_tool: block a call (the reason becomes its result) or rewrite its arguments; matched by tool name.
- after_tool: replace a call's result or add a note; matched by tool name.
- turn_end: a note added after the turn's tool results.
- before_stop: the session asks to stop (finish, or a reply without tool calls); a block keeps it working.
Hooks return None or an Effect. Notes of one turn are sent together as one message. A hook that raises is
logged and skipped, except a gate, whose failure blocks the call (fail closed). Invariants (paths, compiler
files, write normalisation) stay in the tools, where no hook can turn them off.
"""

from dataclasses import dataclass, field
from typing import Callable

from arcgen import log, repair_runtime

EVENTS = ("before_model", "before_tool", "after_tool", "turn_end", "before_stop")
PHASES = ("build", "repair")


@dataclass
class Effect:
    block: str = ""
    args: dict | None = None
    result: str | None = None
    note: str = ""


@dataclass
class Hook:
    event: str
    name: str
    run: Callable
    tools: tuple = ()
    phases: tuple = PHASES
    limit: int = 0  # times it may act per session; 0 is unlimited
    gate: bool = False


@dataclass
class Context:
    state: object
    phase: str
    remaining: Callable = lambda: 1e9
    budget: float = 0.0
    spent: float = 0.0
    step: int = 0
    memory: dict = field(default_factory=dict)


class Hooks:
    def __init__(self, hooks: list[Hook], context: Context) -> None:
        unknown = [hook.name for hook in hooks if hook.event not in EVENTS]
        if unknown:
            raise ValueError(f"Unknown hook events: {unknown}")
        self.hooks, self.context, self.counts = hooks, context, {}

    def _fire(self, event, current=lambda: (), tool=None):
        """Yield (hook, effect) for each acting hook; current() gives each hook the latest chained arguments."""
        for hook in self.hooks:
            if hook.event != event or self.context.phase not in hook.phases or (hook.tools and tool not in hook.tools):
                continue
            if hook.limit and self.counts.get(hook.name, 0) >= hook.limit:
                continue
            try:
                effect = hook.run(self.context, *current())
            except repair_runtime.IntegrityError:
                raise  # A cold measurement with a changed runtime cannot continue through advisory recovery.
            except Exception as error:  # noqa: BLE001 - a broken advisory hook must not stop the session
                log.record("hook_error", name=hook.name, on=event, error=f"{type(error).__name__}: {error}"[:300])
                log.info(f"hook {hook.name} raised ({event}): {type(error).__name__}: {log.one_line(error, 200)}")
                if not hook.gate:
                    continue
                effect = Effect(block=f"{hook.name} could not check this call ({type(error).__name__}); it was not run.")
            if not effect:
                continue
            self.counts[hook.name] = self.counts.get(hook.name, 0) + 1
            log.record("hook", name=hook.name, on=event, phase=self.context.phase, step=self.context.step,
                effect={key: str(value)[:200] for key, value in vars(effect).items() if value})
            said = effect.block or effect.note or ("rewrote the arguments" if effect.args is not None else "replaced the result")
            log.info(f"{self.context.phase} {self.context.step}: hook {hook.name} {'blocked' if effect.block else 'acted'}"
                f" ({event}): {log.one_line(said, 200)}")
            yield hook, effect

    def before_model(self) -> list[str]:
        return [effect.note for _, effect in self._fire("before_model") if effect.note]

    def before_tool(self, name: str, args: dict) -> tuple[dict, str, list[str]]:
        notes = []
        for hook, effect in self._fire("before_tool", lambda: (name, args), tool=name):
            notes += [effect.note] if effect.note else []
            if effect.block:
                return args, f"Blocked by {hook.name}: {effect.block}", notes
            if effect.args is not None:
                args = effect.args
        return args, "", notes

    def after_tool(self, name: str, args: dict, result) -> tuple[object, list[str]]:
        notes = []
        for _, effect in self._fire("after_tool", lambda: (name, args, result), tool=name):
            notes += [effect.note] if effect.note else []
            if effect.result is not None:
                result = effect.result
        return result, notes

    def turn_end(self) -> list[str]:
        return [effect.note for _, effect in self._fire("turn_end") if effect.note]

    def before_stop(self, kind: str) -> str:
        """kind is "finish" or "reply"; returns the reason to keep working, or "" to stop."""
        for _, effect in self._fire("before_stop", lambda: (kind,)):
            if effect.block:
                return effect.block
        return ""
