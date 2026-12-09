# Residencial Aurora — assistente virtual (Google ADK)

API em Python (FastAPI + Google ADK 2.16.0) do assistente dos moradores do Residencial Aurora.
O modelo conduz a conversa; as regras críticas estão no código.

## Arquitetura

```
POST /sessoes/{id}/mensagens ─┐
POST /sessoes/{id}/confirmacoes ─► Runner (App "residencial_aurora", SqliteSessionService: sessions.db)
                                     │
                                     ▼
                         assistente_aurora  (agente principal, sem tools de dados)
                           ├── reservas    (sub-agente, transferência)  ─► tools de reservas ─┐
                           ├── visitantes  (sub-agente, transferência)  ─► tools de visitantes ┤─► aurora.db (SQLite)
                           └── regulamento (AgentTool, contexto isolado) ─► tools de capítulo ─► dados/regulamento.md
```

| Agente | Responsabilidade | Como é acionado | Por quê |
|---|---|---|---|
| `assistente_aurora` | Conversa com o morador e encaminha cada pedido. Não lê nem grava dados e não tem o regulamento nas instruções. | É o `root_agent` do `App`. | Ponto único de entrada; mantém o prompt principal pequeno. |
| `reservas` | Listar áreas, ver disponibilidade, listar/cancelar as próprias reservas, reservar. | `sub_agents` do principal (transferência). | Precisa conversar com o morador e pedir confirmação de cobrança. Como sub-agente, o pedido de confirmação fica na sessão do morador com ele como autor, e o Runner devolve a resposta da confirmação a ele. |
| `visitantes` | Listar e autorizar visitantes. | `sub_agents` do principal (transferência). | Mesmo motivo: autorizar visitante sempre exige confirmação, que precisa voltar a esse agente. |
| `regulamento` | Ler só o capítulo do assunto e responder a dúvida. | `AgentTool` do principal. | Roda numa sessão em memória separada: o texto do capítulo fica lá dentro; para a sessão do morador volta só a resposta curta (Garantia 4). |

Os especialistas têm `disallow_transfer_to_peers=True`: quando o assunto muda, voltam para o principal, que redistribui.
Código: [aurora/agents.py](aurora/agents.py), tools em [aurora/tools.py](aurora/tools.py), dados em [aurora/db.py](aurora/db.py), API em [aurora/api.py](aurora/api.py).

Armazenamento:
- `aurora.db` (SQLite): reservas e visitantes. Os JSON de `dados/` são só o estado inicial e nunca são alterados.
- `sessions.db` (SQLite, `SqliteSessionService` do ADK): sessões e eventos.

## Garantias

### 1. Cobrança ou acesso só com confirmação

- [aurora/tools.py](aurora/tools.py): `FunctionTool(reservar_area, require_confirmation=_reserva_gera_cobranca)` e `FunctionTool(autorizar_visitante, require_confirmation=True)`. `_reserva_gera_cobranca` decide pela `taxa` da área em `dados/areas.json`: quadra (taxa 0) não pede confirmação; salão e churrasqueira pedem. Visitante sempre pede.
- Com `require_confirmation`, o próprio ADK não executa a função: grava um `adk_request_confirmation` na sessão e para. A função só roda quando chega um `FunctionResponse` com `confirmed: true` para aquele id; com `false`, o ADK devolve "rejected" e nada é gravado.
- [aurora/tools.py](aurora/tools.py) `nao_repetir_apos_negativa` (`before_tool_callback` dos especialistas): depois de um "não", a tool não roda nem pede nova confirmação na mesma execução. Sem isso o modelo reenviava a chamada logo após a negativa e criava uma pendência que o morador não pediu.
- [aurora/api.py](aurora/api.py): `_pendentes()` lista os `adk_request_confirmation` da sessão sem resposta (é o `confirmacoes_pendentes`, com `acao` = nome da tool e `detalhes` = argumentos, ex. `area`/`data` ou `nome`/`data`). `responder_confirmacao()` só aceita um `id` que está em `_pendentes()` daquela sessão; qualquer outro (inexistente, de outra sessão ou já respondido) recebe `409` antes de chamar o Runner. Uma mensagem nova enviada com confirmação em aberto descarta essa confirmação (`confirmacoes_descartadas` no state da sessão, em `enviar_mensagem()`): ela some da lista, passa a receber `409` e nunca executa. Um lock por sessão serializa mensagens e confirmações.

Não depende do modelo: escrever "já confirmei" na conversa não gera `FunctionResponse` de confirmação; só a rota de confirmações gera.

### 2. Cada sessão pertence a um apartamento

- [aurora/api.py](aurora/api.py) `criar_sessao()`: o apartamento é gravado uma vez em `state["apartamento"]`. Nenhuma rota nem tool o altera depois.
- [aurora/tools.py](aurora/tools.py): nenhuma tool tem parâmetro de apartamento; todas usam `_apto(tool_context)`, que lê `tool_context.state["apartamento"]`.
- [aurora/db.py](aurora/db.py): `cancelar_reserva()` filtra `WHERE apartamento = ?` no próprio `UPDATE`; `verificar_disponibilidade` devolve só `livre`/`ocupada`; `reservar_area` em data ocupada devolve só "já está reservada". Nenhuma tool devolve código, nome ou apartamento de outra unidade, então o modelo não tem esses dados para vazar.

### 3. Nada se perde no reinício

- [aurora/api.py](aurora/api.py): `SqliteSessionService(str(SESSIONS_DB))` guarda sessões e eventos em `sessions.db`.
- [aurora/db.py](aurora/db.py): reservas e visitantes em `aurora.db`. Subir a API não restaura nada; só `aurora-reset` faz isso.
- Testado: confirmação pendente criada num processo e aprovada em outro, depois de reiniciar.

### 4. O regulamento é consultado, não carregado

- [aurora/agents.py](aurora/agents.py): a instrução de `assistente_aurora` não contém o regulamento; ele chama `AgentTool(agent=regulamento_agent)`.
- O `AgentTool` executa o `regulamento` num Runner próprio com `InMemorySessionService`: as chamadas `listar_capitulos_regulamento`/`ler_capitulo_regulamento` e o texto do capítulo ficam nessa sessão descartável. Na sessão do morador entram só a chamada `regulamento(request=...)` e a resposta curta.
- [aurora/regulamento.py](aurora/regulamento.py): o arquivo é fatiado por capítulo (`## Capítulo ...`) e `ler_capitulo_regulamento` devolve um único capítulo, então mesmo o especialista nunca recebe capítulos de outros assuntos.

### 5. Dois moradores, uma reserva

- [aurora/db.py](aurora/db.py), `SCHEMA`: `CREATE UNIQUE INDEX uma_reserva_ativa_por_area_data ON reservas(area, data) WHERE ativa = 1`.
- `criar_reserva()` faz o `INSERT` direto; se outra reserva ativa entrou antes, o SQLite rejeita o `INSERT` (`IntegrityError`) e a função devolve `None`, que a tool transforma em `{"status": "recusada"}`: resposta normal, `200`. A exclusividade vale no instante da gravação, não numa conferência anterior.
- Códigos: `RSV-` + 8 hex aleatórios, `codigo` é `PRIMARY KEY` e reservas canceladas não são apagadas (`ativa = 0`), então nenhum código se repete.

## Como rodar

Pré-requisitos: [uv](https://docs.astral.sh/uv/) e uma chave do Google AI Studio.

1. Copie `.env.example` para `.env` e preencha:
   - `GOOGLE_API_KEY`: sua chave do Google AI Studio.
   - `GOOGLE_GENAI_USE_VERTEXAI=FALSE`.
   - `GEMINI_MODEL` (opcional): modelo dos agentes; padrão `gemini-3.5-flash-lite` (o fluxo do avaliador foi validado com ele; no plano gratuito o `gemini-3.5-flash` só permite 20 requisições por dia, menos do que o fluxo precisa). Há retentativas automáticas em 429/503.
2. Instale:

```bash
uv sync
```

3. Restaure os dados (reservas e visitantes de `dados/`; também apaga as sessões):

```bash
uv run aurora-reset
```

4. Suba a API em `http://localhost:8000`:

```bash
uv run aurora-api
```

Nenhum serviço externo é necessário: os dois bancos são arquivos SQLite na raiz do projeto, fora do Git.
