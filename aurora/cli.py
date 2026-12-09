import uvicorn

from . import db


def serve() -> None:
    uvicorn.run("aurora.api:app", host="0.0.0.0", port=8000)


def reset() -> None:
    """Restaura reservas e visitantes de dados/ e apaga as sessões."""
    db.restaurar()
    for f in db.RAIZ.glob("sessions.db*"):
        f.unlink()
    print("Dados restaurados e sessões apagadas.")
