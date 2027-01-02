#!/usr/bin/env python3
"""Read-only GEDCOM audit; never modify the input (see references/07-gedcom.md).

Report encoding problems, candidate duplicates, missing data, ancestry cycles,
asymmetric links and chronological anomalies for human review, not automatic repair.
One child-link map reconciles FAMC and CHIL while retaining their provenance:
asymmetry remains an error even when a relationship can be read from either side.
STAT disproven never supplies ancestry. Non-biological PEDI links count as known
parents, but are excluded from biological age checks. Approximate dates support
warnings, not categorical impossibility. These distinctions prevent the auditor
from inventing ancestry or turning uncertain dates into contradictions.

The file is decoded as its HEAD declares (1 CHAR), ANSEL included; a header that
disagrees with the bytes is reported, never silently obeyed or silently ignored.

Uses only the Python standard library; run --help for output and --walls options.
Source comments are ASCII; names and input data retain their original encoding.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field, replace
from typing import NamedTuple, Optional

# Sequencias tipicas de mojibake (UTF-8 lido como latin-1/cp1252).
MOJIBAKE_RE = re.compile(r"[ÃÂ][\x80-¿]")


class GedcomError(Exception):
    """Ficheiro ilegivel ou que nao parece ser um GEDCOM."""


# O mesmo par, mas com o segundo byte na faixa 0x80-0x9F lido como cp1252. E
# onde caem as MAIUSCULAS acentuadas (C3 89 = E agudo, C3 87 = C cedilha,
# C3 83 = A til): o cp1252 mostra esses bytes como pontuacao, fora da classe de
# MOJIBAKE_RE, e por isso um apelido em maiusculas nunca era apontado.
# Parte dessa pontuacao pode vir depois de um A-til LEGITIMO (aspas, travessao,
# reticencias, a cruz de obito): esse par so conta quando o campo inteiro se
# rele como UTF-8 (ver is_mojibake). O resto (por mil, cruz dupla, florim...)
# nao tem o que fazer ali e basta sozinho.
_CP1252_ALTO = bytes(range(0x80, 0xA0)).decode("cp1252", errors="ignore")
_PONTUACAO_LEGITIMA = "\u2018\u2019\u201c\u201d\u2013\u2014\u2026\u2020\u2022\u2039\u203a"
MOJIBAKE_MAIUSCULA_RE = re.compile("[\u00c3\u00c2][%s]" % re.escape(
    "".join(c for c in _CP1252_ALTO if c not in _PONTUACAO_LEGITIMA)))
MOJIBAKE_AMBIGUO_RE = re.compile("[\u00c3\u00c2][%s]" % re.escape(_PONTUACAO_LEGITIMA))


def _mojibake_score(text: str) -> int:
    """Quantas sequencias suspeitas ha no texto. Menor = melhor.

    Conta tambem os pares das maiusculas: sem eles, um UTF-8 valido com mojibake
    gravado dentro perdia para a leitura cp1252, que o estragava outra vez.
    """
    return len(MOJIBAKE_RE.findall(text)) + len(MOJIBAKE_MAIUSCULA_RE.findall(text))


# --------------------------------------------------------------------------- #
# ANSEL (ANSI/NISO Z39.47-1993), o encoding que o GEDCOM 5.5.1 da como preferido
# --------------------------------------------------------------------------- #
# Byte -> ponto de codigo Unicode. Os codigos e os nomes sao os das tabelas 5 e
# 6 da norma, lida em 24/12/2026 em groups.niso.org (download/6450); os pontos
# Unicode foram conferidos contra a tabela do pacote python-ansel, que segue a
# da Library of Congress. O 0xCF (eszett) nao esta na norma: e do apendice C do
# GEDCOM 5.5.1. Fica FORA o que nao esta nessas fontes (0xC7, 0xC8, 0xBE, 0xBF,
# 0xCD, 0xCE): byte sem lugar na tabela vira U+FFFD e conta como anomalia.
_ANSEL_ESPACADOS = {
    0xA1: 0x0141, 0xA2: 0x00D8, 0xA3: 0x0110, 0xA4: 0x00DE, 0xA5: 0x00C6,
    0xA6: 0x0152, 0xA7: 0x02B9, 0xA8: 0x00B7, 0xA9: 0x266D, 0xAA: 0x00AE,
    0xAB: 0x00B1, 0xAC: 0x01A0, 0xAD: 0x01AF, 0xAE: 0x02BC, 0xB0: 0x02BB,
    0xB1: 0x0142, 0xB2: 0x00F8, 0xB3: 0x0111, 0xB4: 0x00FE, 0xB5: 0x00E6,
    0xB6: 0x0153, 0xB7: 0x02BA, 0xB8: 0x0131, 0xB9: 0x00A3, 0xBA: 0x00F0,
    0xBC: 0x01A1, 0xBD: 0x01B0, 0xC0: 0x00B0, 0xC1: 0x2113, 0xC2: 0x2117,
    0xC3: 0x00A9, 0xC4: 0x266F, 0xC5: 0x00BF, 0xC6: 0x00A1, 0xCF: 0x00DF,
}
# Diacriticos sem avanco: no ANSEL vem ANTES da letra que modificam.
_ANSEL_COMBINANTES = {
    0xE0: 0x0309, 0xE1: 0x0300, 0xE2: 0x0301, 0xE3: 0x0302, 0xE4: 0x0303,
    0xE5: 0x0304, 0xE6: 0x0306, 0xE7: 0x0307, 0xE8: 0x0308, 0xE9: 0x030C,
    0xEA: 0x030A, 0xEB: 0xFE20, 0xEC: 0xFE21, 0xED: 0x0315, 0xEE: 0x030B,
    0xEF: 0x0310, 0xF0: 0x0327, 0xF1: 0x0328, 0xF2: 0x0323, 0xF3: 0x0324,
    0xF4: 0x0325, 0xF5: 0x0333, 0xF6: 0x0332, 0xF7: 0x0326, 0xF8: 0x031C,
    0xF9: 0x032E, 0xFA: 0xFE22, 0xFB: 0xFE23, 0xFE: 0x0313,
}


def decode_ansel(raw: bytes) -> tuple[str, int]:
    """Decodifica ANSEL. Devolve (texto em NFC, numero de anomalias).

    Anomalia e o que um ANSEL verdadeiro nao tem: byte sem lugar na tabela, ou
    diacritico que nao e seguido de letra. Os dois viram U+FFFD. Serve para
    desconfiar do cabecalho: um ficheiro cp1252 que se declara ANSEL produz
    anomalias logo no primeiro acento em fim de palavra. Mas zero anomalias NAO
    valida o cabecalho: o "Joao" (com til) do cp1252 e tambem ANSEL valido, e
    sai "Joo" com circunflexo. Os bytes nao permitem distinguir.

    Vai linha a linha, e a linha so ASCII (quase todas) passa direta: guardar o
    ficheiro inteiro caractere a caractere multiplicava a memoria.
    """
    out = []
    anomalias = 0
    for linha in raw.splitlines(keepends=True):
        if linha.isascii():
            out.append(linha.decode("ascii"))
        else:
            texto, n = _decode_ansel_linha(linha)
            out.append(texto)
            anomalias += n
    return "".join(out), anomalias


def _decode_ansel_linha(linha: bytes) -> tuple[str, int]:
    """O diacritico e guardado ate chegar a letra base e escrito DEPOIS dela.

    Com mais de um na mesma letra, a norma (4.2) manda escreve-los de cima para
    baixo, e o Unicode empilha da letra para fora: os de CIMA sao invertidos, e
    os de baixo ja vem na ordem certa. O diacritico sem letra nao pode ficar
    solto no texto: o NFC colava-o a letra ANTERIOR e inventava um acento.
    """
    out: list[str] = []
    pend: list[str] = []
    anomalias = 0
    for b in linha:
        if b in _ANSEL_COMBINANTES:
            pend.append(chr(_ANSEL_COMBINANTES[b]))
            continue
        if b < 0x80:
            ch = chr(b)
        elif b in _ANSEL_ESPACADOS:
            ch = chr(_ANSEL_ESPACADOS[b])
        else:
            ch = "\ufffd"
            anomalias += 1
        if pend and ch.isalpha():
            cima = [c for c in pend if unicodedata.combining(c) == 230]
            out.append(ch)
            out.extend(c for c in pend if c not in cima)
            out.extend(reversed(cima))
        else:
            anomalias += 1 if pend else 0
            out.extend("\ufffd" * len(pend))
            out.append(ch)
        pend = []
    if pend:
        anomalias += 1
        out.extend("\ufffd" * len(pend))
    return unicodedata.normalize("NFC", "".join(out)), anomalias


# 1 CHAR -> codec. So os quatro valores do GEDCOM 5.5.1 (ANSEL, UTF-8, UNICODE,
# ASCII) e os tres que os programas antigos escrevem. UNICODE sem BOM e ASCII
# nao dizem como ler um byte acima de 0x7F, e por isso ficam de fora: caem na
# heuristica, com aviso. O IBMPC e proibido pela especificacao justamente por
# nao dizer a pagina de codigo; cp850 e a tentativa, e vai com aviso.
_CODEC_DO_CHAR = {
    "UTF-8": "utf-8",
    "UTF8": "utf-8",
    "ANSEL": "ansel",
    "ANSI": "cp1252",
    "IBMPC": "cp850",
    "MACINTOSH": "mac_roman",
}
_LINHA_HEAD_RE = re.compile(rb"^(\d+)[ \t]+(\S+)(?:[ \t]+(.*))?$")


@dataclass
class Leitura:
    """O texto de um GEDCOM e como se chegou a ele."""
    text: str
    encoding: str                 # codec efetivamente usado
    declarado: str = ""           # valor de 1 CHAR no HEAD ("" se nao houver)
    avisos: list = field(default_factory=list)


def declared_charset(raw: bytes) -> str:
    """Valor de `1 CHAR` dentro do HEAD, em maiusculas; "" se nao houver."""
    no_head = False
    for linha in re.split(rb"[\r\n]+", raw[:65536]):
        m = _LINHA_HEAD_RE.match(linha.lstrip(b"\xef\xbb\xbf \t"))
        if not m:
            continue
        nivel, tag = m.group(1), m.group(2).upper()
        if nivel == b"0":
            if tag != b"HEAD":
                break  # o HEAD acabou: um CHAR mais abaixo nao e o do cabecalho
            no_head = True
        elif no_head and nivel == b"1" and tag == b"CHAR":
            return (m.group(3) or b"").strip().decode("ascii", "replace").upper()
    return ""


def _declarado_no_texto(text: str) -> str:
    """declared_charset para um ficheiro ja decodificado (UTF-16, forcado)."""
    return declared_charset(text[:65536].encode("utf-8", "replace"))


def _decodificar(raw: bytes, codec: str) -> tuple[str, list]:
    """Decodifica com um codec ESCOLHIDO (declarado ou forcado), sem heuristica."""
    if codec == "ansel":
        text, anomalias = decode_ansel(raw)
        avisos = []
        if anomalias:
            avisos.append(
                "%d sequencia(s) invalida(s) em ANSEL (byte sem lugar na tabela, ou "
                "diacritico sem letra a seguir). O ficheiro pode nao ser ANSEL: se os "
                "nomes sairem trocados, repita com --encoding cp1252." % anomalias)
        return text, avisos
    try:
        return raw.decode(codec), []
    except LookupError:
        raise GedcomError("encoding desconhecido: %r" % codec) from None
    except UnicodeDecodeError as e:
        raise GedcomError("o ficheiro nao e valido em %s: %s" % (codec, e)) from None


def read_gedcom_info(path: str, encoding: Optional[str] = None) -> Leitura:
    """Le o ficheiro e devolve o texto, o encoding usado, o declarado e os avisos.

    Ordem: (1) `encoding` forcado por quem chama; (2) BOM de UTF-16; (3) o
    `1 CHAR` do cabecalho; (4) a heuristica antiga (utf-8, cp1252, latin-1, o
    que der menos mojibake), para quando o cabecalho nao diz ou nao serve.

    A versao anterior nunca lia o `1 CHAR`: um ficheiro ANSEL, IBMPC ou
    MACINTOSH passava por cp1252 sem um unico aviso, e todos os nomes
    acentuados saiam trocados nos muros e nos duplicados.

    O cabecalho tambem mente. Conteudo que nao e so ASCII e que e UTF-8 valido
    de ponta a ponta e lido como UTF-8, diga o CHAR o que disser. Nao e prova
    (dois simbolos seguidos em ANSEL podem formar UTF-8 valido), mas obedecer ao
    cabecalho seria pior: um UTF-8 que se declara ANSEL decodifica sem uma unica
    anomalia e com todos os nomes trocados. O aviso diz como forcar o outro. E
    todo desacordo entre o declarado e o usado vira aviso.
    """
    with open(path, "rb") as fh:
        raw = fh.read()

    if encoding:
        codec = encoding.strip().lower()
        if codec in ("utf-8", "utf8"):
            codec = "utf-8-sig"  # aceita o ficheiro com e sem BOM
        text, avisos = _decodificar(raw, codec)
        return Leitura(text, codec, _declarado_no_texto(text), avisos)

    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
        else:
            declarado = _declarado_no_texto(text)
            avisos = []
            if declarado not in ("", "UNICODE", "UTF-16"):
                avisos.append("o cabecalho declara CHAR %s, mas o ficheiro e UTF-16 "
                              "(tem BOM): lido como UTF-16." % declarado)
            return Leitura(text, "utf-16", declarado, avisos)

    declarado = declared_charset(raw)
    codec = _CODEC_DO_CHAR.get(declarado)
    so_ascii = raw.isascii()
    avisos: list = []

    if codec == "utf-8" or raw.startswith(b"\xef\xbb\xbf"):
        # Declarado e valido: e UTF-8, tenha ou nao mojibake la dentro. A
        # heuristica podia preferir o cp1252 num ficheiro duplamente codificado.
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            if raw.startswith(b"\xef\xbb\xbf"):
                raw = raw[3:]
                avisos.append("o ficheiro comeca com o BOM de UTF-8, mas ha bytes "
                              "invalidos em UTF-8.")
        else:
            if (declarado and codec != "utf-8"
                    and not (declarado == "ASCII" and text.isascii())):
                avisos.append("o cabecalho declara CHAR %s, mas o ficheiro e UTF-8 "
                              "(tem BOM): lido como UTF-8." % declarado)
            return Leitura(text, "utf-8-sig", declarado, avisos)

    if codec and codec != "utf-8":
        utf8_valido = False
        if not so_ascii:
            try:
                raw.decode("utf-8")
                utf8_valido = True
            except UnicodeDecodeError:
                pass
        if utf8_valido:
            avisos.append(
                "o cabecalho declara CHAR %s, mas o conteudo e UTF-8 valido: lido "
                "como UTF-8. Se os nomes sairem trocados, repita com --encoding %s."
                % (declarado, codec))
            return Leitura(raw.decode("utf-8-sig"), "utf-8-sig", declarado, avisos)
        try:
            text, avisos_codec = _decodificar(raw, codec)
        except GedcomError:
            avisos.append(
                "o cabecalho declara CHAR %s, mas o conteudo nao e valido nesse "
                "encoding: o encoding foi escolhido por heuristica." % declarado)
        else:
            if codec == "cp850" and not so_ascii:
                avisos_codec.append(
                    "CHAR IBMPC nao diz a pagina de codigo (cp437, cp850, cp860...): "
                    "lido como cp850. Confira os nomes acentuados; se sairem "
                    "trocados, repita com --encoding cp437 ou --encoding cp860.")
            return Leitura(text, codec, declarado, avisos + avisos_codec)

    text, usado = _heuristica(raw)
    if declarado and not so_ascii:
        if codec == "utf-8":
            avisos.append(
                "o cabecalho declara CHAR %s, mas ha bytes invalidos em UTF-8: "
                "lido como %s." % (declarado, usado))
        elif codec is None:
            avisos.append(
                "o cabecalho declara CHAR %s, que nao diz como ler os bytes acima de "
                "0x7F que o ficheiro tem: lido como %s, por heuristica."
                % (declarado, usado))
    return Leitura(text, usado, declarado, avisos)


def read_gedcom(path: str) -> tuple[str, str]:
    """Retorna (texto, encoding_usado). Ver read_gedcom_info, que tambem devolve
    o encoding declarado e os avisos; esta forma fica para quem ja a chamava."""
    leitura = read_gedcom_info(path)
    return leitura.text, leitura.encoding


def _heuristica(raw: bytes) -> tuple[str, str]:
    """Escolhe, entre utf-8-sig, utf-8, cp1252 e latin-1, o que da menos mojibake.

    E o ultimo recurso, para ficheiro sem `1 CHAR` aproveitavel. O latin-1
    nunca falha, e por isso vem no fim.
    """
    candidates = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
    best_text: Optional[str] = None
    best_enc = "latin-1"
    best_score = None
    for enc in candidates:
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        score = _mojibake_score(text)
        if best_score is None or score < best_score:
            best_text, best_enc, best_score = text, enc, score
            if score == 0 and enc in ("utf-8-sig", "utf-8"):
                break  # utf-8 limpo: e o que queremos
    if best_text is None:  # ultimo recurso: latin-1 nunca falha
        best_text, best_enc = raw.decode("latin-1"), "latin-1"
    return best_text, best_enc


def _reler_como_utf8(s: str) -> Optional[str]:
    """Desfaz a leitura errada: volta aos bytes e le-os como UTF-8.

    Cada caractere volta ao byte que o cp1252 lhe da; os cinco bytes que o
    cp1252 nao define (0x81, 0x8D, 0x8F, 0x90, 0x9D, onde caem o A e o I agudos
    maiusculos) so existem pela via latin-1. None quando a cadeia tem um
    caractere que nenhuma das duas vias produz, ou quando os bytes nao formam
    UTF-8: nesse caso o texto nao e (so) mojibake.
    """
    out = bytearray()
    for ch in s:
        try:
            out += ch.encode("cp1252")
        except UnicodeEncodeError:
            if ord(ch) > 0xFF:
                return None
            out.append(ord(ch))
    try:
        return bytes(out).decode("utf-8")
    except UnicodeDecodeError:
        return None


def is_mojibake(s: str) -> bool:
    """True quando o campo tem UTF-8 lido como latin-1/cp1252.

    O par ambiguo so conta se o campo INTEIRO se rele como UTF-8: aspas curvas
    de abertura soltas, por exemplo, provam que o texto foi lido certo.
    """
    if MOJIBAKE_RE.search(s) or MOJIBAKE_MAIUSCULA_RE.search(s):
        return True
    return bool(MOJIBAKE_AMBIGUO_RE.search(s)) and _reler_como_utf8(s) is not None


def fix_mojibake(s: str) -> str:
    """Sugere a leitura corrigida, SO se o padrao mojibake estiver presente.

    A versao anterior fazia s.encode("latin-1"), que falha em qualquer
    caractere do cp1252 fora do latin-1: a excecao era engolida e a "sugestao"
    saia igual ao texto estragado. So se corrige o campo que se rele INTEIRO.
    Em texto misto (parte certa, parte estragada) o campo e apontado e volta
    como esta: trocar pares soltos estragaria texto certo, porque um A-til
    maiusculo seguido de aspas angulares tambem forma um par.
    """
    if not is_mojibake(s):
        return s
    inteiro = _reler_como_utf8(s)
    if inteiro is None:
        # Um U+00A0 ou U+0085 solto no fim nao e metade de letra nenhuma: e
        # espaco, e nao pode impedir a correcao do resto. So aqui, e nao no
        # is_mojibake: la faria apontar um par ambiguo que hoje passa.
        inteiro = _reler_como_utf8(s.rstrip())
    return s if inteiro is None else inteiro


LINE_RE = re.compile(r"^\s*(\d+)\s+(@[^@]+@\s+)?(\S+)(?:\s(.*))?$")

MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
# So uma data EXATA sustenta acusacao de impossibilidade: "BEF 1900" contra um
# obito em 1890 e perfeitamente coerente (nasceu antes de 1900, e antes de 1890).
# A versao anterior tinha uma lista de qualificadores em ingles e tratava o
# resto como exato: "cerca de 1780" e "c. 1899" davam "idade implausivel".
# Agora a lista e a das formas EXATAS, e tudo o que nao couber nela (ABT, BEF,
# BET..AND, "cerca de", "c.", "1890?", texto livre) so levanta suspeita. Errar
# para esse lado custa uma linha na secao das suspeitas; errar para o outro
# acusa de impossivel o que nao e. As formas:
#   [dia] [mes] ano, com o mes abreviado ou por extenso, em ingles (o do GEDCOM)
#       ou em portugues ("3 de maio de 1890"), e o calendario @#DGREGORIAN@ ou
#       @#DJULIAN@ opcional;
#   aaaa-mm[-dd];
#   dd/mm/aaaa ou mm/dd/aaaa (tambem com ponto ou hifen, sempre o mesmo).
# O dia e o mes tem de existir: "1890-95" costuma ser um intervalo, e
# "00/00/1900" ou "31 FEB 1900" sao erro de quem escreveu.
_MES = ("JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUNE?|JULY?|"
        "AUG(?:UST)?|SEP(?:T(?:EMBER)?)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?")
_MES_PT = ("JAN(?:EIRO)?|FEV(?:EREIRO)?|MAR(?:[C\u00c7]O)?|ABR(?:IL)?|MAIO?|"
           "JUN(?:HO)?|JUL(?:HO)?|AGO(?:STO)?|SET(?:EMBRO)?|OUT(?:UBRO)?|"
           "NOV(?:EMBRO)?|DEZ(?:EMBRO)?")
_DATA_TEXTO_RE = re.compile(
    r"^(?:@#D(?P<cal>GREGORIAN|JULIAN)@\s*)?"
    r"(?:(?:(?P<dia>\d{1,2})\.?[\u00ba\u00b0]?\s+(?:de\s+)?)?(?P<mes>%s|%s)\.?\s+(?:de\s+)?)?"
    r"(?P<ano>\d{3,4})$" % (_MES, _MES_PT), re.IGNORECASE)
_DATA_ISO_RE = re.compile(r"^(?P<ano>\d{4})-(?P<mes>\d{2})(?:-(?P<dia>\d{2}))?$")
_DATA_NUM_RE = re.compile(r"^(?P<a>\d{1,2})(?P<sep>[/.-])(?P<b>\d{1,2})(?P=sep)(?P<ano>\d{3,4})$")
# As tres primeiras letras chegam, nas duas linguas.
_NUM_DO_MES = {
    "JAN": 1, "FEB": 2, "FEV": 2, "MAR": 3, "APR": 4, "ABR": 4, "MAY": 5, "MAI": 5,
    "JUN": 6, "JUL": 7, "AUG": 8, "AGO": 8, "SEP": 9, "SET": 9, "OCT": 10, "OUT": 10,
    "NOV": 11, "DEC": 12, "DEZ": 12,
}


def _dia_existe(dia: int, mes: int, ano: int, calendario: str = "") -> bool:
    """O dia existe nesse mes? Sem calendario declarado, basta existir num deles:
    1900 foi bissexto no juliano e nao no gregoriano."""
    if not 1 <= mes <= 12:
        return False
    bissexto = ano % 4 == 0 and (
        calendario.upper() != "GREGORIAN" or ano % 100 != 0 or ano % 400 == 0)
    fevereiro = 29 if bissexto else 28
    return 1 <= dia <= (fevereiro if mes == 2 else 30 if mes in (4, 6, 9, 11) else 31)


def _data_exata(valor: str) -> bool:
    m = _DATA_TEXTO_RE.match(valor)
    if m:
        if not m.group("mes"):
            return True
        # .get: o IGNORECASE aceita letras que o upper() nao traz para o ASCII (o
        # I com ponto do turco), e o mes desconhecido deixa a data como suspeita.
        mes = _NUM_DO_MES.get(m.group("mes")[:3].upper(), 0)
        return _dia_existe(int(m.group("dia") or 1), mes, int(m.group("ano")),
                           m.group("cal") or "")
    m = _DATA_ISO_RE.match(valor)
    if m:
        return _dia_existe(int(m.group("dia") or 1), int(m.group("mes")), int(m.group("ano")))
    m = _DATA_NUM_RE.match(valor)
    if m:
        a, b, ano = int(m.group("a")), int(m.group("b")), int(m.group("ano"))
        return _dia_existe(a, b, ano) or _dia_existe(b, a, ano)
    return False


# Calendarios cujo ano nao se compara com o gregoriano (o hebraico conta 5600).
OUTRO_CALENDARIO_RE = re.compile(r"@#D(?:HEBREW|FRENCH R|ROMAN|UNKNOWN)@", re.IGNORECASE)
# Sem \b: em "c1900" nao ha fronteira de palavra, e a data sumia sem aviso.
YEAR_RE = re.compile(r"(?<!\d)(\d{3,4})(?!\d)")
JULIANO_RE = re.compile(r"@#DJULIAN@", re.IGNORECASE)

# Campos de nivel 1 do INDI que aceitam continuacao por CONC/CONT.
CONTINUABLE = ("NAME", "PLAC", "NOTE", "TITL", "OCCU", "SOUR", "TEXT")

# "other" e do GEDCOM 7: "a value not listed here". Nao diz que e adocao, mas o
# ficheiro escolheu nao dizer "birth", e isso basta para nao acusar.
NON_BIOLOGICAL_PEDI = ("adopted", "foster", "sealing", "other")
# Valores de _FREL/_MREL (extensao do Ancestry e do Family Tree Maker) que dizem
# filiacao de nascimento. Qualquer outro valor declarado tira esse genitor do
# teste biologico.
RELACAO_BIOLOGICA = ("", "natural", "birth", "biological")


def _relacao_biologica(rel: str) -> bool:
    return rel.strip().lower() in RELACAO_BIOLOGICA


def _juntar_relacao(a: str, b: str) -> str:
    """Duas declaracoes de _FREL/_MREL para o mesmo vinculo: vence a que NAO e
    de nascimento. Um vinculo contraditorio nao pode sustentar acusacao."""
    if not a or not b:
        return a or b
    return b if _relacao_biologica(a) else a


def _juntar_stat(a: str, b: str) -> str:
    """Vale o STAT que mais duvida, venha em que ordem vier: com `proven` e `challenged`
    no mesmo vinculo, ficar com o primeiro dava um resultado para cada ordem."""
    peso = {"disproven": 3, "challenged": 2, "proven": 1}
    return max((a, b), key=lambda s: (peso.get(s.lower(), 0), bool(s)))


def _juntar_pedi(a: str, b: str) -> str:
    """Vence o que tira do teste, e o OTHER acima de todos (ver biologica_com):
    o resultado nao pode depender da ordem das linhas."""
    if "other" in (a.lower(), b.lower()):
        return "OTHER"
    return b if b and (not a or b.lower() in NON_BIOLOGICAL_PEDI) else a


@dataclass
class GedLine:
    level: int
    tag: str
    xref: Optional[str]
    value: str
    lineno: int
    trail: str = ""               # espacos tirados do fim de `value` (para o CONC)


@dataclass
class ChildLink:
    """Uma ligacao 'esta pessoa e filho desta familia', com a sua procedencia."""
    fam: str
    origem: str = "FAMC"          # FAMC | CHIL | ambos
    pedi: str = ""                # birth | adopted | foster | sealing | ""
    stat: str = ""                # challenged | disproven | proven | ""
    lineno: int = 0
    frel: str = ""                # _FREL: relacao com o HUSB (Natural, Adopted...)
    mrel: str = ""                # _MREL: relacao com a WIFE
    adop: str = ""                # evento ADOP com esta familia: HUSB | WIFE | BOTH

    @property
    def conta_como_ascendencia(self) -> bool:
        return self.stat.lower() != "disproven"

    def biologica_com(self, papel: str) -> bool:
        """A filiacao e de nascimento em relacao a ESTE genitor (HUSB ou WIFE)?

        _FREL/_MREL e o ADOP dizem de qual dos dois se trata, e valem mais do
        que o PEDI, que fala da familia inteira. Marcar a familia toda como
        adotiva quando so um adotou faria sumir a conferencia de idade do
        genitor biologico. Em contradicao, vale o que tira do teste.

        O PEDI OTHER e a excecao: o ficheiro diz que o vinculo nao cabe em
        nenhuma das categorias, e nenhum _FREL Natural o torna de nascimento.
        """
        if self.pedi.lower() == "other":
            return False
        if self.adop in ("BOTH", papel):
            return False
        rel = self.frel if papel == "HUSB" else self.mrel
        if rel.strip():
            return _relacao_biologica(rel)
        return self.pedi.lower() not in NON_BIOLOGICAL_PEDI

    @property
    def e_biologica(self) -> bool:
        """Biologica em relacao aos dois genitores."""
        return self.biologica_com("HUSB") and self.biologica_com("WIFE")


@dataclass
class Evento:
    """Uma ocorrencia de BIRT, CHR, BAPM, DEAT ou MARR, com o que ELA declara."""
    tag: str
    lineno: int
    date: str = ""
    place: str = ""
    outras: list = field(default_factory=list)      # outras DATE do mesmo evento, uma por Evento


@dataclass
class Indi:
    xref: str
    lineno: int
    name: str = ""                # o primeiro NAME com conteudo (o preferido)
    sex: str = ""
    birt_date: str = ""           # so de BIRT; o batismo tem campos proprios
    birt_place: str = ""
    birt_lineno: int = 0
    deat_date: str = ""
    deat_place: str = ""
    deat_lineno: int = 0
    famc: list = field(default_factory=list)   # list[ChildLink] declarados no INDI
    fams: list = field(default_factory=list)   # familias onde e CONJUGE
    # Campos acrescentados depois: ficam no fim para nao mudar a ordem posicional.
    alt_names: list = field(default_factory=list)   # os NAME seguintes
    fams_lines: dict = field(default_factory=dict)  # FAM -> linha do FAMS
    # Batismo (CHR ou BAPM). A versao anterior gravava nascimento e batismo nos
    # mesmos campos e valia o primeiro: um CHR antes do BIRT virava data de
    # nascimento, e a data de um juntava-se ao lugar do outro.
    bapt_date: str = ""
    bapt_place: str = ""
    bapt_lineno: int = 0
    bapt_tag: str = ""
    adocoes: list = field(default_factory=list)  # [FAM, HUSB | WIFE | BOTH] por evento ADOP
    eventos: list = field(default_factory=list)  # list[Evento], na ordem do ficheiro
    # (tag, FAM, linha) de declaracoes que se contradizem dentro do mesmo vinculo
    conflitos: list = field(default_factory=list)

    def adotado_por(self, fam: str) -> str:
        """HUSB, WIFE, BOTH ou "": a uniao de todos os eventos ADOP nesta familia."""
        papeis = {p for f, p in self.adocoes if f == fam}
        if "BOTH" in papeis or len(papeis) == 2:
            return "BOTH"
        return papeis.pop() if papeis else ""


@dataclass
class Fam:
    xref: str
    lineno: int
    husb: Optional[str] = None    # o primeiro HUSB
    wife: Optional[str] = None    # o primeiro WIFE
    chil: list = field(default_factory=list)
    marr_date: str = ""
    marr_place: str = ""
    # Campos acrescentados depois (ver Indi).
    husb_lineno: int = 0
    wife_lineno: int = 0
    # (tag, xref, linha) dos HUSB/WIFE a mais. A especificacao so admite um de
    # cada, mas ha ficheiros com dois; a versao anterior ficava com o ultimo e
    # o primeiro sumia sem deixar rasto.
    extras: list = field(default_factory=list)
    chil_rel: dict = field(default_factory=dict)  # filho -> {"_FREL": .., "_MREL": ..}
    casamentos: list = field(default_factory=list)  # list[Evento] dos MARR

    def conjuges(self) -> list:
        """(papel, xref, linha) de TODOS os HUSB/WIFE declarados, repetidos ou nao."""
        out = []
        if self.husb:
            out.append(("HUSB", self.husb, self.husb_lineno or self.lineno))
        if self.wife:
            out.append(("WIFE", self.wife, self.wife_lineno or self.lineno))
        return out + list(self.extras)

    def genitores(self) -> list:
        """(papel, xref, unico) sem repeticao, para as inferencias.

        `unico` e False quando ha dois HUSB (ou duas WIFE) DIFERENTES: nao se
        sabe qual deles e o genitor, e nenhum pode sustentar uma acusacao.
        """
        pares = list(dict.fromkeys((p, x) for p, x, _ in self.conjuges()))
        return [(p, x, sum(1 for q, _ in pares if q == p) == 1) for p, x in pares]


def parse_lines(text: str) -> list:
    out = []
    # So CRLF, CR e LF. O str.splitlines() tambem quebra em U+0085, que e metade
    # de um A com anel lido errado: o resto do nome virava outra linha e sumia.
    for i, raw in enumerate(re.split(r"\r\n|\r|\n", text), start=1):
        if not raw.strip():
            continue
        m = LINE_RE.match(raw)
        if not m:
            continue  # linha que nao casa o formato: ignora (nao e fatal)
        level = int(m.group(1))
        xref = m.group(2).strip() if m.group(2) else None
        tag = m.group(3).upper()
        bruto = m.group(4) or ""
        # O valor continua a perder os espacos do fim (um `2 PLAC` so com
        # espacos tem de contar como vazio), mas eles ficam guardados: se a
        # linha seguinte for um CONC, sao devolvidos na juncao.
        # So espaco e tabulacao: U+0085 e U+00A0 podem ser metade de uma letra.
        # Num CONC, a metade pode ate ser o pedaco inteiro.
        value = bruto.rstrip(" \t") if bruto.strip() or tag == "CONC" else ""
        out.append(GedLine(level, tag, xref, value, i, bruto[len(value):]))
    return out


def parse(text: str) -> tuple:
    """Constroi os dicionarios de INDI e FAM, mais a lista de XREF duplicados.

    Junta CONC/CONT: sem isso um nome ou lugar longo, partido em varias linhas
    pelo exportador, ficava truncado em silencio no primeiro pedaco.
    """
    lines = parse_lines(text)
    indis: dict = {}
    fams: dict = {}
    duplicados: list = []

    cur_indi: Optional[Indi] = None
    cur_fam: Optional[Fam] = None
    cur_event = ""
    cur_famc: Optional[ChildLink] = None
    cur_chil = ""        # filho do CHIL corrente (para _FREL/_MREL)
    cur_adop = None      # [familia, papel] do evento ADOP corrente
    adop_explicito = False   # o papel foi lido, e nao suposto
    cur_ev: Optional[Evento] = None
    # Para onde uma linha CONC/CONT deve escrever: (objeto, atributo), ou
    # (lista, indice) quando o alvo e um nome alternativo.
    cont_alvo = None
    trail = ""

    for ln in lines:
        trail_anterior, trail = trail, ln.trail
        if ln.level == 0:
            cur_indi = cur_fam = None
            cur_event = ""
            cur_famc = None
            cur_chil = ""
            cur_adop = cur_ev = None
            cont_alvo = None
            if ln.tag == "INDI" and ln.xref:
                if ln.xref in indis:
                    duplicados.append({"xref": ln.xref, "tipo": "INDI",
                                       "line": ln.lineno,
                                       "line_anterior": indis[ln.xref].lineno})
                cur_indi = Indi(xref=ln.xref, lineno=ln.lineno)
                indis[ln.xref] = cur_indi
            elif ln.tag == "FAM" and ln.xref:
                if ln.xref in fams:
                    duplicados.append({"xref": ln.xref, "tipo": "FAM",
                                       "line": ln.lineno,
                                       "line_anterior": fams[ln.xref].lineno})
                cur_fam = Fam(xref=ln.xref, lineno=ln.lineno)
                fams[ln.xref] = cur_fam
            continue

        # Continuacao de valor longo. So se aplica ao campo imediatamente
        # anterior; qualquer outra tag limpa o alvo (evita colar uma NOTE no
        # fim do NAME anterior).
        if ln.tag in ("CONC", "CONT") and cont_alvo is not None:
            obj, attr = cont_alvo
            # CONC cola sem separador, e a especificacao manda nao partir num
            # espaco. Muitos exportadores partem, e deixam o espaco no FIM do
            # pedaco anterior: sem o devolver aqui, "Maria da " + "Silva" virava
            # "Maria daSilva".
            atual = obj[attr] if isinstance(obj, list) else getattr(obj, attr)
            sep = "\n" if ln.tag == "CONT" else (trail_anterior if atual else "")
            if isinstance(obj, list):
                obj[attr] = atual + sep + ln.value
            else:
                setattr(obj, attr, atual + sep + ln.value)
            continue

        if cur_indi is not None:
            if ln.level == 1:
                cur_event = ln.tag
                cur_famc = None
                cur_adop = cur_ev = None
                cont_alvo = None
                if ln.tag == "NAME":
                    # O primeiro NAME com conteudo e o preferido (GEDCOM 5.5.1,
                    # "Multiple Names"); os seguintes sao nome de casada,
                    # grafias, etc. A versao anterior ficava com o ULTIMO.
                    if not cur_indi.name:
                        cur_indi.name = ln.value
                        cont_alvo = (cur_indi, "name")
                    else:
                        cur_indi.alt_names.append(ln.value)
                        cont_alvo = (cur_indi.alt_names, len(cur_indi.alt_names) - 1)
                elif ln.tag == "SEX":
                    cur_indi.sex = ln.value
                elif ln.tag == "FAMC" and ln.value:
                    cur_famc = ChildLink(fam=ln.value.strip(), origem="FAMC",
                                         lineno=ln.lineno)
                    cur_indi.famc.append(cur_famc)
                elif ln.tag == "FAMS" and ln.value:
                    cur_indi.fams.append(ln.value.strip())
                    cur_indi.fams_lines.setdefault(ln.value.strip(), ln.lineno)
                elif ln.tag in ("BIRT", "CHR", "BAPM", "DEAT"):
                    cur_ev = Evento(ln.tag, ln.lineno)
                    cur_indi.eventos.append(cur_ev)
            else:
                # So o nivel 2 interessa: DATE dentro de SOUR/DATA (nivel 3+) e a
                # data da FONTE, e um _FREL dentro de NOTE nao e do vinculo.
                cont_alvo = None
                if ln.level == 2:
                    cur_adop = None
                if ln.level == 2 and cur_famc is not None:
                    juntar = {"PEDI": ("pedi", _juntar_pedi), "STAT": ("stat", _juntar_stat),
                              "_FREL": ("frel", _juntar_relacao),
                              "_MREL": ("mrel", _juntar_relacao)}.get(ln.tag)
                    novo = ln.value.strip()
                    if juntar and novo:
                        attr, regra = juntar
                        atual = getattr(cur_famc, attr)
                        if atual and (
                                _relacao_biologica(atual) != _relacao_biologica(novo)
                                if regra is _juntar_relacao else atual.lower() != novo.lower()):
                            cur_indi.conflitos.append((ln.tag, cur_famc.fam, ln.lineno))
                        setattr(cur_famc, attr, regra(atual, novo))
                elif cur_event == "ADOP":
                    # 1 ADOP / 2 FAMC @F@ / 3 ADOP HUSB|WIFE|BOTH (GEDCOM 5.5.1).
                    # Sem o nivel 3 nao se sabe qual dos dois adotou: ficam os
                    # dois fora do teste biologico.
                    papel = ln.value.strip().upper()
                    if ln.level == 2 and ln.tag == "FAMC" and ln.value:
                        cur_adop = [ln.value.strip(), "BOTH"]
                        adop_explicito = False
                        cur_indi.adocoes.append(cur_adop)
                    elif (ln.level == 3 and ln.tag == "ADOP" and cur_adop is not None
                          and papel in ("HUSB", "WIFE", "BOTH")):
                        if adop_explicito and papel != cur_adop[1]:
                            cur_indi.conflitos.append(("ADOP", cur_adop[0], ln.lineno))
                            papel = "BOTH"
                        cur_adop[1] = papel
                        adop_explicito = True
                elif ln.level == 2 and cur_ev is not None:
                    if ln.tag == "DATE" and not cur_ev.date:
                        cur_ev.date = ln.value
                    elif ln.tag == "DATE" and ln.value.strip():
                        # Fora da norma, mas acontece em arvores fundidas: nao se perde.
                        cur_ev.outras.append(replace(cur_ev, date=ln.value, outras=[]))
                    elif ln.tag == "PLAC" and not cur_ev.place.strip():
                        cur_ev.place = ln.value
                        cont_alvo = (cur_ev, "place")
            continue

        if cur_fam is not None:
            cont_alvo = None
            if ln.level == 1:
                cur_event = ln.tag
                cur_chil = ""
                if ln.tag in ("HUSB", "WIFE") and ln.value:
                    attr = ln.tag.lower()
                    if getattr(cur_fam, attr) is None:
                        setattr(cur_fam, attr, ln.value.strip())
                        setattr(cur_fam, attr + "_lineno", ln.lineno)
                    else:
                        cur_fam.extras.append((ln.tag, ln.value.strip(), ln.lineno))
                elif ln.tag == "CHIL" and ln.value:
                    cur_chil = ln.value.strip()
                    cur_fam.chil.append((cur_chil, ln.lineno))
                elif ln.tag == "MARR":
                    cur_ev = Evento(ln.tag, ln.lineno)
                    cur_fam.casamentos.append(cur_ev)
            elif (ln.level == 2 and cur_event == "CHIL" and cur_chil
                  and ln.tag in ("_FREL", "_MREL")):
                # A versao anterior guardava so o ponteiro do CHIL: a adocao
                # marcada aqui (Ancestry, Family Tree Maker) era ignorada.
                rel = cur_fam.chil_rel.setdefault(cur_chil, {})
                rel[ln.tag] = _juntar_relacao(rel.get(ln.tag, ""), ln.value.strip())
            elif ln.level == 2 and cur_event == "MARR":
                if ln.tag == "DATE" and not cur_ev.date:
                    cur_ev.date = ln.value
                elif ln.tag == "PLAC" and not cur_ev.place.strip():
                    cur_ev.place = ln.value
                    cont_alvo = (cur_ev, "place")
            continue

    for ind in indis.values():
        _fechar_indi(ind)
    for fam in fams.values():
        ev = _escolher_evento(fam.casamentos)
        if ev is not None:
            fam.marr_date, fam.marr_place = ev.date, ev.place
    return indis, fams, duplicados


def _limpo(v: str) -> str:
    """Um CONC/CONT vazio no fim nao e conteudo."""
    return v.rstrip(" \t\n").lstrip("\n") if v.strip() else ""


def _escolher_evento(evs: list) -> Optional[Evento]:
    """A ocorrencia que vale, INTEIRA.

    Escolher cada campo por si montava um evento que o ficheiro nao declara (a
    data do CHR com o lugar do BAPM). Vale a primeira ocorrencia com data; sem
    nenhuma, a primeira com lugar; sem nenhuma, a primeira.
    """
    if not evs:
        return None
    for e in evs:
        e.place = _limpo(e.place)
    return next((e for e in evs if e.date), next((e for e in evs if e.place), evs[0]))


def _fechar_indi(ind: Indi) -> None:
    """Fecha nomes e eventos, depois de juntas as continuacoes."""
    # So agora se sabe se um NAME tem conteudo: "//" e um CONT vazio nao tem.
    nomes = [n for n in map(_limpo, [ind.name] + ind.alt_names) if clean_name(n)]
    ind.name = nomes[0] if nomes else _limpo(ind.name)
    ind.alt_names = nomes[1:]
    for prefixo, tags in (("birt", ("BIRT",)), ("bapt", ("CHR", "BAPM")), ("deat", ("DEAT",))):
        ev = _escolher_evento([e for e in ind.eventos if e.tag in tags])
        if ev is None:
            continue
        setattr(ind, prefixo + "_date", ev.date)
        setattr(ind, prefixo + "_place", ev.place)
        setattr(ind, prefixo + "_lineno", ev.lineno)
        if prefixo == "bapt":
            ind.bapt_tag = ev.tag


def parse_year(date_value: str) -> Optional[int]:
    """Extrai o ano (int) de uma DATE GEDCOM, tolerando qualificadores."""
    if not date_value or OUTRO_CALENDARIO_RE.search(date_value):
        return None
    m = YEAR_RE.search(date_value)
    return int(m.group(1)) if m else None


def date_is_approximate(date_value: str) -> bool:
    """True quando a data NAO esta numa das formas exatas (ver _data_exata).

    Inclui ABT/BEF/AFT/EST/CAL/BET..AND, os qualificadores em portugues e
    qualquer texto que o auditor nao reconheca. Uma data assim nao serve para
    acusar impossibilidade; so para levantar suspeita.
    """
    valor = (date_value or "").strip()
    return bool(valor) and not _data_exata(valor)


def nascimento_ref(ind: "Indi") -> tuple:
    """(data, e_batismo): a data de BIRT; sem ano que se leia nela, a do batismo.

    O batismo nao e o nascimento, mas limita-o: ninguem e batizado antes de
    nascer. Quem usa esta data tem de saber de qual das duas se trata.
    """
    if ind.birt_date and (parse_year(ind.birt_date) is not None
                          or parse_year(ind.bapt_date) is None):
        return ind.birt_date, False
    return ind.bapt_date, bool(ind.bapt_date)


def referencias_nascimento(ind: "Indi") -> list:
    """As datas que limitam o nascimento, a de nascimento_ref em primeiro lugar.

    Um BIRT aproximado nao esconde o batismo: "BEF 1806" com batismo em 1800
    prova que a pessoa nasceu ate 1800.
    """
    principal = nascimento_ref(ind)
    refs = [principal] if parse_year(principal[0]) is not None else []
    if (refs and not principal[1] and date_is_approximate(principal[0])
            and parse_year(ind.bapt_date) is not None):
        refs.append((ind.bapt_date, True))
    return refs


def calendarios_diferentes(a: str, b: str) -> bool:
    """31 DEC 1899 juliano ja e janeiro de 1900 no gregoriano: entre os dois, a
    conta por anos pode errar por um."""
    return bool(JULIANO_RE.search(a)) != bool(JULIANO_RE.search(b))


# --------------------------------------------------------------------------- #
# Datas como intervalo de dias
# --------------------------------------------------------------------------- #
# As contas por ano nao chegam para "nasceu depois da morte da mae": `JAN 1900` pode
# ser o dia 1 ou o 31, e `BEF 1900` nao tem inicio. Aqui cada DATE vira os dias em que
# o evento PODE ter sido; so ha achado quando nenhuma leitura das datas o desfaz.
MARGEM_APROX = 5 * 366          # dias dados a ABT, EST, CAL e INT para cada lado


class Faixa(NamedTuple):
    """UMA das coisas que uma DATE pode querer dizer. `03/04/1900` tem duas, e a data sem
    calendario declarado tem uma por calendario. Nunca se juntam: a mistura dizia
    impossivel onde uma delas era possivel."""
    inicio: Optional[int]       # None: sem limite desse lado
    fim: Optional[int]
    cal: str                    # do inicio: JULIAN | GREGORIAN
    cal_fim: str
    solto: bool                 # calendario do inicio suposto, e nao declarado
    solto_fim: bool
    aprox: bool = False


def _numero_do_dia(ano: int, mes: int, dia: int, calendario: str) -> int:
    """Dia contado sem saltos (Julian Day Number), igual nos dois calendarios.
    `datetime` so conhece o gregoriano."""
    a = (14 - mes) // 12
    y, m = ano + 4800 - a, mes + 12 * a - 3
    n = dia + (153 * m + 2) // 5 + 365 * y + y // 4
    return n - 32083 if calendario == "JULIAN" else n - y // 100 + y // 400 - 32045


def _anos_completos(de: int, ate: int, calendario: str = "") -> int:
    """Aniversarios entre dois numeros de dia. Dividir por 365,2425 errava no proprio dia,
    e o aniversario de 1 MAR juliano so cai certo no calendario juliano."""
    def partes(n):
        if calendario == "JULIAN":
            seculo, resto = 0, n + 32082
        else:
            c = 4 * (n + 32044) + 3
            seculo, resto = c // 146097, c % 146097 // 4
        ano, resto = (4 * resto + 3) // 1461, (4 * resto + 3) % 1461 // 4
        m = (5 * resto + 2) // 153
        return (100 * seculo + ano - 4800 + m // 10, m + 3 - 12 * (m // 10),
                resto - (153 * m + 2) // 5 + 1)
    a, b = partes(de), partes(ate)
    return b[0] - a[0] - (b[1:] < a[1:])


def _leituras(ano: int, mes: Optional[int], dia: Optional[int], cal: str = "") -> list:
    """As leituras de um dia, mes ou ano escrito num calendario, ou nos dois."""
    feitas = []
    for c in ([cal] if cal else ["GREGORIAN", "JULIAN"]):
        if dia and not _dia_existe(dia, mes, ano, c):
            continue
        de = _numero_do_dia(ano, mes or 1, dia or 1, c)
        seguinte = (ano, mes + 1) if mes and mes < 12 else (ano + 1, 1)
        ate = de if dia else _numero_do_dia(*seguinte, 1, c) - 1
        feitas.append(Faixa(de, ate, c, c, not cal, not cal))
    # 29 FEB 1900 so existiu no juliano: e como se o declarasse.
    return feitas if len(feitas) != 1 else [feitas[0]._replace(solto=False, solto_fim=False)]


def _leituras_exatas(valor: str) -> list:
    """Dia, mes ou ano sem qualificador; [] para tudo o resto."""
    if not _data_exata(valor):
        return []
    m = _DATA_NUM_RE.match(valor)
    if m:
        # 03/04/1900 e 3 de abril ou 4 de marco: valem as duas.
        a, b, ano = int(m.group("a")), int(m.group("b")), int(m.group("ano"))
        return [f for dia, mes in sorted({(a, b), (b, a)}) if _dia_existe(dia, mes, ano)
                for f in _leituras(ano, mes, dia)]
    m = _DATA_TEXTO_RE.match(valor)
    if m:
        cal = (m.group("cal") or "").upper()
        mes = _NUM_DO_MES[m.group("mes")[:3].upper()] if m.group("mes") else None
    else:
        m, cal = _DATA_ISO_RE.match(valor), ""
        mes = int(m.group("mes"))
    return _leituras(int(m.group("ano")), mes, int(m.group("dia") or 0) or None, cal)


_QUALIFICADOR_RE = re.compile(r"^(BEF|AFT|FROM|TO|ABT|EST|CAL|INT)\.?\s+(.+)$",
                              re.IGNORECASE | re.DOTALL)
_ENTRE_RE = re.compile(r"^(?:BET\.?\s+(.+?)\s+AND|FROM\s+(.+?)\s+TO)\s+(.+)$",
                       re.IGNORECASE | re.DOTALL)


def leituras_da_data(valor: str) -> list:
    """O que a data pode querer dizer. [] quando o texto nao diz (outro calendario, ano
    duplo como 1648/49, frase): quem nao sabe ler nao acusa."""
    valor = (valor or "").strip()
    m = _ENTRE_RE.match(valor)
    if m:
        pares = [(a, b) for a in _leituras_exatas((m.group(1) or m.group(2)).strip())
                 for b in _leituras_exatas(m.group(3).strip())
                 if not (a.solto and b.solto and a.cal != b.cal)]
        return [Faixa(ini.inicio, fim.fim, ini.cal, fim.cal_fim, ini.solto, fim.solto_fim)
                for ini, fim in ((min(p, key=lambda f: f.inicio), max(p, key=lambda f: f.fim))
                                 for p in pares)]
    m = _QUALIFICADOR_RE.match(valor)
    if not m:
        return _leituras_exatas(valor)
    tag, resto = m.group(1).upper(), m.group(2).strip()
    if tag == "INT":
        resto = resto.split("(")[0].strip()

    def qualificada(f):
        # BEF 1900 acaba a 31 DEC 1899, e AFT 1900 comeca em 1901; TO e FROM incluem o ano.
        if tag in ("BEF", "TO"):
            return f._replace(inicio=None, fim=f.inicio - 1 if tag == "BEF" else f.fim)
        if tag in ("AFT", "FROM"):
            return f._replace(inicio=f.fim + 1 if tag == "AFT" else f.inicio, fim=None)
        return f._replace(inicio=f.inicio - MARGEM_APROX, fim=f.fim + MARGEM_APROX, aprox=True)
    return [qualificada(f) for f in _leituras_exatas(resto)]


def leituras_do_evento(ind: "Indi", *tags: str) -> list:
    """[(Faixa, Evento)] de TODAS as ocorrencias datadas. Dois DEAT diferentes nao podem
    dar um resultado ou outro conforme a ordem no ficheiro; e basta uma data que nao se le,
    porque pode ser qualquer uma, para nao haver nenhuma."""
    lidas = [(leituras_da_data(e.date), e) for ev in ind.eventos for e in (ev, *ev.outras)
             if e.tag in tags and e.date.strip()]
    if not all(ls for ls, _ in lidas):
        return []
    return [(f, e) for ls, e in lidas for f in ls]


def _combinacoes(antes: list, depois: list, lado_a: str, lado_d: str):
    """Os pares de leituras que podem valer juntos. Duas datas sem calendario declarado contam
    como do MESMO: duvidar tambem disso calaria os achados ate 13 dias em quase toda a arvore.
    `lado` e "" para o inicio da faixa e "_fim" para o fim."""
    for a in antes:
        for d in depois:
            if not (getattr(a[0], "solto" + lado_a) and getattr(d[0], "solto" + lado_d)
                    and getattr(a[0], "cal" + lado_a) != getattr(d[0], "cal" + lado_d)):
                yield a, d


def pares_possiveis(antes: list, depois: list) -> list:
    """[(dias, anos completos, (Faixa, Evento), (Faixa, Evento))]: o MENOS que pode separar
    os dois eventos em cada combinacao de leituras; [] se alguma nao tem limite."""
    pares = []
    for a, d in _combinacoes(antes, depois, "_fim", ""):
        fa, fd = a[0], d[0]
        if fa.fim is None or fd.inicio is None:
            return []
        # Entre calendarios diferentes o aniversario cai em dois dias: vale o mais tarde.
        anos = min(_anos_completos(fa.fim, fd.inicio, c) for c in {fa.cal, fa.cal_fim, fd.cal})
        pares.append((fd.inicio - fa.fim, anos, a, d))
    return pares


def mais_anos(antes: list, depois: list) -> Optional[int]:
    """O MAIS que pode separar os dois, em anos completos; None se nao ha limite."""
    anos = []
    for (fa, _), (fd, _) in _combinacoes(antes, depois, "", "_fim"):
        if fa.inicio is None or fd.fim is None:
            return None
        anos += [_anos_completos(fa.inicio, fd.fim, c) for c in {fa.cal, fd.cal_fim}]
    return max(anos, default=None)


def cabe_na_ordem(antes: list, depois: list) -> bool:
    """Alguma leitura deixa `antes` acontecer no mesmo dia que `depois` ou primeiro?"""
    return not antes or not depois or any(
        a[0].inicio is None or d[0].fim is None or a[0].inicio <= d[0].fim
        for a, d in _combinacoes(antes, depois, "", "_fim"))


def _lidas(valor: str) -> list:
    return [(f, None) for f in leituras_da_data(valor)]


def _todas_exatas(eventos: list) -> bool:
    """Das datas do mesmo evento, basta uma aproximada para nao haver certeza, venha ela em
    primeiro lugar ou nao."""
    return not any(date_is_approximate(e.date) for _, e in eventos)


def _dia_certo(valor: str) -> bool:
    lidas = leituras_da_data(valor)
    return bool(lidas) and all(f.inicio == f.fim for f in lidas)


def batismo_contradiz(ind: "Indi") -> bool:
    """Batizado antes do primeiro dia em que o BIRT o deixa nascer."""
    return not cabe_na_ordem(_lidas(ind.birt_date), _lidas(ind.bapt_date))


def ultimo_nascimento(ind: "Indi", nasc: Optional[list] = None) -> list:
    """O mais tarde que a pessoa pode ter nascido. O batismo aperta um BIRT aberto, de um ano
    ou de um mes, mas so se os dois couberem: batizado antes de nascer e erro de uma das
    datas, nao prova. O calendario do BIRT fica, porque e nele que se fazem anos."""
    nasc = leituras_do_evento(ind, "BIRT") if nasc is None else nasc
    bat = leituras_do_evento(ind, "CHR", "BAPM")
    if not nasc or not bat:
        return nasc or bat
    juntos = []
    for (n, en), (b, eb) in _combinacoes(nasc, bat, "", "_fim"):
        if (b.fim is not None and (n.fim is None or b.fim < n.fim)
                and (n.inicio is None or n.inicio <= b.fim)):
            juntos.append((n._replace(fim=b.fim, cal_fim=b.cal_fim, solto_fim=b.solto_fim), eb))
        else:
            juntos.append((n, en))
    return juntos


def clean_name(name: str) -> str:
    """Remove as barras do apelido GEDCOM e normaliza espacos."""
    return re.sub(r"\s+", " ", name.replace("/", " ")).strip()


# Nomes que sao o proprio lembrete, e nao uma pessoa.
# Dois niveis de propositio:
#   JUNK_WHOLE_RE so casa quando e o nome INTEIRO ("teste", "n/a", "living");
#   JUNK_ANY_RE casa lembretes com contexto ("ver livro 2", "a confirmar").
# Por que estreitar: a versao anterior tinha `\btest[ae]\b`, `\bver\b` e
# `\bvide\b` soltos, e marcava como lixo os apelidos REAIS portugueses "Testa"
# e "Vide". Falso positivo aqui e pior que falso negativo: um apelido marcado
# como lixo suja a lista de muros, que e a lista de trabalho do investigador;
# um lembrete que escapa custa uma linha a mais no relatorio.
# NB: o padrao roda DEPOIS de clean_name(), que troca as barras do apelido
# GEDCOM por espaco. Por isso "N/A" chega aqui como "N A", e o padrao tem de
# aceitar o separador ja convertido.
JUNK_WHOLE_RE = re.compile(
    r"^(?:\?+|x{3,}|n\s*[/\s]?\s*a|teste?|test|unknown|desconhecid[oa]s?|"
    r"sem\s+nome|living|vivo|viva|nn|n\.?\s*n\.?)$",
    re.IGNORECASE,
)
JUNK_ANY_RE = re.compile(
    r"(?:\?{2,}|\ba\s*confirmar\b|\bcorrigir\b|\bfixme\b|\btodo\b|"
    r"\bduplicad[oa]\b|\bver\s+(?:livro|liv\.?|fl\.?|folio|nota|pag|pagina)\b)",
    re.IGNORECASE,
)


def looks_like_junk_name(name: str) -> bool:
    n = clean_name(name)
    if not n:
        return False  # vazio e tratado a parte
    if JUNK_WHOLE_RE.match(n) or JUNK_ANY_RE.search(n):
        return True
    # Sem nenhuma letra (so pontuacao/numeros) tambem e lixo. Usa isalpha() em
    # vez de uma classe latina: a versao anterior exigia [A-Za-z...] e por isso
    # classificava como lixo qualquer nome chines, cirilico, arabe ou grego.
    if not any(ch.isalpha() for ch in n):
        return True
    return False


MAX_PLAUSIBLE_AGE = 115
MAX_PARENT_AGE = 70   # idade max plausivel de um pai/mae ao ter um filho
MIN_PARENT_AGE = 11   # idade min plausivel
MAX_MOTHER_AGE = 55   # acima disto e raro: so suspeita
# Escolhas desta ferramenta, para triagem. Gestacao passa dos 280 dias, e a data do
# registo pode atrasar: 310 dias da folga ao filho postumo.
MAX_DIAS_POSTUMO = 310
# So acima de um ano, e antes da reproducao assistida (o primeiro nascimento com semen
# congelado foi em 1953), e que um nascimento depois da morte e dado como impossivel.
MIN_DIAS_IMPOSSIVEL = 366
ANO_REPRODUCAO_ASSISTIDA = 1950
# Irmaos da mesma mae: 0 e 1 dia sao gemeos; menos de 8 meses pede conferencia.
IRMAOS_DIAS = (2, 239)


def build_child_links(indis: dict, fams: dict, report: dict) -> dict:
    """Mapa xref -> list[ChildLink], unindo INDI.FAMC e FAM.CHIL.

    Cada assimetria vai para report["link_inconsistencies"]. Reconciliar sem
    reportar esconderia um defeito real do ficheiro; reportar sem reconciliar
    deixaria o auditor a contradizer-se de seccao para seccao.
    """
    inc = report["link_inconsistencies"]
    links: dict = {}
    for xref, ind in indis.items():
        links[xref] = []
        for tag, fam_xref, linha in ind.conflitos:
            inc.append({"tipo": "%s contraditorio no mesmo vinculo" % tag,
                        "indi": xref, "fam": fam_xref, "line": linha})
        for cl in ind.famc:
            if cl.fam not in fams:
                inc.append({"tipo": "FAMC aponta para FAM inexistente",
                            "indi": xref, "fam": cl.fam, "line": cl.lineno})
                continue
            # Dois FAMC para a mesma FAM sao UM vinculo: auditados em separado,
            # o segundo anulava o PEDI adopted ou o STAT disproven do primeiro.
            igual = next((c for c in links[xref] if c.fam == cl.fam), None)
            if igual is not None:
                inc.append({"tipo": "FAMC repetido para a mesma FAM",
                            "indi": xref, "fam": cl.fam, "line": cl.lineno})
                igual.pedi = _juntar_pedi(igual.pedi, cl.pedi)
                igual.frel = _juntar_relacao(igual.frel, cl.frel)
                igual.mrel = _juntar_relacao(igual.mrel, cl.mrel)
                igual.stat = _juntar_stat(igual.stat, cl.stat)
                continue
            # Copia: a juncao com o CHIL e com o ADOP nao pode alterar o que o
            # INDI declarou, senao uma segunda auditoria ja nao ve a contradicao.
            links[xref].append(replace(cl))

    # CHIL -> FAMC
    for fam in fams.values():
        for filho, lineno in fam.chil:
            if filho not in indis:
                inc.append({"tipo": "CHIL aponta para INDI inexistente",
                            "fam": fam.xref, "indi": filho, "line": lineno})
                continue
            existente = next((c for c in links[filho] if c.fam == fam.xref), None)
            if existente is None:
                inc.append({"tipo": "FAM.CHIL sem FAMC reciproco no INDI",
                            "fam": fam.xref, "indi": filho, "line": lineno})
                links[filho].append(ChildLink(fam=fam.xref, origem="CHIL", lineno=lineno))
            else:
                existente.origem = "ambos"

    # Adocao: o evento ADOP do INDI e os _FREL/_MREL do CHIL valem para a
    # ligacao, tenha ela vindo do FAMC, do CHIL ou dos dois.
    for xref, cls in links.items():
        for cl in cls:
            cl.adop = indis[xref].adotado_por(cl.fam)
            rel = fams[cl.fam].chil_rel.get(xref, {})
            for tag, attr in (("_FREL", "frel"), ("_MREL", "mrel")):
                no_indi, na_fam = getattr(cl, attr), rel.get(tag, "")
                if (no_indi and na_fam
                        and _relacao_biologica(no_indi) != _relacao_biologica(na_fam)):
                    inc.append({"tipo": "%s contraditorio (FAMC x CHIL)" % tag,
                                "indi": xref, "fam": cl.fam, "line": cl.lineno})
                setattr(cl, attr, _juntar_relacao(no_indi, na_fam))

    # FAMC -> CHIL
    for xref, cls in links.items():
        for cl in cls:
            if cl.origem == "FAMC":
                fam = fams.get(cl.fam)
                if fam is not None and not any(c == xref for c, _ in fam.chil):
                    inc.append({"tipo": "FAMC sem CHIL reciproco na FAM",
                                "indi": xref, "fam": cl.fam, "line": cl.lineno})

    # HUSB/WIFE sem FAMS reciproco
    for fam in fams.values():
        for papel, conjuge, linha in fam.conjuges():
            if conjuge not in indis:
                inc.append({"tipo": "%s aponta para INDI inexistente" % papel,
                            "fam": fam.xref, "indi": conjuge, "line": linha})
            elif fam.xref not in indis[conjuge].fams:
                inc.append({"tipo": "%s sem FAMS reciproco no INDI" % papel,
                            "fam": fam.xref, "indi": conjuge, "line": linha})
        for papel, conjuge, linha in fam.extras:
            inc.append({"tipo": "%s repetido na FAM" % papel,
                        "fam": fam.xref, "indi": conjuge, "line": linha})

    # FAMS -> HUSB/WIFE: o sentido que faltava. Um FAMS para uma familia que nao
    # existe, ou que nao tem a pessoa como conjuge, passava sem alerta.
    for xref, ind in indis.items():
        for fam_xref in dict.fromkeys(ind.fams):
            linha = ind.fams_lines.get(fam_xref, ind.lineno)
            fam = fams.get(fam_xref)
            if fam is None:
                inc.append({"tipo": "FAMS aponta para FAM inexistente",
                            "indi": xref, "fam": fam_xref, "line": linha})
            elif not any(c == xref for _, c, _ in fam.conjuges()):
                inc.append({"tipo": "FAMS sem HUSB/WIFE reciproco na FAM",
                            "indi": xref, "fam": fam_xref, "line": linha})
    return links


def parents_of(xref: str, links: dict, fams: dict, so_biologicos: bool = False) -> list:
    """Pais de alguem, respeitando STAT disproven e, se pedido, so os biologicos."""
    out = []
    for cl in links.get(xref, []):
        if not cl.conta_como_ascendencia:
            continue
        fam = fams.get(cl.fam)
        if not fam:
            continue
        out.extend(x for papel, x, _ in fam.genitores()
                   if not so_biologicos or cl.biologica_com(papel))
    return list(dict.fromkeys(out))


def audit(indis: dict, fams: dict, encoding: str, duplicados: list,
          declarado: str = "", avisos=()) -> dict:
    report: dict = {
        "summary": {
            "individuals": len(indis),
            "families": len(fams),
            "encoding": encoding,
            "encoding_declared": declarado,
            "encoding_warnings": list(avisos),
        },
        "link_inconsistencies": [],
        "duplicate_xrefs": list(duplicados),
        "walls": [],
        "impossible_dates": [],
        "suspicious_dates": [],
        "birt_as_death": [],
        "mojibake": [],
        "junk_nodes": [],
        "duplicates": [],
        "ancestry_loops": [],
        "empty": {"no_name": [], "date_without_place": []},
    }

    links = build_child_links(indis, fams, report)

    # --- muros: ninguem aponta pais para esta pessoa ---
    for xref, ind in indis.items():
        tem_pais = False
        for cl in links.get(xref, []):
            if not cl.conta_como_ascendencia:
                continue
            fam = fams.get(cl.fam)
            # So conta o pai que EXISTE como registo: um HUSB a apontar para um
            # INDI inexistente tirava o filho da lista de muros.
            if fam and any(c in indis for _, c, _ in fam.conjuges()):
                tem_pais = True
                break
        if not tem_pais:
            report["walls"].append({
                "id": xref,
                "name": clean_name(ind.name) or "(sem nome)",
                "birth_date": ind.birt_date,
                "birth_place": ind.birt_place,
                "baptism_date": ind.bapt_date,
                "baptism_place": ind.bapt_place,
                # o lugar do batismo tambem diz em que paroquia procurar
                "place_missing": not (ind.birt_place or ind.bapt_place),
                "line": ind.lineno,
            })

    APROX = "data aproximada ou em formato nao reconhecido"
    BATISMO = "data de batismo no lugar da de nascimento"
    REPETIDO = "o ficheiro da mais de um pai ou mais de uma mae a esta pessoa"
    CONTRADICAO = "o batismo e anterior ao nascimento declarado da mesma pessoa"
    ALTERNATIVA = "outra data do mesmo evento, no ficheiro, desfaz a conta"
    CONTESTADO = "vinculo contestado (STAT challenged)"
    CALENDARIO = "calendarios diferentes, e a conta passa do limite por um ano so"

    def registar_data(destino_impossivel, item, ressalva):
        """Com ressalva (data aproximada, batismo por nascimento) vira suspeita."""
        if ressalva:
            item = dict(item)
            item["issue"] += " (%s: verificar, nao e prova)" % ressalva
            report["suspicious_dates"].append(item)
        else:
            destino_impossivel.append(item)

    def ressalva_de(a, b, excesso):
        """`excesso`: por quantos anos a conta passa do limite."""
        if date_is_approximate(a) or date_is_approximate(b):
            return APROX
        return CALENDARIO if excesso == 1 and calendarios_diferentes(a, b) else ""

    def mais_conclusivo(achados):
        """Um achado por teste: o primeiro sem ressalva; sem nenhum, o da
        referencia principal. O batismo de quem tem BIRT so entra se provar.
        A duvida do vinculo so se junta depois da escolha: antes, tirava a prova ao
        batismo e o achado desaparecia em vez de descer a suspeita."""
        firme = next((a for a in achados if a and not a[1]), None)
        contradito = next((a for a in achados if a and a[1] in (CONTRADICAO, ALTERNATIVA)),
                          None)
        return firme or (achados[0] if achados else None) or contradito

    def idade_acima(teto, ind, nasc, bat, depois, todas_depois):
        """(anos, ressalva) de `ind` quando se deu o outro evento. A diferenca entre os anos
        escritos nao basta: de 31 DEC 1830 a 1 JAN 1901 da 71, e sao 70. Com duas datas exatas
        vale o que elas provam; e, se o ficheiro tem outra data para o mesmo evento, ela
        tambem tem de passar do teto."""
        anos = parse_year(depois) - parse_year(nasc)
        if anos <= teto:
            return anos, ""
        if date_is_approximate(nasc) or date_is_approximate(depois):
            return anos, APROX
        pares = pares_possiveis(_lidas(nasc) if bat else ultimo_nascimento(ind, _lidas(nasc)),
                                _lidas(depois))
        certos = min((p[1] for p in pares), default=anos)
        if certos <= teto:
            return certos, ""
        if (_dia_certo(nasc) and _dia_certo(depois)) or calendarios_diferentes(nasc, depois):
            anos = certos
        if bat and batismo_contradiz(ind):
            return anos, CONTRADICAO
        todos = pares_possiveis(ultimo_nascimento(ind), todas_depois)
        if not todos or min(p[1] for p in todos) <= teto:
            return anos, ALTERNATIVA
        # So as datas que sustentam a conta: o batismo exato dispensa o "ABT" do nascimento.
        # Se so o batismo ja passa do teto, nem interessa o que os BIRT dizem.
        batismos = leituras_do_evento(ind, "CHR", "BAPM")
        so_batismo = pares_possiveis(batismos, todas_depois)
        firmes = _todas_exatas(todas_depois) and (
            _todas_exatas([a for _, _, a, _ in todos])
            or bool(so_batismo) and _todas_exatas(batismos)
            and min(p[1] for p in so_batismo) > teto)
        return anos, "" if firmes else APROX

    def depois_da_morte(ind, data, *tags):
        """(ha achado, ressalva), quando o ano da `data` e o da morte ou vem depois."""
        if date_is_approximate(data) or date_is_approximate(ind.deat_date):
            return parse_year(data) > parse_year(ind.deat_date), APROX
        if cabe_na_ordem(_lidas(data), _lidas(ind.deat_date)):
            return False, ""
        antes, mortes = leituras_do_evento(ind, *tags), leituras_do_evento(ind, "DEAT")
        if cabe_na_ordem(antes, mortes):
            return True, ALTERNATIVA
        return True, "" if _todas_exatas(antes + mortes) else APROX

    # --- datas impossiveis do proprio individuo ---
    # O batismo e um teto do nascimento, e as conclusoes com ele continuam firmes:
    # batizado depois de morto e impossivel, haja ou nao um BIRT; e quem morreu
    # mais de 115 anos depois do batismo viveu ainda mais do que isso.
    for xref, ind in indis.items():
        dy = parse_year(ind.deat_date)
        if dy is None:
            continue
        base = {"id": xref, "name": clean_name(ind.name)}
        by, ty = parse_year(ind.birt_date), parse_year(ind.bapt_date)
        mortes = leituras_do_evento(ind, "DEAT")
        achou, ressalva = (depois_da_morte(ind, ind.birt_date, "BIRT") if by and by >= dy
                           else (False, ""))
        if achou:
            registar_data(report["impossible_dates"], dict(
                base, birth=ind.birt_date, death=ind.deat_date,
                issue="nascimento depois do obito", line=ind.birt_lineno or ind.lineno),
                ressalva)
        achou, ressalva = (depois_da_morte(ind, ind.bapt_date, "CHR", "BAPM") if ty and ty >= dy
                           else (False, ""))
        if achou:
            registar_data(report["impossible_dates"], dict(
                base, birth=ind.bapt_date, death=ind.deat_date, birth_is_baptism=True,
                issue="batismo depois do obito", line=ind.bapt_lineno or ind.lineno),
                ressalva)
        achados = []
        for nasc, bat in referencias_nascimento(ind):
            idade, ressalva = idade_acima(MAX_PLAUSIBLE_AGE, ind, nasc, bat, ind.deat_date, mortes)
            if idade <= MAX_PLAUSIBLE_AGE:
                achados.append(None)
                continue
            item = dict(base, birth=nasc, death=ind.deat_date,
                        line=ind.deat_lineno or ind.lineno)
            if bat:
                item["birth_is_baptism"] = True
                item["issue"] = ("idade ao morrer implausivel (pelo menos %d anos, "
                                 "contados do batismo)" % idade)
            else:
                item["issue"] = "idade ao morrer implausivel (%d anos)" % idade
            achados.append((item, ressalva))
        achado = mais_conclusivo(achados)
        if achado:
            registar_data(report["impossible_dates"], *achado)

    # Quantos pais (e quantas maes) de nascimento o ficheiro da a cada pessoa, em TODAS
    # as familias. Dois FAMC com um HUSB cada sao dois candidatos, tal como dois HUSB
    # na mesma FAM: nenhum deles sustenta uma acusacao.
    candidatos: dict = {}
    for filho, cls in links.items():
        for cl in cls:
            fam = fams.get(cl.fam)
            if fam and cl.conta_como_ascendencia:
                for papel, x, _ in fam.genitores():
                    if cl.biologica_com(papel):
                        candidatos.setdefault((filho, papel), set()).add(x)

    def genitores_de(filho):
        """(papel, genitor, ressalva do vinculo): cada genitor de nascimento UMA vez, ainda
        que por duas familias; se um dos vinculos nao e contestado, vale esse."""
        vistos = set()
        for cl in sorted(links[filho], key=lambda c: c.stat.lower() == "challenged"):
            fam = fams.get(cl.fam)
            if not fam or not cl.conta_como_ascendencia:
                continue
            for papel, x, _ in fam.genitores():
                if x not in indis or not cl.biologica_com(papel) or (papel, x) in vistos:
                    continue
                vistos.add((papel, x))
                yield papel, indis[x], (
                    REPETIDO if len(candidatos[filho, papel]) > 1
                    else CONTESTADO if cl.stat.lower() == "challenged" else "")

    # --- idade do pai/mae ao ter o filho (so ligacoes BIOLOGICAS, por genitor) ---
    def conferir_idade(child, cn, cbat, pai, pn, pbat):
        """(item, ressalva), ou None se a idade for plausivel."""
        gap = parse_year(cn) - parse_year(pn)
        exatas = not date_is_approximate(cn) and not date_is_approximate(pn)
        nasc_filho = leituras_do_evento(child, *(("CHR", "BAPM") if cbat else ("BIRT",)))
        outra = ""
        if gap > MAX_PARENT_AGE:
            gap, outra = idade_acima(MAX_PARENT_AGE, pai, pn, pbat, cn, nasc_filho)
        elif gap <= MIN_PARENT_AGE and exatas:
            maximo = mais_anos(_lidas(pn), _lidas(cn))
            if maximo is not None and maximo >= MIN_PARENT_AGE:
                return None
            if gap == MIN_PARENT_AGE and maximo is not None:
                gap = maximo            # de 31 DEC 1880 a 1 JAN 1891 sao 10, e nao 11
            nasc_pai = leituras_do_evento(pai, *(("CHR", "BAPM") if pbat else ("BIRT",)))
            maximo = mais_anos(nasc_pai, nasc_filho)
            outra = (ALTERNATIVA if maximo is None or maximo >= MIN_PARENT_AGE
                     else "" if _todas_exatas(nasc_pai + nasc_filho) else APROX)
        item = {"id": child.xref, "name": clean_name(child.name),
                "birth": cn, "parent_birth": pn,
                "line": (child.bapt_lineno if cbat else child.birt_lineno) or child.lineno}
        if cbat:
            item["birth_is_baptism"] = True
        if pbat:
            item["parent_birth_is_baptism"] = True
        if gap < MIN_PARENT_AGE:
            # O batismo do FILHO so aperta a conta (ele nasceu antes de ser
            # batizado); o do PAI afrouxa (pode ter sido batizado adulto), e ai
            # nao e prova.
            item["issue"] = ("filho nasce %s%d ano(s) depois do pai/mae %s "
                             "(minimo plausivel: %d)"
                             % ("no maximo " if cbat and not pbat else "",
                                gap, pai.xref, MIN_PARENT_AGE))
            frouxo = pbat
        elif gap > MAX_PARENT_AGE:
            # Aqui e ao contrario: o batismo tardio do FILHO e que afrouxa.
            item["issue"] = ("pai/mae %s teria %s%d anos ao nascer este filho "
                             "(maximo plausivel: %d)"
                             % (pai.xref, "pelo menos " if pbat and not cbat else "",
                                gap, MAX_PARENT_AGE))
            frouxo = cbat
        else:
            return None
        return item, ((APROX if not exatas else "") or (BATISMO if frouxo else "") or (
            CONTRADICAO if cbat and batismo_contradiz(child) or pbat and batismo_contradiz(pai)
            else "") or outra)

    def conferir_idade_da_mae(child, mae):
        """(item, ressalva) se ela tinha de certeza mais de 55 anos."""
        pares = pares_possiveis(ultimo_nascimento(mae), leituras_do_evento(child, "BIRT"))
        if not pares:
            return None
        _, idade, (_, nasceu), (_, parto) = min(pares, key=lambda p: p[1])
        if idade <= MAX_MOTHER_AGE:
            return None
        item = {"id": child.xref, "name": clean_name(child.name), "rule": "mother_age",
                "birth": parto.date, "parent": mae.xref, "parent_birth": nasceu.date,
                "issue": "mae %s teria pelo menos %d anos ao nascer este filho"
                         % (mae.xref, idade),
                "line": parto.lineno, "parent_line": nasceu.lineno}
        if nasceu.tag != "BIRT":
            item["parent_birth_is_baptism"] = True
        return item, "acima de %d anos e raro" % MAX_MOTHER_AGE

    for filho in links:
        child = indis[filho]
        refs_filho = referencias_nascimento(child)
        for papel, pai, vinculo in genitores_de(filho):
            achado = mais_conclusivo([conferir_idade(child, cn, cbat, pai, pn, pbat)
                                      for cn, cbat in refs_filho
                                      for pn, pbat in referencias_nascimento(pai)])
            velha = conferir_idade_da_mae(child, pai) if papel == "WIFE" else None
            # BEF 1855 com batismo em 1801: a conta por anos suspeitava de mae aos 5, e ela
            # tinha pelo menos 58. A suspeita cede ao que as datas provam.
            if velha and (achado is None or (achado[1] and "filho nasce" in achado[0]["issue"])):
                achado = velha
            if achado:
                registar_data(report["impossible_dates"], achado[0], achado[1] or vinculo)

    # --- filho nascido depois da morte do genitor, e mae acima dos 55 ---
    def conferir_morte(child, papel, pai, vinculo):
        """(item, ressalva), ou None se alguma leitura das datas for possivel."""
        nasc, limite, bat = leituras_do_evento(child, "BIRT"), 0, False
        if papel == "HUSB":
            limite = MAX_DIAS_POSTUMO
        if not nasc and not child.birt_date.strip():
            # O batismo nao diz quando a crianca nasceu, e batizar depois de a mae
            # morrer e o normal. So a partir de um ano, e so como suspeita.
            nasc, bat = leituras_do_evento(child, "CHR", "BAPM"), True
            limite += MIN_DIAS_IMPOSSIVEL - 1
        pares = pares_possiveis(leituras_do_evento(pai, "DEAT"), nasc)
        if not pares or min(p[0] for p in pares) <= limite:
            return None
        # No empate vale a data aproximada, para a ordem no ficheiro nao decidir a gravidade.
        dias, anos, (morte, obito), (parto, evento) = min(
            pares, key=lambda p: (p[0], not (p[2][0].aprox or p[3][0].aprox)))
        quando = "%d dia(s)" % dias if dias < 2 * 366 else "%d anos" % anos
        item = {"id": child.xref, "name": clean_name(child.name), "rule": "parent_death",
                "birth": evento.date, "parent": pai.xref, "parent_role": papel,
                "parent_death": obito.date,
                "days_after": dias,
                "issue": "%s pelo menos %s depois da morte %s %s"
                         % ("batizado" if bat else "nasce", quando,
                            "da mae" if papel == "WIFE" else "do pai", pai.xref),
                "line": evento.lineno, "parent_line": obito.lineno}
        if bat:
            item["birth_is_baptism"] = True
        limiar = _numero_do_dia(ANO_REPRODUCAO_ASSISTIDA, 1, 1, "GREGORIAN")
        moderno = any(f.fim is None or f.fim >= limiar for f, _ in nasc)
        return item, ((APROX if any(a[0].aprox or d[0].aprox for _, _, a, d in pares)
                       else "") or vinculo
                      or (BATISMO if bat else "")
                      or ("confira as duas datas e o vinculo"
                          if dias < MIN_DIAS_IMPOSSIVEL or moderno else ""))

    irmaos: dict = {}
    for filho in links:
        child = indis[filho]
        nasc = leituras_do_evento(child, "BIRT")
        for papel, pai, vinculo in genitores_de(filho):
            achado = conferir_morte(child, papel, pai, vinculo)
            if achado:
                registar_data(report["impossible_dates"], *achado)
            if (papel == "WIFE" and not vinculo and nasc
                    and all(f.inicio == f.fim and not f.aprox for f, _ in nasc)):
                irmaos.setdefault(pai.xref, []).append((nasc[0][0].inicio, filho, nasc))

    # --- irmaos da mesma mae, nascidos perto de mais ---
    for mae, lista in irmaos.items():
        lista.sort(key=lambda x: x[:2])
        for i, (_, filho, nasc) in enumerate(lista):
            # O irmao mais proximo que se possa comparar; um do meio, com o calendario por
            # declarar, nao esconde os outros. So conta se TODAS as leituras derem perto.
            for _, mais_velho, antes in reversed(lista[:i]):
                pares = pares_possiveis(antes, nasc)
                menor, maior = min(p[0] for p in pares), max(p[0] for p in pares)
                if not (IRMAOS_DIAS[0] <= menor and maior <= IRMAOS_DIAS[1]):
                    continue
                parto, outro = nasc[0][1], antes[0][1]
                registar_data(report["impossible_dates"], {
                    "id": filho, "name": clean_name(indis[filho].name), "rule": "sibling_gap",
                    "birth": parto.date, "sibling": mais_velho,
                    "sibling_birth": outro.date, "parent": mae, "days_after": menor,
                    "issue": "nasce %s%d dias depois do irmao %s, da mesma mae %s"
                             % ("" if menor == maior else "pelo menos ", menor,
                                mais_velho, mae),
                    "line": parto.lineno, "sibling_line": outro.lineno},
                    "gemeos registados em dias diferentes, data trocada, a mesma pessoa em "
                    "duas fichas ou duas familias juntas")
                break

    # --- BIRT que parece ser uma data de OBITO ---
    # So datas EXATAS, dos dois lados. A versao anterior nao olhava para o
    # qualificador: "BEF 1900" contra um obito em 1890 saia como "campos
    # possivelmente trocados", e a data aproximada de um filho podia esconder a
    # data exata de outro, porque so o minimo era guardado. O que for aproximado
    # ja aparece em suspicious_dates.
    filho_mais_velho: dict = {}
    for filho in links:
        # Um BIRT aproximado nao serve, mas o batismo exato dele serve.
        exatas = [(parse_year(d), bat, d) for d, bat in referencias_nascimento(indis[filho])
                  if not date_is_approximate(d) and not (bat and batismo_contradiz(indis[filho]))]
        if not exatas:
            continue
        mais_cedo = min(exatas)
        # So filiacao BIOLOGICA e certa: um pai adotivo pode legitimamente ser mais
        # novo que o filho, e isso nao e indicio de data trocada.
        for _, pai, vinculo in genitores_de(filho):
            if not vinculo:
                filho_mais_velho.setdefault(pai.xref, []).append(mais_cedo)

    for xref, ind in indis.items():
        by = parse_year(ind.birt_date)
        if by is None or date_is_approximate(ind.birt_date):
            continue
        razoes = []
        # No empate de ano, o filho cuja data esta no calendario do BIRT: e ele que
        # sustenta a comparacao sem ressalva.
        ecy, ecy_batismo, ecd = min(
            filho_mais_velho.get(xref, [(None, False, "")]),
            key=lambda r: (r[0], calendarios_diferentes(ind.birt_date, r[2]), r[1]))
        excesso = by - ecy - MIN_PARENT_AGE if ecy is not None else 0
        if excesso > 0 and not ressalva_de(ind.birt_date, ecd, excesso):
            razoes.append("BIRT (%d) posterior ao filho mais velho (%d%s); a data parece ser "
                          "de obito" % (by, ecy, ", batismo" if ecy_batismo else ""))
        dy = parse_year(ind.deat_date)
        if dy is not None and by > dy and depois_da_morte(
                ind, ind.birt_date, "BIRT") == (True, ""):
            razoes.append("BIRT (%d) > DEAT (%d); campos possivelmente trocados" % (by, dy))
        if razoes:
            report["birt_as_death"].append({
                "id": xref, "name": clean_name(ind.name),
                "birth": ind.birt_date, "death": ind.deat_date,
                "earliest_child_birth": ecy, "earliest_child_is_baptism": ecy_batismo,
                "reasons": razoes,
                "line": ind.birt_lineno or ind.lineno})

    # --- mojibake ---
    for xref, ind in indis.items():
        for label, val in (("name", ind.name), ("birth_place", ind.birt_place),
                           ("baptism_place", ind.bapt_place), ("death_place", ind.deat_place),
                           *(("alt_name", n) for n in ind.alt_names)):
            if val and is_mojibake(val):
                report["mojibake"].append({
                    "id": xref, "field": label, "raw": val,
                    "suggested": fix_mojibake(val), "line": ind.lineno})

    # --- nos-lixo ---
    conjuges = {c for fam in fams.values() for _, c, _ in fam.conjuges()}
    for xref, ind in indis.items():
        if looks_like_junk_name(ind.name):
            report["junk_nodes"].append({
                "id": xref, "name": ind.name,
                "reason": "nome parece lembrete/lixo", "line": ind.lineno})
            continue
        # FAMS para uma familia que nao existe nao liga a pessoa a ninguem.
        orfao = (not clean_name(ind.name) and not ind.birt_date and not ind.deat_date
                 and not ind.bapt_date
                 and not links.get(xref) and xref not in conjuges
                 and not any(f in fams for f in ind.fams))
        if orfao:
            report["junk_nodes"].append({
                "id": xref, "name": ind.name,
                "reason": "INDI orfao (sem nome/datas/familia)", "line": ind.lineno})

    # --- duplicados candidatos (assinatura nome + ano de nascimento) ---
    # Os nomes alternativos tambem assinam: a mesma pessoa entra por uma fonte
    # com o nome de solteira e por outra com o de casada. Cada pessoa entra UMA
    # vez por assinatura (dois NAME que normalizam igual nao a tornam duplicada
    # de si mesma), e o mesmo grupo de pessoas e listado uma vez so.
    sig_map: dict = {}
    for xref, ind in indis.items():
        ano = parse_year(nascimento_ref(ind)[0])
        if ano is None:
            continue
        nomes = set()
        for bruto in [ind.name] + ind.alt_names:
            nome = clean_name(fix_mojibake(bruto)).lower()
            if nome and nome not in nomes:
                nomes.add(nome)
                sig_map.setdefault((nome, ano), []).append(xref)
    grupos_vistos = set()
    for (nome, ano), ids in sig_map.items():
        if len(ids) > 1 and tuple(ids) not in grupos_vistos:
            grupos_vistos.add(tuple(ids))
            report["duplicates"].append({"name": nome, "birth_year": ano, "ids": ids})

    # --- loops de ascendencia (DFS iterativa de tres cores, O(V+E)) ---
    # A versao anterior partia de CADA individuo copiando a lista de caminho, o
    # que era quadratico e ainda incluia no "ciclo" descendentes que so levavam
    # ate ele (D -> A -> B -> A reportava D como parte do ciclo).
    BRANCO, CINZENTO, PRETO = 0, 1, 2
    cor = {x: BRANCO for x in indis}
    ciclos_vistos = set()
    for inicio in indis:
        if cor[inicio] != BRANCO:
            continue
        pilha = [(inicio, iter(parents_of(inicio, links, fams)))]
        caminho = [inicio]
        cor[inicio] = CINZENTO
        while pilha:
            no, it = pilha[-1]
            avancou = False
            for p in it:
                if p not in cor:
                    continue
                if cor[p] == CINZENTO:
                    # Ciclo: so os nos entre a ocorrencia anterior de p e o topo.
                    i = caminho.index(p)
                    ciclo = caminho[i:] + [p]
                    chave = frozenset(ciclo)
                    if chave not in ciclos_vistos:
                        ciclos_vistos.add(chave)
                        report["ancestry_loops"].append({
                            "cycle": ciclo,
                            "note": "ancestral aponta de volta (ligacao errada?)"})
                elif cor[p] == BRANCO:
                    cor[p] = CINZENTO
                    caminho.append(p)
                    pilha.append((p, iter(parents_of(p, links, fams))))
                    avancou = True
                    break
            if not avancou:
                cor[no] = PRETO
                pilha.pop()
                caminho.pop()

    # --- vazios ---
    for xref, ind in indis.items():
        if not clean_name(ind.name):
            report["empty"]["no_name"].append({"id": xref, "line": ind.lineno})
        if ind.birt_date and not ind.birt_place:
            report["empty"]["date_without_place"].append({
                "id": xref, "event": "BIRT", "date": ind.birt_date,
                "line": ind.birt_lineno or ind.lineno})
        if ind.bapt_date and not ind.bapt_place:
            report["empty"]["date_without_place"].append({
                "id": xref, "event": ind.bapt_tag, "date": ind.bapt_date,
                "line": ind.bapt_lineno or ind.lineno})
        if ind.deat_date and not ind.deat_place:
            report["empty"]["date_without_place"].append({
                "id": xref, "event": "DEAT", "date": ind.deat_date,
                "line": ind.deat_lineno or ind.lineno})

    return report


def _origem(w: dict, falta: str) -> str:
    """'n. DATA  LUGAR' e 'bat. DATA  LUGAR', cada lugar junto da SUA data."""
    partes = []
    batismo = w["baptism_date"] or w["baptism_place"]
    if w["birth_date"] or w["birth_place"] or not batismo:
        partes.append(("n. %s  %s" % (w["birth_date"] or "s/d", w["birth_place"])).rstrip())
    if batismo:
        partes.append(("bat. %s  %s" % (w["baptism_date"] or "s/d", w["baptism_place"])).rstrip())
    if w["place_missing"]:
        partes.append(falta)
    return "  ".join(partes)


def print_human(report: dict, walls_only: bool = False) -> None:
    s = report["summary"]
    if walls_only:
        print("# Muros (sem pais conhecidos): %d" % len(report["walls"]))
        for w in report["walls"]:
            print("  %-10s %-40s %s" % (w["id"], w["name"], _origem(w, "(LUGAR EM FALTA)")))
        return

    print("=" * 64)
    print("AUDITORIA GEDCOM")
    print("=" * 64)
    print("  Individuos (INDI): %d" % s["individuals"])
    print("  Familias  (FAM):   %d" % s["families"])
    print("  Encoding detetado: %s" % s["encoding"])
    if s.get("encoding_declared"):
        print("  Encoding declarado (1 CHAR): %s" % s["encoding_declared"])
    for aviso in s.get("encoding_warnings", []):
        print("  AVISO: %s" % aviso)
    print()

    def section(title, items, fmt):
        print("--- %s: %d ---" % (title, len(items)))
        for it in items[:200]:
            print("  " + fmt(it))
        if len(items) > 200:
            print("  ... (+%d mais; use --json para tudo)" % (len(items) - 200))
        print()

    section("XREF DUPLICADO (o segundo registo sobrepoe o primeiro)",
            report["duplicate_xrefs"],
            lambda d: "%s %s definido na linha %s e outra vez na linha %s"
                      % (d["tipo"], d["xref"], d["line_anterior"], d["line"]))
    section("LIGACOES ASSIMETRICAS (FAMC x CHIL, HUSB/WIFE x FAMS)",
            report["link_inconsistencies"],
            lambda i: "%-38s indi=%-10s fam=%-10s (linha %s)"
                      % (i["tipo"], i.get("indi", "-"), i.get("fam", "-"), i.get("line", "?")))
    section("MUROS (sem pais conhecidos = alvos de pesquisa)", report["walls"],
            lambda w: "%-10s %-36s %s" % (w["id"], w["name"], _origem(w, "[LUGAR EM FALTA]")))
    section("DATAS IMPOSSIVEIS", report["impossible_dates"],
            lambda d: "%-10s %-30s %s (linha %s)"
                      % (d["id"], d.get("name", "")[:30], d["issue"], d["line"]))
    section("DATAS SUSPEITAS (confira na fonte; nao e prova)",
            report["suspicious_dates"],
            lambda d: "%-10s %-30s %s (linha %s)"
                      % (d["id"], d.get("name", "")[:30], d["issue"], d["line"]))
    section("BIRT QUE PARECE OBITO (data de obito lancada no nascimento?)",
            report["birt_as_death"],
            lambda b: "%-10s %-30s %s (linha %s)"
                      % (b["id"], b.get("name", "")[:30], "; ".join(b["reasons"]), b["line"]))
    section("MOJIBAKE (encoding partido)", report["mojibake"],
            lambda m: "%-10s %-12s %r -> %r" % (m["id"], m["field"], m["raw"], m["suggested"]))
    section("NOS-LIXO (rever)", report["junk_nodes"],
            lambda j: "%-10s %-40s %r (linha %s)" % (j["id"], j["reason"], j["name"], j["line"]))
    section("DUPLICADOS CANDIDATOS", report["duplicates"],
            lambda d: "%s (%s): %s" % (d["name"], d["birth_year"], ", ".join(d["ids"])))
    section("LOOPS DE ASCENDENCIA", report["ancestry_loops"],
            lambda c: " -> ".join(c["cycle"]))
    section("INDIVIDUOS SEM NOME", report["empty"]["no_name"],
            lambda e: "%s (linha %s)" % (e["id"], e["line"]))
    section("EVENTOS COM DATA E SEM LUGAR", report["empty"]["date_without_place"],
            lambda e: "%-10s %s %s (linha %s)" % (e["id"], e["event"], e["date"], e["line"]))

    print("Nota: este auditor NAO corrige nada. Volte ao assento original")
    print("(SOUR/imagem) para decidir cada correcao. Ver references/07-gedcom.md.")


def main(argv=None) -> int:
    # No stderr, o que nem UTF-8 escreve sai como \udcXX: o diagnostico nao perde a letra.
    for stream, erros in ((sys.stdout, "replace"), (sys.stderr, "backslashreplace")):
        try:
            stream.reconfigure(encoding="utf-8", errors=erros)
        except (AttributeError, ValueError):  # pragma: no cover
            pass

    ap = argparse.ArgumentParser(
        description="Audita um ficheiro GEDCOM (.ged). So-leitura.")
    ap.add_argument("gedcom", help="caminho para o ficheiro .ged")
    ap.add_argument("--json", action="store_true", help="saida em JSON")
    ap.add_argument("--walls", action="store_true",
                    help="listar so os muros (sem pais conhecidos)")
    ap.add_argument("--encoding", metavar="CODEC",
                    help="forcar o encoding de leitura (cp1252, cp850, cp437, "
                         "mac_roman, ansel, utf-8...) em vez do 1 CHAR do cabecalho")
    args = ap.parse_args(argv)

    try:
        leitura = read_gedcom_info(args.gedcom, args.encoding)
    except OSError as e:
        sys.stderr.write("erro a abrir %r: %s\n" % (args.gedcom, e))
        return 2
    except GedcomError as e:
        sys.stderr.write("erro a ler %r: %s\n" % (args.gedcom, e))
        return 2
    text, encoding = leitura.text, leitura.encoding
    # No relatorio completo os avisos saem no resumo; em --json e --walls o
    # stdout e para outro programa ler, e o aviso vai para o stderr.
    if args.json or args.walls:
        for aviso in leitura.avisos:
            sys.stderr.write("aviso: %s\n" % aviso)

    indis, fams, duplicados = parse(text)
    if not indis and not fams:
        sys.stderr.write(
            "erro: nenhum registo INDI ou FAM encontrado em %r (encoding lido: %s).\n"
            "      O ficheiro pode nao ser um GEDCOM, estar noutro encoding, ou estar\n"
            "      truncado. Um relatorio vazio aqui seria enganador, por isso e erro.\n"
            % (args.gedcom, encoding))
        return 2

    report = audit(indis, fams, encoding, duplicados,
                   declarado=leitura.declarado, avisos=leitura.avisos)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_human(report, walls_only=args.walls)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
