# book-to-json — decisões de projeto

Objetivo: ler um livro de RPG (PDF com camada de texto), e gerar um JSON pesquisável (por nome e por texto), com custo de tokens baixo. Sistema-alvo inicial: GURPS 4e, mas o esquema aceita regras fora do padrão.

## Decisões

1. **Entrada**: PDF com camada de texto (inclusive quadros flutuantes). Texto extraído localmente com PyMuPDF — zero tokens. Scans ficam fora da v1 (exigiriam OCR local antes).
2. **Texto literal**: o LLM nunca escreve o texto das regras. Recebe blocos numerados e devolve só faixas de IDs + metadados; o código recorta o texto. Única normalização do extrator: quebras de linha viram espaço e hifenização de fim de linha é desfeita.
3. **Esquema** (`src/book_to_json/book.schema.json`): núcleo fixo e igual para todo livro (`id, nome, tipo, papel, texto, paginas, caminho, tags, dados, referencias`).
   - `tipo` é aberto. Base GURPS: `advantage, disadvantage, skill, technique, spell, equipment, rule, table, sidebar, example`. Regras fora do padrão ganham tipos novos sem mudar o esquema.
   - `dados` é livre (`{campo: valor}`), preenchido só com o que está explícito no texto.
   - `papel` (principalmente para quadros): `regra | exemplo | opcional | nota | lore`. Na dúvida, `regra`.
   - `paginas`: `impressa` (rodapé do livro, `[ini, fim]`, pode ser `null`) e `pdf` (índice no PDF, base 1).
   - `referencias` fica vazio na v1; "veja p. 45" permanece como texto literal.
   - Tabelas: texto bruto literal, sem reconstruir linhas/colunas.
4. **Quadros (sidebars)**: detectados por retângulos desenhados no PDF; cada quadro vira uma entrada própria (`tipo: sidebar`) com página e `papel`.
5. **Fora das entradas**: cabeçalhos/rodapés repetidos, números de página, sumário e índice remissivo.
6. **Custo**: script em Python com a API da Anthropic, em lote (Batch, -50%), `effort: low`, saída estruturada, prompt de sistema fixo com `cache_control`. Modelo padrão `claude-haiku-5-5`; chunks inválidos são repetidos uma vez com `claude-sonnet-5-5`; o que ainda falhar vai para `pendencias` no JSON. Não se usa a Files API (o PDF inteiro como entrada custaria texto + imagem de cada página).
   Preços em `config.py` (USD/1M tokens) — conferir antes de confiar na estimativa. Meta: < US$ 3 por livro (estimativa de ordem de grandeza: bem abaixo de US$ 1 para ~1M tokens de entrada em lote com Haiku).
7. **Retomada**: cada etapa grava em `work/<livro>/`. Mudou o prompt? Incremente `PROMPT_VERSION` em `config.py` e só os chunks afetados são refeitos. `run` mostra a estimativa e pede confirmação antes de chamar a API.
8. **Verificação** (`build`): esquema JSON, literalidade (texto da entrada == texto dos blocos) e cobertura (todo bloco fora de seção excluída/pendente em exatamente uma entrada).
9. **Copyright**: livros ficam em `books/`, ignorado pelo git; os testes usam um PDF minúsculo gerado por código.

## Fluxo

```
book-to-json extract books/livro.pdf --title "GURPS Basic Set" --first 1 --last 40   # teste com um capítulo
book-to-json estimate work/gurps-basic-set
book-to-json run work/gurps-basic-set            # pede confirmação; --sync para sem lote
book-to-json build work/gurps-basic-set --out out/livro.json
```

Requer `ANTHROPIC_API_KEY` (ou `ant auth login`).

## Fora do escopo da v1 (próximos passos)

- Resolver remissões ("veja p. 45") em `referencias`.
- Reconstruir tabelas.
- OCR para PDFs escaneados.
- Vocabulário fechado de tags por sistema.
- Medir no livro real: tamanho em tokens (500 páginas ≈ 250–400 mil tokens esperados, não 1 milhão) e taxa de chunks inválidos.

## Resultado medido (GURPS 4e Módulo Básico, 576 páginas)

- 3.943 entradas, 0 pendências, 0 problemas de esquema/literalidade/cobertura; 38 capítulos/partes do outline do PDF.
- Uma rodada completa (1.089 chunks) custou cerca de US$ 0,5 (lote Haiku 5.5 + repetições). O custo real da saída ficou ~0,7 token por token de entrada (`OUTPUT_RATIO`).
- ~6% dos chunks vieram inválidos na 1ª chamada; quase todos resolvidos repetindo com o Haiku, poucos com o Sonnet. O erro típico (fronteira repetida em duas entradas) é reparado por código em `assemble.py`.
- Sumário/índice são excluídos pelo outline do PDF (`outline_excluded_pages`); sem outline, vale só a heurística de página de índice.
- Lições do livro real: rodapé que muda por capítulo precisa de limiar absoluto de repetição; texto contornando ilustração exige ordem de leitura por colunas limpas; hifens suaves (U+00AD) quebram palavras.
- Limitações conhecidas: tabelas misturadas com texto vizinho, tipos inventados pelo modelo (normalizados por `TYPE_ALIASES`), `caminho` por tamanho de fonte é irregular (use `capitulo`, que vem do outline).
