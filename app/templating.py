"""Templates compiled once for each language, with their words already in them.

A page is mostly words and links that are the same for everyone who reads its language: `_('Characters')`,
`url_for('main.tools')`. Jinja looked each of them up again on every page, hundreds of times. Here they are looked up
once, when the template is compiled, and become part of the text around them. Neither the templates nor what they
write change: what only the page knows (`_(stat.name)`, a character's link) is still looked up on each page.

Not in debug, where translations, scripts and styles change while the app runs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from flask import has_request_context, request
from flask.templating import Environment
from flask_babel import get_locale, gettext, pgettext
from jinja2 import nodes
from jinja2.nodes import EvalContext
from jinja2.visitor import NodeTransformer
from markupsafe import Markup

from kettlewright import system

if TYPE_CHECKING:
    from flask import Flask
    from jinja2 import Template

    from kettlewright import GameSystem

TEXTS = {'_': gettext, 'gettext': gettext, 'pgettext': pgettext}
# The app's functions that give a template the same every time, for the same arguments.
SAME_EVERY_TIME = {
    'url_for',
    'stylesheet',
    'modal_close',
    'generator_labels',
    'free_slots',
    'kettlewright_importmap',
    'kettlewright_manifest',
}
MAX_SETS = 32


def of_this_visit(endpoint: str = '', **values: Any) -> bool:
    """Whether a link depends on who asks for it, or where: `_external` has the address the visitor wrote, and '.page'
    is in the blueprint of the page that shows it."""
    return '_external' in values or endpoint.startswith('.')


class KnownText(NodeTransformer):
    """Puts in a template's tree what its calls give, when everything they depend on is written in the template."""

    def __init__(self, env: Environment, name: str | None, tree: nodes.Template) -> None:
        self.functions = env.globals
        self.markup = bool(EvalContext(env, name).autoescape)
        # A name that the template sets itself (a loop's variable, a macro's argument) is not the app's function.
        self.own = {each.name for each in tree.find_all(nodes.Name) if each.ctx != 'load'}

    def visit_Call(self, node: nodes.Call) -> nodes.Node:
        self.generic_visit(node)
        name = node.node.name if isinstance(node.node, nodes.Name) else None
        if name is None or name in self.own or node.dyn_args or node.dyn_kwargs:
            return node
        arguments = [argument.value for argument in node.args if isinstance(argument, nodes.Const)]
        if len(arguments) < len(node.args):
            return node
        if name in TEXTS:
            # As Jinja's own gettext: markup where the template writes markup, then its variables put in.
            text = TEXTS[name](*arguments)
            variables = nodes.Dict([nodes.Pair(nodes.Const(given.key), given.value) for given in node.kwargs])
            return nodes.Mod(nodes.Const(Markup(text) if self.markup else text), variables, lineno=node.lineno)
        if name in SAME_EVERY_TIME:
            given = {each.key: each.value.value for each in node.kwargs if isinstance(each.value, nodes.Const)}
            if len(given) < len(node.kwargs) or (name == 'url_for' and of_this_visit(*arguments, **given)):
                return node
            try:
                return nodes.Const(self.functions[name](*arguments, **given), lineno=node.lineno)
            except Exception:  # Say, a page that this game system doesn't have: an error only where it is written.
                return node
        return node


class PageEnvironment(Environment):
    """Flask's template environment, with a set of compiled templates for each language."""

    def __init__(self, app: Flask, **options: Any) -> None:
        super().__init__(app, **options)
        self.sets: dict[tuple[str, str | None, int], PageEnvironment] = {}
        self.rules: GameSystem | None = None

    def for_page(self) -> PageEnvironment:
        """The set in the page's language, with the path the app is served under in its links and the game system it
        plays. Templates get those they include from their own set."""
        if self.overlayed:
            return self
        rules = system()
        key = (str(get_locale()), request.script_root if has_request_context() else None, id(rules))
        if key not in self.sets:
            if len(self.sets) >= MAX_SETS:
                self.sets.clear()
            self.sets[key] = self.overlay()
            self.sets[key].rules = rules  # Kept, so that no other one gets its id.
        return self.sets[key]

    def get_template(self, *args: Any, **kwargs: Any) -> Template:
        return Environment.get_template(self.for_page(), *args, **kwargs)

    def select_template(self, *args: Any, **kwargs: Any) -> Template:
        return Environment.select_template(self.for_page(), *args, **kwargs)

    def _generate(self, source: nodes.Template, name: str | None, *args: Any, **kwargs: Any) -> str:
        if self.overlayed:
            source = KnownText(self, name, source).visit(source)
        return super()._generate(source, name, *args, **kwargs)
