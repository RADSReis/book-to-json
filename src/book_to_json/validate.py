"""Verificacoes: esquema, literalidade e cobertura."""
from __future__ import annotations

import json
from importlib import resources

import jsonschema

from .extract import Block


def load_schema() -> dict:
    return json.loads(resources.files("book_to_json").joinpath("book.schema.json").read_text(encoding="utf-8"))


def validate_book(book: dict, blocks: list[Block], excluded_block_ids: set[int], pending_block_ids: set[int]) -> list[str]:
    problems: list[str] = []
    try:
        jsonschema.validate(book, load_schema())
    except jsonschema.ValidationError as e:
        problems.append(f"esquema: {e.message} em {list(e.absolute_path)}")
        return problems
    by_id = {b.id: b for b in blocks}
    seen: dict[int, str] = {}
    for e in book["entradas"]:
        expected = "\n\n".join(by_id[i].text for i in e["blocos"])
        if e["texto"] != expected:
            problems.append(f"literalidade: {e['id']} difere do texto dos blocos")
        for i in e["blocos"]:
            if i in seen:
                problems.append(f"duplicado: bloco {i} em {seen[i]} e {e['id']}")
            seen[i] = e["id"]
    for b in blocks:
        if b.id in excluded_block_ids or b.id in pending_block_ids:
            continue
        if b.id not in seen:
            problems.append(f"cobertura: bloco {b.id} (p.{b.label}/pdf{b.page}) sem entrada")
    return problems
