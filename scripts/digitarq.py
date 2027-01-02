#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
digitarq.py - Utilitario CLI para o DigitArq (Arquivo Nacional Torre do Tombo, Portugal).

O DigitArq e o portal publico do ANTT. Nao exige login para pesquisa, leitura de
fichas descritivas, listagem de imagens nem download das imagens em alta resolucao.

Este utilitario fala diretamente com a API JSON do DigitArq e expoe quatro
subcomandos:

  search   Pesquisa documentos por termo livre, paginando ate ao limite pedido.
           Imprime: referenceCode | datas | ficheiros | GUID | titulo
           Ex.:  python digitarq.py search "TERMO"
                 python digitarq.py search "PT/TT/PRQ" --max 50 --sort reference_code
                 python digitarq.py search "TERMO" --with-images --json
                 python digitarq.py search "TERMO" --de 1850 --ate 1859

  details  Mostra a ficha descritiva de um documento (descricao, filiacao,
           datas, codigo de referencia, GUID do pai). Para a Inquisicao traz o
           campo "Estatuto social".
           Ex.:  python digitarq.py details {GUID}

  images   Lista TODAS as imagens (fileId + nome) de um documento, paginando.
           Ex.:  python digitarq.py images {GUID}
                 python digitarq.py images {GUID} --max 100

  download Baixa uma imagem em alta resolucao por fileId.
           Ex.:  python digitarq.py download {fileId}
                 python digitarq.py download {fileId} folio_007.jpg

  download-lote  Baixa um lote de imagens (ate 50), UMA DE CADA VEZ, com pausa
           sorteada de 1 a 6 s antes de cada pedido e orcamento de pedidos
           (padrao 120, contando retentativas). Reaproveita o que o registo da
           pasta confere e imprime um unico JSON. E o caminho de download da
           varredura multiagente (references/06).
           Ex.:  python digitarq.py download-lote --pasta DIR {fileId} {fileId}
           Saida: 0 tudo ok/cache; 1 erro; 2 argumentos; 10 houve falhas;
                  11 parou no orcamento; 12 parou por sinal do servidor;
                  130 interrompido.

Notas sobre codigos de referencia de paroquias:
  PT/TT/PRQ/<cod-paroquia>/<serie>/<livro>
  serie 001 = baptismos, 002 = casamentos, 003 = obitos, 004 = mistos.

--- PAGINACAO, LEIA ANTES DE CONFIAR NO RESULTADO ---------------------------
A API devolve 10 resultados por pedido e ignora pedidos de pagina maior. Para
ver alem dos 10 primeiros e preciso repetir o pedido movendo `fromIndex`.

A ordenacao PADRAO do portal e por RELEVANCIA, e relevancia NAO da ordem total
estavel: empates trocam de posicao entre pedidos, de modo que paginar por
relevancia repete alguns resultados e pode saltar outros. Verificado em
07/09/2026: com a ordenacao padrao, `fromIndex=10` devolveu 3 itens que ja
tinham vindo na primeira pagina.

Por isso:
  * `--sort relevance` (padrao) preserva a ordem do portal, que e a que serve
    para procurar um NOME. Ao passar da primeira pagina, este script avisa no
    stderr, remove repetidos pelo GUID e diz quantos removeu. Mesmo assim NAO
    ha garantia de completude.
  * `--sort reference_code` (ou outro campo) da ordem estavel e paginacao
    integra, e e o que serve para varrer uma COTA. Verificado: 5 paginas de uma
    query de 43 resultados devolveram 43 unicos, sem sobreposicao.
Escolha conforme a pergunta. Nao existe cursor/snapshot do lado do servidor: se
o acervo mudar durante a paginacao, resultado pode escapar em qualquer modo.

Dependencias: requests e Pillow  ->  pip install -r requirements.txt
(sem o Pillow, o download confere o JPEG so pelos marcadores e avisa)

Sem credenciais, sem dados pessoais e sem GUIDs reais embutidos: todos os
identificadores sao fornecidos pelo utilizador na linha de comandos.
"""

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

BASE = "https://digitarq.arquivos.pt"
SEARCH_URL = BASE + "/api/docs/search"
DETAILS_URL = BASE + "/api/docs/details/{guid}"
IMAGES_URL = BASE + "/rdigital/{guid}"
DISSEMINATION_URL = BASE + "/rdigital/dissemination"
THUMB_URL = BASE + "/rdigital/thumb"

DEFAULT_TIMEOUT = 30  # segundos
USER_AGENT = "digitarq-cli/2.0 (+ancestry-research-skill)"

# O servidor fixa a pagina em 10; pedir mais nao aumenta (verificado 07/09/2026).
SEARCH_PAGE = 10
# Teto de resultados por execucao. 500 = 50 pedidos. Acima disto o caminho certo
# nao e a busca: e localizar o livro e varrer as imagens com `images`.
HARD_CAP = 500
# Campos de ordenacao aceites. Nome errado devolve HTTP 400.
SORT_FIELDS = ("relevance", "reference_code", "title", "dateInitial", "dateFinal")
# Pausa entre pedidos: o DigitArq e servico publico, nao o martele.
DEFAULT_DELAY = 0.5
MAX_RETRIES = 3
# Piso da espera antes de repetir um pedido de metadados que falhou (429, 5xx, rede),
# para nao sobrecarregar o servico mesmo com --delay 0. Dobra a cada tentativa.
ESPERA_MINIMA_RETENTATIVA = 1.0

# Assinaturas de ficheiro de imagem (JPEG, PNG, TIFF LE/BE, GIF, BMP, WEBP=RIFF).
IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"II*\x00", b"MM\x00*",
               b"GIF87a", b"GIF89a", b"BM", b"RIFF")
JPEG_MAGIC = b"\xff\xd8\xff"
# Tetos por imagem. Uma pagina de livro em alta resolucao tem poucos MB; 64 MiB ou
# 120 s ja e resposta anomala (proxy a despejar lixo, ligacao a pingar bytes), e
# o melhor e cortar e fechar a ligacao em vez de ocupar o servidor.
IMAGEM_TETO_BYTES = 64 * 1024 * 1024
IMAGEM_TETO_SEGUNDOS = 120.0
# Quanto do fim do ficheiro se guarda para conferir o marcador final do JPEG.
_CAUDA = 65536


# Teto da espera pedida pelo servidor (Retry-After). Ate aqui respeita-se e tenta-se
# de novo; acima disto o servidor esta a dizer "volte mais tarde", e quem decide
# voltar e o utilizador, nao um processo que fica parado horas.
RETRY_AFTER_TETO = 120.0

# Formatos aceites ANTES de qualquer pedido ou caminho. O fileId vira nome de
# ficheiro e parametro de URL; o GUID vira segmento de URL. Ate 15 digitos cabe em
# inteiro seguro do JavaScript (o maestro de varredura trata os ids como texto, mas
# o limite comum evita divergencia). O formato do GUID foi escrito a partir dos
# GUIDs vistos no portal; nao ha contrato publicado que o garanta.
_RE_FILE_ID = re.compile(r"[0-9]{1,15}")
_RE_GUID = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,63}")


class DigitarqError(Exception):
    """Falha de rede, de contrato da API ou de conteudo inesperado."""


class FalhaImagem(DigitarqError):
    """
    Um pedido de imagem que nao deu ficheiro valido. `motivo` diz o que fazer:
      rede      timeout ou erro de ligacao: vale nova tentativa
      truncado  corpo menor que o anunciado ou JPEG sem marcador final: idem
      status    HTTP diferente de 200 (ver `status` e `retry_after`)
      conteudo  200 que nao e imagem (ou nao e JPEG, onde so JPEG serve)
      limite    passou do teto de bytes ou de tempo
      disco     erro ao gravar na pasta de destino
    """

    def __init__(self, mensagem, motivo, status=None, retry_after=None):
        DigitarqError.__init__(self, mensagem)
        self.motivo = motivo
        self.status = status
        self.retry_after = retry_after


class ServidorPediuEspera(DigitarqError):
    """O servidor pediu uma espera acima do teto: parar em vez de insistir."""

    def __init__(self, segundos):
        self.segundos = segundos
        DigitarqError.__init__(
            self, "o servidor pediu espera de %d s (acima do teto de %d s); "
                  "pare e tente mais tarde" % (int(min(segundos, 10 ** 9)), RETRY_AFTER_TETO))


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _safe_stdout():
    """
    No Windows, a saida redirecionada vai em cp1252: nome fora do latim rebenta, e
    quem le o --json como UTF-8 recebe erro ate com um "Ze" acentuado (verificado).
    A saida e sempre UTF-8; errors="replace" fica para o que nem UTF-8 escreve.
    """
    # No stderr, o que nem UTF-8 escreve sai como \udcXX: o diagnostico nao perde a letra.
    for stream, erros in ((sys.stdout, "replace"), (sys.stderr, "backslashreplace")):
        try:
            stream.reconfigure(encoding="utf-8", errors=erros)
        except (AttributeError, ValueError):  # pragma: no cover
            pass


def _session():
    """Cria uma sessao HTTP com cabecalho de User-Agent."""
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


def _segundos(minimo, maximo):
    """
    Tipo do argparse para pausas em segundos. `float()` aceita "nan", "inf" e
    "1e999"; `time.sleep(nan)` rebenta com ValueError depois de ja ter havido
    pedidos, e `inf` prende o processo para sempre. Recusa-se na linha de comandos.
    """
    def segundos(texto):
        try:
            valor = float(texto)
        except (TypeError, ValueError):
            raise argparse.ArgumentTypeError("%r nao e um numero de segundos" % texto) from None
        if not math.isfinite(valor) or valor < minimo or valor > maximo:
            raise argparse.ArgumentTypeError(
                "%r fora da faixa de %g a %g segundos" % (texto, minimo, maximo))
        return valor
    return segundos


def _file_id(valor):
    """
    fileId so com digitos ASCII (1 a 15). `str.isdigit()` aceitava o "2" sobrescrito
    e digitos arabes, e um `$` no fim da regex aceitava "123" seguido de quebra de
    linha; o id vira nome de ficheiro, por isso "../../x" tem de ser barrado antes
    de qualquer caminho.
    """
    if not isinstance(valor, str) or not _RE_FILE_ID.fullmatch(valor):
        raise DigitarqError("fileId invalido: %r (esperado 1 a 15 digitos)" % (valor,))
    return valor


def _guid(valor):
    """GUID so com letras, digitos e hifen, sem comecar por hifen (nao vira opcao)."""
    if not isinstance(valor, str) or not _RE_GUID.fullmatch(valor):
        raise DigitarqError("GUID invalido: %r" % (valor,))
    return valor


def _espera_retry_after(valor, padrao, agora=None):
    """
    Converte o cabecalho Retry-After em segundos de espera.

    Aceita segundos ou data HTTP. A versao anterior fazia `max(float(valor), x)`:
    "nan" passava (max devolve nan) e `time.sleep(nan)` rebentava; "86400"
    prendia o processo um dia inteiro. Data sem fuso e tratada como UTC (subtrair
    data sem fuso de data com fuso lancava TypeError). Ilegivel, negativo, nao
    finito ou no passado dao `padrao`. Acima do teto lanca ServidorPediuEspera.
    """
    if valor is None:
        return padrao
    texto = str(valor).strip()
    if not texto:
        return padrao
    try:
        segundos = float(texto)
    except ValueError:
        try:
            quando = parsedate_to_datetime(texto)
        except (TypeError, ValueError, IndexError, OverflowError):
            return padrao
        if quando is None:
            return padrao
        if quando.tzinfo is None:
            quando = quando.replace(tzinfo=timezone.utc)
        if agora is None:
            agora = datetime.now(timezone.utc)
        segundos = (quando - agora).total_seconds()
        if segundos <= 0:
            return padrao
    if not math.isfinite(segundos) or segundos < 0:
        return padrao
    if segundos > RETRY_AFTER_TETO:
        raise ServidorPediuEspera(segundos)
    return segundos


def _get_json(session, url, params=None, delay=DEFAULT_DELAY):
    """
    GET que devolve JSON, com timeout e uma retentativa educada em 429/5xx.
    Levanta DigitarqError (nunca SystemExit: o modulo tem de ser importavel).
    """
    # O tempo antes de uma nova tentativa comeca no --delay, mas nunca abaixo de
    # ESPERA_MINIMA_RETENTATIVA: com --delay 0 ele comecava em 0 e dobrava para 0, e as
    # tentativas em 429/5xx saiam em sequencia, justamente quando o servidor pedia calma.
    espera = max(delay, ESPERA_MINIMA_RETENTATIVA)
    ultimo = ""
    for tentativa in range(1, MAX_RETRIES + 1):
        try:
            # Sem seguir redirecionamento: cada pedido ao servico passa por aqui e
            # pela pausa; um 3xx seguido sozinho seria um pedido a mais, sem pausa.
            resp = session.get(url, params=params, timeout=DEFAULT_TIMEOUT,
                               allow_redirects=False)
        except requests.exceptions.Timeout:
            ultimo = "tempo esgotado (timeout)"
        except requests.exceptions.RequestException as exc:
            ultimo = "erro de rede: %s" % exc
        else:
            if 300 <= resp.status_code < 400:
                raise DigitarqError("HTTP %s (redirecionamento) ao contactar %s; o programa "
                                    "nao segue redirecionamentos" % (resp.status_code, url))
            if resp.status_code == 429 or 500 <= resp.status_code < 600:
                ultimo = "HTTP %s" % resp.status_code
                if tentativa < MAX_RETRIES:
                    # Lanca ServidorPediuEspera se o servidor pedir mais que o teto.
                    pedida = _espera_retry_after(resp.headers.get("Retry-After"), espera)
                    time.sleep(max(pedida, espera))
                    espera *= 2
                    continue
            elif not resp.ok:
                raise DigitarqError("HTTP %s ao contactar %s" % (resp.status_code, url))
            else:
                try:
                    return resp.json()
                except ValueError:
                    raise DigitarqError("resposta nao e JSON valido de %s" % url) from None
        if tentativa < MAX_RETRIES:
            time.sleep(espera)
            espera *= 2
    raise DigitarqError("falhou %d vezes ao contactar %s (%s)" % (MAX_RETRIES, url, ultimo))


def _flatten_date(value):
    """
    Normaliza um campo de data. A API ora devolve uma string, ora um dict
    {"value": "1700-01-01", ...}, ora um dict com TODOS os campos a null.
    Devolve sempre uma string; string vazia quando nao ha data utilizavel.
    NUNCA devolve JSON cru: um dict vazio na tela e ruido, nao informacao.
    """
    if value is None:
        return ""
    if isinstance(value, dict):
        for key in ("value", "date", "text", "displayValue"):
            if value.get(key):
                return str(value[key])
        return ""
    return str(value)


def _flatten_text(value):
    """
    Normaliza campos de texto que podem vir como string, lista de strings,
    ou lista/dict aninhado. Devolve uma string legivel.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        parts = [_flatten_text(item) for item in value]
        return " / ".join(p for p in parts if p)
    if isinstance(value, dict):
        for key in ("value", "text", "displayValue", "title", "name"):
            if value.get(key):
                return _flatten_text(value[key])
        return ""
    return str(value)


def _first_present(d, keys, default=""):
    """Devolve o primeiro valor nao-vazio entre varias chaves possiveis."""
    if not isinstance(d, dict):
        return default
    for key in keys:
        if key in d and d[key] not in (None, "", [], {}):
            return d[key]
    return default


def _files_label(item):
    """
    Quantos ficheiros digitais o resultado declara.

    ATENCAO: o resultado da BUSCA nao traz `hasImages` (a chave simplesmente nao
    existe ali; quem a tem e o `details`). O que existe e `filesCount`. A versao
    anterior deste script procurava `hasImages` na busca, nao encontrava, e por
    isso imprimia SEMPRE "imagens=nao", inclusive para livros digitalizados.

    Rotulamos "ficheiros", nao "imagens", de proposito: `filesCount` conta os
    objetos digitais associados a ficha. Num livro paroquial conferido em
    07/09/2026 os 284 ficheiros eram 284 JPEG, mas o contrato da API nao promete
    que todo ficheiro seja imagem. Use `details` para confirmar `hasImages`.
    """
    valor = item.get("filesCount")
    if valor is None:
        return "?"
    try:
        return str(int(valor))
    except (TypeError, ValueError, OverflowError):      # 1e400 no JSON vira infinito
        return "?"


def _guid_of(item):
    return _flatten_text(_first_present(item, ["id", "guid", "objectId"]))


def _datas_of(item):
    d_ini = _flatten_date(_first_present(item, ["dateInitial", "startDate"]))
    d_fim = _flatten_date(_first_present(item, ["dateFinal", "endDate"]))
    if d_fim and d_fim != d_ini:
        return "%s a %s" % (d_ini or "s/data", d_fim)
    return d_ini or "s/data"


# --------------------------------------------------------------------------- #
# Busca com paginacao
# --------------------------------------------------------------------------- #
def _dia_da_busca(texto, fim=False):
    """
    AAAA ou AAAA-MM-DD, sempre devolvido com dia. O ano sozinho vira o seu primeiro ou
    ultimo dia, porque o servidor responde HTTP 500 a "1850". ValueError se nao for data.
    """
    t = str(texto).strip()
    if re.fullmatch(r"[0-9]{4}", t):
        t += "-12-31" if fim else "-01-01"
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", t):
        raise ValueError("%r nao e uma data: use AAAA ou AAAA-MM-DD" % (texto,))
    try:
        datetime.strptime(t, "%Y-%m-%d")
    except ValueError:
        raise ValueError("%r nao existe no calendario" % (texto,)) from None
    return t


def _data_da_busca(fim):
    """O mesmo, como tipo do argparse para --de/--ate."""
    def data(texto):
        try:
            return _dia_da_busca(texto, fim)
        except ValueError as e:
            raise argparse.ArgumentTypeError(str(e)) from None
    return data


NOTA_DATAS = ("o filtro de datas do DigitArq so traz documento que cabe INTEIRO no periodo: "
              "livro que comeca antes ou acaba depois, e ficha sem data, ficam de fora. A data "
              "e a da ficha no catalogo, nao a de tudo o que o documento conta. "
              "Zero aqui nao prova nada. Para achar o livro que cobre um ano, repita sem "
              "--de/--ate, com --sort dateInitial")


def search(session, termo, obj_type="DOCUMENT", limit=30, sort="relevance",
           order="asc", with_images=False, delay=DEFAULT_DELAY, avisar=None,
           de=None, ate=None):
    """
    Pagina a busca ate reunir `limit` resultados ou esgotar o total.

    Devolve (resultados, total, notas). `notas` e uma lista de avisos em texto:
    repetidos removidos, paginacao interrompida, contrato inesperado. O chamador
    decide o que mostrar; nada e escondido.
    """
    if sort not in SORT_FIELDS:
        raise DigitarqError("sort invalido: %r. Aceites: %s" % (sort, ", ".join(SORT_FIELDS)))
    if limit is None or limit < 1:
        raise DigitarqError("--max tem de ser >= 1")
    try:
        # Aqui, e nao so no argparse: quem importa search() tambem pode passar "1850".
        de = None if de is None else _dia_da_busca(de)
        ate = None if ate is None else _dia_da_busca(ate, fim=True)
    except ValueError as e:
        raise DigitarqError(str(e)) from None
    if de and ate and de > ate:
        # O servidor responde 0 a um periodo ao contrario, sem dizer porque.
        raise DigitarqError("--de (%s) e posterior a --ate (%s)" % (de, ate))
    teto = min(limit, HARD_CAP)
    notas = [NOTA_DATAS] if de or ate else []
    if limit > HARD_CAP:
        notas.append("pedido de %d cortado no teto de %d resultados por execucao "
                     "(acima disto, localize o livro e use o subcomando images)"
                     % (limit, HARD_CAP))
    if avisar is None:
        avisar = lambda _m: None  # noqa: E731

    resultados, vistos, total, offset = [], set(), None, 0
    repetidos = 0
    while True:
        params = {"query": termo, "objType": obj_type,
                  "fromIndex": offset, "max": SEARCH_PAGE, "sortField": sort}
        if sort != "relevance":
            params["sortOrder"] = order
        if with_images:
            params["hasImages"] = "true"
        if de:
            params["dateInitial"] = de
        if ate:
            params["dateFinal"] = ate

        data = _get_json(session, SEARCH_URL, params=params, delay=delay)
        if not isinstance(data, dict):
            raise DigitarqError("resposta da busca fora do formato esperado; repita. "
                                "Isto nao e um zero")
        pagina = data.get("results")

        # O total e relido a cada pagina: se o acervo mudar durante a varredura,
        # e melhor saber do que continuar com um numero congelado.
        novo_total = data.get("total")
        try:
            novo_total = None if isinstance(novo_total, bool) else int(novo_total)
        except (TypeError, ValueError, OverflowError):
            novo_total = None
        if novo_total is not None:
            if total is not None and novo_total != total:
                notas.append("o total mudou durante a paginacao (%d -> %d): o acervo "
                             "foi alterado, o resultado pode estar incompleto"
                             % (total, novo_total))
            total = novo_total

        if not isinstance(pagina, list) or not all(isinstance(i, dict) for i in pagina):
            if not resultados:
                raise DigitarqError("'results' da busca fora do formato esperado; repita. "
                                    "Isto nao e um zero")
            notas.append("a API devolveu 'results' fora do formato esperado; "
                         "paginacao interrompida")
            break

        if not pagina:
            if total is not None and offset < total:
                notas.append("o servidor anuncia %d resultados e mandou uma pagina vazia em "
                             "fromIndex=%d: a busca ficou INCOMPLETA, nao e um zero"
                             % (total, offset))
            break

        antes = len(resultados)
        for item in pagina:
            guid = _guid_of(item)
            chave = guid or json.dumps(item, sort_keys=True)[:200]
            if chave in vistos:
                repetidos += 1
                continue
            vistos.add(chave)
            resultados.append(item)

        if len(resultados) == antes:
            # A pagina inteira era repetida: sem progresso, parar em vez de
            # rodar em circulos gastando pedidos do servico publico.
            notas.append("pagina em fromIndex=%d nao trouxe nenhum resultado novo; "
                         "paginacao interrompida" % offset)
            break

        offset += len(pagina)
        if len(resultados) >= teto:
            break
        if total is not None and offset >= total:
            break
        if len(pagina) < SEARCH_PAGE and total is not None and offset < total:
            notas.append("o servidor devolveu %d resultados (menos que a pagina de %d) "
                         "antes de esgotar o total; paginacao interrompida"
                         % (len(pagina), SEARCH_PAGE))
            break
        time.sleep(delay)

    if repetidos:
        notas.append("%d resultado(s) repetido(s) removido(s) por GUID%s"
                     % (repetidos,
                        " (efeito da ordenacao por relevancia; use --sort reference_code "
                        "para paginacao integra)" if sort == "relevance" else ""))
    return resultados[:teto], total, notas


def cmd_search(args):
    session = _session()
    if args.sort == "relevance" and args.max > SEARCH_PAGE:
        sys.stderr.write(
            "Aviso: --sort relevance nao da ordem estavel; alem da primeira pagina pode\n"
            "       repetir e saltar resultados. Para varrer uma cota de forma integra\n"
            "       use --sort reference_code.\n")

    resultados, total, notas = search(
        session, args.termo, obj_type=args.obj_type, limit=args.max,
        sort=args.sort, order=args.order, with_images=args.with_images,
        delay=args.delay, de=args.de, ate=args.ate)

    if args.json:
        print(json.dumps({"total": total, "returned": len(resultados),
                          "notes": notas, "results": resultados},
                         ensure_ascii=False, indent=2))
        return

    print("Total de resultados: %s" % (total if total is not None else "?"))
    if not resultados:
        # Quem guarda so a saida normal nao pode ficar com um zero que o site nao disse.
        print("(busca INCOMPLETA: o site diz haver %d e nao enviou nenhum; repita)" % total
              if total else "(sem resultados)" if total == 0
              else "(o site nao disse quantos ha, e isto nao e um zero; repita)")
        for n in notas:
            sys.stderr.write("Aviso: %s\n" % n)
        return

    print("-" * 78)
    for item in resultados:
        ref = _flatten_text(_first_present(item, ["referenceCode", "reference"]))
        title = _flatten_text(_first_present(item, ["titles", "title", "name"]))
        print("%s | %s | ficheiros=%s | %s"
              % (ref or "s/ref", _datas_of(item), _files_label(item), _guid_of(item)))
        if title:
            print("    %s" % title)
    print("-" * 78)
    print("Mostrados %d de %s." % (len(resultados), total if total is not None else "?"))
    if total is not None and len(resultados) < total:
        print("Faltam %d: repita com --max maior (teto %d) ou refine o termo."
              % (total - len(resultados), HARD_CAP))
    for n in notas:
        sys.stderr.write("Aviso: %s\n" % n)


# --------------------------------------------------------------------------- #
# Subcomando: details
# --------------------------------------------------------------------------- #
def cmd_details(args):
    _guid(args.guid)
    session = _session()
    data = _get_json(session, DETAILS_URL.format(guid=args.guid))
    if not isinstance(data, dict):
        raise DigitarqError("ficha fora do formato esperado; repita a consulta")

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return

    guid = _guid_of(data) or args.guid
    ref = _flatten_text(_first_present(data, ["referenceCode", "reference"]))
    title = _flatten_text(_first_present(data, ["titles", "title", "name"]))
    parent = _flatten_text(_first_present(data, ["parentId", "parent", "parentGuid"]))
    descricao = _flatten_text(
        _first_present(data, ["scopeContent", "description", "scopeAndContent"]))
    filiacao = _flatten_text(_first_present(data, ["filiacao", "filiation"]))
    estatuto = _flatten_text(
        _first_present(data, ["estatutoSocial", "socialStatus", "estatuto"]))
    # Aqui a chave EXISTE: e o details, nao a busca.
    tem_img = data.get("hasImages")
    tem_img = "sim" if tem_img is True else ("nao" if tem_img is False else "?")

    print("=" * 78)
    print("GUID:            %s" % guid)
    if ref:
        print("Cod. referencia: %s" % ref)
    if title:
        print("Titulo:          %s" % title)
    datas = _datas_of(data)
    if datas and datas != "s/data":
        print("Datas:           %s" % datas)
    print("Tem imagens:     %s" % tem_img)
    if parent:
        print("Pai (parent):    %s" % parent)
    if filiacao:
        print("Filiacao:        %s" % filiacao)
    if estatuto:
        print("Estatuto social: %s" % estatuto)
    if descricao:
        print("-" * 78)
        print("Descricao:")
        print(descricao)
    print("=" * 78)


# --------------------------------------------------------------------------- #
# Subcomando: images
# --------------------------------------------------------------------------- #
def _image_integer(value, field):
    # bool e float passam em int(), mas nao sao posicoes inteiras do contrato.
    if isinstance(value, bool) or not (
        isinstance(value, int) or
        (isinstance(value, str) and value.isascii() and value.isdigit())
    ):
        raise DigitarqError("campo de imagens %s ausente ou invalido" % field)
    result = int(value)
    if result < 0:
        raise DigitarqError("campo de imagens %s negativo" % field)
    return result


def list_images(session, guid, limit=None, delay=DEFAULT_DELAY, start=0):
    """
    Enumera imagens a partir de start (base zero), validando cada pagina.
    'from' era ignorado pelo servidor e repetia o inicio; fromIndex e o
    deslocamento verificado em 07/09/2026. Uma lista repetida nao e cobertura.
    """
    start = _image_integer(start, "start")
    if limit is not None:
        limit = _image_integer(limit, "max")
        if limit == 0:
            raise DigitarqError("--max tem de ser >= 1")
    imagens, vistos, total, offset = [], set(), None, start
    while True:
        pedido = 500 if limit is None else min(500, limit - len(imagens))
        data = _get_json(session, IMAGES_URL.format(guid=guid),
                         params={"fromIndex": offset, "max": pedido}, delay=delay)
        if not isinstance(data, dict):
            raise DigitarqError("resposta de imagens fora do formato esperado")
        recebido = _image_integer(data.get("fromIndex"), "fromIndex")
        if recebido != offset:
            raise DigitarqError("fromIndex devolvido %d difere do pedido %d" % (recebido, offset))
        novo_total = _image_integer(data.get("total"), "total")
        if total is not None and novo_total != total:
            raise DigitarqError("total de imagens mudou durante a paginacao; repita a consulta")
        total = novo_total
        pagina = data.get("results")
        if not isinstance(pagina, list):
            raise DigitarqError("results de imagens fora do formato esperado")
        if not pagina:
            if offset < total:
                raise DigitarqError("pagina vazia antes do total de imagens; cobertura incompleta")
            break
        if offset + len(pagina) > total:
            raise DigitarqError("pagina excede o total declarado de imagens")
        for item in pagina:
            ident = item.get("id") if isinstance(item, dict) else None
            if isinstance(ident, bool) or not isinstance(ident, (str, int)) or ident == "":
                raise DigitarqError("imagem sem id valido; cobertura nao verificavel")
            chave = str(ident)
            if chave in vistos:
                raise DigitarqError("id de imagem repetido; cobertura nao verificavel")
            vistos.add(chave)
        imagens.extend(pagina)
        offset = recebido + len(pagina)
        if limit is not None and len(imagens) >= limit:
            break
        if offset >= total:
            break
        time.sleep(delay)
    if limit is not None:
        imagens = imagens[:limit]
    return imagens, total


def fnv1a32(texto):
    """FNV-1a de 32 bits sobre um texto ASCII, como "fnv1a32:" + 8 hexadecimais."""
    h = 0x811C9DC5
    for byte in texto.encode("ascii"):
        h ^= byte
        h = (h * 16777619) & 0xFFFFFFFF
    return "fnv1a32:%08x" % h


def conferencia_lista(guid, inicio, total, ids):
    """
    Soma de conferencia da lista de imagens: FNV-1a de 32 bits sobre
    "GUID|inicio|total|id1,id2,...". Nao e seguranca: serve para o maestro de
    varredura apanhar um digito trocado, um total alterado ou a lista de OUTRO
    livro quando ela passa por um agente. So com os ids, a lista do livro B passava
    com o GUID do livro A, e as imagens de B ficavam citadas como prova de A. O
    mesmo calculo existe no template JS e no Python, com os mesmos vetores.
    """
    return fnv1a32("%s|%d|%d|%s" % (guid, inicio, total, ",".join(ids)))


def _ids_numericos(imagens):
    """Ids como texto, ou None se algum nao for 1 a 15 digitos ASCII."""
    ids = []
    for item in imagens:
        ident = item.get("id") if isinstance(item, dict) else None
        if isinstance(ident, bool) or not isinstance(ident, (int, str)):
            return None
        texto = str(ident)
        if not _RE_FILE_ID.fullmatch(texto):
            return None
        ids.append(texto)
    return ids


def cmd_images(args):
    _guid(args.guid)
    session = _session()
    imagens, total = list_images(session, args.guid, limit=args.max, delay=args.delay,
                                 start=args.start)

    if args.json:
        saida = {"guid": args.guid, "fromIndex": args.start, "total": total,
                 "returned": len(imagens), "results": imagens}
        # `ids` e `conferencia` sao o que o maestro de varredura consome. So saem
        # quando todos os ids sao numericos: um id fora do formato nao pode ser
        # baixado pelo download-lote, e uma lista meio aproveitavel engana mais
        # do que nenhuma. A conferencia prende a lista ao livro (GUID), a janela e
        # ao total.
        ids = _ids_numericos(imagens)
        if ids is None:
            sys.stderr.write("Aviso: ha ids de imagem nao numericos; 'ids' e 'conferencia' "
                             "omitidos do JSON (o download-lote so aceita fileId numerico)\n")
        else:
            saida["ids"] = ids
            saida["conferencia"] = conferencia_lista(args.guid, args.start, total, ids)
        print(json.dumps(saida, ensure_ascii=False, indent=2))
        return

    if not imagens:
        print("(sem imagens no intervalo solicitado)")
        return

    print("Imagens do documento %s: %d de %s"
          % (args.guid, len(imagens), total if total is not None else "?"))
    print("-" * 78)
    for item in imagens:
        file_id = _flatten_text(_first_present(item, ["id", "fileId"]))
        name = _flatten_text(_first_present(item, ["name", "title", "label"]))
        print("fileId=%s\t%s" % (file_id or "?", name or ""))
    print("-" * 78)
    print("Para baixar:  python digitarq.py download <fileId> [saida.jpg]")


# --------------------------------------------------------------------------- #
# Download de uma imagem (usado por `download` e `download-lote`)
# --------------------------------------------------------------------------- #
def _fechar(resp):
    fechar = getattr(resp, "close", None)
    if fechar is not None:
        fechar()


def _jpeg_completo(cauda):
    """
    O JPEG tem de TERMINAR no marcador FF D9 (ignorando zeros e espacos finais).
    A regra antiga ("FF D9 algures nos ultimos 64 KB") aceitava um ficheiro
    cortado logo depois da miniatura EXIF, que tem o seu proprio FF D9.
    """
    return cauda.rstrip(b"\x00 \t\r\n").endswith(b"\xff\xd9")


# No Windows o os.rename recusa destino existente e e atomico; nos outros sistemas
# ele SUBSTITUI, por isso la a publicacao usa os.link (ver _publicar).
_PUBLICAR_COM_RENAME = os.name == "nt"


def _publicar(temporario, destino, sobrescrever):
    """
    Move o temporario para o destino. Sem `sobrescrever`, a publicacao FALHA se o
    destino ja existir, mesmo que ele tenha aparecido durante o download (outro
    processo, outra janela). Nunca ha "conferir se existe" seguido de troca:
    - Windows: os.rename, que e atomico e recusa destino existente (inclusive em
      FAT, exFAT e partilhas de rede);
    - outros sistemas: os.link, que tambem recusa destino existente; onde nao ha
      hard link (FAT, exFAT, algumas partilhas), o nome e reservado com criacao
      exclusiva (O_EXCL) e so entao o temporario substitui a reserva, que e nossa.
      Resta um caso so: outro processo que APAGUE a reserva e ponha la o seu
      ficheiro no instante entre as duas operacoes.
    """
    existe = "'%s' apareceu durante o download; nada foi sobrescrito" % destino
    if sobrescrever:
        os.replace(temporario, destino)
        return
    if _PUBLICAR_COM_RENAME:
        try:
            os.rename(temporario, destino)
        except FileExistsError:
            raise FalhaImagem(existe, "existe") from None
        return
    try:
        os.link(temporario, destino)
    except FileExistsError:
        raise FalhaImagem(existe, "existe") from None
    except (OSError, NotImplementedError, AttributeError):
        try:
            fd = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                         | getattr(os, "O_BINARY", 0))
        except FileExistsError:
            raise FalhaImagem(existe, "existe") from None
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
    for espera in ESPERAS_REGISTO + (None,):
        try:
            os.remove(temporario)
            return
        except OSError:
            if espera is None:
                # O destino ja esta publicado; sobra o temporario, que e um segundo
                # nome do mesmo ficheiro. Avisa para quem limpar a pasta.
                sys.stderr.write("Aviso: nao foi possivel apagar o temporario '%s'; "
                                 "apague-o a mao\n" % temporario)
                return
            time.sleep(espera)


def _decodificador():
    """Os modulos do Pillow que a conferencia usa, ou None se nao estao instalados."""
    try:
        from PIL import Image, ImageSequence
    except ImportError:
        return None
    return Image, ImageSequence


def _pillow_instalado():
    # A mesma importacao que a conferencia usa: "import PIL" podia funcionar com uma
    # instalacao incompleta em que "from PIL import Image" falha.
    return _decodificador() is not None


def _conferir_imagem(caminho, formatos=("JPEG", "MPO")):
    """
    Decodifica a imagem inteira (todos os quadros). `formatos` limita os formatos
    aceites (None aceita qualquer um que o Pillow abra). Devolve um par (estado,
    detalhe): "decodificado"; "invalido" (o decodificador recusou o conteudo);
    "limite" (imagem grande demais para a protecao do Pillow); "local" (falta de
    memoria ou erro do disco ao ler o temporario: problema desta maquina, nao do
    servidor nem da imagem); "sem_pillow" (a conferencia fica so nos marcadores).
    Os marcadores FF D8 e FF D9 sozinhos deixavam passar um corpo sem imagem.
    """
    dec = _decodificador()
    if dec is None:
        return "sem_pillow", None
    Image, ImageSequence = dec
    from PIL import ImageFile
    # Quem importar este modulo pode ter ligado LOAD_TRUNCATED_IMAGES; aqui o JPEG
    # truncado tem de falhar, entao a conferencia desliga-o e repoe no fim.
    anterior = ImageFile.LOAD_TRUNCATED_IMAGES
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    try:
        with Image.open(caminho) as im:
            if formatos is not None and im.format not in formatos:
                return "invalido", "formato %s" % im.format
            for quadro in ImageSequence.Iterator(im):
                quadro.load()
        return "decodificado", None
    except Image.DecompressionBombError as exc:
        return "limite", "imagem grande demais para conferir (%s)" % exc
    except MemoryError:
        return "local", "memoria insuficiente para decodificar a imagem"
    except (PermissionError, FileNotFoundError, IsADirectoryError) as exc:
        return "local", "erro ao ler o temporario: %s" % exc
    except Exception as exc:  # noqa: BLE001 - o resto e recusa do decodificador
        return "invalido", str(exc)
    finally:
        ImageFile.LOAD_TRUNCATED_IMAGES = anterior


def _baixar_imagem(session, file_id, destino, thumb=False, so_jpeg=False,
                   relogio=time.monotonic, antes_de_publicar=None,
                   teto_bytes=IMAGEM_TETO_BYTES, teto_segundos=IMAGEM_TETO_SEGUNDOS,
                   sobrescrever=False):
    """
    Faz UM pedido de imagem e, se tudo conferir, publica-a em `destino`.

    Decide antes de publicar: so HTTP 200, sem seguir redirecionamento (204, 206 e
    3xx passavam em `resp.ok`, e um 3xx seguido sozinho seria um segundo pedido
    sem pausa); Content-Type de HTML ou JSON e recusado; a assinatura e conferida
    nos primeiros 12 bytes acumulados (o primeiro bloco pode ter 2 bytes);
    Content-Length, quando veio sem Content-Encoding, tem de bater com o recebido;
    JPEG tem de terminar em FF D9 e, com o Pillow instalado, decodificar inteiro.
    O teto de tempo e conferido a cada bloco recebido, nao e um prazo global.
    Grava num temporario de nome unico na mesma pasta e so no fim o publica; sem
    `sobrescrever`, um destino que tenha aparecido entretanto nao e substituido.
    `antes_de_publicar(info)` corre entre a validacao e a publicacao (o lote
    regista o item ai). A resposta e fechada em todo caminho.

    Devolve {arquivo, bytes, sha256, ctype, clen}. Lanca FalhaImagem.
    """
    base = THUMB_URL if thumb else DISSEMINATION_URL
    inicio = relogio()
    try:
        resp = session.get(base, params={"fileId": file_id}, timeout=DEFAULT_TIMEOUT,
                           stream=True, headers={"Accept": "image/*"},
                           allow_redirects=False)
    except requests.exceptions.Timeout:
        raise FalhaImagem("tempo esgotado (timeout) ao baixar fileId=%s" % file_id,
                          "rede") from None
    except requests.exceptions.RequestException as exc:
        raise FalhaImagem("erro de rede ao baixar fileId=%s: %s" % (file_id, exc),
                          "rede") from None

    temporario = None
    try:
        status = getattr(resp, "status_code", None)
        if status != 200:
            raise FalhaImagem("HTTP %s ao baixar fileId=%s" % (status, file_id), "status",
                              status=status, retry_after=resp.headers.get("Retry-After"))
        ctype = (resp.headers.get("Content-Type") or "").lower()
        clen = resp.headers.get("Content-Length")
        codificado = bool(resp.headers.get("Content-Encoding"))
        if "html" in ctype or "json" in ctype:
            raise FalhaImagem(
                "a resposta para fileId=%s nao e uma imagem (Content-Type: %s). "
                "Nada foi gravado; confirme o fileId." % (file_id, ctype or "?"), "conteudo")

        pasta = os.path.dirname(destino) or "."
        os.makedirs(pasta, exist_ok=True)
        fd, temporario = tempfile.mkstemp(prefix=".%s." % os.path.basename(destino),
                                          suffix=".part", dir=pasta)
        resumo = hashlib.sha256()
        total = 0
        cabeca = b""
        cauda = b""
        with os.fdopen(fd, "wb") as fh:
            for pedaco in resp.iter_content(chunk_size=65536):
                if relogio() - inicio > teto_segundos:
                    raise FalhaImagem("fileId=%s passou de %d s; download abortado"
                                      % (file_id, teto_segundos), "limite")
                if not pedaco:
                    continue
                total += len(pedaco)
                if total > teto_bytes:
                    raise FalhaImagem("fileId=%s passou de %d bytes; download abortado"
                                      % (file_id, teto_bytes), "limite")
                if len(cabeca) < 12:
                    cabeca = (cabeca + pedaco)[:12]
                    if len(cabeca) >= 12:
                        _conferir_assinatura(cabeca, file_id, ctype, so_jpeg)
                resumo.update(pedaco)
                cauda = (cauda + pedaco)[-_CAUDA:]
                fh.write(pedaco)
        if len(cabeca) < 12:
            _conferir_assinatura(cabeca, file_id, ctype, so_jpeg)
        if clen is not None and not codificado:
            try:
                esperado = int(clen)
            except ValueError:
                esperado = None
            if esperado is not None and esperado != total:
                raise FalhaImagem("fileId=%s veio com %d de %d bytes anunciados"
                                  % (file_id, total, esperado), "truncado")
        validacao = "assinatura"
        if cabeca.startswith(JPEG_MAGIC):
            if not _jpeg_completo(cauda):
                raise FalhaImagem("fileId=%s: JPEG sem o marcador final (FF D9); corpo "
                                  "truncado" % file_id, "truncado")
            estado, detalhe = _conferir_imagem(temporario)
            validacao = "decodificacao" if estado == "decodificado" else "marcadores"
        elif sobrescrever and os.path.lexists(destino):
            # Outro formato (PNG, TIFF, GIF, BMP, WebP) so substitui um ficheiro com a
            # imagem decodificada: a assinatura sozinha deixava passar lixo.
            estado, detalhe = _conferir_imagem(temporario, formatos=None)
            validacao = "decodificacao" if estado == "decodificado" else "assinatura"
        else:
            estado, detalhe = None, None
        if estado == "invalido":
            raise FalhaImagem("fileId=%s: a imagem nao decodifica (%s); nada foi gravado"
                              % (file_id, detalhe), "conteudo")
        if estado == "limite":
            raise FalhaImagem("fileId=%s: %s; nada foi gravado" % (file_id, detalhe), "limite")
        if estado == "local":
            raise FalhaImagem("fileId=%s: %s" % (file_id, detalhe), "disco")
        if estado == "sem_pillow" and sobrescrever and os.path.lexists(destino):
            raise FalhaImagem(
                "fileId=%s: sem o Pillow a imagem so e conferida pela assinatura, e isso "
                "nao basta para substituir '%s' com --force; instale o Pillow "
                "(pip install -r requirements.txt)" % (file_id, destino), "conteudo")
        info = {"arquivo": destino, "bytes": total, "sha256": resumo.hexdigest(),
                "ctype": ctype, "clen": clen, "validacao": validacao}
        if antes_de_publicar is not None:
            antes_de_publicar(info)
        _publicar(temporario, destino, sobrescrever)
        temporario = None
        return info
    except requests.exceptions.RequestException as exc:
        # Tem de vir antes do OSError: as excecoes do requests herdam de IOError.
        raise FalhaImagem("ligacao interrompida a meio de fileId=%s: %s" % (file_id, exc),
                          "truncado") from None
    except OSError as exc:
        raise FalhaImagem("erro ao gravar '%s': %s" % (destino, exc), "disco") from None
    finally:
        _fechar(resp)
        if temporario is not None:
            try:
                os.remove(temporario)
            except OSError:
                pass


def _conferir_assinatura(cabeca, file_id, ctype, so_jpeg):
    aceites = (JPEG_MAGIC,) if so_jpeg else IMAGE_MAGIC
    if not cabeca.startswith(aceites):
        raise FalhaImagem(
            "a resposta para fileId=%s nao e uma imagem%s (Content-Type: %s). "
            "Nada foi gravado; confirme o fileId."
            % (file_id, " JPEG" if so_jpeg else "", ctype or "?"), "conteudo")


# --------------------------------------------------------------------------- #
# Subcomando: download
# --------------------------------------------------------------------------- #
def cmd_download(args):
    _file_id(args.file_id)
    session = _session()
    out = args.saida or ("thumb_%s.jpg" % args.file_id if args.thumb else "%s.jpg" % args.file_id)
    out = os.path.abspath(out)

    if os.path.lexists(out) and not args.force:
        raise DigitarqError("'%s' ja existe. Use --force para sobrescrever ou indique "
                            "outro nome de saida." % out)

    # DECIDIR ANTES DE GRAVAR. A versao anterior avisava no stderr e gravava a
    # pagina de erro como .jpg, saindo com codigo 0; se o destino ja existisse,
    # destruia o ficheiro bom. _baixar_imagem so publica depois de conferir.
    info = _baixar_imagem(session, args.file_id, out, thumb=args.thumb,
                          sobrescrever=bool(args.force))
    if info["validacao"] == "marcadores":
        sys.stderr.write("Aviso: Pillow nao instalado; o JPEG foi conferido so pelos "
                         "marcadores, sem decodificar (pip install -r requirements.txt)\n")
    print("Gravado: %s (%d bytes)" % (out, info["bytes"]))


# --------------------------------------------------------------------------- #
# Download em lote (download-lote): o unico caminho de download da varredura
# --------------------------------------------------------------------------- #
# Codigos de saida do download-lote. 2 fica reservado ao argparse.
SAIDA_OK = 0
SAIDA_ERRO = 1
SAIDA_COM_FALHAS = 10
SAIDA_ORCAMENTO = 11
SAIDA_SERVIDOR = 12
SAIDA_INTERROMPIDO = 130

LOTE_MAX_IDS = 50
ORCAMENTO_PADRAO = 120
REGISTO = ".digitarq-lote.json"
REGISTO_VERSAO = 1
# Pausa sorteada antes de CADA pedido de imagem, inclusive o primeiro. Existe para
# nao sobrecarregar o servico publico: um pedido de cada vez, com folga entre eles.
# Depois de o servidor pedir calma (429, ou 503 com Retry-After) a faixa dobra,
# uma vez so, ate ao fim do processo.
PAUSA_LOTE = (1.0, 6.0)
PAUSA_LOTE_APOS_SINAL = (2.0, 12.0)
# Espera quando o 429/503 nao diz quanto esperar.
ESPERA_SINAL_PADRAO = 30.0
# Tentativas por imagem e esperas extra entre elas (alem da pausa sorteada).
TENTATIVAS_IMAGEM = 3
ESPERA_RETENTATIVA = (2.0, 4.0)
# Pedidos seguidos sem imagem valida que fazem parar: um servidor em pane recebe
# no maximo isto por processo.
FALHAS_SEGUIDAS_MAX = 3
# Esperas entre tentativas de gravar o registo quando o Windows o tem preso
# (antivirus, indexador, sincronizacao).
ESPERAS_REGISTO = (0.05, 0.15, 0.4)
EVENTOS_MAX = 500


def _orcamento(texto):
    """Tipo do argparse para --orcamento: inteiro >= 1 (0, negativo e texto saem 2)."""
    if not (isinstance(texto, str) and texto.isascii() and texto.isdigit()) or int(texto) < 1:
        raise argparse.ArgumentTypeError("%r nao e um inteiro >= 1" % texto)
    return int(texto)


def _agora_utc():
    return datetime.now(timezone.utc)


def _carimbo(quando):
    return quando.isoformat(timespec="milliseconds")


def _sha256_ficheiro(caminho):
    h = hashlib.sha256()
    with open(caminho, "rb") as fh:
        for bloco in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def _ler_registo(pasta, tipo):
    """
    Le o registo da pasta. Pasta sem registo comeca vazia. Registo ilegivel ou de
    outro tipo (miniatura x alta) e erro antes de qualquer pedido: misturar os dois
    numa pasta faria o cache servir miniatura como pagina em alta resolucao.
    """
    caminho = os.path.join(pasta, REGISTO)
    if not os.path.exists(caminho):
        return {"versao": REGISTO_VERSAO, "tipo": tipo, "itens": {}, "eventos": []}
    try:
        with open(caminho, encoding="utf-8") as fh:
            dados = json.load(fh)
    except (OSError, ValueError) as exc:
        raise DigitarqError("registo '%s' ilegivel (%s); mova-o ou use outra pasta"
                            % (caminho, exc)) from None
    if (not isinstance(dados, dict) or dados.get("versao") != REGISTO_VERSAO
            or not isinstance(dados.get("itens"), dict)
            or not isinstance(dados.get("eventos"), list)):
        raise DigitarqError("registo '%s' fora do formato esperado; mova-o ou use outra pasta"
                            % caminho)
    if dados.get("tipo") != tipo:
        raise DigitarqError("a pasta '%s' tem registo de %s e este pedido e de %s; "
                            "use outra pasta" % (pasta, dados.get("tipo"), tipo))
    return dados


def _gravar_registo(pasta, registo, dormir):
    """
    Escrita atomica: temporario na mesma pasta e os.replace. No Windows o replace
    falha com PermissionError se outro processo tiver o ficheiro aberto; tenta-se
    de novo depois de 50, 150 e 400 ms. Se nunca conseguir, o registo anterior
    fica intacto (o replace e tudo ou nada) e a execucao para.
    """
    caminho = os.path.join(pasta, REGISTO)
    registo["eventos"] = registo["eventos"][-EVENTOS_MAX:]
    fd, temporario = tempfile.mkstemp(prefix=".digitarq-lote.", suffix=".tmp", dir=pasta)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(registo, fh, ensure_ascii=True, indent=1, sort_keys=True)
        esperas = list(ESPERAS_REGISTO)
        while True:
            try:
                os.replace(temporario, caminho)
                temporario = None
                return
            except PermissionError:
                if not esperas:
                    raise DigitarqError("nao foi possivel gravar o registo '%s' (ficheiro "
                                        "preso por outro processo)" % caminho) from None
                dormir(esperas.pop(0))
    finally:
        if temporario is not None:
            try:
                os.remove(temporario)
            except OSError:
                pass


def _estado_cache(pasta, file_id, registo):
    """
    'cache' se o ficheiro existe e confere com o registo; 'baixar' se nao existe;
    'alheio' se existe sem registo ou alterado; 'invalido' se confere com o registo
    mas, registado sem decodificar, agora nao decodifica. Arquivo alheio ou invalido
    nunca e adotado nem sobrescrito: uma miniatura com o mesmo nome passaria por
    pagina boa.
    """
    nome = "%s.jpg" % file_id
    caminho = os.path.join(pasta, nome)
    if not os.path.exists(caminho):
        return "baixar"
    item = registo["itens"].get(file_id)
    if not isinstance(item, dict) or item.get("arquivo") != nome:
        return "alheio"
    try:
        if os.path.getsize(caminho) != item.get("bytes"):
            return "alheio"
        if _sha256_ficheiro(caminho) != item.get("sha256"):
            return "alheio"
    except OSError:
        return "alheio"
    if item.get("validacao") != "decodificacao":
        # Registado por versao antiga ou sem o Pillow: so os marcadores foram vistos.
        # Decodifica agora, no disco, sem pedido; se nao decodificar, o ficheiro fica
        # como esta e o item falha, para ninguem o ler como pagina boa.
        estado, _ = _conferir_imagem(caminho)
        if estado == "decodificado":
            item["validacao"] = "decodificacao"
        elif estado != "sem_pillow":
            return "invalido"  # nao decodifica, ou nao foi possivel decodificar agora
    return "cache"


def baixar_lote(session, ids, pasta, orcamento=ORCAMENTO_PADRAO, thumb=False,
                dormir=None, sortear=None, agora=None):
    """
    Baixa um lote de imagens JPEG, uma de cada vez, para `pasta`.

    Conta PEDIDOS de imagem enviados (com retentativas) contra `orcamento` e para
    ao chegar nele. Para tambem quando o servidor pede: 403, Retry-After acima de
    120 s, ou 3 pedidos seguidos sem imagem valida. Nunca lanca: devolve sempre o
    resultado, com `codigo` (0, 1, 10, 11, 12 ou 130) e um item por id na ordem
    pedida, cada um em ok, cache, falhou ou pendente.
    """
    # Resolvidos na chamada (e nao na definicao) para os testes poderem trocar
    # time.sleep e random.uniform tambem quando o lote corre pela linha de comandos.
    dormir = dormir or time.sleep
    sortear = sortear or random.uniform
    agora = agora or _agora_utc
    tipo = "miniatura" if thumb else "alta"
    resultado = {"versao": REGISTO_VERSAO, "tipo": tipo, "orcamento": orcamento,
                 "pedidos": 0, "parada": None, "sinalServidor": None, "erro": None,
                 "validacaoJpeg": "decodificacao" if _pillow_instalado() else "marcadores",
                 "itens": [], "codigo": SAIDA_OK}
    itens = []
    registo = None
    try:
        if not isinstance(ids, (list, tuple)) or not ids:
            raise DigitarqError("download-lote precisa de pelo menos um fileId")
        if len(ids) > LOTE_MAX_IDS:
            raise DigitarqError("download-lote aceita ate %d fileIds por execucao (veio %d)"
                                % (LOTE_MAX_IDS, len(ids)))
        for file_id in ids:
            _file_id(file_id)
        if len(set(ids)) != len(ids):
            raise DigitarqError("fileId repetido no lote")
        if (isinstance(orcamento, bool) or not isinstance(orcamento, int)
                or orcamento < 1):
            raise DigitarqError("orcamento tem de ser inteiro >= 1")
        # Os itens existem (pendentes, sem tentativa) antes de tocar no disco: um erro
        # de pasta ou de registo devolve o lote inteiro como pendente, com 0 pedidos,
        # e o maestro sabe que nada foi baixado (antes vinha `itens: []`).
        itens = [{"id": i, "estado": "pendente", "arquivo": None, "tentativas": 0,
                  "erro": None} for i in ids]
        resultado["itens"] = itens
        pasta = os.path.abspath(pasta)
        os.makedirs(pasta, exist_ok=True)
        registo = _ler_registo(pasta, tipo)
        resultado["pasta"] = pasta
        _executar_lote(session, itens, pasta, orcamento, thumb, registo, resultado,
                       dormir, sortear, agora)
    except DigitarqError as exc:
        resultado["erro"] = str(exc)
        resultado["parada"] = "erro"
        resultado["codigo"] = SAIDA_ERRO
        return resultado
    except OSError as exc:
        # Pasta que e um ficheiro, sem permissao, disco cheio ao gravar o registo:
        # vira resultado como os outros erros, nunca traceback sem JSON.
        resultado["erro"] = "erro de disco em '%s': %s" % (pasta, exc)
        resultado["parada"] = "erro"
        resultado["codigo"] = SAIDA_ERRO
        return resultado
    except KeyboardInterrupt:
        resultado["parada"] = "interrompido"
        resultado["codigo"] = SAIDA_INTERROMPIDO
        if registo is not None:
            try:
                _gravar_registo(pasta, registo, dormir)
            except (DigitarqError, OSError):
                pass
        return resultado

    if resultado["parada"] == "erro":
        resultado["codigo"] = SAIDA_ERRO
    elif resultado["parada"] == "servidor":
        resultado["codigo"] = SAIDA_SERVIDOR
    elif resultado["parada"] == "orcamento":
        resultado["codigo"] = SAIDA_ORCAMENTO
    elif any(i["estado"] == "falhou" for i in itens):
        resultado["codigo"] = SAIDA_COM_FALHAS
    return resultado


def _executar_lote(session, itens, pasta, orcamento, thumb, registo, resultado,
                   dormir, sortear, agora):
    faixa = PAUSA_LOTE
    falhas_seguidas = 0

    def evento(file_id, tentativa, falha):
        registo["eventos"].append({
            "quando": _carimbo(agora()), "id": file_id, "tentativa": tentativa,
            "motivo": falha.motivo, "status": falha.status,
            "retryAfter": falha.retry_after, "mensagem": str(falha)})

    def parar(motivo, sinal=None):
        resultado["parada"] = motivo
        if sinal is not None:
            resultado["sinalServidor"] = sinal

    for item in itens:
        if resultado["parada"]:
            break
        file_id = item["id"]
        nome = "%s.jpg" % file_id
        estado = _estado_cache(pasta, file_id, registo)
        if estado == "cache":
            item["estado"], item["arquivo"] = "cache", nome
            continue
        if estado == "alheio":
            item["estado"] = "falhou"
            item["erro"] = ("arquivo sem registo ou alterado; mova-o ou use outra pasta")
            continue
        if estado == "invalido":
            item["estado"] = "falhou"
            item["erro"] = ("o ficheiro em cache nao decodificou como JPEG (ou nao foi possivel "
                            "decodifica-lo agora); mova-o ou apague-o e repita (nada foi pedido "
                            "nem sobrescrito)")
            continue

        while not resultado["parada"]:
            if resultado["pedidos"] >= orcamento:
                parar("orcamento")
                break
            # Antes de CADA pedido, para nao sobrecarregar o servico.
            dormir(sortear(*faixa))
            resultado["pedidos"] += 1
            item["tentativas"] += 1
            inicio = agora()

            anterior = registo["itens"].get(file_id)
            registado = []

            def registar(info, item=item, inicio=inicio, nome=nome, registado=registado):
                # O item entra no registo ANTES de o temporario virar o ficheiro
                # final: um ficheiro publicado tem sempre registo que o confira. Se a
                # publicacao falhar depois disto, a entrada e desfeita (abaixo).
                registado.append(True)
                registo["itens"][item["id"]] = {
                    "arquivo": nome, "bytes": info["bytes"], "sha256": info["sha256"],
                    "ctype": info["ctype"], "clen": info["clen"],
                    "validacao": info["validacao"],
                    "tentativas": item["tentativas"], "inicio": _carimbo(inicio),
                    "fim": _carimbo(agora())}
                _gravar_registo(pasta, registo, dormir)

            try:
                _baixar_imagem(session, file_id, os.path.join(pasta, nome), thumb=thumb,
                               so_jpeg=True, antes_de_publicar=registar)
            except FalhaImagem as falha:
                evento(file_id, item["tentativas"], falha)
                item["erro"] = str(falha)
                if registado:
                    # Falhou depois de registar (na publicacao): a entrada nao vale.
                    if anterior is None:
                        registo["itens"].pop(file_id, None)
                    else:
                        registo["itens"][file_id] = anterior
                    try:
                        _gravar_registo(pasta, registo, dormir)
                    except (DigitarqError, OSError):
                        pass  # a gravacao final do lote tenta de novo
                if falha.motivo == "disco":
                    # Disco cheio ou sem permissao: problema local, nao do servidor. Para
                    # ja, sem novos pedidos; nao entra nas falhas seguidas do servidor.
                    item["estado"] = "falhou"
                    resultado["erro"] = str(falha)
                    parar("erro")
                    break
                if falha.motivo == "existe":
                    # Outro processo criou o destino; o ficheiro dele fica intacto.
                    item["estado"] = "falhou"
                    break
                falhas_seguidas += 1
                if falha.motivo == "status" and falha.status == 403:
                    item["estado"] = "falhou"
                    parar("servidor", "403")
                    break
                sinal = falha.motivo == "status" and (
                    falha.status == 429 or (falha.status == 503 and falha.retry_after))
                if sinal:
                    resultado["sinalServidor"] = str(falha.status)
                    try:
                        espera = _espera_retry_after(falha.retry_after, ESPERA_SINAL_PADRAO,
                                                     agora=agora())
                    except ServidorPediuEspera as longa:
                        item["erro"] = str(longa)
                        parar("servidor", str(falha.status))
                        break
                if falhas_seguidas >= FALHAS_SEGUIDAS_MAX:
                    item["estado"] = "falhou"
                    parar("servidor", resultado["sinalServidor"] or "falhas_seguidas")
                    break
                transitoria = sinal or falha.motivo in ("rede", "truncado") or (
                    falha.motivo == "status" and isinstance(falha.status, int)
                    and 500 <= falha.status < 600)
                if not transitoria or item["tentativas"] >= TENTATIVAS_IMAGEM:
                    item["estado"] = "falhou"
                    break
                if sinal:
                    dormir(espera)
                    faixa = PAUSA_LOTE_APOS_SINAL
                else:
                    dormir(ESPERA_RETENTATIVA[min(item["tentativas"],
                                                  len(ESPERA_RETENTATIVA)) - 1])
                continue
            item["estado"], item["arquivo"], item["erro"] = "ok", nome, None
            falhas_seguidas = 0
            break

    for item in itens:
        if item["estado"] == "pendente" and not resultado["parada"]:
            item["estado"] = "falhou"
    _gravar_registo(pasta, registo, dormir)


def cmd_download_lote(args):
    resultado = baixar_lote(_session(), args.ids, args.pasta, orcamento=args.orcamento,
                            thumb=args.thumb)
    # Um unico JSON no stdout em qualquer desfecho: e o que o baixador devolve ao
    # maestro. O resumo humano vai para o stderr.
    print(json.dumps(resultado, ensure_ascii=False, indent=1))
    if resultado["validacaoJpeg"] == "marcadores":
        sys.stderr.write("Aviso: Pillow nao instalado; o JPEG foi conferido so pelos "
                         "marcadores, sem decodificar (pip install -r requirements.txt)\n")
    contagem = {}
    for item in resultado["itens"]:
        contagem[item["estado"]] = contagem.get(item["estado"], 0) + 1
    sys.stderr.write("download-lote: %d ok, %d cache, %d falhou, %d pendente; %d pedidos de %d;"
                     " parada: %s%s\n"
                     % (contagem.get("ok", 0), contagem.get("cache", 0),
                        contagem.get("falhou", 0), contagem.get("pendente", 0),
                        resultado["pedidos"], resultado["orcamento"],
                        resultado["parada"] or "nenhuma",
                        "; erro: %s" % resultado["erro"] if resultado["erro"] else ""))
    return resultado["codigo"]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser():
    parser = argparse.ArgumentParser(
        prog="digitarq.py",
        description="Utilitario CLI para o DigitArq (Torre do Tombo, Portugal). "
        "Pesquisa, fichas, listagem de imagens e download em alta resolucao.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="comando", metavar="<comando>")
    sub.required = True

    p_search = sub.add_parser("search", help="Pesquisa documentos por termo livre.")
    p_search.add_argument("termo", help="Termo de pesquisa (ex.: \"PT/TT/PRQ\" ou um lugar).")
    p_search.add_argument("--obj-type", default="DOCUMENT",
                          help="objType da pesquisa (padrao: DOCUMENT).")
    p_search.add_argument("--max", type=int, default=30,
                          help="Quantos resultados reunir, paginando (padrao: 30, teto %d)."
                               % HARD_CAP)
    p_search.add_argument("--sort", default="relevance", choices=list(SORT_FIELDS),
                          help="Campo de ordenacao. 'relevance' (padrao) e a ordem do portal "
                               "e serve para procurar NOME, mas NAO pagina de forma fiavel. "
                               "'reference_code' da paginacao integra e serve para varrer COTA.")
    p_search.add_argument("--order", default="asc", choices=["asc", "desc"],
                          help="Sentido da ordenacao (ignorado com --sort relevance).")
    p_search.add_argument("--with-images", action="store_true",
                          help="Filtra no SERVIDOR so documentos com imagens (hasImages=true).")
    p_search.add_argument("--de", type=_data_da_busca(False), metavar="DATA",
                          help="So documentos que comecam nesta data ou depois (AAAA ou "
                               "AAAA-MM-DD).")
    p_search.add_argument("--ate", type=_data_da_busca(True), metavar="DATA",
                          help="So documentos que acabam nesta data ou antes. Com --de, o "
                               "documento tem de caber INTEIRO no periodo: serve para "
                               "processo ou passaporte, nao para achar o livro de um ano.")
    p_search.add_argument("--delay", type=_segundos(0.0, 60.0), default=DEFAULT_DELAY,
                          help="Pausa em segundos entre pedidos (padrao: %.1f)." % DEFAULT_DELAY)
    p_search.add_argument("--json", action="store_true",
                          help="Imprime um objeto JSON unico com total, notas e resultados.")
    p_search.set_defaults(func=cmd_search)

    p_details = sub.add_parser("details", help="Mostra a ficha descritiva de um documento.")
    p_details.add_argument("guid", help="GUID do documento.")
    p_details.add_argument("--json", action="store_true", help="Imprime o JSON bruto.")
    p_details.set_defaults(func=cmd_details)

    p_images = sub.add_parser("images", help="Lista fileIds e nomes das imagens de um documento.")
    p_images.add_argument("guid", help="GUID do documento.")
    p_images.add_argument("--start", type=int, default=0,
                          help="Indice inicial de base zero (padrao: 0).")
    p_images.add_argument("--max", type=int, default=None,
                          help="Teto de imagens a listar (padrao: todas).")
    p_images.add_argument("--delay", type=_segundos(0.0, 60.0), default=DEFAULT_DELAY,
                          help="Pausa em segundos entre pedidos (padrao: %.1f)." % DEFAULT_DELAY)
    p_images.add_argument("--json", action="store_true", help="Imprime o JSON bruto.")
    p_images.set_defaults(func=cmd_images)

    p_download = sub.add_parser("download", help="Baixa uma imagem por fileId.")
    p_download.add_argument("file_id", help="fileId da imagem (numero).")
    p_download.add_argument("saida", nargs="?", default=None,
                            help="Caminho de saida (padrao: <fileId>.jpg).")
    p_download.add_argument("--thumb", action="store_true",
                            help="Baixa a miniatura (/rdigital/thumb) em vez da alta resolucao.")
    p_download.add_argument("--force", action="store_true",
                            help="Sobrescreve o ficheiro de saida se ja existir.")
    p_download.set_defaults(func=cmd_download)

    p_lote = sub.add_parser(
        "download-lote",
        help="Baixa um lote de imagens JPEG, uma de cada vez, com pausa sorteada e orcamento.")
    p_lote.add_argument("--pasta", required=True,
                        help="Pasta de destino (fora de pastas sincronizadas, como o OneDrive).")
    p_lote.add_argument("--orcamento", type=_orcamento, default=ORCAMENTO_PADRAO,
                        help="Teto de PEDIDOS de imagem, contando retentativas (padrao: %d). "
                             "Ao chegar nele o comando para e sai com %d."
                             % (ORCAMENTO_PADRAO, SAIDA_ORCAMENTO))
    p_lote.add_argument("--thumb", action="store_true",
                        help="Baixa miniaturas em vez da alta resolucao (pasta propria).")
    p_lote.add_argument("ids", nargs="+", metavar="ID",
                        help="fileIds (ate %d), cada um de 1 a 15 digitos." % LOTE_MAX_IDS)
    p_lote.set_defaults(func=cmd_download_lote)

    return parser


def main(argv=None):
    _safe_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        codigo = args.func(args)
    except DigitarqError as exc:
        sys.stderr.write("Erro: %s\n" % exc)
        return 1
    except KeyboardInterrupt:
        sys.stderr.write("\nInterrompido pelo utilizador.\n")
        return 130
    # download-lote devolve o seu codigo (10, 11, 12...); os outros devolvem None.
    return codigo if isinstance(codigo, int) else 0


if __name__ == "__main__":
    sys.exit(main())
