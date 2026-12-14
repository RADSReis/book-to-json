"""Orquestracao com estado em disco: extract -> estimate -> run -> build."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from . import config, llm
from .assemble import InvalidResult, build_entry, check_and_cut, slugify
from .extract import (Block, blocks_from_json, blocks_to_json, build_sections, chunk_sections, extract_blocks,
                      outline_excluded_pages)
from .validate import validate_book


def _w(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _r(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ extract

def extract(pdf: str, workdir: Path, first=None, last=None, title=None, system="GURPS", edition=None) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    skip = outline_excluded_pages(pdf)
    blocks = extract_blocks(pdf, first, last, skip_pages=skip)
    sections = build_sections(blocks)
    chunks = chunk_sections(sections, blocks)
    import pymupdf
    outline = [list(t) for t in pymupdf.open(pdf).get_toc()]
    title = title or Path(pdf).stem
    meta = {"titulo": title, "slug": slugify(title), "sistema": system, "edicao": edition,
            "pdf": str(pdf), "paginas_excluidas": sorted(skip), "outline": outline, "paginas_pdf": [blocks[0].page, blocks[-1].page] if blocks else [0, 0]}
    _w(workdir / "meta.json", meta)
    _w(workdir / "blocks.json", blocks_to_json(blocks))
    _w(workdir / "sections.json", [asdict(s) for s in sections])
    _w(workdir / "chunks.json", chunks)
    (workdir / "llm").mkdir(exist_ok=True)
    return {"blocos": len(blocks), "secoes": len(sections), "excluidas": sum(1 for s in sections if s.excluded),
            "chunks": len(chunks), "chars": sum(len(b.text) for b in blocks)}


def load(workdir: Path):
    meta = _r(workdir / "meta.json")
    blocks = blocks_from_json(_r(workdir / "blocks.json"))
    sections = _r(workdir / "sections.json")
    chunks = _r(workdir / "chunks.json")
    return meta, blocks, sections, chunks


# ------------------------------------------------------------------ resultados por chunk

def _result_path(workdir: Path, chunk_id: str) -> Path:
    return workdir / "llm" / f"{chunk_id}.json"


def valid_result(workdir: Path, chunk: dict, by_id: dict[int, Block]):
    """Devolve as entradas cortadas se ha resultado valido (e da versao atual do prompt), senao None."""
    p = _result_path(workdir, chunk["id"])
    if not p.exists():
        return None
    d = _r(p)
    if d.get("prompt_version") != config.PROMPT_VERSION or "result" not in d:
        return None
    try:
        return check_and_cut(chunk, d["result"], by_id)
    except (InvalidResult, KeyError, TypeError):
        return None


def pending_chunks(workdir: Path, chunks: list[dict], by_id) -> list[dict]:
    return [c for c in chunks if valid_result(workdir, c, by_id) is None]


# ------------------------------------------------------------------ estimate

def estimate(workdir: Path, model: str = config.DEFAULT_MODEL, max_block_chars: int = config.MAX_BLOCK_CHARS_IN_PROMPT) -> dict:
    meta, blocks, sections, chunks = load(workdir)
    by_id = {b.id: b for b in blocks}
    todo = pending_chunks(workdir, chunks, by_id)
    chars = sum(len(llm.build_user_message(c, by_id, max_block_chars)) + len(llm.SYSTEM) for c in todo)
    tin = llm.estimate_tokens(chars)
    tout = int(tin * config.OUTPUT_RATIO)
    return {"chunks_total": len(chunks), "chunks_pendentes": len(todo), "tokens_entrada": tin, "tokens_saida": tout,
            "custo_batch": {m: round(llm.estimate_cost(tin, tout, m, True), 3) for m in config.PRICES},
            "custo_sync": {m: round(llm.estimate_cost(tin, tout, m, False), 3) for m in config.PRICES}}


# ------------------------------------------------------------------ run

def _handle(workdir, chunk, by_id, message, error, model, usage_acc: Counter) -> str | None:
    """Salva se valido. Devolve motivo da falha ou None."""
    if message is None:
        return f"api: {error}"
    result, usage, err = llm.parse_response(message)
    usage_acc[f"{model}:in"] += usage["in"]
    usage_acc[f"{model}:out"] += usage["out"]
    usage_acc[f"{model}:cache_read"] += usage["cache_read"]
    if err:
        return err
    try:
        check_and_cut(chunk, result, by_id)
    except (InvalidResult, KeyError, TypeError) as e:
        return f"invalido: {e}"
    _w(_result_path(workdir, chunk["id"]),
       {"prompt_version": config.PROMPT_VERSION, "model": model, "result": result, "usage": usage})
    return None


def run(workdir: Path, model: str = config.DEFAULT_MODEL, sync: bool = False, escalate: bool = True,
        limit: int | None = None, max_block_chars: int = config.MAX_BLOCK_CHARS_IN_PROMPT,
        poll_seconds: int = 30, log=print) -> dict:
    meta, blocks, sections, chunks = load(workdir)
    by_id = {b.id: b for b in blocks}
    todo = pending_chunks(workdir, chunks, by_id)
    if limit:
        todo = todo[:limit]
    usage: Counter = Counter()
    failures: dict[str, str] = {}
    if not todo:
        log("Nada a fazer: todos os chunks ja tem resultado valido.")
    messages = {c["id"]: llm.build_user_message(c, by_id, max_block_chars) for c in todo}

    if sync:
        for c in todo:
            try:
                msg, err = llm.call_sync(llm.request_params(messages[c["id"]], model)), None
            except Exception as e:  # erro de rede/API: registra e segue
                msg, err = None, type(e).__name__
            why = _handle(workdir, c, by_id, msg, err, model, usage)
            if why:
                failures[c["id"]] = why
    elif todo:
        reqs = [{"custom_id": c["id"], "params": llm.request_params(messages[c["id"]], model)} for c in todo]
        bpath = workdir / "batch.json"
        existing = None
        if bpath.exists():
            b = _r(bpath)
            if set(b.get("chunks", [])) == {c["id"] for c in todo} and b.get("model") == model:
                existing = b["batch_id"]
                log(f"Retomando lote {existing}")
        results = llm.run_batch(reqs, poll_seconds, existing_id=existing,
                                on_created=lambda i: (_w(bpath, {"batch_id": i, "model": model, "chunks": [c["id"] for c in todo]}),
                                                      log(f"Lote criado: {i}")))
        for c in todo:
            msg, err = results.get(c["id"], (None, "ausente"))
            why = _handle(workdir, c, by_id, msg, err, model, usage)
            if why:
                failures[c["id"]] = why
        if bpath.exists():
            bpath.unlink()

    if failures and escalate:
        # 1) mais uma tentativa com o modelo barato (a saida varia entre chamadas); 2) so entao o modelo caro
        stages = [model] + ([config.ESCALATION_MODEL] if model != config.ESCALATION_MODEL else [])
        for stage_model in stages:
            left = [c for c in todo if c["id"] in failures]
            if not left:
                break
            log(f"{len(left)} chunk(s) invalidos; repetindo com {stage_model}")
            for c in left:
                try:
                    msg, err = llm.call_sync(llm.request_params(messages[c["id"]], stage_model)), None
                except Exception as e:
                    msg, err = None, type(e).__name__
                why = _handle(workdir, c, by_id, msg, err, stage_model, usage)
                if why:
                    failures[c["id"]] = f"{failures[c['id']]} | {stage_model}: {why}"
                else:
                    del failures[c["id"]]

    prev = _r(workdir / "pending.json") if (workdir / "pending.json").exists() else {}
    prev = {k: v for k, v in prev.items() if k not in {c["id"] for c in todo}}
    prev.update(failures)
    _w(workdir / "pending.json", prev)

    cost = 0.0
    for m in config.PRICES:
        cost += llm.estimate_cost(usage[f"{m}:in"], usage[f"{m}:out"], m, batch=not sync) if m == model else \
            llm.estimate_cost(usage[f"{m}:in"], usage[f"{m}:out"], m, batch=False)
    return {"processados": len(todo), "falhas": len(failures), "uso": dict(usage), "custo_aprox_usd": round(cost, 4)}


# ------------------------------------------------------------------ build

def _chapter_at(outline: list, page: int) -> str | None:
    """Titulo de nivel 1 do outline do PDF vigente nessa pagina."""
    cur = None
    for lvl, title, pg in sorted((o for o in outline if o[0] == 1), key=lambda o: o[2]):
        if pg <= page:
            cur = title
    return cur


def build(workdir: Path, out: Path) -> dict:
    meta, blocks, sections, chunks = load(workdir)
    by_id = {b.id: b for b in blocks}
    pend_reasons = _r(workdir / "pending.json") if (workdir / "pending.json").exists() else {}
    entries, pendencias, pending_ids = [], [], set()
    for c in chunks:
        cut = valid_result(workdir, c, by_id)
        if cut is None:
            pending_ids.update(c["block_ids"])
            pgs = [by_id[i].page for i in c["block_ids"]]
            pendencias.append({"chunk": c["id"], "caminho": c["path"], "paginas_pdf": [min(pgs), max(pgs)],
                               "motivo": pend_reasons.get(c["id"], "sem resultado (rode `run`)")})
            continue
        cut.sort(key=lambda x: x["blocks"][0])
        for item in cut:
            entries.append(build_entry(meta["slug"], len(entries) + 1, c, item, by_id))
    outline = meta.get("outline") or []
    label_of_page = {b.page: b.label for b in blocks}
    capitulos = [{"titulo": t, "pagina_pdf": pg, "pagina_impressa": label_of_page.get(pg)}
                 for lvl, t, pg in outline if lvl == 1 and pg >= 1]
    if not capitulos:       # sem outline no PDF: usa os titulos de maior nivel
        capitulos = [{"titulo": b.text, "pagina_pdf": b.page, "pagina_impressa": b.label}
                     for b in blocks if b.kind == "heading" and b.level == 1]
    for e in entries:
        e["capitulo"] = _chapter_at(outline, e["paginas"]["pdf"][0]) or (e["caminho"][0] if e["caminho"] else None)
    book = {"versao_esquema": "1",
            "livro": {k: meta[k] for k in ("titulo", "slug", "sistema", "edicao", "paginas_pdf")},
            "capitulos": capitulos, "entradas": entries, "pendencias": pendencias}
    excluded = {i for s in sections if s["excluded"] for i in s["block_ids"]}
    problems = validate_book(book, blocks, excluded, pending_ids)
    out.parent.mkdir(parents=True, exist_ok=True)
    _w(out, book)
    tipos = Counter(e["tipo"] for e in entries)
    return {"entradas": len(entries), "pendencias": len(pendencias), "problemas": problems, "tipos": dict(tipos.most_common(12))}
