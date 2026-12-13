"""Transforma a resposta do modelo (faixas de blocos) em entradas com texto literal."""
from __future__ import annotations

import re
import unicodedata

from .extract import Block


class InvalidResult(ValueError):
    pass


def check_and_cut(chunk: dict, result: dict, by_id: dict[int, Block]) -> list[dict]:
    """Valida cobertura exata dos blocos do chunk e devolve entradas (ainda sem id global)."""
    ids = chunk["block_ids"]
    pos = {b: i for i, b in enumerate(ids)}
    entries = result.get("entradas")
    if not isinstance(entries, list) or not entries:
        raise InvalidResult("sem entradas")
    covered: dict[int, int] = {}
    cut = []
    for n, e in enumerate(entries):
        a, z = e["bloco_inicio"], e["bloco_fim"]
        if a not in pos or z not in pos:
            raise InvalidResult(f"entrada {n}: bloco fora do chunk ({a}-{z})")
        if pos[a] > pos[z]:
            raise InvalidResult(f"entrada {n}: faixa invertida ({a}-{z})")
        rng = ids[pos[a]: pos[z] + 1]
        is_single_sidebar = a == z and by_id[a].kind == "sidebar"
        take = rng if is_single_sidebar else [b for b in rng if by_id[b].kind != "sidebar"]
        if not take:
            raise InvalidResult(f"entrada {n}: faixa so com quadros ({a}-{z})")
        for b in take:
            if b in covered:
                raise InvalidResult(f"bloco {b} em duas entradas ({covered[b]} e {n})")
            covered[b] = n
        cut.append({"meta": e, "blocks": take})
    missing = [b for b in ids if b not in covered]
    if missing:
        raise InvalidResult(f"blocos sem entrada: {missing[:10]}")
    # entradas comuns devem seguir a ordem do livro
    firsts = [c["blocks"][0] for c in cut if not (len(c["blocks"]) == 1 and by_id[c["blocks"][0]].kind == "sidebar")]
    if firsts != sorted(firsts):
        raise InvalidResult("entradas fora de ordem")
    return cut


def slugify(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "livro"


def normalize_tags(tags: list[str]) -> list[str]:
    seen, out = set(), []
    for t in tags:
        t = re.sub(r"\s+", " ", t.strip().lower())
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def build_entry(book_slug: str, seq: int, chunk: dict, c: dict, by_id: dict[int, Block]) -> dict:
    blocks = [by_id[b] for b in c["blocks"]]
    meta = c["meta"]
    labels = [b.label for b in blocks if b.label is not None]
    pdfs = [b.page for b in blocks]
    return {
        "id": f"{book_slug}-{seq:05d}",
        "nome": meta["nome"].strip(),
        "tipo": meta["tipo"].strip().lower(),
        "papel": meta["papel"],
        "texto": "\n\n".join(b.text for b in blocks),
        "paginas": {
            "impressa": [min(labels), max(labels)] if labels else None,
            "pdf": [min(pdfs), max(pdfs)],
        },
        "caminho": chunk["path"],
        "tags": normalize_tags(meta["tags"]),
        "dados": {d["campo"].strip(): d["valor"].strip() for d in meta["dados"] if d["campo"].strip()},
        "referencias": [],
        "blocos": [b.id for b in blocks],
    }
