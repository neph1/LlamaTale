"""Consistency tests between prompt templates and their .format() call sites.

Every prompt template in tale/llm/prompt_templates is loaded by llm_config.
This test scans the tale package for `.format(...)` calls on those templates
and asserts that the set of placeholders in the template equals the set of
keyword arguments passed at the call site. str.format silently ignores
extra kwargs and raises KeyError on missing ones, so a mismatch here is a
prompt bug (dropped context or a crash), not a style issue.
"""

import ast
import os
import string

from tale.llm import llm_config

TALE_ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), '..', 'tale'))
PROMPTS_DIR = os.path.join(os.path.dirname(llm_config.__file__), 'prompt_templates')


def template_placeholders(template: str) -> set:
    """Placeholder names in a template; {{ }} escapes yield no field."""
    fields = set()
    for _, field, _, _ in string.Formatter().parse(template):
        if field:
            fields.add(field.split('.')[0].split('[')[0])
    return fields


def load_templates() -> dict:
    templates = {}
    for filename in os.listdir(PROMPTS_DIR):
        if filename.endswith('.txt'):
            with open(os.path.join(PROMPTS_DIR, filename)) as f:
                templates[filename[:-4]] = f.read()
    return templates


def params_key(subscript: ast.Subscript):
    """The constant key if subscript is llm_config.params['KEY'], else None."""
    value = subscript.value
    if (isinstance(value, ast.Attribute) and value.attr == 'params'
            and isinstance(value.value, ast.Name) and value.value.id == 'llm_config'):
        index = subscript.slice
        if isinstance(index, ast.Constant) and isinstance(index.value, str):
            return index.value
    return None


def format_call_sites() -> list:
    """All (template_key, kwargs, location) for .format() calls on templates."""
    sites = []
    for dirpath, dirnames, filenames in os.walk(TALE_ROOT):
        dirnames[:] = [d for d in dirnames if d != '__pycache__']
        for filename in filenames:
            if not filename.endswith('.py'):
                continue
            path = os.path.join(dirpath, filename)
            with open(path) as f:
                tree = ast.parse(f.read(), filename=path)
            # map self.<attr> -> template key for `self.<attr> = llm_config.params['KEY']`
            attr_map = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Subscript):
                    key = params_key(node.value)
                    if key:
                        for target in node.targets:
                            if (isinstance(target, ast.Attribute)
                                    and isinstance(target.value, ast.Name)
                                    and target.value.id == 'self'):
                                attr_map[target.attr] = key
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == 'format'):
                    continue
                obj = node.func.value
                key = None
                if isinstance(obj, ast.Subscript):
                    key = params_key(obj)
                elif isinstance(obj, ast.Attribute) and isinstance(obj.value, ast.Name) \
                        and obj.value.id == 'self' and obj.attr in attr_map:
                    key = attr_map[obj.attr]
                if key is None:
                    continue
                kwargs = {kw.arg for kw in node.keywords if kw.arg}
                sites.append((key, kwargs, f'{path}:{node.lineno}'))
    return sites


class TestPromptTemplateConsistency:

    def test_every_format_call_site_matches_its_template(self):
        templates = load_templates()
        sites = format_call_sites()
        assert sites, 'no .format() call sites on prompt templates found'
        failures = []
        for key, kwargs, location in sites:
            if key not in templates:
                continue
            expected = template_placeholders(templates[key])
            if expected != kwargs:
                failures.append(
                    f'{location}: {key} placeholders {sorted(expected)} != kwargs {sorted(kwargs)}')
        assert not failures, '\n'.join(failures)

    def test_templates_actually_format(self):
        # smoke check: every template that is .format()ed at a call site can
        # be formatted with dummy kwargs (catches malformed fields)
        templates = load_templates()
        used = {key for key, _, _ in format_call_sites()}
        for key in used:
            if key not in templates:
                continue
            fields = template_placeholders(templates[key])
            templates[key].format(**{f: 'x' for f in fields})
