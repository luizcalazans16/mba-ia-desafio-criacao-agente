"""Acesso ao regulamento por capítulo, para nunca carregar o texto inteiro."""
import re

from .db import DADOS

_TEXTO = (DADOS / "regulamento.md").read_text(encoding="utf-8")
# {"Capítulo IV: Piscina": "## Capítulo IV: Piscina\n..."}
CAPITULOS = {
    m.group(1).strip(): m.group(0).strip()
    for m in re.finditer(r"^## (.+?)$.*?(?=^## |\Z)", _TEXTO, re.M | re.S)
}


def titulos() -> list[str]:
    return list(CAPITULOS)


def capitulo(titulo: str) -> str | None:
    alvo = titulo.strip().lower()
    for t, texto in CAPITULOS.items():
        if alvo == t.lower():
            return texto
    for t, texto in CAPITULOS.items():  # "piscina", "Capítulo IV"
        if alvo in t.lower():
            return texto
    return None
