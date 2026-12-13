"""Prompt, schema de saida e chamadas a API (sincrona e em lote).

O modelo NUNCA devolve o texto das regras: so faixas de IDs de blocos + metadados.
"""
from __future__ import annotations

import json
import time

from . import config
from .extract import Block

SYSTEM = f"""Voce organiza livros de RPG (foco em GURPS) em entradas pesquisaveis.
Voce recebe UMA parte de um livro como blocos numerados e deve dividi-la em entradas.

Regras:
- Cada bloco deve pertencer a exatamente UMA entrada. Nao deixe blocos de fora e nao repita blocos.
- Uma entrada e uma faixa continua de blocos (bloco_inicio ate bloco_fim, inclusive), em ordem.
- Blocos marcados "quadro" (sidebar) sao SEMPRE entradas proprias (bloco_inicio = bloco_fim = o id do quadro),
  mesmo quando estao no meio do texto de outra regra. A faixa de uma entrada comum pode atravessar um quadro:
  o quadro e ignorado nessa faixa.
- Titulos (marcados "titulo") entram na entrada que eles abrem. Titulo sem conteudo proprio entra na entrada seguinte.
- Texto introdutorio ou narrativo sem regra vira uma entrada com tipo "rule" e papel "lore" ou "nota".
- "nome": o nome da regra/item como o livro o chama (use o titulo quando houver).
- "tipo": preferencialmente um de {config.BASE_TYPES}. Se nada servir, invente um tipo curto em ingles minusculo
  (ex.: "combat_maneuver"). Quadros usam "sidebar", salvo se claramente outra coisa.
- "papel": um de {config.ROLES}. Quadros de exemplo = "exemplo"; regra variante = "opcional";
  comentario do autor = "nota". NA DUVIDA, use "regra".
- "tags": 0 a 6 palavras curtas em portugues, minusculas.
- "dados": so campos EXPLICITOS no texto (ex.: custo em pontos, nivel de dificuldade, pre-requisitos, atributo base).
  Nao invente. Lista vazia se nao houver.
- Os textos dos blocos podem estar cortados com "[...]" apenas para economizar espaco; ignore o corte.
Responda somente no formato JSON pedido."""

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "entradas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "nome": {"type": "string"},
                    "tipo": {"type": "string"},
                    "papel": {"type": "string", "enum": config.ROLES},
                    "bloco_inicio": {"type": "integer"},
                    "bloco_fim": {"type": "integer"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "dados": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"campo": {"type": "string"}, "valor": {"type": "string"}},
                            "required": ["campo", "valor"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["nome", "tipo", "papel", "bloco_inicio", "bloco_fim", "tags", "dados"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["entradas"],
    "additionalProperties": False,
}


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: int(limit * 0.75)] + " [...] " + text[-int(limit * 0.2):]


def build_user_message(chunk: dict, by_id: dict[int, Block], max_block_chars: int = config.MAX_BLOCK_CHARS_IN_PROMPT) -> str:
    lines = ["Caminho: " + " > ".join(chunk["path"]), "Blocos:"]
    for bid in chunk["block_ids"]:
        b = by_id[bid]
        tag = {"sidebar": "quadro", "heading": "titulo"}.get(b.kind, "")
        pg = f"p.{b.label}" if b.label is not None else f"pdf{b.page}"
        meta = ", ".join(x for x in (tag, pg) if x)
        lines.append(f"[{bid}] ({meta}) {_clip(b.text, max_block_chars)}")
    return "\n".join(lines)


def request_params(user_message: str, model: str, max_tokens: int = 8000) -> dict:
    return {
        "model": model,
        "max_tokens": max_tokens,
        "system": [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user_message}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
    }


def estimate_tokens(chars: int) -> int:
    return int(chars / config.CHARS_PER_TOKEN)


def estimate_cost(in_tokens: int, out_tokens: int, model: str, batch: bool = True) -> float:
    p = config.PRICES[model]
    cost = in_tokens / 1e6 * p["in"] + out_tokens / 1e6 * p["out"]
    return cost * (config.BATCH_DISCOUNT if batch else 1.0)


def parse_response(message) -> tuple[dict | None, dict, str | None]:
    """-> (json, usage, erro)"""
    usage = {"in": message.usage.input_tokens, "out": message.usage.output_tokens,
             "cache_read": getattr(message.usage, "cache_read_input_tokens", 0) or 0}
    if message.stop_reason == "refusal":
        return None, usage, "refusal"
    if message.stop_reason == "max_tokens":
        return None, usage, "max_tokens"
    text = "".join(getattr(b, "text", "") for b in message.content if b.type == "text")
    try:
        return json.loads(text), usage, None
    except json.JSONDecodeError as e:
        return None, usage, f"json: {e}"


def client():
    import anthropic
    return anthropic.Anthropic()


def call_sync(params: dict):
    """Uma chamada normal (sem desconto de lote). Usa streaming-safe: max_tokens baixo, entao nao precisa."""
    return client().messages.create(**params)


def run_batch(requests: list[dict], poll_seconds: int = 30, on_created=None, existing_id: str | None = None):
    """requests: [{custom_id, params}]. Devolve {custom_id: (message|None, erro|None)}."""
    c = client()
    if existing_id:
        batch_id = existing_id
    else:
        batch = c.messages.batches.create(requests=requests)
        batch_id = batch.id
        if on_created:
            on_created(batch_id)
    while True:
        b = c.messages.batches.retrieve(batch_id)
        if b.processing_status == "ended":
            break
        time.sleep(poll_seconds)
    out = {}
    for r in c.messages.batches.results(batch_id):
        if r.result.type == "succeeded":
            out[r.custom_id] = (r.result.message, None)
        else:
            out[r.custom_id] = (None, r.result.type)
    return out
