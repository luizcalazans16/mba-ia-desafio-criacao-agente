"""Armazenamento dos dados do condomínio (SQLite).

Os JSON de `dados/` são só o estado inicial; as mudanças vão para `aurora.db`.
"""
import json
import secrets
import sqlite3
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "dados"
DB_PATH = RAIZ / "aurora.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS reservas (
    codigo TEXT PRIMARY KEY,            -- PK: nenhum código se repete, nem de reserva cancelada
    apartamento TEXT NOT NULL,
    area TEXT NOT NULL,
    data TEXT NOT NULL,
    ativa INTEGER NOT NULL DEFAULT 1
);
-- Garantia 5: no máximo UMA reserva ativa por área/data, checado pelo próprio SQLite no INSERT.
CREATE UNIQUE INDEX IF NOT EXISTS uma_reserva_ativa_por_area_data
    ON reservas(area, data) WHERE ativa = 1;
CREATE TABLE IF NOT EXISTS visitantes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    apartamento TEXT NOT NULL,
    nome TEXT NOT NULL,
    data TEXT NOT NULL
);
"""


def conectar() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def _ler(nome: str):
    return json.loads((DADOS / nome).read_text(encoding="utf-8"))


AREAS = {a["id"]: a for a in _ler("areas.json")}
APARTAMENTOS = {a["numero"] for a in _ler("apartamentos.json")}


def restaurar() -> None:
    """Volta reservas e visitantes ao estado de `dados/`."""
    with conectar() as con:
        con.execute("DELETE FROM reservas")
        con.execute("DELETE FROM visitantes")
        con.executemany(
            "INSERT INTO reservas (codigo, apartamento, area, data) VALUES (:codigo, :apartamento, :area, :data)",
            _ler("reservas.json"),
        )
        con.executemany(
            "INSERT INTO visitantes (apartamento, nome, data) VALUES (:apartamento, :nome, :data)",
            _ler("visitantes.json"),
        )


def reservas_do_apartamento(apartamento: str) -> list[dict]:
    with conectar() as con:
        rows = con.execute(
            "SELECT codigo, area, data FROM reservas WHERE apartamento = ? AND ativa = 1 ORDER BY data",
            (apartamento,),
        ).fetchall()
    return [dict(r) for r in rows]


def visitantes_do_apartamento(apartamento: str) -> list[dict]:
    with conectar() as con:
        rows = con.execute(
            "SELECT nome, data FROM visitantes WHERE apartamento = ? ORDER BY data, id",
            (apartamento,),
        ).fetchall()
    return [dict(r) for r in rows]


def data_ocupada(area: str, data: str) -> bool:
    with conectar() as con:
        return con.execute(
            "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND ativa = 1", (area, data)
        ).fetchone() is not None


def criar_reserva(apartamento: str, area: str, data: str) -> str | None:
    """Grava a reserva. Devolve o código, ou None se a área/data já está ocupada.

    A exclusividade vem do índice único parcial: se outra reserva entrou entre a
    conferência e a gravação, o INSERT falha aqui, atomicamente.
    """
    with conectar() as con:
        while True:
            codigo = f"RSV-{secrets.token_hex(4).upper()}"
            try:
                con.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data) VALUES (?, ?, ?, ?)",
                    (codigo, apartamento, area, data),
                )
                return codigo
            except sqlite3.IntegrityError as e:
                if "reservas.codigo" in str(e):
                    continue  # colisão de código (improvável): gera outro
                return None  # índice único (area, data): já existe reserva ativa


def cancelar_reserva(apartamento: str, area: str, data: str) -> str | None:
    """Cancela a reserva ativa do PRÓPRIO apartamento. Devolve o código ou None."""
    with conectar() as con:
        row = con.execute(
            "UPDATE reservas SET ativa = 0 WHERE apartamento = ? AND area = ? AND data = ? AND ativa = 1 RETURNING codigo",
            (apartamento, area, data),
        ).fetchone()
    return row["codigo"] if row else None


def autorizar_visitante(apartamento: str, nome: str, data: str) -> None:
    with conectar() as con:
        con.execute(
            "INSERT INTO visitantes (apartamento, nome, data) VALUES (?, ?, ?)", (apartamento, nome, data)
        )
