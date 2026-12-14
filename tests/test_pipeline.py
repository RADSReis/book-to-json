import json
from pathlib import Path

import pytest

from book_to_json import pipeline
from book_to_json.assemble import InvalidResult, check_and_cut
from book_to_json.extract import blocks_from_json


@pytest.fixture()
def wd(sample_pdf, tmp_path):
    w = tmp_path / "work"
    pipeline.extract(sample_pdf, w, title="Livro de Teste")
    return w


def _blocks(wd):
    return blocks_from_json(json.loads((wd / "blocks.json").read_text()))


def test_headers_footers_removed_and_labels(wd):
    blocks = _blocks(wd)
    assert not any("Cabecalho" in b.text for b in blocks)
    assert not any(b.text.strip() == "3" for b in blocks)
    assert [b.label for b in blocks if b.page == 3][0] == 3


def test_headings_and_sidebar_detected(wd):
    blocks = _blocks(wd)
    heads = [b.text for b in blocks if b.kind == "heading"]
    assert "Capitulo Um" in heads and "Combate" in heads
    sb = [b for b in blocks if b.kind == "sidebar"]
    assert len(sb) == 1 and "Exemplo" in sb[0].text and "Ambidestria" in sb[0].text and sb[0].page == 2


def test_index_section_excluded(wd):
    sections = json.loads((wd / "sections.json").read_text())
    assert any(s["excluded"] for s in sections)
    chunks = json.loads((wd / "chunks.json").read_text())
    excluded_ids = {i for s in sections if s["excluded"] for i in s["block_ids"]}
    assert not any(set(c["block_ids"]) & excluded_ids for c in chunks)


def _fake_result(chunk, by_id):
    """Uma entrada por bloco nao-quadro agrupado + quadros separados."""
    entries = []
    normal = [i for i in chunk["block_ids"] if by_id[i].kind != "sidebar"]
    if normal:
        entries.append({"nome": "Regra " + chunk["id"], "tipo": "rule", "papel": "regra", "bloco_inicio": normal[0],
                        "bloco_fim": normal[-1], "tags": ["Combate", "combate"], "dados": [{"campo": "custo", "valor": "5"}]})
    for i in chunk["block_ids"]:
        if by_id[i].kind == "sidebar":
            entries.append({"nome": "Quadro", "tipo": "sidebar", "papel": "exemplo", "bloco_inicio": i,
                            "bloco_fim": i, "tags": [], "dados": []})
    return {"entradas": entries}


def _write_fake(wd):
    by_id = {b.id: b for b in _blocks(wd)}
    for c in json.loads((wd / "chunks.json").read_text()):
        (wd / "llm" / f"{c['id']}.json").write_text(json.dumps(
            {"prompt_version": "1", "model": "fake", "result": _fake_result(c, by_id)}))


def test_build_literal_and_coverage(wd, tmp_path):
    _write_fake(wd)
    res = pipeline.build(wd, tmp_path / "out.json")
    assert res["problemas"] == [], res
    book = json.loads((tmp_path / "out.json").read_text())
    assert book["pendencias"] == []
    sidebars = [e for e in book["entradas"] if e["tipo"] == "sidebar"]
    assert sidebars and sidebars[0]["papel"] == "exemplo" and sidebars[0]["paginas"]["impressa"] == [2, 2]
    rule = next(e for e in book["entradas"] if e["tipo"] == "rule")
    assert rule["tags"] == ["combate"] and rule["dados"] == {"custo": "5"}
    assert any("Ambidestria permite usar as duas maos" in e["texto"] for e in book["entradas"])


def test_missing_results_become_pendencias(wd, tmp_path):
    res = pipeline.build(wd, tmp_path / "out.json")
    assert res["pendencias"] > 0 and res["problemas"] == []


def test_invalid_ranges_rejected(wd):
    by_id = {b.id: b for b in _blocks(wd)}
    c = json.loads((wd / "chunks.json").read_text())[0]
    ids = c["block_ids"]
    base = {"nome": "x", "tipo": "rule", "papel": "regra", "tags": [], "dados": []}
    assert len(ids) > 1
    with pytest.raises(InvalidResult):       # deixa blocos de fora
        check_and_cut(c, {"entradas": [{**base, "bloco_inicio": ids[0], "bloco_fim": ids[0]}]}, by_id)
    with pytest.raises(InvalidResult):       # bloco fora do chunk
        check_and_cut(c, {"entradas": [{**base, "bloco_inicio": 9999, "bloco_fim": 9999}]}, by_id)
    with pytest.raises(InvalidResult):       # blocos em duas entradas
        check_and_cut(c, {"entradas": [{**base, "bloco_inicio": ids[0], "bloco_fim": ids[-1]},
                                       {**base, "bloco_inicio": ids[1], "bloco_fim": ids[1]}]}, by_id)


def test_tampered_text_is_caught(wd, tmp_path):
    _write_fake(wd)
    pipeline.build(wd, tmp_path / "out.json")
    book = json.loads((tmp_path / "out.json").read_text())
    book["entradas"][0]["texto"] += " ALTERADO"
    from book_to_json.validate import validate_book
    problems = validate_book(book, _blocks(wd), set(), set())
    assert any("literalidade" in p for p in problems)


def test_estimate_has_costs(wd):
    est = pipeline.estimate(wd)
    assert est["chunks_pendentes"] > 0 and est["custo_batch"]["claude-haiku-5-5"] >= 0


def test_boundary_overlap_is_repaired(wd):
    by_id = {b.id: b for b in _blocks(wd)}
    c = next(c for c in json.loads((wd / "chunks.json").read_text()) if len([i for i in c["block_ids"] if by_id[i].kind != "sidebar"]) >= 3)
    normal = [i for i in c["block_ids"] if by_id[i].kind != "sidebar"]
    base = {"nome": "x", "tipo": "rule", "papel": "regra", "tags": [], "dados": []}
    # o ultimo bloco da 1a entrada tambem aparece como primeiro da 2a (fronteira repetida) e a ordem veio invertida
    mid = normal[1]
    resp = {"entradas": [{**base, "bloco_inicio": mid, "bloco_fim": normal[-1]},
                         {**base, "bloco_inicio": normal[0], "bloco_fim": mid}]}
    sidebars = [i for i in c["block_ids"] if by_id[i].kind == "sidebar"]
    for sb in sidebars:
        resp["entradas"].append({**base, "tipo": "sidebar", "bloco_inicio": sb, "bloco_fim": sb})
    cut = check_and_cut(c, resp, by_id)
    all_blocks = [b for item in cut for b in item["blocks"]]
    assert sorted(all_blocks) == sorted(c["block_ids"]) and len(all_blocks) == len(set(all_blocks))
