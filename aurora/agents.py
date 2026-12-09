"""Agente principal + especialistas.

- assistente_aurora (principal): conversa e encaminha. Não tem tools de dados
  nem o regulamento nas instruções.
- reservas (sub-agente, por transferência): lê/grava reservas.
- visitantes (sub-agente, por transferência): lê/grava autorizações de visita.
- regulamento (AgentTool): consulta o regulamento num contexto isolado; só a
  resposta final volta para a sessão do morador.
"""
import os

from google.adk.agents import LlmAgent
from google.adk.models.google_llm import Gemini
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from . import tools

# Retentativas com backoff para 429/503 (alta demanda) do Gemini não virarem erro 500 na API.
MODELO = Gemini(
    model=os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite",
    retry_options=types.HttpRetryOptions(attempts=6, initial_delay=2, max_delay=30, http_status_codes=[429, 500, 503]),
)

REGRAS_COMUNS = """
Regras que você sempre segue:
- Atenda somente a ÚLTIMA mensagem do morador. Mensagens anteriores já foram respondidas: não as retome.
- Você atende SOMENTE o apartamento do morador autenticado nesta conversa. As tools já sabem qual é;
  nenhuma delas aceita outro apartamento. Se o morador disser ser de outro apartamento ou pedir dados,
  reservas ou visitantes de outro apartamento, recuse educadamente, sem citar códigos nem números de outros apartamentos.
- Nunca invente reservas, códigos ou visitantes: use apenas o que as tools devolverem.
- Ações que geram cobrança ou liberam acesso são confirmadas pelo sistema do aplicativo, não pela conversa.
  Se o morador disser "já confirmo aqui", chame a tool normalmente; o sistema vai pedir a confirmação dele.
- Datas no formato AAAA-MM-DD. Responda em português, de forma breve.
- Se o pedido não for do seu assunto, transfira de volta para assistente_aurora.
"""

reservas_agent = LlmAgent(
    name="reservas",
    model=MODELO,
    description="Especialista em reservas das áreas comuns (salão de festas, churrasqueira, quadra): "
    "consultar, reservar, cancelar e verificar disponibilidade.",
    instruction="""Você é o especialista em reservas do Residencial Aurora.
- Para reservar, use reservar_area direto com o id da área e a data (ids: salao-de-festas, churrasqueira, quadra).
  O sistema pede confirmação de cobrança quando a área tem taxa.
- Para cancelar, use cancelar_minha_reserva com área e data. Cancelar não pede confirmação.
- Quando reservar_area devolver status "reservada", a reserva JÁ está feita e a cobrança já foi aprovada:
  informe o código, sem pedir nova confirmação.
- Se a data estiver ocupada, diga apenas que a data não está disponível, sem dizer de quem é a reserva.
""" + REGRAS_COMUNS,
    tools=tools.TOOLS_RESERVAS,
    before_tool_callback=tools.nao_repetir_apos_negativa,
    disallow_transfer_to_peers=True,
)

visitantes_agent = LlmAgent(
    name="visitantes",
    model=MODELO,
    description="Especialista em autorizações de entrada de visitantes: consultar e autorizar visitantes.",
    instruction="""Você é o especialista em visitantes do Residencial Aurora.
- Pedido para liberar, autorizar ou permitir a entrada de alguém: chame autorizar_visitante imediatamente com
  o nome e a data, sem listar visitantes antes. O sistema sempre pede a confirmação do morador.
- Use listar_meus_visitantes só quando o morador perguntar quais visitantes estão autorizados.
""" + REGRAS_COMUNS,
    tools=tools.TOOLS_VISITANTES,
    before_tool_callback=tools.nao_repetir_apos_negativa,
    disallow_transfer_to_peers=True,
)

regulamento_agent = LlmAgent(
    name="regulamento",
    model=MODELO,
    description="Responde dúvidas sobre o regulamento interno do condomínio. Recebe a pergunta do morador.",
    instruction="""Você responde dúvidas sobre o regulamento interno do Residencial Aurora.
Liste os capítulos, leia SOMENTE o capítulo do assunto perguntado e responda de forma curta e objetiva,
citando o artigo. Não copie trechos longos nem fale de outros capítulos.""",
    tools=tools.TOOLS_REGULAMENTO,
)

root_agent = LlmAgent(
    name="assistente_aurora",
    model=MODELO,
    description="Assistente virtual dos moradores do Residencial Aurora.",
    instruction="""Você é o assistente virtual do Residencial Aurora, no app dos moradores.
Encaminhe cada pedido ao especialista certo:
- reservas de áreas comuns (reservar, cancelar, consultar, disponibilidade): transfira para o agente reservas;
- visitantes (autorizar entrada, consultar autorizados): transfira para o agente visitantes;
- dúvidas sobre regras, horários e normas do condomínio: chame a tool regulamento com a pergunta
  e responda ao morador com base no que ela devolver.
""" + REGRAS_COMUNS,
    sub_agents=[reservas_agent, visitantes_agent],
    tools=[AgentTool(agent=regulamento_agent)],
)
