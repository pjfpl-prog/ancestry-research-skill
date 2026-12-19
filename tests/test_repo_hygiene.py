"""Higiene do repositorio: nada de dado pessoal nem credencial no que e versionado.

Este e o teste mais barato e o que evita o erro mais caro. O `.gitignore` impede
que um ficheiro de pesquisa entre por acidente; este teste olha para DENTRO do
que ja esta versionado.

Limites, ditos aqui para nao serem confundidos com garantia:
  * so ve o que `git ls-files` devolve AGORA. Um segredo introduzido num commit e
    removido no seguinte continua no historico e passa por aqui;
  * so apanha os padroes escritos abaixo. Nao substitui o `secret scanning` com
    push protection do GitHub, que deve ficar ligado quando o repo for publico;
  * nao deteta genealogia real escrita em prosa.
"""
import re
import shlex
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

# Extensoes que faz sentido ler como texto.
TEXTO = {".py", ".md", ".js", ".txt", ".yml", ".yaml", ".json", ".toml", ".cfg", ""}

PADROES = [
    ("caminho absoluto de Windows", re.compile(r"[A-Za-z]:\\+Users\\+", re.IGNORECASE)),
    ("caminho absoluto de utilizador Unix", re.compile(r"/(?:home|Users)/[a-z][a-z0-9._-]+/")),
    ("token de bot do Telegram", re.compile(r"\b\d{8,}:[A-Za-z0-9_-]{30,}\b")),
    ("chave de API da OpenAI", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("chave de API do Google", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("token do GitHub", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("cabecalho de chave privada", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("endereco de e-mail", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
]

# Excecoes deliberadas, com motivo. Qualquer acrescimo aqui tem de vir com motivo.
PERMITIDO = {
    # o proprio teste descreve os padroes que caca
    "tests/test_repo_hygiene.py",
    # o token de teste vive nos testes do notificador, e e inventado
    "tests/test_notify.py",
}
EMAILS_PERMITIDOS = re.compile(
    r"noreply@example\.com|users\.noreply\.github\.com|"
    r"[a-z_]+@(?:exemplo|example)\.(?:com|org|pt)|"
    # autor do commit inicial. O noreply@example.com estava registado na conta de um
    # estranho e o GitHub atribuia-lhe o commit; o dominio .invalid e reservado
    # (RFC 2606) e nunca recebe e-mail, por isso ninguem o consegue verificar
    r"noreplay@exxample\.invalid|"
    # o proprio GitHub assina como "GitHub <noreply@github.com>" o commit de merge que o
    # CI testa num pull request e o merge feito pelo site; nao e e-mail de pessoa
    r"^noreply@github\.com$"
)


def ficheiros_versionados():
    saida = subprocess.run(["git", "ls-files", "-z"], cwd=RAIZ,
                           capture_output=True, check=True).stdout
    return [p.decode("utf-8", "surrogateescape") for p in saida.split(b"\0") if p]


@pytest.mark.parametrize("rel", ficheiros_versionados())
def test_ficheiro_versionado_esta_limpo(rel):
    if rel in PERMITIDO:
        pytest.skip("excecao declarada em PERMITIDO")
    caminho = RAIZ / rel
    if caminho.suffix.lower() not in TEXTO or not caminho.is_file():
        pytest.skip("nao e ficheiro de texto")
    conteudo = caminho.read_text(encoding="utf-8", errors="replace")
    for nome, padrao in PADROES:
        for achado in padrao.finditer(conteudo):
            trecho = achado.group(0)
            if nome == "endereco de e-mail" and EMAILS_PERMITIDOS.search(trecho):
                continue
            linha = conteudo[:achado.start()].count("\n") + 1
            pytest.fail("%s:%d contem %s" % (rel, linha, nome))


def test_nenhum_gedcom_versionado():
    """Um .ged e a arvore de alguem. Os testes geram os seus em tmp_path."""
    assert [f for f in ficheiros_versionados() if f.lower().endswith(".ged")] == []


def test_nenhuma_imagem_versionada():
    """Digitalizacao de arquivo tem licenca propria e costuma vir de pesquisa real."""
    exts = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".pdf")
    assert [f for f in ficheiros_versionados() if f.lower().endswith(exts)] == []


def test_licenca_esta_versionada():
    """A MIT exige preservar o aviso; o README manda copiar a skill para outro sitio."""
    assert "LICENSE" in ficheiros_versionados()


def test_readme_nao_manda_copiar_pasta_inexistente():
    """O comando de instalacao tem de funcionar para quem clona, nao so aqui."""
    readme = (RAIZ / "README.md").read_text(encoding="utf-8")
    for linha in readme.splitlines():
        if linha.strip().startswith("cp -r "):
            # cp -r ORIGEM... DESTINO: so as origens tem de existir no clone; o destino
            # e a pasta de skills do usuario (global ou do projeto de pesquisa).
            partes = shlex.split(linha.strip())
            assert len(partes) >= 4, "cp -r sem origem ou sem destino: %r" % linha
            assert partes[-1].endswith(".claude/skills/ancestry-research/"), (
                "destino inesperado no cp -r do README: %r" % partes[-1])
            for item in partes[2:-1]:
                alvo = RAIZ / item
                assert alvo.exists(), "README manda copiar %r, que nao existe" % item
                if alvo.is_dir():
                    versionados = [f for f in ficheiros_versionados()
                                   if f.startswith(item.rstrip("/") + "/")]
                    assert versionados, (
                        "%r existe aqui mas nao tem nada versionado: nao chega a quem clonar"
                        % item)


def test_identidade_do_commit_nao_expoe_email_pessoal():
    """Num repo publico o autor do commit fica gravado para sempre."""
    saida = subprocess.run(["git", "log", "--format=%ae%n%ce"], cwd=RAIZ,
                           capture_output=True, text=True)
    if saida.returncode != 0:
        pytest.skip("sem historico git")
    for email in {e.strip() for e in saida.stdout.splitlines() if e.strip()}:
        assert EMAILS_PERMITIDOS.search(email), (
            "commit assinado com %r: use o noreply do GitHub" % email)


def test_emails_permitidos_aceita_o_github_e_recusa_pessoais():
    """O merge do CI e do site e assinado pelo GitHub; e-mail de pessoa continua barrado."""
    assert EMAILS_PERMITIDOS.search("noreply@github.com")
    assert EMAILS_PERMITIDOS.search("123+fulano@users.noreply.github.com")
    for email in ("fulano@gmail.com", "noreply@github.com.br", "x.noreply@github.com"):
        assert not EMAILS_PERMITIDOS.search(email), email
