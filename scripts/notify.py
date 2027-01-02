#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
notify.py - Envio de notificacoes/resultados por Telegram.

Parte da skill generica de pesquisa de ancestralidade/genealogia.
Util para um agente avisar o usuario quando termina uma varredura,
ou para entregar um achado (transcricao, recorte de imagem, PDF).

CREDENCIAIS: lidas EXCLUSIVAMENTE de variaveis de ambiente. Nunca hardcode.
    NOTIFY_TELEGRAM_TOKEN  -> token do bot (BotFather), ex.: 123456:ABC-DEF...
    NOTIFY_TELEGRAM_CHAT   -> chat_id de destino (numero ou @canal)

Exemplos de uso (CLI):
    python notify.py msg "Varredura do livro {GUID} concluida: 3 achados"
    python notify.py file ./recorte_folio_12.jpg --caption "Casamento [?] folio 12"
    python notify.py file ./relatorio_varredura.txt --caption "Relatorio da varredura"
    python notify.py --keep-emoji msg "texto com emoji"   # a opcao vem ANTES de msg/file

Como definir as variaveis sem deixar o token no historico do shell (o valor e
digitado sem eco; nunca o escreva na linha de comando):
    # Linux/macOS (bash)
    read -rs NOTIFY_TELEGRAM_TOKEN && export NOTIFY_TELEGRAM_TOKEN
    export NOTIFY_TELEGRAM_CHAT="..."     # o chat_id nao e segredo
    # PowerShell 7.1 ou mais recente
    $env:NOTIFY_TELEGRAM_TOKEN = Read-Host -MaskInput
    # Windows PowerShell 5.1 (nao tem -MaskInput)
    $s = Read-Host -AsSecureString
    $env:NOTIFY_TELEGRAM_TOKEN = [Net.NetworkCredential]::new("", $s).Password
    $env:NOTIFY_TELEGRAM_CHAT = "..."

Dependencias: requests  (ver requirements.txt).

O QUE SAI DAQUI E DADO PESSOAL:
    O arquivo e enviado INTEIRO e fica guardado nos servidores do Telegram, no
    chat do bot. NOTIFY_TELEGRAM_CHAT aceita @canal: se o canal for publico, o
    que for enviado fica publico. Uma arvore completa (.ged, .gramps) traz
    pessoas vivas: so a envie a um destino que possa recebe-la, e prefira
    mensagens de status e recortes.

EMOJIS:
    Emojis sao removidos por padrao ANTES do envio (strip_emoji), e setas,
    aspas curvas, travessoes e reticencias viram ASCII; --keep-emoji (ou
    no_emoji=False) envia o texto como esta. So sai o que e emoji: simbolos
    como o grau, o copyright, o numero, a cruz e os sinais de casamento e de
    sexo ficam. Texto que fique vazio depois da limpeza e recusado com erro.

MENSAGENS E LEGENDAS LONGAS:
    A Bot API aceita 4096 caracteres por mensagem e 1024 por legenda. Texto
    maior e dividido em partes numeradas "[k/n]", enviadas em ordem (ate
    MAX_PARTES); acima disso nada e enviado e o erro manda usar `file`.
    Legenda maior que 1024 segue inteira em mensagem(ns) logo depois do
    arquivo. Se uma parte falhar, o erro diz quais ja foram entregues.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time
import unicodedata
from urllib.parse import quote

try:
    import requests
except ImportError:  # pragma: no cover
    sys.stderr.write(
        "ERRO: o pacote 'requests' nao esta instalado.\n"
        "      Instale com: pip install -r requirements.txt\n"
    )
    raise

# Tempo maximo (segundos) de espera por resposta da API do Telegram.
HTTP_TIMEOUT = 60

# Limite de tamanho de um documento via Bot API (50 MB).
TELEGRAM_FILE_LIMIT = 50 * 1024 * 1024

# Limites de texto da Bot API (sendMessage.text e sendDocument.caption): "1-4096
# characters after entities parsing" e "0-1024 characters after entities
# parsing". A documentacao nao diz a unidade de "characters"; aqui conta-se em
# unidades UTF-16, a leitura mais estrita (um caractere fora do plano basico
# conta 2), para o corte nunca passar do limite em nenhuma das leituras.
TELEGRAM_TEXT_LIMIT = 4096
TELEGRAM_CAPTION_LIMIT = 1024
# Espaco reservado em cada parte para o rotulo "[k/n]" e a quebra de linha.
RESERVA_ROTULO = 12
# Teto de partes de uma mensagem dividida. Acima disto o conteudo e um
# documento, e deve ir por `file`; cada parte e um pedido a mais ao Telegram.
MAX_PARTES = 10
# Pausa entre partes: o FAQ de bots pede para nao passar de uma mensagem por
# segundo no mesmo chat.
PAUSA_ENTRE_PARTES = 1.1

# Nomes das variaveis de ambiente (centralizados para facil leitura/erro).
ENV_TOKEN = "NOTIFY_TELEGRAM_TOKEN"
ENV_CHAT = "NOTIFY_TELEGRAM_CHAT"


class NotifyError(RuntimeError):
    """Erro de configuracao ou de envio."""


# --------------------------------------------------------------------------- #
# Credenciais / configuracao
# --------------------------------------------------------------------------- #
def _get_credentials() -> tuple[str, str]:
    """Le token e chat das variaveis de ambiente. Nunca hardcoded."""
    token = os.environ.get(ENV_TOKEN, "").strip()
    chat = os.environ.get(ENV_CHAT, "").strip()
    faltando = []
    if not token:
        faltando.append(ENV_TOKEN)
    if not chat:
        faltando.append(ENV_CHAT)
    if faltando:
        raise NotifyError(
            "Variavel(eis) de ambiente ausente(s): "
            + ", ".join(faltando)
            + ".\nDefina-as antes de usar (veja o cabecalho de notify.py). "
            "NUNCA coloque o token no codigo."
        )
    return token, chat


def _api_url(token: str, method: str) -> str:
    return f"https://api.telegram.org/bot{token}/{method}"


_URL_DO_BOT_RE = re.compile(r"bot\d[^/\s\"'<>]*", re.IGNORECASE)


def _redact(texto: str, token: str) -> str:
    """
    Remove o token de qualquer texto antes de ele ir para stderr ou log.

    Por que isto existe: o token do bot viaja NO CAMINHO do URL da Bot API, e as
    excecoes do `requests` trazem o URL completo na mensagem. Interpolar `{exc}`
    numa mensagem de erro, como a versao anterior fazia, escrevia a credencial
    no stderr e em qualquer log que capturasse o processo.

    Duas redes. A primeira troca o token e as formas percent-encoded dele. A
    segunda nao depende de reconhecer a forma: tudo o que vier colado a "bot" +
    algarismo sai ate a proxima barra ou espaco. E o que apanha o token
    codificado duas vezes, em entidade HTML ou ja cortado por um intermediario.
    """
    if not token:
        return texto
    for forma in (token, token.replace(":", "%3A"), token.replace(":", "%3a"),
                  quote(token, safe="")):
        texto = texto.replace(forma, "<token-redigido>")
    texto = _URL_DO_BOT_RE.sub("bot<token-redigido>", texto)
    # A metade secreta sozinha, sem o numero do bot a frente.
    segredo = token.partition(":")[2]
    if segredo:
        texto = texto.replace(segredo, "<token-redigido>")
    return texto


class _FiltroDoToken(logging.Filter):
    """Tira o token do log do urllib3, que regista o caminho do URL por conta
    propria: em DEBUG a cada pedido, e em WARNING (que vai para o stderr mesmo
    sem logging configurado) quando a resposta traz cabecalhos malformados."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _URL_DO_BOT_RE.sub("bot<token-redigido>", record.getMessage())
        record.args = ()
        return True


for _nome in ("urllib3.connectionpool", "urllib3.connection"):
    logging.getLogger(_nome).addFilter(_FiltroDoToken())


def _erro_de_rede(exc: Exception, token: str, acao: str) -> "NotifyError":
    """
    Constroi o NotifyError de uma falha de rede sem transportar o URL.

    Guarda a CLASSE da excecao (ConnectTimeout, ConnectionError, SSLError...),
    que e o que diz ao utilizador o que aconteceu, e passa a mensagem pelo
    redator.

    O erro e CONSTRUIDO aqui mas levantado FORA do bloco `except` pelo chamador.
    Isso e deliberado: `raise ... from None` limpa o `__cause__` e esconde o
    encadeamento no traceback, mas o `__context__` continua a apontar para a
    excecao original do requests, que tem o URL com o token dentro. Um logger
    que percorra `__context__` acharia a credencial. Levantar fora do `except`,
    quando a excecao do requests ja nao esta ativa, tira-a da cadeia. (Se quem
    chama ja estiver a tratar outra excecao, o Python encadeia essa, nao a do
    requests.)
    """
    return NotifyError("%s: %s: %s" % (acao, type(exc).__name__,
                                       _redact(str(exc), token)))


# --------------------------------------------------------------------------- #
# Higienizacao de texto (emojis / caracteres problematicos)
# --------------------------------------------------------------------------- #
# Mapeamento de simbolos nao-ASCII comuns para equivalentes seguros.
_REPLACEMENTS = {
    "→": "->",   # seta direita
    "←": "<-",   # seta esquerda
    "—": "-",    # travessao em
    "–": "-",    # travessao en
    "‘": "'",
    "’": "'",
    "“": '"',
    "”": '"',
    "…": "...",  # reticencias
    " ": " ",    # espaco nao separavel
    "•": "*",    # bullet
}


# O que conta como emoji. A versao anterior apagava a categoria Unicode "So"
# inteira e tudo de U+1F000 para cima: iam embora o grau, o copyright, o numero,
# a cruz, os sinais de casamento e de sexo (todos "So") e ate letras, como os
# ideogramas de U+20000 em diante. Agora sai so:
#   * no plano basico, o que tem apresentacao de emoji por omissao
#     (Emoji_Presentation=Yes no emoji-data.txt do Unicode 18.0, lido em
#     24/12/2026 em unicode.org/Public/UCD/latest/ucd/emoji/emoji-data.txt);
#   * no plano suplementar, os blocos de pictogramas e os sinais que tem
#     apresentacao de emoji. Ficam as letras e algarismos enquadrados, as cruzes
#     (U+1F540 a U+1F548), as setas, o xadrez e os simbolos alquimicos: sao sinais de texto.
# Os demais simbolos ficam, e perdem apenas o seletor U+FE0F que os desenharia
# como emoji. Emoji que escapa custa um desenho a mais na mensagem; simbolo
# apagado e informacao perdida.
_EMOJI_BMP = (
    "\u231a\u231b\u23e9-\u23ec\u23f0\u23f3\u25fd\u25fe\u2614\u2615"
    "\u2648-\u2653\u267f\u2693\u26a1\u26aa\u26ab\u26bd\u26be\u26c4\u26c5"
    "\u26ce\u26d4\u26ea\u26f2\u26f3\u26f5\u26fa\u26fd\u2705\u270a\u270b"
    "\u2728\u274c\u274e\u2753-\u2755\u2757\u2795-\u2797\u27b0\u27bf"
    "\u2b1b\u2b1c\u2b50\u2b55"
)
_EMOJI_SUPLEMENTAR = (
    "\U0001F004\U0001F0CF\U0001F18E"
    "\U0001F191-\U0001F19A\U0001F1E6-\U0001F1FF\U0001F201\U0001F202\U0001F21A"
    "\U0001F22F\U0001F232-\U0001F23A\U0001F250\U0001F251\U0001F300-\U0001F53D\U0001F54B-\U0001F64F"
    "\U0001F680-\U0001F6FF\U0001F7E0-\U0001F7EB\U0001F7F0\U0001F90C-\U0001F9FF"
    "\U0001FA70-\U0001FAFF"
)
_EMOJI_RE = re.compile("[" + _EMOJI_BMP + _EMOJI_SUPLEMENTAR + "]")
_SELETORES_RE = re.compile("[\ufe0f\u20e3]")   # desenho de emoji e tecla
_ZWJ = "\u200d"


def _tirar_emojis(text: str) -> str:
    """Tira cada emoji com o que o compoe, numa passagem so.

    Sem expressao regular de sequencia de proposito: um quantificador antes do
    emoji torna a busca quadratica num texto com muitos ZWJ soltos.

    O ZWJ so sai colado a um emoji (em escritas como o devanagari ele faz parte
    da palavra), e leva o simbolo que ele juntava: "corredor + ZWJ + sinal
    masculino" e UM emoji, e nao pode deixar o sinal de sexo no texto.
    """
    out: list[str] = []
    colado = False      # o caractere anterior fazia parte de um emoji
    juncao = False      # e era um ZWJ
    for ch in text:
        if _EMOJI_RE.match(ch):
            while out and out[-1] == _ZWJ:
                out.pop()
            colado, juncao = True, False
        elif colado and ch == _ZWJ:
            juncao = True
        elif colado and "\U000E0020" <= ch <= "\U000E007F":
            juncao = False      # etiquetas das bandeiras regionais
        elif juncao and (unicodedata.category(ch) == "So" or ch in "\u2194\u2195"):
            juncao = False
        else:
            out.append(ch)
            colado = juncao = False
    return "".join(out)


def strip_emoji(text: str) -> str:
    """
    Remove emojis e troca simbolos nao-ASCII problematicos por equivalentes
    seguros. Acentos, letras de qualquer escrita e simbolos que nao sao emoji
    sao PRESERVADOS; o alvo sao os pictogramas que poluem mensagens de status.
    """
    if not text:
        return text
    for src, dst in _REPLACEMENTS.items():
        text = text.replace(src, dst)
    text = _tirar_emojis(_SELETORES_RE.sub("", text))
    # Cs = meio par substituto solto: nao e texto e nao pode ser codificado.
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cs")


# --------------------------------------------------------------------------- #
# Divisao de texto longo
# --------------------------------------------------------------------------- #
def _u16(text: str) -> int:
    """Comprimento em unidades UTF-16 (ver TELEGRAM_TEXT_LIMIT)."""
    return len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)


def _fim_da_janela(text: str, ini: int, unidades: int) -> int:
    """Indice ate onde `text`, a partir de `ini`, cabe em `unidades` UTF-16."""
    usado = 0
    for i in range(ini, len(text)):
        usado += 2 if ord(text[i]) > 0xFFFF else 1
        if usado > unidades:
            return i
    return len(text)


def _cortar(text: str, no_separador: bool) -> list[str]:
    """Corta em pedacos de uma mensagem; para no que passaria de MAX_PARTES."""
    corpos: list[str] = []
    ini = 0
    while ini < len(text) and len(corpos) <= MAX_PARTES:
        fim = _fim_da_janela(text, ini, TELEGRAM_TEXT_LIMIT - RESERVA_ROTULO)
        if fim < len(text):
            if no_separador:
                meio = ini + (fim - ini) // 2
                corte = text.rfind("\n", meio, fim)
                if corte < 0:
                    corte = text.rfind(" ", meio, fim)
                if corte > ini:
                    fim = corte
            # O Telegram apaga os espacos do FIM de cada mensagem: os que ficarem
            # no corte passam para o comeco da parte seguinte, depois do rotulo.
            recuo = fim
            while recuo > ini and text[recuo - 1].isspace():
                recuo -= 1
            if recuo > ini:
                fim = recuo
        corpos.append(text[ini:fim])
        ini = fim
    return corpos


def _dividir(text: str) -> list[str]:
    """
    Divide `text` em partes que cabem numa mensagem, cada uma com o rotulo
    "[k/n]" na primeira linha. Texto que cabe volta inteiro, sem rotulo.

    O corte procura uma quebra de linha na segunda metade da janela; sem ela, um
    espaco; sem ele, corta no limite. O separador abre a parte seguinte: juntar
    os corpos, sem acrescentar nada, devolve o texto. So os espacos do fim do
    texto inteiro saem antes da divisao.
    """
    if _u16(text) <= TELEGRAM_TEXT_LIMIT:
        return [text]
    text = text.rstrip()
    if _u16(text) <= TELEGRAM_TEXT_LIMIT:
        return [text]
    corpos = _cortar(text, no_separador=True)
    if len(corpos) > MAX_PARTES:
        # Cortar nos separadores desperdica ate meia janela: antes de recusar,
        # tenta cheio.
        corpos = _cortar(text, no_separador=False)
    if len(corpos) > MAX_PARTES:
        raise NotifyError(
            "Texto longo demais: %d caracteres passam de %d partes. Nada foi "
            "enviado. Grave o texto num arquivo e envie com `file`."
            % (len(text), MAX_PARTES))
    return ["[%d/%d]\n%s" % (k, len(corpos), c) for k, c in enumerate(corpos, start=1)]


# --------------------------------------------------------------------------- #
# Tratamento de resposta HTTP
# --------------------------------------------------------------------------- #
def _handle_response(resp: "requests.Response", token: str = "") -> dict:
    """Valida a resposta da API e devolve o JSON, levantando NotifyError.

    O corpo remoto tambem passa pelo redator: um erro de intermediario (proxy,
    portal cativo, 502 de gateway) costuma ecoar o URL pedido, e esse URL tem o
    token dentro.
    """
    try:
        data = resp.json()
    except ValueError:
        data = None

    # Um intermediario pode devolver JSON que nao e o da Bot API (uma lista, um
    # "ok" em texto). So conta como entregue o objeto com ok = true; o resto e
    # NotifyError, para a falha a meio de varias partes dizer o que ja chegou.
    if not isinstance(data, dict):
        data = {}
    if resp.status_code != 200 or data.get("ok") is not True:
        descr = data.get("description")
        if not isinstance(descr, str):
            descr = ""
        # Redigir ANTES de cortar. A versao anterior cortava em 300 caracteres e
        # so depois redigia: se o corte caisse no meio do token ecoado, o pedaco
        # que sobrava ja nao era igual ao token e saia no erro.
        detalhe = _redact(descr or resp.text, token)[:300]
        raise NotifyError(
            "Telegram respondeu HTTP %s: %s" % (resp.status_code, detalhe)
        )
    return data


# --------------------------------------------------------------------------- #
# API publica
# --------------------------------------------------------------------------- #
def _conferir_codificavel(text: str) -> None:
    """Meio par substituto solto nao vira UTF-8. Descobrir isso no pedido seria
    tarde: o arquivo, ou as primeiras partes, ja teriam seguido."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise NotifyError("O texto tem um caractere invalido (meio par substituto) e "
                          "nao pode ser enviado. Nada foi enviado.") from None


def _preparar_partes(text: str, no_emoji: bool) -> list[str]:
    """Limpa, confere e divide o texto. Levanta NotifyError sem tocar na rede."""
    if not text or not text.strip():
        raise NotifyError("Texto vazio: nada a enviar.")
    if no_emoji:
        text = strip_emoji(text)
        # A conferencia de vazio tem de vir DEPOIS da limpeza: uma mensagem so de
        # emojis passava na conferencia de cima e seguia vazia para o Telegram.
        if not text.strip():
            raise NotifyError(
                "Texto vazio depois de remover os emojis: nada a enviar "
                "(--keep-emoji envia o texto como esta).")
    _conferir_codificavel(text)
    return _dividir(text)


def send_message_parts(text: str, no_emoji: bool = True) -> list[dict]:
    """
    Envia uma mensagem de texto, dividida em partes se passar de 4096
    caracteres, e devolve a resposta do Telegram a cada parte, em ordem.

    A versao anterior cortava o texto em 4096 e dizia "OK". Nao ha como desfazer
    uma parte ja enviada: se a parte k falhar, o erro diz quais chegaram e quais
    nao foram tentadas, para ninguem repetir a mensagem inteira as cegas.
    """
    partes = _preparar_partes(text, no_emoji)
    token, chat = _get_credentials()
    return _enviar_partes(partes, token, chat)


def _enviar_partes(partes: list[str], token: str, chat: str) -> list[dict]:
    respostas = []
    total = len(partes)
    for i, parte in enumerate(partes, start=1):
        if i > 1:
            time.sleep(PAUSA_ENTRE_PARTES)
        falha = None
        try:
            respostas.append(_enviar_texto(parte, token, chat))
        except NotifyError as exc:
            if total == 1:
                raise
            falha = str(exc)
        if falha is not None:
            entregues = "nenhuma parte foi entregue" if i == 1 else (
                "as partes 1 a %d JA foram entregues" % (i - 1))
            raise NotifyError(
                "Mensagem em %d partes: a parte %d falhou (%s). Antes dela, %s; as "
                "partes seguintes NAO foram enviadas. Numa falha de rede, a parte %d "
                "pode ter chegado mesmo assim. Nao repita a mensagem inteira sem "
                "conferir o chat." % (total, i, falha, entregues, i))
    return respostas


def send_message(text: str, no_emoji: bool = True) -> dict:
    """
    Envia uma mensagem de texto.

    text     : conteudo da mensagem.
    no_emoji : se True (padrao), remove emojis (ver strip_emoji).

    Texto acima de 4096 caracteres segue em varias partes (ver
    send_message_parts); o retorno e a resposta do Telegram a ULTIMA parte.
    """
    return send_message_parts(text, no_emoji=no_emoji)[-1]


def _enviar_texto(text: str, token: str, chat: str) -> dict:
    """Um pedido sendMessage. `text` ja vem limpo e dentro do limite."""
    erro = None
    resp = None
    try:
        resp = requests.post(
            _api_url(token, "sendMessage"),
            data={"chat_id": chat, "text": text, "disable_web_page_preview": True},
            timeout=HTTP_TIMEOUT,
        )
    except requests.RequestException as exc:
        erro = _erro_de_rede(exc, token, "Falha de rede ao enviar mensagem")
    if erro is not None:
        raise erro  # fora do except: __context__ fica a None (ver _erro_de_rede)

    return _handle_response(resp, token)


def send_document(path: str, caption: str = "", no_emoji: bool = True) -> dict:
    """
    Envia um arquivo (documento) com legenda opcional.

    path     : caminho do arquivo a enviar.
    caption  : legenda. Acima de 1024 caracteres, o arquivo leva um aviso
               curto e a legenda inteira segue em mensagem(ns) logo depois.
    no_emoji : se True (padrao), remove emojis da legenda.

    Devolve a resposta do Telegram ao envio do ARQUIVO.
    """
    return _send_document(path, caption, no_emoji)[0]


def _send_document(path: str, caption: str, no_emoji: bool) -> tuple[dict, int]:
    """Como send_document; devolve tambem em quantas mensagens a legenda seguiu."""
    if not path or not os.path.isfile(path):
        raise NotifyError(f"Arquivo nao encontrado: {path!r}")

    size = os.path.getsize(path)
    if size > TELEGRAM_FILE_LIMIT:
        raise NotifyError(
            f"Arquivo de {size / (1024*1024):.1f} MB excede o limite de "
            f"50 MB da Bot API. Compacte, divida ou envie por outro meio."
        )

    token, chat = _get_credentials()
    caption = caption or ""
    if no_emoji:
        caption = strip_emoji(caption)
    if not caption.strip():
        caption = ""  # legenda so de emojis ou espacos: o arquivo segue sem ela
    _conferir_codificavel(caption)
    # A versao anterior cortava a legenda em 1024 sem avisar. Agora ela segue
    # inteira DEPOIS do arquivo; as partes sao calculadas ja aqui, para uma
    # legenda grande demais ser recusada antes de qualquer envio.
    partes_legenda: list[str] = []
    if _u16(caption) > TELEGRAM_CAPTION_LIMIT:
        partes_legenda = _preparar_partes(caption, no_emoji=False)
        caption = "Legenda completa na mensagem seguinte."

    data = {"chat_id": chat}
    if caption:
        data["caption"] = caption

    erro = None
    resp = None
    try:
        with open(path, "rb") as fh:
            files = {"document": (os.path.basename(path), fh)}
            resp = requests.post(
                _api_url(token, "sendDocument"),
                data=data,
                files=files,
                timeout=HTTP_TIMEOUT,
            )
    except requests.RequestException as exc:
        erro = _erro_de_rede(exc, token, "Falha de rede ao enviar documento")
    except OSError as exc:
        erro = NotifyError("Falha ao abrir arquivo %r: %s" % (path, exc))
    if erro is not None:
        raise erro  # fora do except: __context__ fica a None (ver _erro_de_rede)

    resposta = _handle_response(resp, token)
    if partes_legenda:
        falha = None
        time.sleep(PAUSA_ENTRE_PARTES)
        try:
            _enviar_partes(partes_legenda, token, chat)
        except NotifyError as exc:
            falha = str(exc)
        if falha is not None:
            raise NotifyError(
                "O arquivo FOI entregue, mas a legenda completa, que seguia a parte "
                "por passar de %d caracteres, falhou: %s"
                % (TELEGRAM_CAPTION_LIMIT, falha))
    return resposta, len(partes_legenda)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="notify.py",
        description="Envia notificacao/resultado por Telegram "
        "(token e chat vem de variaveis de ambiente).",
    )
    parser.add_argument(
        "--keep-emoji",
        action="store_true",
        help="NAO remover emojis (por padrao sao removidos). "
        "Vem antes do subcomando: notify.py --keep-emoji msg ...",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_msg = sub.add_parser("msg", help="Enviar uma mensagem de texto.")
    p_msg.add_argument("text", help="Texto da mensagem.")

    p_file = sub.add_parser("file", help="Enviar um arquivo com legenda.")
    p_file.add_argument("path", help="Caminho do arquivo.")
    p_file.add_argument("--caption", default="", help="Legenda do arquivo.")

    return parser


def _safe_stdout() -> None:
    """Saida em UTF-8: em cp1252 (Windows), um nome polaco no ficheiro rebentava o
    print depois do envio, e quem repetia o comando mandava duas vezes."""
    # No stderr, o que nem UTF-8 escreve sai como \udcXX: o diagnostico nao perde a letra.
    for stream, erros in ((sys.stdout, "replace"), (sys.stderr, "backslashreplace")):
        try:
            stream.reconfigure(encoding="utf-8", errors=erros)
        except (AttributeError, ValueError):  # pragma: no cover
            pass


def main(argv: list[str] | None = None) -> int:
    _safe_stdout()
    parser = _build_parser()
    args = parser.parse_args(argv)
    no_emoji = not args.keep_emoji

    try:
        if args.cmd == "msg":
            partes = len(send_message_parts(args.text, no_emoji=no_emoji))
            if partes > 1:
                print("OK: mensagem enviada em %d partes." % partes)
            else:
                print("OK: mensagem enviada.")
        elif args.cmd == "file":
            _, partes = _send_document(args.path, args.caption, no_emoji)
            if partes:
                print(f"OK: arquivo enviado ({args.path}); a legenda, longa, "
                      f"seguiu em {partes} mensagem(ns) a parte.")
            else:
                print(f"OK: arquivo enviado ({args.path}).")
        else:  # pragma: no cover
            parser.error("comando desconhecido")
    except NotifyError as exc:
        sys.stderr.write(f"ERRO: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
