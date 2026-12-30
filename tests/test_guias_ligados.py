"""Guias alcancaveis e links internos vivos. Offline: nao abre nenhum site.

Um guia que a SKILL.md nao alcanca nunca e lido durante a pesquisa, e um link quebrado
manda o agente para lado nenhum. Ficam de fora de proposito os links externos (mudam sem
aviso, e testa-los no CI carregaria os arquivos) e as ancoras de secao (#...).
"""
import re
from pathlib import Path
from urllib.parse import unquote

import pytest

RAIZ = Path(__file__).resolve().parents[1]
CODIGO = re.compile(r"^(```|~~~).*?^\1|`[^`\n]+`", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"""(!?)\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+["'][^)]*)?\)""")
ESQUEMA = re.compile(r"[a-z][a-z0-9+.-]*:", re.IGNORECASE)


def destinos(texto, pasta, raiz=RAIZ):
    """(alvo, ficheiro, navegavel) de cada link local, fora de codigo. Nada sai de `raiz`."""
    for imagem, alvo in LINK.findall(CODIGO.sub("", texto)):
        caminho = unquote(alvo.split("#", 1)[0])
        if not caminho or ESQUEMA.match(caminho):
            continue
        # Antes de tocar no disco: "//servidor/x" seria lido pela rede no Windows.
        assert not caminho.startswith(("/", "\\")), "caminho absoluto: " + alvo
        destino = (pasta / caminho).resolve()
        assert destino.is_relative_to(raiz), "link sai do repositorio: " + alvo
        yield alvo, destino, not imagem


def ligados(doc):
    return destinos(doc.read_text(encoding="utf-8"), doc.parent)


def guias():
    return sorted((RAIZ / "references").rglob("*.md"))


def test_links_internos_existem():
    documentos = [RAIZ / "SKILL.md", RAIZ / "README.md", *guias()]
    quebrados = ["%s -> %s" % (doc.name, alvo) for doc in documentos
                 for alvo, destino, _ in ligados(doc) if not destino.exists()]
    assert quebrados == []


def test_todo_guia_e_alcancado_a_partir_da_skill():
    assert guias(), "nenhum guia em references/"
    vistos, fila = set(), [RAIZ / "SKILL.md"]
    while fila:
        doc = fila.pop()
        if doc in vistos:
            continue
        vistos.add(doc)
        fila += [d for _, d, navegavel in ligados(doc)
                 if navegavel and d.suffix == ".md" and d.is_file()]
    assert [g.name for g in guias() if g.resolve() not in vistos] == []


def test_leitor_de_links():
    texto = ('[a](x.md "Titulo") [b](meu%20guia.md#s) ![c](y.md) `[d](nao.md)` [e](https://z.pt/f.md)\n'
             "~~~\n[g](nao.md)\n~~~\n```\n[h](nao.md)\n```\n[i](#s)\n")
    assert [(d.name, n) for _, d, n in destinos(texto, RAIZ)] == [
        ("x.md", True), ("meu guia.md", True), ("y.md", False)]


@pytest.mark.parametrize("alvo", ["../fora.md", "//servidor/x.md", "/x.md", "\\\\servidor\\x.md"])
def test_link_nao_sai_do_repositorio(alvo):
    with pytest.raises(AssertionError):
        list(destinos("[a](%s)" % alvo, RAIZ))
