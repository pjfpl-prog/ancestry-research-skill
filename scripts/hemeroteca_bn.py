#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
hemeroteca_bn.py - Utilitario CLI para a Hemeroteca Digital Brasileira (Biblioteca
Nacional, memoria.bn.gov.br).

A Hemeroteca e um acervo publico de jornais e revistas com busca por OCR. O
visualizador oficial (DocReader) exige CAPTCHA desde 2025 e NAO serve para
automacao; este utilitario usa os dois caminhos publicos que respondem a frio,
sem sessao e sem CAPTCHA (contrato conferido em 15/09/2026, ver
references/18-hemeroteca-bn.md):

  1. a lista de edicoes de UM periodico que contem um termo
     (docreader/ListaPastaOcor.aspx);
  2. o PDF estatico de UMA edicao inteira (hemeroteca-pdf.bn.gov.br), com a camada
     de texto do OCR da BN.

Subcomandos:

  edicoes   Lista as edicoes de um periodico (bib) em que o termo ocorre.
            Ex.:  python hemeroteca_bn.py edicoes 103730_05 "TERMO"
                  python hemeroteca_bn.py edicoes 103730_05 "TERMO" --json

  pdf       Baixa o PDF publico de uma edicao. So publica no destino um PDF que
            chegou inteiro e abre.
            Ex.:  python hemeroteca_bn.py pdf 103730 1921 00193 edicao.pdf

  paginas   Acha, pelo texto OCR embutido, as paginas de um PDF que citam o termo.
            Ex.:  python hemeroteca_bn.py paginas edicao.pdf "TERMO" --json

  extrair   Grava uma pagina isolada (PDF sem perda), a imagem da pagina (PNG), o
            texto OCR e, se pedido, recortes em volta do termo. Os nomes levam o
            nome do PDF de origem, para duas edicoes nao se misturarem na pasta.
            Ex.:  python hemeroteca_bn.py extrair edicao.pdf 2 saida/ --termo "TERMO"

  dpi       Mede a resolucao real das imagens embutidas: decide se vale tentar OCR.
            Ex.:  python hemeroteca_bn.py dpi edicao.pdf

O que e o "bib": o identificador do periodico na BN, 5 a 7 digitos, quase sempre
com um sufixo de bloco de decada na lista (`089842_05`). A lista de edicoes usa o
bib COM sufixo; o PDF usa o bib SEM sufixo. O script trata isso sozinho.

O que este utilitario nao faz, de proposito:
  * nao descobre em que periodicos um termo aparece (a busca global da BN so roda
    no navegador; o bib vem de la, ou do catalogo);
  * nao resolve nem contorna CAPTCHA;
  * nao faz pedidos em paralelo DENTRO de um processo. A pausa sorteada vale
    entre pedidos ao mesmo servidor tambem de uma execucao para a seguinte: o
    script guarda a hora do ultimo pedido por servidor na pasta temporaria do
    sistema. Processos que correm AO MESMO TEMPO nao se coordenam: a carga que o
    servidor sente e a soma, e nao os lance em paralelo.

--- COBERTURA, LEIA ANTES DE CONFIAR NO RESULTADO -----------------------------
  * A lista de edicoes vem inteira numa resposta (nao ha paginacao). Zero linhas
    COM a tabela presente significa "sem ocorrencia neste bloco" OU "bloco (sufixo)
    inexistente": o servidor responde igual nos dois casos (conferido em
    15/09/2026). Este script diz isso em vez de afirmar ausencia.
  * A busca da BN indexa com um OCR melhor do que o texto embutido no PDF. A lista
    pode apontar uma edicao cujo PDF nao traz o termo em pagina nenhuma; isso e
    resultado, nao erro, e sai como `paginas: []`.
  * OCR nunca e prova. O que for citado tem de ser lido na imagem (o PNG ou o
    recorte que `extrair` grava).

Dependencias:
  pip install -r scripts/requirements.txt -r scripts/requirements-hemeroteca.txt
`requests` (base), `truststore` (obrigatorio para a BN e so existe para Python
3.10+: sem ele o Python nao valida o certificado dos servidores) e PyMuPDF (so
para `paginas`, `extrair` e `dpi`).

Sem credenciais, sem dados pessoais e sem identificadores de familia embutidos:
bib, termo e edicao sao sempre fornecidos na linha de comandos.
"""

import argparse
import email.utils
import glob
import hashlib
import html as _html
import json
import math
import os
import random
import re
import sys
import tempfile
import time
import unicodedata
from urllib.parse import urlsplit

import requests

LISTA_URL = "https://memoria.bn.gov.br/docreader/ListaPastaOcor.aspx"
LEITOR_URL = "https://memoria.bn.gov.br/DocReader/DocReader.aspx"
PDF_URL = "https://hemeroteca-pdf.bn.gov.br/{bib}/per{bib}_{ano}_{edicao}.pdf"

DEFAULT_TIMEOUT = 120      # segundos SEM DADOS antes de desistir (nao e prazo total)
DEFAULT_DELAY = 4.0        # base da pausa sorteada entre pedidos (ver _pausar)
MAX_RETRIES = 3
# Retry-After acima disto e o servidor a pedir para parar: o script para e diz,
# em vez de dormir horas em silencio (o guia manda parar em 429 repetido).
RETRY_AFTER_MAX = 120.0
# Pasta da hora do ultimo pedido por servidor (None = pasta temporaria do sistema).
RITMO_DIR = None
# Uma edicao tem 5 a 30 MB. O teto existe porque o timeout do requests mede espera
# por dados, nao duracao: um servidor que nunca pare de mandar bytes ocuparia o
# disco sem nunca disparar o timeout.
MAX_PDF_BYTES = 300 * 1024 * 1024
# Identificacao honesta: nome da ferramenta e endereco do projeto, para que a BN
# saiba quem pede. Medido em 09/12/2026: a lista de ocorrencias atende este
# User-Agent igual a um navegador (mesmas edicoes), e o servidor de PDF respondeu
# 206 aos primeiros 2.048 bytes. Se um dia a BN recusar, registre data e status no
# guia 18 §6.6.
USER_AGENT = ("hemeroteca-bn-cli/1.0 "
              "(+https://github.com/pjfpl-prog/ancestry-research-skill)")

# Uma linha da tabela de ocorrencias, depois de tirar as tags:
#   "ano 1922\edicao a00165 1"
# A edicao pode ter PREFIXO DE LETRA (edicao extra/vespertina). Um padrao que so
# aceite digitos perde essas edicoes em silencio, e o ficheiro PDF usa o prefixo.
LINHA_RE = re.compile(r"ano\s*(\d{4})\\edicao\s*([a-z]?\d+)\s+(\d+)", re.I)
# Cada edicao vem numa celula com esta classe. Contar as celulas e o que permite
# saber se alguma linha ficou por interpretar, em vez de a descartar em silencio.
CELULA_RE = re.compile(r'class=["\']?listapastasnome', re.I)
# A tabela vem com este cabecalho mesmo quando esta vazia. Sem ele, a resposta
# nao e a pagina esperada (mudanca de estrutura, erro do servidor, bloqueio).
CABECALHO_RE = re.compile(r"PASTA\s+OCORR", re.I)
BIB_RE = re.compile(r"^(\d{5,7})(?:_(\d{1,2}))?$")
EDICAO_RE = re.compile(r"^[a-z]?\d+$", re.I)
PDF_MAGIC = b"%PDF-"


class HemerotecaError(Exception):
    """Erro de uso ou de contrato. Nunca SystemExit: o modulo tem de ser importavel."""


# --------------------------------------------------------------------------- #
# TLS, sessao e ritmo
# --------------------------------------------------------------------------- #
def _ativar_truststore():
    """
    O pacote de certificados que o Python traz (certifi) nao tem a cadeia dos
    servidores da BN: `requests` falha com CERTIFICATE_VERIFY_FAILED nos DOIS
    hosts (verificado em 15/09/2026). O repositorio de certificados do sistema
    operativo tem a cadeia, e `truststore` faz o Python usa-lo. Devolve False se
    o pacote nao estiver instalado (ou o Python for anterior a 3.10, que ele nao
    suporta), para a mensagem de erro dizer o que falta.

    O efeito e GLOBAL ao processo: `inject_into_ssl` substitui o SSLContext padrao,
    e quem importar este modulo como biblioteca passa a validar TLS de todos os
    hosts pelo repositorio do sistema operativo.
    """
    try:
        import truststore
    except ImportError:
        return False
    truststore.inject_into_ssl()
    return True


def _sessao():
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT,
                      "Accept": "text/html,application/pdf,*/*;q=0.8",
                      "Accept-Language": "pt-BR,pt;q=0.9"})
    s.hemeroteca_truststore = _ativar_truststore()
    s.hemeroteca_pedidos = 0
    return s


def _usuario():
    try:
        import getpass
        return re.sub(r"[^A-Za-z0-9._-]", "_", getpass.getuser()) or "usuario"
    except Exception:  # noqa: BLE001 - sem nome de usuario, um nome fixo serve
        return "usuario"


def _ficheiro_ritmo(url, tipo="ritmo"):
    """Ficheiro por servidor E por usuario: num /tmp partilhado, o de outro usuario
    podia ser ilegivel ou impossivel de substituir, e a pausa perdia-se."""
    host = (urlsplit(url).hostname or "desconhecido").lower()
    nome = "hemeroteca-bn-%s-%s-%s.txt" % (tipo, re.sub(r"[^a-z0-9.-]", "_", host), _usuario())
    return os.path.join(RITMO_DIR or tempfile.gettempdir(), nome)


def _ultimo_pedido(caminho):
    try:
        with open(caminho, encoding="ascii") as fh:
            valor = float(fh.read().strip())
    except (OSError, ValueError):
        return None
    return valor if math.isfinite(valor) else None


def _gravar_hora(caminho, valor):
    """Grava um instante no ficheiro (melhor esforco; o temporario nunca fica)."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(caminho), prefix=".ritmo.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write("%.3f" % valor)
        os.replace(tmp, caminho)
        tmp = None
    except OSError:
        pass
    finally:
        if tmp is not None:
            try:
                os.remove(tmp)
            except OSError:
                pass


def _marcar_pedido(session, url):
    """Hora do pedido no ficheiro do servidor (entre execucoes) e na sessao (relogio
    monotonico, que vale mesmo se o ficheiro nao gravar ou o relogio saltar)."""
    _gravar_hora(_ficheiro_ritmo(url), time.time())
    try:
        session.hemeroteca_ultimo = time.monotonic()
    except AttributeError:
        pass


def _pausar(session, url, delay):
    """
    Pausa SORTEADA entre pedidos ao mesmo servidor, entre `delay` e o dobro,
    contada desde o ultimo pedido, nesta execucao ou numa anterior (a hora fica
    num ficheiro por servidor na pasta temporaria). Existe para nao sobrecarregar
    um servidor publico: garante pelo menos `delay` entre pedidos, e o sorteio
    espalha os pedidos no tempo, para que varias coletas com o mesmo `--delay` nao
    cheguem ao servidor no mesmo instante. Antes a pausa so valia dentro de uma
    execucao, e um laco de `pdf` mandava os pedidos em sequencia, sem intervalo.
    `delay=0` desliga (testes).
    """
    ate = _ultimo_pedido(_ficheiro_ritmo(url, "espera"))
    if ate is not None and ate > time.time():
        quando = time.strftime("%d/%m %H:%M", time.localtime(ate))
        raise HemerotecaError("o servidor pediu para esperar ate %s (Retry-After); retome "
                              "depois dessa hora" % quando)
    if not delay or delay <= 0:
        return
    alvo = random.uniform(delay, delay * 2)
    esperas = []
    ultimo = _ultimo_pedido(_ficheiro_ritmo(url))
    agora = time.time()
    if ultimo is not None:
        # relogio do ficheiro no futuro (relogio que saltou): pausa inteira
        esperas.append(alvo - (agora - ultimo) if ultimo <= agora else alvo)
    na_sessao = getattr(session, "hemeroteca_ultimo", None)
    if na_sessao is not None:
        esperas.append(alvo - (time.monotonic() - na_sessao))
    elif getattr(session, "hemeroteca_pedidos", 0):
        esperas.append(alvo)
    espera = max(esperas) if esperas else 0
    if espera > 0:
        time.sleep(espera)


def _sleep_from_retry_after(resp, fallback):
    """
    Respeita Retry-After em segundos OU em data HTTP (RFC 9110, 10.2.3). Valor
    nao finito, negativo ou ilegivel vale `fallback`; acima de RETRY_AFTER_MAX o
    script PARA (HemerotecaError) em vez de dormir horas sem dizer nada.
    """
    valor = (resp.headers.get("Retry-After") or "").strip()
    if not valor:
        return fallback
    try:
        segundos = float(valor)
    except ValueError:
        try:
            segundos = email.utils.parsedate_to_datetime(valor).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return fallback
    if not math.isfinite(segundos) or segundos < 0:
        return fallback
    if segundos > RETRY_AFTER_MAX:
        # Guarda o prazo: a execucao seguinte tambem nao pede antes dele (teto de 7
        # dias para um cabecalho absurdo nao travar o script para sempre).
        url = getattr(resp, "url", None)
        if url:
            _gravar_hora(_ficheiro_ritmo(url, "espera"), time.time() + min(segundos, 7 * 86400))
        raise HemerotecaError("o servidor pediu para esperar %d s (Retry-After); pare e "
                              "retome depois" % segundos)
    return max(segundos, fallback)


def _get(session, url, delay=DEFAULT_DELAY, stream=False, referer=None):
    """
    GET com pausa entre pedidos da sessao, timeout e retentativa educada em
    429/5xx. Levanta HemerotecaError. Quem chama e responsavel por fechar a
    resposta (`with resp:`), em especial em modo `stream`.
    """
    espera = max(delay, 1.0)
    ultimo = ""
    headers = {"Referer": referer} if referer else None
    for tentativa in range(1, MAX_RETRIES + 1):
        _pausar(session, url, delay)
        try:
            # Sem seguir redirecionamento: um 3xx seguido sozinho seria um segundo
            # pedido sem pausa. Medido em 09/12/2026: lista e PDF nao redirecionam.
            resp = session.get(url, timeout=DEFAULT_TIMEOUT, stream=stream, headers=headers,
                               allow_redirects=False)
        except requests.exceptions.SSLError as exc:
            _marcar_pedido(session, url)
            dica = ("" if getattr(session, "hemeroteca_truststore", True)
                    else " (instale `truststore`, Python 3.10+: o certificado da BN nao e "
                         "validado pelo pacote de certificados do Python)")
            raise HemerotecaError("erro TLS ao contactar %s: %s%s" % (url, exc, dica)) from None
        except requests.exceptions.Timeout:
            _marcar_pedido(session, url)
            ultimo = "tempo esgotado (timeout)"
        except requests.exceptions.RequestException as exc:
            _marcar_pedido(session, url)
            ultimo = "erro de rede: %s" % exc
        else:
            _marcar_pedido(session, url)
            if not getattr(resp, "url", None):
                try:
                    resp.url = url
                except AttributeError:
                    pass
            try:
                session.hemeroteca_pedidos += 1
            except (AttributeError, TypeError):
                session.hemeroteca_pedidos = 1
            if 300 <= resp.status_code < 400:
                resp.close()
                raise HemerotecaError("HTTP %s (redirecionamento) em %s; o script nao segue "
                                      "redirecionamentos" % (resp.status_code, url))
            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                ultimo = "HTTP %s" % resp.status_code
                resp.close()  # antes: se o Retry-After mandar parar, nada fica aberto
                pausa = _sleep_from_retry_after(resp, espera)
                if tentativa < MAX_RETRIES:
                    sys.stderr.write("HTTP %s em %s; nova tentativa em %.0f s\n"
                                     % (resp.status_code, url, pausa))
                    time.sleep(pausa)
                    espera *= 2
                    continue
            else:
                return resp
        if tentativa < MAX_RETRIES:
            sys.stderr.write("%s; nova tentativa em %.0f s\n" % (ultimo, espera))
            time.sleep(espera)
            espera *= 2
    raise HemerotecaError("falhou %d vezes ao contactar %s (%s)" % (MAX_RETRIES, url, ultimo))


# --------------------------------------------------------------------------- #
# Identificadores e URLs
# --------------------------------------------------------------------------- #
def validar_bib(bib):
    """Aceita `089842` ou `089842_05`; recusa qualquer outra coisa antes de ir a rede."""
    m = BIB_RE.match(str(bib).strip())
    if not m:
        raise HemerotecaError("bib invalido: %r (esperado 5 a 7 digitos, com ou sem "
                              "sufixo de decada, ex. 089842_05)" % bib)
    return m.group(0)


def bib_base(bib):
    """O bib SEM o sufixo de decada: e o que o servidor de PDF usa."""
    return validar_bib(bib).split("_")[0]


def validar_edicao(edicao):
    e = str(edicao).strip().lower()
    if not EDICAO_RE.match(e):
        raise HemerotecaError("edicao invalida: %r (esperado digitos, com prefixo de "
                              "letra opcional, ex. 00193 ou a00165)" % edicao)
    return e


def url_lista(bib, termo):
    """
    URL da lista de edicoes. O termo vai entre aspas, com o espaco codificado como
    %20, e isso NAO e detalhe: a busca so e por frase exacta com %20. Verificado em
    15/09/2026 no mesmo bloco e termo: `pesq=%22A%20B%22` devolveu 9 edicoes;
    `pesq=%22A+B%22` (que e o que `urlencode` produz) e `pesq=A%20B` (sem aspas)
    devolveram 1451, isto e, qualquer pagina com as duas palavras em qualquer
    lugar. O erro e silencioso: a lista vem maior e parece melhor.
    """
    from urllib.parse import quote
    return "%s?bib=%s&pesq=%%22%s%%22" % (LISTA_URL, validar_bib(bib), quote(termo, safe=""))


def url_pdf(bib, ano, edicao):
    ano = str(ano).strip()
    if not re.match(r"^\d{4}$", ano):
        raise HemerotecaError("ano invalido: %r" % ano)
    return PDF_URL.format(bib=bib_base(bib), ano=ano, edicao=validar_edicao(edicao))


def url_leitor(bib, termo, ano, edicao):
    """
    Link para um HUMANO abrir a edicao no visualizador oficial (com CAPTCHA), no
    formato que a propria pagina da lista monta (`DocReader.aspx?bib=&pesq=&pasta=`).
    Serve para citar a fonte e para conferir na imagem o que o OCR disse.
    """
    from urllib.parse import quote
    pasta = "ano %s\\edicao %s" % (str(ano).strip(), validar_edicao(edicao))
    return "%s?bib=%s&pesq=%s&pasta=%s" % (LEITOR_URL, validar_bib(bib), quote(termo, safe=""),
                                            quote(pasta, safe=""))


# --------------------------------------------------------------------------- #
# Lista de edicoes
# --------------------------------------------------------------------------- #
def analisar_lista(html_bruto):
    """
    HTML da ListaPastaOcor -> lista de {ano, edicao, ocorrencias}, na ordem servida.

    Levanta HemerotecaError se a resposta nao traz a tabela (cabecalho ausente):
    devolver [] nesse caso faria quem chamou concluir "sem ocorrencias" a partir de
    uma pagina de erro. Levanta tambem se ha celulas de edicao que o padrao nao
    interpretou: uma lista parcial devolvida em silencio e o defeito que mais
    custa numa pesquisa. Zero linhas COM cabecalho e um resultado legitimo, mas
    ambiguo (ver `listar_edicoes`).
    """
    bruto = html_bruto or ""
    texto = re.sub(r"<[^>]+>", " ", bruto)
    texto = re.sub(r"\s+", " ", _html.unescape(texto))
    if not CABECALHO_RE.search(texto):
        raise HemerotecaError("a resposta nao traz a tabela de ocorrencias esperada "
                              "(estrutura mudou, bloqueio ou erro do servidor)")
    linhas = LINHA_RE.findall(texto)
    celulas = len(CELULA_RE.findall(bruto))
    if celulas != len(linhas):
        raise HemerotecaError("a tabela tem %d edicoes e o padrao interpretou %d: o formato "
                              "das linhas mudou; nada foi devolvido para nao passar lista "
                              "parcial por completa" % (celulas, len(linhas)))
    return [{"ano": ano, "edicao": ed.lower(), "ocorrencias": int(n)}
            for ano, ed, n in linhas]


def listar_edicoes(session, bib, termo, delay=DEFAULT_DELAY):
    """
    Devolve (edicoes, nota). `nota` e "" quando ha linhas; quando nao ha, explica
    que o servidor nao distingue "termo sem ocorrencia" de "bloco inexistente".
    """
    bib = validar_bib(bib)
    if not str(termo).strip():
        raise HemerotecaError("termo vazio")
    with _get(session, url_lista(bib, termo), delay=delay) as resp:
        if not resp.ok:
            raise HemerotecaError("HTTP %s ao pedir a lista de %s" % (resp.status_code, bib))
        edicoes = analisar_lista(resp.text)
    for e in edicoes:
        e["bib"] = bib
        e["url_pdf"] = url_pdf(bib, e["ano"], e["edicao"])
        e["url_leitor"] = url_leitor(bib, termo, e["ano"], e["edicao"])
    nota = ""
    if not edicoes:
        nota = ("nenhuma edicao: ou o termo nao ocorre neste bloco, ou o bloco %s nao "
                "existe; o servidor responde igual nos dois casos" % bib)
    return edicoes, nota


# --------------------------------------------------------------------------- #
# PDF da edicao
# --------------------------------------------------------------------------- #
def _importar_fitz():
    """
    O PyMuPDF pelo nome `pymupdf` (existe desde a 1.24, o piso do requirements). O
    nome antigo `fitz` imprime um aviso de obsolescencia no STDOUT nas versoes
    recentes, e esse aviso estragava o JSON de `paginas --json`. Devolve None se
    nao estiver instalado.
    """
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz  # PyMuPDF antigo, sem o nome pymupdf
        except ImportError:
            return None
    return fitz


def _pdf_integro(caminho):
    """
    Um PDF que chegou inteiro termina em %%EOF (nos ultimos bytes) e, se o PyMuPDF
    estiver instalado, abre com pelo menos uma pagina. `%PDF-` no inicio nao
    basta: um download truncado ou uma pagina de erro com esse prefixo passaria.
    """
    try:
        with open(caminho, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            tamanho = fh.tell()
            fh.seek(max(0, tamanho - 2048))
            cauda = fh.read()
    except OSError:
        return False
    if b"%%EOF" not in cauda:
        return False
    fitz = _importar_fitz()
    if fitz is None:
        return True
    try:
        with fitz.open(caminho) as doc:
            return len(doc) > 0
    except Exception:  # noqa: BLE001 - qualquer falha de abertura e "nao integro"
        return False


# No Windows o os.rename recusa destino existente e e atomico; nos outros sistemas
# ele substitui, por isso la a publicacao usa os.link (ver _publicar).
_PUBLICAR_COM_RENAME = os.name == "nt"


def _publicar(temporario, destino, sobrescrever):
    """
    Move o temporario para o destino. Sem `sobrescrever`, levanta FileExistsError
    se o destino existir, inclusive se apareceu durante o download; nunca ha
    "conferir e depois trocar". Windows: os.rename. Outros: os.link e, sem hard
    link, reserva do nome com O_EXCL antes do os.replace (mesmo desenho do
    digitarq.py).
    """
    if sobrescrever:
        os.replace(temporario, destino)
        return
    if _PUBLICAR_COM_RENAME:
        os.rename(temporario, destino)
        return
    try:
        os.link(temporario, destino)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError, AttributeError):
        fd = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0))
        os.close(fd)
        try:
            os.replace(temporario, destino)
        except OSError:
            try:
                if os.path.getsize(destino) == 0:
                    os.remove(destino)  # a reserva vazia e nossa
            except OSError:
                pass
            raise
        return
    try:
        os.remove(temporario)
    except OSError:
        pass


def baixar_edicao(session, bib, ano, edicao, destino, delay=DEFAULT_DELAY, force=False,
                  max_bytes=MAX_PDF_BYTES):
    """
    Baixa o PDF publico de uma edicao para `destino`. Devolve {caminho, bytes, sha256, url}.

    Ordem das defesas, e o que cada uma impede:
      * nada e escrito no destino antes de o corpo comecar por %PDF- E de o ficheiro
        inteiro passar em `_pdf_integro`: o servidor responde 200 com HTML em alguns
        erros, e um corte no meio deixaria um .pdf que nao abre;
      * o download vai para um temporario EXCLUSIVO desta execucao (mkstemp) e so no
        fim e movido para o destino: nem processos concorrentes se atropelam, nem um
        ficheiro bom ja existente e destruido por um download mau, mesmo com `force`;
      * `max_bytes` fecha a porta a um servidor que nao pare de mandar dados.
    Um 404 aqui NAO prova que a edicao nao existe: alguns titulos nao tem PDF
    estatico e so existem no visualizador.
    """
    url = url_pdf(bib, ano, edicao)
    destino = os.path.abspath(destino)
    if os.path.isdir(destino):
        raise HemerotecaError("'%s' e uma pasta; indique o ficheiro de saida (.pdf). Nada "
                              "foi pedido." % destino)
    if os.path.lexists(destino) and not force:
        raise HemerotecaError("'%s' ja existe. Use --force para sobrescrever." % destino)

    # Sem Referer: medido em 18/12/2026, o servidor de PDF responde igual com e sem
    # ele, e mandar a pagina do visualizador como origem seria declarar uma visita
    # que nao houve.
    resp = _get(session, url, delay=delay, stream=True)
    fd = None
    parcial = None
    try:
        if resp.status_code == 404:
            raise HemerotecaError("HTTP 404 em %s: esta edicao nao tem PDF publico (o titulo "
                                  "pode existir so no visualizador com CAPTCHA)" % url)
        if resp.status_code != 200:
            # So 200: um 206 (parcial) ou outro 2xx passava em `resp.ok`.
            raise HemerotecaError("HTTP %s ao baixar %s; nada foi gravado" % (resp.status_code,
                                                                               url))
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "html" in ctype:
            raise HemerotecaError("a resposta de %s e HTML, nao PDF. Nada foi gravado." % url)
        clen = resp.headers.get("Content-Length")
        codificado = bool(resp.headers.get("Content-Encoding"))

        pasta = os.path.dirname(destino) or "."
        os.makedirs(pasta, exist_ok=True)
        fd, parcial = tempfile.mkstemp(dir=pasta, prefix=os.path.basename(destino) + ".",
                                       suffix=".part")
        h = hashlib.sha256()
        total = 0
        inicio = b""
        try:
            with os.fdopen(fd, "wb") as fh:
                fd = None
                for pedaco in resp.iter_content(chunk_size=65536):
                    if not pedaco:
                        continue
                    if len(inicio) < len(PDF_MAGIC):
                        # a assinatura pode chegar dividida entre dois pedacos
                        inicio += pedaco[:len(PDF_MAGIC) - len(inicio)]
                        if len(inicio) >= len(PDF_MAGIC) and not inicio.startswith(PDF_MAGIC):
                            raise HemerotecaError(
                                "a resposta de %s nao e um PDF (Content-Type: %s). Nada foi "
                                "gravado no destino." % (url, ctype or "?"))
                    total += len(pedaco)
                    if total > max_bytes:
                        raise HemerotecaError("%s passou de %d bytes; download abandonado"
                                              % (url, max_bytes))
                    fh.write(pedaco)
                    h.update(pedaco)
        except requests.exceptions.RequestException as exc:
            raise HemerotecaError("erro de rede a meio de %s: %s. Nada foi gravado no destino."
                                  % (url, exc)) from None
        finally:
            # O intervalo ate ao proximo pedido conta do FIM da transferencia, nao da
            # chegada dos cabecalhos (um PDF de 30 MB demora).
            _marcar_pedido(session, url)
        if clen is not None and not codificado and clen.strip().isdigit() \
                and int(clen) != total:
            # Um PDF incremental cortado depois de uma revisao anterior conserva o
            # %%EOF dela e pode abrir; o tamanho anunciado apanha o corte.
            raise HemerotecaError("o PDF de %s veio com %d de %s bytes anunciados. Nada foi "
                                  "gravado no destino." % (url, total, clen.strip()))
        if total < len(PDF_MAGIC) or not inicio.startswith(PDF_MAGIC):
            raise HemerotecaError("a resposta de %s veio vazia ou nao e um PDF. Nada foi "
                                  "gravado no destino." % url)
        if not _pdf_integro(parcial):
            raise HemerotecaError("o PDF de %s chegou incompleto ou nao abre (%d bytes). "
                                  "Nada foi gravado no destino." % (url, total))
        if force and os.path.lexists(destino) and _importar_fitz() is None:
            raise HemerotecaError("sem o PyMuPDF o PDF so e conferido pelas marcas %%PDF- e "
                                  "%%%%EOF, e isso nao basta para substituir '%s' com --force; "
                                  "instale-o (pip install -r scripts/requirements-hemeroteca.txt)"
                                  % destino)
        try:
            _publicar(parcial, destino, force)
        except FileExistsError:
            raise HemerotecaError("'%s' passou a existir durante o download; nada foi "
                                  "sobrescrito." % destino) from None
        except OSError as exc:
            raise HemerotecaError("erro ao gravar '%s': %s" % (destino, exc)) from None
        parcial = None
        return {"caminho": destino, "bytes": total, "sha256": h.hexdigest(), "url": url}
    finally:
        resp.close()
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if parcial and os.path.exists(parcial):
            try:
                os.remove(parcial)
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# Texto: normalizacao e busca dentro do PDF
# --------------------------------------------------------------------------- #
def normalizar(texto):
    """
    Minusculas, sem acento, hifenizacao de fim de linha juntada e quebras viradas
    em espaco. Jornal parte palavra no fim da linha o tempo todo: "Sou-\\nza" tem
    de casar com "souza", e o OCR da BN e insensivel a acento.
    """
    t = (texto or "").replace("-\n", "").replace("\n", " ")
    # Todas as variantes de apostrofo saem ANTES do NFKD: o NFKD nao converte o
    # tipografico (U+2019) e o encode o apagava, mas o ASCII ficava, e "Sant'Anna"
    # nao casava com "Sant\u2019Anna" (autocorrecao do telemovel, OCR).
    t = re.sub("['`\u2018\u2019\u02bc\u00b4]", "", t)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", t.lower())


def _partes_do_termo(termo):
    """Lista de listas: palavras separadas por espaco, cada uma partida nos hifens."""
    return [[p for p in tok.split("-") if p] for tok in normalizar(termo).split()]


def padrao_do_termo(termo):
    """
    Regex que casa o termo no texto normalizado, com espaco ou hifen entre as
    palavras e fronteira de palavra nas pontas: "TERMO" nao casa dentro de
    "termonuclear". OCR que cola letras ao nome escapa a esta busca; e um custo
    aceite, porque a alternativa (substring) enche a lista de falsos.

    Apelido composto com hifen ("Sa-Carneiro") e caso a parte: quando o jornal o
    parte no fim da linha, `normalizar` junta as metades ("sacarneiro"), e a
    primeira versao exigia um separador entre elas e nunca casava. Entre partes
    unidas por hifen no termo o separador e OPCIONAL; entre palavras separadas por
    espaco continua obrigatorio.
    """
    grupos = [r"[\s\-]*".join(re.escape(p) for p in partes)
              for partes in _partes_do_termo(termo) if partes]
    if not grupos:
        raise HemerotecaError("termo vazio")
    return re.compile(r"(?<![a-z0-9])" + r"[\s\-]+".join(grupos) + r"(?![a-z0-9])")


def palavra_distintiva(termo):
    """
    A palavra mais longa do termo, para a segunda tentativa quando o termo inteiro
    nao casa: o OCR quebra nomes ("fra nklin"), e a palavra sozinha ainda acha a
    pagina. Em empate de comprimento vence a ULTIMA, porque num nome o sobrenome
    distingue mais do que o prenome. Nao e sinonimo de "sobrenome": num termo como
    "Alexandre Reis" sai "alexandre". Devolve None com uma palavra so.
    """
    # parte tambem no hifen: "Sa-Carneiro" tem duas palavras, e a segunda e a
    # que serve de plano B
    palavras = [p for partes in _partes_do_termo(termo) for p in partes]
    if len(palavras) < 2:
        return None
    return max(reversed(palavras), key=len)


def _abrir_fitz():
    fitz = _importar_fitz()
    if fitz is None:
        raise HemerotecaError("PyMuPDF nao instalado: pip install -r "
                              "scripts/requirements-hemeroteca.txt")
    return fitz


def _abrir_pdf(fitz, caminho):
    """PDF inexistente ou corrompido e erro de uso (ERRO: ... e exit 1), nao traceback."""
    try:
        return fitz.open(caminho)
    except FileNotFoundError:
        raise HemerotecaError("PDF nao encontrado: %s" % caminho) from None
    except RuntimeError as exc:
        raise HemerotecaError("nao foi possivel abrir %s como PDF: %s" % (caminho, exc)) from None


def paginas_com_termo(caminho_pdf, termo, tentar_distintiva=True, alternativa=None,
                      contexto=200):
    """
    Devolve {termo_usado, paginas:[{pagina, ocorrencias, trecho}], total_paginas}
    usando a camada de texto do PDF (OCR da BN). Se o termo inteiro nao casa em
    pagina nenhuma, repete com `alternativa` (se dada) ou com a palavra mais longa
    (se `tentar_distintiva`), e diz que o fez em `termo_usado`.

    Lista vazia e resultado, nao erro: a busca da BN usa um OCR melhor do que o
    embutido no PDF, e ha edicoes em que o texto embutido nem sequer corresponde a
    imagem. Registe como pendente e confira no visualizador.
    """
    fitz = _abrir_fitz()
    tentativas = [(termo, padrao_do_termo(termo))]
    segunda = alternativa or (palavra_distintiva(termo) if tentar_distintiva else None)
    if segunda and normalizar(segunda) != normalizar(termo):
        tentativas.append((segunda, padrao_do_termo(segunda)))

    with _abrir_pdf(fitz, caminho_pdf) as doc:
        planos = [normalizar(pg.get_text()) for pg in doc]
    for usado, padrao in tentativas:
        achadas = []
        for i, plano in enumerate(planos, 1):
            ms = list(padrao.finditer(plano))
            if not ms:
                continue
            m = ms[0]
            achadas.append({"pagina": i, "ocorrencias": len(ms),
                            "trecho": plano[max(0, m.start() - contexto): m.end() + contexto]})
        if achadas:
            return {"termo_usado": usado, "paginas": achadas, "total_paginas": len(planos)}
    return {"termo_usado": termo, "paginas": [], "total_paginas": len(planos)}


def _caixas_do_termo(pagina, padrao, fitz):
    """
    Uniao das caixas das palavras que formam cada ocorrencia.

    O OCR hifeniza na quebra de LINHA ("Sou-" no fim de uma linha, "za" no inicio
    da seguinte), e `page.search_for` nao junta as duas metades. Aqui a pagina
    vira um fio continuo de palavras, em que uma palavra terminada em hifen so e
    colada a seguinte se a seguinte esta noutra linha (o PyMuPDF da bloco e
    linha de cada palavra); "alfa- beta" na mesma linha continua a ser duas
    palavras. Cada caractere lembra a caixa da palavra de origem.
    """
    fio, donos = "", []
    anterior = None
    for w in pagina.get_text("words"):
        txt = normalizar(w[4])
        if not txt:
            continue
        linha = (w[5], w[6])
        if fio.endswith("-") and anterior is not None and linha != anterior:
            fio, donos = fio[:-1], donos[:-1]
        elif fio:
            fio += " "
            donos.append(None)
        caixa = fitz.Rect(w[:4])
        donos.extend([caixa] * len(txt))
        fio += txt
        anterior = linha
    caixas = []
    for m in padrao.finditer(fio):
        rects = [r for r in donos[m.start():m.end()] if r is not None]
        if rects:
            u = rects[0]
            for r in rects[1:]:
                u = u | r
            caixas.append(u)
    return caixas


def extrair_pagina(caminho_pdf, pagina, pasta, termo=None, largura_png=1700,
                   max_recortes=6, force=False):
    """
    Grava <origem>_pNN.pdf (a pagina, sem perda), <origem>_pNN.png (pagina inteira),
    <origem>_pNN.txt (texto OCR embutido) e, com `termo`, <origem>_pNN_recorteK.png
    em volta de cada ocorrencia. <origem> e o nome do PDF de entrada, para que duas
    edicoes extraidas para a mesma pasta nao se sobreponham. Recusa sobrescrever
    sem `force`.

    Devolve {gravados, ocorrencias, recortes, truncado}: `truncado` e True quando
    havia mais ocorrencias do que `max_recortes`, para a cobertura dos recortes nao
    passar por completa. A imagem e derivado para LEITURA; a afirmacao que sair
    dela tem de citar titulo, data, edicao e pagina.
    """
    fitz = _abrir_fitz()
    n = int(pagina)
    origem = os.path.splitext(os.path.basename(caminho_pdf))[0]
    base = os.path.join(pasta, "%s_p%02d" % (origem, n))
    alvos = [base + ".pdf", base + ".png", base + ".txt"]
    # So os recortes desta extracao (nome exato _recorteN.png): o glob largo pegava
    # tambem ficheiros alheios com o mesmo comeco de nome.
    padrao_recorte = re.compile(re.escape(os.path.basename(base)) + r"_recorte[1-9]\d{0,2}\.png$")
    recortes_velhos = sorted(c for c in glob.glob(glob.escape(base) + "_recorte*.png")
                             if padrao_recorte.match(os.path.basename(c)))
    existentes = [a for a in alvos if os.path.exists(a)] + recortes_velhos
    if existentes and not force:
        raise HemerotecaError("ja existe %s; use --force para sobrescrever" % existentes[0])

    # Tudo e gerado em temporarios e so no fim troca de lugar; os recortes velhos que
    # sobram saem DEPOIS. Antes, com --force, os recortes velhos eram apagados antes
    # de conferir a pagina, e uma pagina inexistente ou um PDF invalido deixava o
    # usuario sem eles.
    temporarios = {}

    def temporario(final):
        os.makedirs(pasta, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=pasta, prefix=".hb-extrair-",
                                   suffix=os.path.splitext(final)[1])
        os.close(fd)
        temporarios[final] = tmp
        return tmp

    ocorrencias = 0
    try:
        with _abrir_pdf(fitz, caminho_pdf) as doc:
            if n < 1 or n > len(doc):
                raise HemerotecaError("pagina %d fora do PDF (1 a %d)" % (n, len(doc)))
            pg = doc[n - 1]

            uma = fitz.open()
            uma.insert_pdf(doc, from_page=n - 1, to_page=n - 1)
            uma.save(temporario(base + ".pdf"), garbage=3, deflate=True)
            uma.close()

            # ~100 dpi numa pagina de jornal: legivel e cabe no disco. Pagina de revista
            # muito grande estoura o limite interno do MuPDF; o teto de zoom protege.
            zoom = min(1.5, float(largura_png) / max(pg.rect.width, 1))
            pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(temporario(base + ".png"))

            with open(temporario(base + ".txt"), "w", encoding="utf-8") as fh:
                fh.write(pg.get_text())

            if termo:
                caixas = _caixas_do_termo(pg, padrao_do_termo(termo), fitz)
                ocorrencias = len(caixas)
                w_, h_ = pg.rect.width, pg.rect.height
                for k, rc in enumerate(caixas[:max_recortes], 1):
                    clip = fitz.Rect(rc.x0 - 0.16 * w_, rc.y0 - 0.12 * h_,
                                     rc.x1 + 0.16 * w_, rc.y1 + 0.16 * h_) & pg.rect
                    z = min(3.0, 1800.0 / max(clip.width, 1))
                    saida = "%s_recorte%d.png" % (base, k)
                    pg.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip).save(temporario(saida))
        gravados = []
        for final, tmp in list(temporarios.items()):
            try:
                _publicar(tmp, final, force)
            except FileExistsError:
                raise HemerotecaError("'%s' apareceu durante a extracao; nada mais foi "
                                      "gravado%s" % (final, _ja_gravados(gravados))) from None
            except OSError as exc:
                raise HemerotecaError("erro ao gravar '%s': %s%s"
                                      % (final, exc, _ja_gravados(gravados))) from None
            del temporarios[final]
            gravados.append(final)
    except OSError as exc:
        raise HemerotecaError("erro ao gravar em %s: %s" % (pasta, exc)) from None
    finally:
        for tmp in temporarios.values():
            try:
                os.remove(tmp)
            except OSError:
                pass
    # Os recortes da extracao anterior que a nova nao repos (menos ocorrencias agora)
    # saem so depois de tudo gravado: senao o "recortes=1" contradizia os ficheiros.
    # Comparacao por caminho normalizado: no Windows, "saida/" + nome e o que o glob
    # devolve ("saida\\nome") sao o mesmo ficheiro escrito de dois jeitos, e o recorte
    # recem-gravado era apagado.
    publicados = {_mesmo_caminho(g) for g in gravados}
    for velho in recortes_velhos:
        if _mesmo_caminho(velho) not in publicados:
            try:
                os.remove(velho)
            except OSError as exc:
                raise HemerotecaError("nao consegui apagar %s: %s" % (velho, exc)) from None
    recortes = min(ocorrencias, max_recortes)
    return {"gravados": gravados, "ocorrencias": ocorrencias, "recortes": recortes,
            "truncado": ocorrencias > recortes}


def _mesmo_caminho(caminho):
    return os.path.normcase(os.path.abspath(caminho))


def _ja_gravados(gravados):
    if not gravados:
        return ""
    return ("; ja tinham sido gravados %s: refaca a extracao com --force para um conjunto "
            "coerente" % ", ".join(os.path.basename(g) for g in gravados))


def medir_dpi(caminho_pdf, pagina=None):
    """
    Resolucao real das imagens embutidas, por pagina: [{pagina, largura_px, dpi}].
    O dpi sai da largura em pixels da imagem dividida pela largura em polegadas da
    CAIXA em que ela e desenhada na pagina (nao da pagina inteira: uma imagem
    pequena numa pagina grande daria um numero absurdo). Com varias imagens, a
    maior. E o que decide se vale tentar OCR proprio: abaixo de ~200 dpi o OCR
    erra digito e ampliar nao recupera o que nao foi capturado.
    """
    fitz = _abrir_fitz()
    saida = []
    with _abrir_pdf(fitz, caminho_pdf) as doc:
        # `is not None`, nao truthiness: `--pagina 0` tem de cair na validacao de
        # intervalo e falhar, nao medir todas as paginas em silencio
        indices = [int(pagina) - 1] if pagina is not None else range(len(doc))
        for i in indices:
            if i < 0 or i >= len(doc):
                raise HemerotecaError("pagina %d fora do PDF (1 a %d)" % (i + 1, len(doc)))
            pg = doc[i]
            melhor = None
            for img in pg.get_images(full=True):
                rects = pg.get_image_rects(img[0])
                if not rects:
                    continue
                info = doc.extract_image(img[0])
                caixa = max(rects, key=lambda r: r.width * r.height)
                dpi = info["width"] / (max(caixa.width, 1) / 72.0)
                if melhor is None or caixa.width * caixa.height > melhor[2]:
                    melhor = (info["width"], round(dpi), caixa.width * caixa.height)
            if melhor is None:
                saida.append({"pagina": i + 1, "largura_px": None, "dpi": None})
            else:
                saida.append({"pagina": i + 1, "largura_px": melhor[0], "dpi": melhor[1]})
    return saida


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _safe_stdout():
    # No stderr, o que nem UTF-8 escreve sai como \udcXX: o diagnostico nao perde a letra.
    for stream, erros in ((sys.stdout, "replace"), (sys.stderr, "backslashreplace")):
        try:
            stream.reconfigure(encoding="utf-8", errors=erros)
        except (AttributeError, ValueError):  # pragma: no cover
            pass


def _termo_em_texto_simples(termo):
    """
    O termo vai em texto simples: o script ja o poe entre aspas e codifica o espaco
    como %20. Termo com `%20` buscava o texto literal "%20"; termo entre aspas ia
    com aspas duplicadas. Os dois davam lista vazia, que o guia chama de ambigua, e
    o erro ficava escondido.
    """
    t = str(termo).strip()
    aspas = '"\u201c\u201d\u201e\u00ab\u00bb'
    if (re.search(r"%[0-9A-Fa-f]{2}", t) or any(c in t for c in aspas)
            or (len(t) >= 2 and t[0] == t[-1] == "'")):
        raise HemerotecaError("passe o termo em texto simples, sem codificacao (%%20) nem aspas "
                              "(o script ja envia a frase exata): %r" % termo)
    return termo


def cmd_edicoes(args):
    _termo_em_texto_simples(args.termo)
    edicoes, nota = listar_edicoes(_sessao(), args.bib, args.termo, delay=args.delay)
    if args.json:
        print(json.dumps({"bib": validar_bib(args.bib), "termo": args.termo,
                          "edicoes": edicoes, "nota": nota}, ensure_ascii=False, indent=1))
        return
    for e in edicoes:
        print("%s | edicao %-8s | %3d ocorr. | %s" % (e["ano"], e["edicao"], e["ocorrencias"],
                                                     e["url_pdf"]))
    print("%d edicoes com ocorrencia em %s" % (len(edicoes), validar_bib(args.bib)),
          file=sys.stderr)
    if nota:
        print("Nota: " + nota, file=sys.stderr)


def cmd_pdf(args):
    nome = "per%s_%s_%s.pdf" % (bib_base(args.bib), args.ano, validar_edicao(args.edicao))
    destino = args.saida or nome
    # Pasta como saida (como no `extrair`): o PDF vai para dentro dela com o nome padrao.
    if os.path.isdir(destino) or destino.endswith(("/", "\\")):
        destino = os.path.join(destino, nome)
    r = baixar_edicao(_sessao(), args.bib, args.ano, args.edicao, destino,
                      delay=args.delay, force=args.force)
    print("Gravado: %s (%d bytes, sha256 %s)" % (r["caminho"], r["bytes"], r["sha256"]))


def cmd_paginas(args):
    r = paginas_com_termo(args.pdf, args.termo, tentar_distintiva=not args.so_termo_inteiro,
                          alternativa=args.alternativa)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return
    if r["termo_usado"] != args.termo:
        print("Termo inteiro nao casou; usada a palavra '%s'." % r["termo_usado"],
              file=sys.stderr)
    for p in r["paginas"]:
        print("pagina %d (%d ocorr.): ...%s..." % (p["pagina"], p["ocorrencias"], p["trecho"]))
    if not r["paginas"]:
        print("Nenhuma pagina com o termo no texto OCR embutido (%d paginas). Isto nao prova "
              "ausencia: confira no visualizador." % r["total_paginas"], file=sys.stderr)


def cmd_extrair(args):
    r = extrair_pagina(args.pdf, args.pagina, args.pasta, termo=args.termo, force=args.force,
                       max_recortes=args.max_recortes)
    for caminho in r["gravados"]:
        print("Gravado: %s" % caminho)
    if args.termo:
        aviso = " (TRUNCADO: ha mais ocorrencias do que recortes)" if r["truncado"] else ""
        print("%d ocorrencia(s) do termo na pagina, %d recorte(s)%s"
              % (r["ocorrencias"], r["recortes"], aviso), file=sys.stderr)


def cmd_dpi(args):
    for m in medir_dpi(args.pdf, args.pagina):
        if m["dpi"] is None:
            print("pagina %d: sem imagem embutida" % m["pagina"])
        else:
            print("pagina %d: %d px de largura, ~%d dpi" % (m["pagina"], m["largura_px"],
                                                            m["dpi"]))


def _segundos(minimo, maximo):
    """
    Tipo do argparse para --delay. `float()` aceita "nan", "inf" e "1e999":
    `time.sleep(nan)` rebentava com ValueError e `inf` prendia o processo.
    """
    def segundos(texto):
        try:
            valor = float(texto)
        except (TypeError, ValueError):
            raise argparse.ArgumentTypeError("%r nao e um numero de segundos" % texto) from None
        if not math.isfinite(valor) or valor < minimo or valor > maximo:
            raise argparse.ArgumentTypeError("%r fora de %g a %g segundos"
                                             % (texto, minimo, maximo))
        return valor
    return segundos


AJUDA_DELAY = ("Base da pausa sorteada entre pedidos ao mesmo servidor, em segundos (padrao "
               "%.1f; de 0 a 60). Vale tambem de uma execucao para a seguinte; processos ao "
               "mesmo tempo nao se coordenam." % DEFAULT_DELAY)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="hemeroteca_bn.py",
        description="Hemeroteca Digital Brasileira (BN): edicoes por termo, PDF da edicao, "
                    "paginas e recortes. Ver o cabecalho do ficheiro para os detalhes.",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("edicoes", help="Lista as edicoes de um periodico em que o termo ocorre.")
    p.add_argument("bib", help="Identificador do periodico, com sufixo de decada (ex. 089842_05).")
    p.add_argument("termo", help="Termo de busca em texto simples, sem aspas nem %%20 (o script "
                                 "envia a frase exata; a BN ignora acentos).")
    p.add_argument("--delay", type=_segundos(0.0, 60.0), default=DEFAULT_DELAY, help=AJUDA_DELAY)
    p.add_argument("--json", action="store_true", help="Imprime JSON.")
    p.set_defaults(func=cmd_edicoes)

    p = sub.add_parser("pdf", help="Baixa o PDF publico de uma edicao.")
    p.add_argument("bib", help="Identificador do periodico (com ou sem sufixo).")
    p.add_argument("ano", help="Ano da edicao (AAAA).")
    p.add_argument("edicao", help="Numero da edicao como a lista o da (ex. 00193, a00165).")
    p.add_argument("saida", nargs="?", default=None,
                   help="Ficheiro de saida (.pdf) ou pasta (o nome padrao vai dentro dela).")
    p.add_argument("--delay", type=_segundos(0.0, 60.0), default=DEFAULT_DELAY, help=AJUDA_DELAY)
    p.add_argument("--force", action="store_true", help="Sobrescreve se ja existir.")
    p.set_defaults(func=cmd_pdf)

    p = sub.add_parser("paginas", help="Acha as paginas de um PDF que citam o termo.")
    p.add_argument("pdf", help="PDF da edicao.")
    p.add_argument("termo", help="Termo a procurar.")
    p.add_argument("--alternativa", default=None,
                   help="Palavra a tentar quando o termo inteiro nao casa (em vez da mais longa).")
    p.add_argument("--so-termo-inteiro", action="store_true",
                   help="Nao tentar segunda palavra quando o termo inteiro nao casa.")
    p.add_argument("--json", action="store_true", help="Imprime JSON.")
    p.set_defaults(func=cmd_paginas)

    p = sub.add_parser("extrair", help="Grava pagina isolada, PNG, texto e recortes.")
    p.add_argument("pdf", help="PDF da edicao.")
    p.add_argument("pagina", type=int, help="Numero da pagina (1 = primeira).")
    p.add_argument("pasta", help="Pasta de saida.")
    p.add_argument("--termo", default=None, help="Termo para os recortes em volta.")
    p.add_argument("--max-recortes", type=int, default=6, help="Teto de recortes (padrao 6).")
    p.add_argument("--force", action="store_true", help="Sobrescreve ficheiros existentes.")
    p.set_defaults(func=cmd_extrair)

    p = sub.add_parser("dpi", help="Mede a resolucao real das imagens embutidas.")
    p.add_argument("pdf", help="PDF da edicao.")
    p.add_argument("--pagina", type=int, default=None, help="So esta pagina.")
    p.set_defaults(func=cmd_dpi)
    return parser


def main(argv=None):
    _safe_stdout()
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except HemerotecaError as exc:
        print("ERRO: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # pragma: no cover
        print("Interrompido.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
