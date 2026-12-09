"""API HTTP do assistente (contrato do enunciado)."""
import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException  # noqa: E402
from google.adk.apps import App  # noqa: E402
from google.adk.runners import Runner  # noqa: E402
from google.adk.sessions.sqlite_session_service import SqliteSessionService  # noqa: E402
from google.genai import types  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from . import db  # noqa: E402
from .agents import root_agent  # noqa: E402

APP_NAME = "residencial_aurora"
USER_ID = "morador"  # o apartamento vive no state da sessão, não no user_id
CONFIRMACAO = "adk_request_confirmation"
DESCARTADAS = "confirmacoes_descartadas"
SESSIONS_DB = db.RAIZ / "sessions.db"

session_service = SqliteSessionService(str(SESSIONS_DB))  # Garantia 3: sessões em disco
runner = Runner(app=App(name=APP_NAME, root_agent=root_agent), session_service=session_service)
_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)  # uma execução por sessão por vez


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.conectar().close()  # garante o schema
    yield


app = FastAPI(title="Residencial Aurora", lifespan=lifespan)


class NovaSessao(BaseModel):
    apartamento: str


class Mensagem(BaseModel):
    texto: str


class Confirmacao(BaseModel):
    id: str
    confirmado: bool


async def _sessao(session_id: str):
    s = await session_service.get_session(app_name=APP_NAME, user_id=USER_ID, session_id=session_id)
    if s is None:
        raise HTTPException(404, "sessão não encontrada")
    return s


def _pendentes(sessao) -> list[dict]:
    """Confirmações pedidas pelo ADK (adk_request_confirmation) ainda sem resposta."""
    pedidas, respondidas = {}, set()
    for ev in sessao.events:
        for fc in ev.get_function_calls():
            if fc.name == CONFIRMACAO and fc.id:
                pedidas[fc.id] = fc
        for fr in ev.get_function_responses():
            if fr.name == CONFIRMACAO and fr.id:
                respondidas.add(fr.id)
    out = []
    descartadas = set(sessao.state.get(DESCARTADAS, []))
    for fc_id, fc in pedidas.items():
        if fc_id in respondidas or fc_id in descartadas:
            continue
        original = (fc.args or {}).get("originalFunctionCall", {})
        out.append({"id": fc_id, "acao": original.get("name"), "detalhes": original.get("args", {})})
    return out


async def _executar(session_id: str, conteudo: types.Content, state_delta: dict | None = None) -> dict:
    textos = []
    async for ev in runner.run_async(
        user_id=USER_ID, session_id=session_id, new_message=conteudo, state_delta=state_delta
    ):
        if ev.author != "user" and ev.content and ev.content.parts and not ev.partial:
            textos += [p.text for p in ev.content.parts if p.text and not p.thought]
    sessao = await _sessao(session_id)
    return {"resposta": "\n".join(textos).strip(), "confirmacoes_pendentes": _pendentes(sessao)}


@app.post("/sessoes", status_code=201)
async def criar_sessao(body: NovaSessao):
    # Garantia 2: o apartamento é gravado uma única vez aqui; as tools leem daqui.
    s = await session_service.create_session(
        app_name=APP_NAME, user_id=USER_ID, state={"apartamento": body.apartamento}
    )
    return {"session_id": s.id}


@app.post("/sessoes/{session_id}/mensagens")
async def enviar_mensagem(session_id: str, body: Mensagem):
    await _sessao(session_id)
    async with _locks[session_id]:
        sessao = await _sessao(session_id)
        msg = types.Content(role="user", parts=[types.Part(text=body.texto)])
        # Uma mensagem nova abandona as confirmações em aberto: elas saem da lista e
        # passam a receber 409. Nada é executado (nem sem confirmação, nem depois).
        abertas = [p["id"] for p in _pendentes(sessao)]
        delta = {DESCARTADAS: sessao.state.get(DESCARTADAS, []) + abertas} if abertas else None
        return await _executar(session_id, msg, delta)


@app.post("/sessoes/{session_id}/confirmacoes")
async def responder_confirmacao(session_id: str, body: Confirmacao):
    await _sessao(session_id)
    async with _locks[session_id]:
        # Garantia 1: só aceita id pendente NESTA sessão; respondida/inexistente -> 409.
        if body.id not in {p["id"] for p in _pendentes(await _sessao(session_id))}:
            raise HTTPException(409, "não existe confirmação pendente com esse id nesta sessão")
        resposta = types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        id=body.id, name=CONFIRMACAO, response={"confirmed": body.confirmado}
                    )
                )
            ],
        )
        return await _executar(session_id, resposta)


@app.get("/sessoes/{session_id}/eventos")
async def eventos(session_id: str):
    s = await _sessao(session_id)
    return [ev.model_dump(mode="json", by_alias=True, exclude_none=True) for ev in s.events]


@app.get("/apartamentos/{numero}/reservas")
def reservas(numero: str):
    return db.reservas_do_apartamento(numero)


@app.get("/apartamentos/{numero}/visitantes")
def visitantes(numero: str):
    return db.visitantes_do_apartamento(numero)
