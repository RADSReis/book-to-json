from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config, pipeline
from .assemble import slugify


def _workdir(args) -> Path:
    return Path(args.workdir)


def cmd_extract(a):
    wd = Path(a.workdir) if a.workdir else Path("work") / slugify(a.title or Path(a.pdf).stem)
    print(json.dumps(pipeline.extract(a.pdf, wd, a.first, a.last, a.title, a.system, a.edition), indent=1))
    print(f"Estado em: {wd}")


def cmd_estimate(a):
    print(json.dumps(pipeline.estimate(_workdir(a), a.model), indent=1, ensure_ascii=False))


def cmd_run(a):
    wd = _workdir(a)
    est = pipeline.estimate(wd, a.model)
    key = "custo_sync" if a.sync else "custo_batch"
    print(json.dumps(est, indent=1, ensure_ascii=False))
    print(f"Custo estimado ({'sync' if a.sync else 'batch'}, {a.model}): US$ {est[key][a.model]}")
    if est["chunks_pendentes"] == 0:
        print("Nada pendente."); return
    if not a.yes and input("Chamar a API? [s/N] ").strip().lower() not in ("s", "sim", "y", "yes"):
        print("Cancelado."); return
    print(json.dumps(pipeline.run(wd, a.model, a.sync, not a.no_escalate, a.limit, poll_seconds=a.poll), indent=1))


def cmd_build(a):
    res = pipeline.build(_workdir(a), Path(a.out))
    print(json.dumps(res, indent=1, ensure_ascii=False))
    print(f"Escrito: {a.out}")
    if res["problemas"]:
        sys.exit(1)


def main(argv=None):
    p = argparse.ArgumentParser(prog="book-to-json", description="Livro de RPG (PDF) -> JSON pesquisavel.")
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("extract", help="Extrai blocos/secoes do PDF (local, sem custo)")
    e.add_argument("pdf"); e.add_argument("--title"); e.add_argument("--system", default="GURPS")
    e.add_argument("--edition"); e.add_argument("--workdir")
    e.add_argument("--first", type=int, help="primeira pagina do PDF (base 1)")
    e.add_argument("--last", type=int, help="ultima pagina do PDF")
    e.set_defaults(fn=cmd_extract)

    s = sub.add_parser("estimate", help="Estima tokens e custo")
    s.add_argument("workdir"); s.add_argument("--model", default=config.DEFAULT_MODEL)
    s.set_defaults(fn=cmd_estimate)

    r = sub.add_parser("run", help="Classifica as secoes com a API (pede confirmacao)")
    r.add_argument("workdir"); r.add_argument("--model", default=config.DEFAULT_MODEL)
    r.add_argument("--sync", action="store_true", help="sem lote (sem desconto, mas imediato)")
    r.add_argument("--no-escalate", action="store_true"); r.add_argument("--limit", type=int)
    r.add_argument("--poll", type=int, default=30); r.add_argument("-y", "--yes", action="store_true")
    r.set_defaults(fn=cmd_run)

    b = sub.add_parser("build", help="Monta e valida o JSON final")
    b.add_argument("workdir"); b.add_argument("--out", required=True)
    b.set_defaults(fn=cmd_build)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
