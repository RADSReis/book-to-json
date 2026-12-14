"""Extracao local (sem tokens): PDF -> blocos ordenados, quadros, titulos e secoes.

O texto de cada bloco e o texto do PDF com uma unica normalizacao: quebras de linha
viram espaco e hifenizacao de fim de linha e desfeita. Todo o resto e literal.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field

import pymupdf

from .config import MAX_CHUNK_CHARS

EXCLUDED_TITLES = re.compile(r"^\s*(index|índice|indice|contents|table of contents|sum[áa]rio)\b", re.I)


def outline_excluded_pages(pdf_path: str) -> set[int]:
    """Paginas (base 1) de sumario/indice segundo o outline do proprio PDF (confiavel quando existe)."""
    doc = pymupdf.open(pdf_path)
    toc = doc.get_toc()
    pages: set[int] = set()
    for i, (lvl, title, pg) in enumerate(toc):
        if not EXCLUDED_TITLES.match(title) or pg < 1:
            continue
        end = len(doc)
        for lvl2, _, pg2 in toc[i + 1:]:
            if lvl2 <= lvl and pg2 > pg:
                end = pg2 - 1
                break
        pages.update(range(pg, end + 1))
    return pages


@dataclass
class Block:
    id: int
    page: int                # indice no PDF, base 1
    label: int | None        # pagina impressa no livro (None se desconhecida)
    bbox: tuple[float, float, float, float]
    text: str
    size: float
    bold: bool
    kind: str = "text"       # text | heading | sidebar
    level: int = 0           # nivel do titulo (1 = maior)


@dataclass
class Section:
    id: str
    path: list[str]
    block_ids: list[int] = field(default_factory=list)
    excluded: str | None = None   # motivo, se fora das entradas


# ---------------------------------------------------------------- leitura de paginas

def _join_lines(lines: list[str]) -> str:
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if not out:
            out = ln
        elif out.endswith("\u00ad"):                       # hifen suave de fim de linha
            out = out[:-1] + ln
        elif out.endswith("-") and ln[:1].islower() and len(out) > 1 and out[-2].isalpha():
            out = out[:-1] + ln
        else:
            out += " " + ln
    return out


def _page_blocks(page) -> list[dict]:
    res = []
    for b in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        if b.get("type") != 0:
            continue
        lines, sizes, chars_bold, chars = [], Counter(), 0, 0
        for ln in b["lines"]:
            txt = "".join(s["text"] for s in ln["spans"])
            lines.append(txt)
            for s in ln["spans"]:
                n = len(s["text"].strip())
                if not n:
                    continue
                sizes[round(s["size"], 1)] += n
                chars += n
                if (s["flags"] & 16) or "bold" in s["font"].lower():
                    chars_bold += n
        text = _join_lines(lines)
        if not text or not sizes:
            continue
        res.append({
            "bbox": tuple(b["bbox"]), "text": text,
            "size": sizes.most_common(1)[0][0],
            "bold": chars_bold / max(chars, 1) > 0.8,
        })
    return res


def _boxes(page) -> list[pymupdf.Rect]:
    """Retangulos que parecem quadros (preenchidos ou com borda), nao o fundo da pagina."""
    pr = page.rect
    boxes = []
    for d in page.get_drawings():
        r = d["rect"]
        if d.get("fill") is None and d.get("color") is None:
            continue
        if d.get("fill") in ((1, 1, 1), (1.0, 1.0, 1.0)) and d.get("color") is None:
            continue
        if r.width < pr.width * 0.25 or r.height < 40:
            continue
        if r.width * r.height > pr.width * pr.height * 0.85:
            continue
        boxes.append(r)
    return boxes


def _reading_order(blocks: list[dict], width: float) -> list[dict]:
    """Ordena em faixas (blocos largos e quadros separam faixas). Dentro da faixa, as colunas sao
    os intervalos horizontais que nao se sobrepoem; le-se coluna por coluna, de cima para baixo.
    Se nao ha colunas limpas (ex.: texto contornando uma ilustracao), ordena so por posicao vertical."""
    blocks = sorted(blocks, key=lambda b: (b["bbox"][1], b["bbox"][0]))
    bands, cur = [], []
    for b in blocks:
        if b["bbox"][2] - b["bbox"][0] > width * 0.6 or b.get("sidebar"):
            if cur:
                bands.append(cur)
                cur = []
            bands.append([b])
        else:
            cur.append(b)
    if cur:
        bands.append(cur)
    out = []
    for band in bands:
        cols: list[list] = []          # [x0, x1, blocos]
        for b in sorted(band, key=lambda b: b["bbox"][0]):
            if cols and b["bbox"][0] < cols[-1][1] - 2:
                cols[-1][1] = max(cols[-1][1], b["bbox"][2])
                cols[-1][2].append(b)
            else:
                cols.append([b["bbox"][0], b["bbox"][2], [b]])
        if len(cols) >= 2 and all(len(c[2]) >= 2 for c in cols):
            for c in cols:
                out += sorted(c[2], key=lambda b: b["bbox"][1])
        else:
            out += sorted(band, key=lambda b: (b["bbox"][1], b["bbox"][0]))
    return out


def _group_sidebars(blocks: list[dict], boxes: list[pymupdf.Rect]) -> list[dict]:
    """Blocos dentro do mesmo retangulo viram um unico bloco 'sidebar'."""
    groups: dict[int, list[dict]] = {}
    rest = []
    for b in blocks:
        cx, cy = (b["bbox"][0] + b["bbox"][2]) / 2, (b["bbox"][1] + b["bbox"][3]) / 2
        inside = [i for i, r in enumerate(boxes) if r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1]
        if inside:
            smallest = min(inside, key=lambda i: boxes[i].width * boxes[i].height)
            groups.setdefault(smallest, []).append(b)
        else:
            rest.append(b)
    for i, members in groups.items():
        text = " ".join(m["text"] for m in sorted(members, key=lambda m: (m["bbox"][1], m["bbox"][0])))
        if len(members) < 2 and len(text) < 150:     # celula de tabela ou caixinha trivial
            rest += members
            continue
        r = boxes[i]
        size = Counter(m["size"] for m in members).most_common(1)[0][0]
        rest.append({"bbox": (r.x0, r.y0, r.x1, r.y1), "text": text, "size": size,
                     "bold": False, "sidebar": True})
    return rest


# ---------------------------------------------------------------- documento inteiro

def extract_blocks(pdf_path: str, first: int | None = None, last: int | None = None,
                   skip_pages: set[int] | None = None) -> list[Block]:
    doc = pymupdf.open(pdf_path)
    n = len(doc)
    lo, hi = (first or 1) - 1, min(last or n, n)
    per_page: list[tuple[int, float, float, list[dict]]] = []
    for pi in range(lo, hi):
        if skip_pages and (pi + 1) in skip_pages:
            continue
        page = doc[pi]
        per_page.append((pi, page.rect.width, page.rect.height, _page_blocks(page)))

    # cabecalhos/rodapes: blocos nas margens cujo texto (com numeros trocados por #) se repete
    key = lambda t: re.sub(r"\d+", "#", t.lower().strip())
    margin: Counter = Counter()
    for _, w, h, bl in per_page:
        for b in bl:
            if b["bbox"][3] < h * 0.08 or b["bbox"][1] > h * 0.92:
                margin[key(b["text"])] += 1
    min_repeat = max(2, min(int(0.3 * len(per_page)), 8))   # rodape tipo "Capitulo N" repete poucas dezenas de vezes
    votes: Counter = Counter()
    pages_clean = []
    for pi, w, h, bl in per_page:
        keep, label = [], None
        for b in bl:
            # abas laterais com numero do capitulo (so digitos, encostadas na borda)
            if re.fullmatch(r"\d{1,3}", b["text"].strip()) and (b["bbox"][0] > w * 0.93 or b["bbox"][2] < w * 0.07):
                continue
            in_margin = b["bbox"][3] < h * 0.08 or b["bbox"][1] > h * 0.92
            if in_margin and (margin[key(b["text"])] >= min_repeat or re.fullmatch(r"\d{1,4}", b["text"].strip())):
                m = re.match(r"^(\d{1,4})\b", b["text"].strip()) or re.search(r"\b(\d{1,4})$", b["text"].strip())
                if m:
                    label = int(m.group(1))
                continue
            keep.append(b)
        if label is not None:
            votes[label - (pi + 1)] += 1
        pages_clean.append((pi, w, h, keep, label))
    offset = votes.most_common(1)[0][0] if votes else None

    sizes: Counter = Counter()
    for _, _, _, bl, _ in pages_clean:
        for b in bl:
            sizes[b["size"]] += len(b["text"])
    body = sizes.most_common(1)[0][0] if sizes else 10.0

    blocks: list[Block] = []
    for pi, w, h, bl, label in pages_clean:
        page = doc[pi]
        bl = _group_sidebars(bl, _boxes(page))
        bl = _reading_order(bl, w)
        lbl = label if label is not None else (pi + 1 + offset if offset is not None else None)
        for b in bl:
            blocks.append(Block(id=len(blocks), page=pi + 1, label=lbl, bbox=tuple(round(x, 1) for x in b["bbox"]),
                                text=b["text"], size=b["size"], bold=b["bold"],
                                kind="sidebar" if b.get("sidebar") else "text"))
    _mark_headings(blocks, body)
    return blocks


def _mark_headings(blocks: list[Block], body: float) -> None:
    cand = []
    for b in blocks:
        if b.kind != "text" or len(b.text) > 150 or b.text.rstrip().endswith((".", ":", ";", ",")):
            continue
        big = b.size >= body * 1.15
        if big or (b.bold and b.size >= body * 0.98 and len(b.text) <= 80):
            cand.append((b, big))
    # agrupa tamanhos parecidos (tolerancia 1.2pt) em poucos niveis
    clusters: list[float] = []
    for sz in sorted({b.size for b, big in cand if big}, reverse=True):
        if not clusters or clusters[-1] - sz > 1.2:
            clusters.append(sz)
    def level_of(size: float) -> int:
        for i, c in enumerate(clusters):
            if c - size <= 1.2:
                return i + 1
        return len(clusters)
    for b, big in cand:
        b.kind = "heading"
        b.level = level_of(b.size) if big else len(clusters) + 1


def build_sections(blocks: list[Block]) -> list[Section]:
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    cur: Section | None = None
    only_headings = False
    for b in blocks:
        if b.kind == "heading":
            while stack and stack[-1][0] >= b.level:
                stack.pop()
            stack.append((b.level, b.text))
            path = [t for _, t in stack]
            if cur is not None and only_headings:      # titulos seguidos: mesma secao
                cur.path = path
                cur.block_ids.append(b.id)
                continue
            cur = Section(id=f"s{len(sections):04d}", path=path, block_ids=[b.id])
            sections.append(cur)
            only_headings = True
        else:
            if cur is None:
                cur = Section(id=f"s{len(sections):04d}", path=["(inicio)"])
                sections.append(cur)
            cur.block_ids.append(b.id)
            only_headings = False
    by_id = {b.id: b for b in blocks}
    for s in sections:
        if not s.excluded and _looks_like_index(s, by_id):
            s.excluded = "parece indice remissivo"
    return sections


def _looks_like_index(s: Section, by_id: dict[int, Block]) -> bool:
    texts = [by_id[i].text for i in s.block_ids if by_id[i].kind != "heading"]
    if len(texts) < 8:
        return False
    numbered = sum(1 for t in texts if len(t) < 90 and re.search(r"\d[\d,\s-]*$", t))
    return numbered / len(texts) > 0.7


def chunk_sections(sections: list[Section], blocks: list[Block], max_chars: int = MAX_CHUNK_CHARS) -> list[dict]:
    """Divide secoes grandes em pedacos (limite de tamanho por chamada). Blocos sao atomicos."""
    by_id = {b.id: b for b in blocks}
    chunks = []
    for s in sections:
        if s.excluded:
            continue
        cur, size, part = [], 0, 0
        def flush():
            nonlocal cur, size, part
            if cur:
                part += 1
                chunks.append({"id": f"{s.id}-{part}", "section": s.id, "path": s.path, "block_ids": cur})
                cur, size = [], 0
        for bid in s.block_ids:
            n = len(by_id[bid].text)
            if cur and size + n > max_chars:
                flush()
            cur.append(bid)
            size += n
        flush()
    return chunks


def blocks_to_json(blocks: list[Block]) -> list[dict]:
    return [asdict(b) for b in blocks]


def blocks_from_json(items: list[dict]) -> list[Block]:
    out = []
    for d in items:
        d = dict(d)
        d["bbox"] = tuple(d["bbox"])
        out.append(Block(**d))
    return out
