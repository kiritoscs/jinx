"""Ensure / merge django.utils.translation imports via AST span edits."""

from __future__ import annotations

import ast

from jinx.common.utils import offset_for_position
from jinx.marker.utils.translation_func import DjangoTranslationFunc, parse_translation_funcs_from_ast


def _has_usable_import(funcs: list, default_func: DjangoTranslationFunc) -> bool:
    wanted = {default_func.func_name, default_func.alias_name}
    for func in funcs:
        if func.alias_name in wanted or func.func_name in wanted:
            return True
    return False


def _import_node_span(source: str, node: ast.ImportFrom) -> tuple[int, int] | None:
    if node.end_lineno is None or node.end_col_offset is None:
        seg = ast.get_source_segment(source, node)
        if not seg:
            return None
        start = offset_for_position(source, node.lineno, node.col_offset or 0)
        return start, start + len(seg)
    start = offset_for_position(source, node.lineno, node.col_offset or 0)
    end = offset_for_position(source, node.end_lineno, node.end_col_offset)
    return start, end


def _format_import_from(node: ast.ImportFrom, default_func: DjangoTranslationFunc) -> str:
    """Rebuild import line including the default func as alias if missing."""
    parts: list[str] = []
    seen: set[tuple[str, str | None]] = set()
    for alias in node.names:
        key = (alias.name, alias.asname)
        if key in seen:
            continue
        seen.add(key)
        if alias.asname:
            parts.append(f"{alias.name} as {alias.asname}")
        else:
            parts.append(alias.name)

    need_alias = default_func.alias_name
    need_func = default_func.func_name
    already = False
    for alias in node.names:
        if alias.asname == need_alias:
            already = True
            break
        if alias.name == need_func and alias.asname is None and need_alias == need_func:
            already = True
            break
        if alias.name == need_func and alias.asname == need_alias:
            already = True
            break
    if not already:
        if need_alias and need_alias != need_func:
            parts.append(f"{need_func} as {need_alias}")
        else:
            parts.append(need_func)

    return f"from django.utils.translation import {', '.join(parts)}"


def ensure_translation_import(source: str, default_func: DjangoTranslationFunc) -> str | None:
    """
    Return updated source with translation import ensured, or None if unchanged.

    If an ImportFrom django.utils.translation already exists, merge the default
    symbol into that statement (AST-based line rewrite). Otherwise insert a new line.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None

    existing = parse_translation_funcs_from_ast(tree)
    if _has_usable_import(existing, default_func):
        return None

    # Try merge into existing import
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.module != "django.utils.translation":
            continue
        span = _import_node_span(source, node)
        if span is None:
            continue
        new_line = _format_import_from(node, default_func)
        # preserve trailing newline if original segment had one
        start, end = span
        return source[:start] + new_line + source[end:]

    # Insert new import
    import_line = (
        f"from django.utils.translation import {default_func.func_name} as {default_func.alias_name}\n"
    )
    lines = source.splitlines(keepends=True)
    if not lines:
        return import_line + source

    # Keep the file header (shebang, encoding, license and blank lines) intact.
    idx = 0
    while idx < len(lines) and (not lines[idx].strip() or lines[idx].lstrip().startswith("#")):
        idx += 1

    # Follow complete statements so we never split a multiline import or
    # insert before a __future__ import separated by comments or blank lines.
    for pos, stmt in enumerate(tree.body):
        is_docstring = pos == 0 and ast.get_docstring(tree, clean=False) is not None
        if not is_docstring and not isinstance(stmt, (ast.Import, ast.ImportFrom)):
            break
        idx = stmt.end_lineno or stmt.lineno

    if idx == len(lines) and not source.endswith(("\n", "\r")):
        import_line = "\n" + import_line.rstrip("\n")
    lines.insert(idx, import_line)
    return "".join(lines)
