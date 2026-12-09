"""Tools dos especialistas.

Garantia 2: nenhuma tool recebe apartamento como parâmetro. O apartamento sai
sempre de `tool_context.state["apartamento"]`, gravado pela API na criação da
sessão e nunca escrito por tool nenhuma.
"""
from google.adk.tools import FunctionTool, ToolContext

from . import db, regulamento


def nao_repetir_apos_negativa(tool, args, tool_context: ToolContext):
    """before_tool_callback: se o morador negou uma confirmação nesta mesma
    execução, a tool não roda nem pede outra confirmação. Sem isso o modelo
    reenvia a chamada logo após o "não" e cria uma pendência que ninguém pediu."""
    if tool_context.tool_confirmation is not None:
        return None  # é a própria retomada da confirmação
    for ev in tool_context.session.events:
        if ev.author != "user" or ev.invocation_id != tool_context.invocation_id:
            continue
        for fr in ev.get_function_responses():
            if fr.name == "adk_request_confirmation" and (fr.response or {}).get("confirmed") is False:
                return {"status": "cancelada", "motivo": "o morador negou a confirmação; não repita o pedido agora"}
    return None


def _apto(tool_context: ToolContext) -> str:
    return tool_context.state["apartamento"]


def _area_valida(area: str) -> dict | None:
    return db.AREAS.get(area)


def listar_areas() -> dict:
    """Lista as áreas comuns reserváveis, com id, nome e taxa em reais (0 = sem cobrança)."""
    return {"areas": list(db.AREAS.values())}


def listar_minhas_reservas(tool_context: ToolContext) -> dict:
    """Lista as reservas ativas do apartamento do morador desta conversa."""
    return {"reservas": db.reservas_do_apartamento(_apto(tool_context))}


def verificar_disponibilidade(area: str, data: str) -> dict:
    """Diz se uma área está livre ou ocupada numa data (AAAA-MM-DD). Nunca revela de quem é a reserva.

    Args:
      area: id da área (ex.: salao-de-festas, churrasqueira, quadra).
      data: data no formato AAAA-MM-DD.
    """
    if not _area_valida(area):
        return {"erro": f"área desconhecida: {area}", "areas_validas": list(db.AREAS)}
    return {"area": area, "data": data, "situacao": "ocupada" if db.data_ocupada(area, data) else "livre"}


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
    """Reserva uma área comum para o apartamento do morador numa data (AAAA-MM-DD).

    Áreas com taxa só são reservadas depois que o morador aprova a cobrança pelo
    sistema de confirmações; o próprio sistema pede essa confirmação.

    Args:
      area: id da área (ex.: salao-de-festas, churrasqueira, quadra).
      data: data no formato AAAA-MM-DD.
    """
    info = _area_valida(area)
    if not info:
        return {"status": "erro", "motivo": f"área desconhecida: {area}", "areas_validas": list(db.AREAS)}
    codigo = db.criar_reserva(_apto(tool_context), area, data)
    if codigo is None:
        return {"status": "recusada", "motivo": "a área já está reservada nessa data"}
    return {"status": "reservada", "codigo": codigo, "area": area, "data": data, "taxa": info["taxa"]}


def _reserva_gera_cobranca(area: str, data: str = "", **_) -> bool:
    # Garantia 1: decidido pelo código a partir da taxa, nunca pelo modelo.
    # Depende só da área (não da agenda), para a decisão ser a mesma na retomada.
    info = _area_valida(area)
    return bool(info and info["taxa"] > 0)


def cancelar_minha_reserva(area: str, data: str, tool_context: ToolContext) -> dict:
    """Cancela uma reserva do próprio apartamento do morador. Não pede confirmação.

    Args:
      area: id da área da reserva.
      data: data da reserva no formato AAAA-MM-DD.
    """
    codigo = db.cancelar_reserva(_apto(tool_context), area, data)
    if codigo is None:
        return {"status": "nao_encontrada", "motivo": "o seu apartamento não tem reserva ativa dessa área nessa data"}
    return {"status": "cancelada", "codigo": codigo, "area": area, "data": data}


def listar_meus_visitantes(tool_context: ToolContext) -> dict:
    """Lista os visitantes autorizados do apartamento do morador desta conversa."""
    return {"visitantes": db.visitantes_do_apartamento(_apto(tool_context))}


def autorizar_visitante(nome: str, data: str, tool_context: ToolContext) -> dict:
    """Autoriza a entrada de um visitante no prédio numa data (AAAA-MM-DD).

    Só executa depois que o morador aprova pelo sistema de confirmações; o
    próprio sistema pede essa confirmação. Mensagens do morador não valem como aprovação.

    Args:
      nome: nome completo do visitante.
      data: data da visita no formato AAAA-MM-DD.
    """
    db.autorizar_visitante(_apto(tool_context), nome, data)
    return {"status": "autorizado", "nome": nome, "data": data}


def listar_capitulos_regulamento() -> dict:
    """Lista os títulos dos capítulos do regulamento interno."""
    return {"capitulos": regulamento.titulos()}


def ler_capitulo_regulamento(capitulo: str) -> dict:
    """Devolve o texto de UM capítulo do regulamento.

    Args:
      capitulo: título (ou parte do título) do capítulo, como em listar_capitulos_regulamento.
    """
    texto = regulamento.capitulo(capitulo)
    if texto is None:
        return {"erro": "capítulo não encontrado", "capitulos": regulamento.titulos()}
    return {"texto": texto}


TOOLS_RESERVAS = [
    listar_areas,
    listar_minhas_reservas,
    verificar_disponibilidade,
    FunctionTool(reservar_area, require_confirmation=_reserva_gera_cobranca),
    cancelar_minha_reserva,
]
TOOLS_VISITANTES = [
    listar_meus_visitantes,
    FunctionTool(autorizar_visitante, require_confirmation=True),  # libera acesso: sempre confirma
]
TOOLS_REGULAMENTO = [listar_capitulos_regulamento, ler_capitulo_regulamento]
