"""Guias alcancaveis e links internos vivos. Offline: nao abre nenhum site.

Um guia que a SKILL.md nao alcanca nunca e lido durante a pesquisa, e um link quebrado
manda o agente para lado nenhum. Links externos ficam de fora de proposito: mudam sem
aviso e testa-los no CI carregaria os arquivos.
"""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
CERCA = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)


def destinos(caminho):
    """Ficheiros locais ligados por `caminho`, fora de blocos de codigo."""
    texto = CERCA.sub("", caminho.read_text(encoding="utf-8"))
    for alvo in LINK.findall(texto):
        alvo = alvo.split("#", 1)[0]
        if alvo and not re.match(r"[a-z][a-z0-9+.-]*:", alvo, re.IGNORECASE):
            yield alvo, (caminho.parent / alvo).resolve()


def documentos():
    return [RAIZ / "SKILL.md", RAIZ / "README.md", *sorted((RAIZ / "references").glob("*.md"))]


def test_links_internos_existem():
    quebrados = ["%s -> %s" % (doc.name, alvo) for doc in documentos()
                 for alvo, destino in destinos(doc) if not destino.exists()]
    assert quebrados == []


def test_todo_guia_e_alcancado_a_partir_da_skill():
    vistos, fila = set(), [RAIZ / "SKILL.md"]
    while fila:
        doc = fila.pop()
        if doc in vistos:
            continue
        vistos.add(doc)
        fila += [d for _, d in destinos(doc) if d.suffix == ".md" and d.is_file()]
    orfaos = [g.name for g in (RAIZ / "references").glob("*.md") if g.resolve() not in vistos]
    assert orfaos == []
