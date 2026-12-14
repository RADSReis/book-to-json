"""Configuracao: modelos, precos e limites. Tudo sobrescrevivel pela CLI."""

# Precos em USD por 1M de tokens (API padrao). Conferir em https://docs.claude.com antes de confiar.
PRICES = {
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50},   # ate 100K tokens de prompt
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00},
}
BATCH_DISCOUNT = 0.5

DEFAULT_MODEL = "claude-haiku-5-5"
ESCALATION_MODEL = "claude-sonnet-5-5"

CHARS_PER_TOKEN = 3.5          # estimativa conservadora, sem chamar a API
OUTPUT_RATIO = 0.7             # medido: ~0.7 token de saida por token de entrada (metadados por entrada)
MAX_CHUNK_CHARS = 24000        # ~7k tokens por chamada
MAX_BLOCK_CHARS_IN_PROMPT = 1000  # blocos longos sao truncados SO no prompt, nunca na saida

# Valores aceitos (o campo "tipo" e aberto; estes sao a base GURPS)
BASE_TYPES = [
    "advantage", "disadvantage", "skill", "technique", "spell", "equipment",
    "rule", "table", "sidebar", "example",
]
ROLES = ["regra", "exemplo", "opcional", "nota", "lore"]

PROMPT_VERSION = "1"
