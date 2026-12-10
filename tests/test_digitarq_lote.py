"""Testes do endurecimento do digitarq.py: validacao de entrada, espera do servidor,
download de uma imagem e download em lote.

Nenhum teste toca na rede. A sessao HTTP e sempre um substituto que REGISTA os
pedidos; a pausa (`dormir`) e o sorteio (`sortear`) sao injetados. O que estes
testes provam e o comportamento do cliente diante de respostas fabricadas; o que
NAO provam (ritmo aceite pelo servidor, JPEG reais terminarem em FF D9) fica para
o teste ao vivo descrito em references/06.
"""
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import digitarq  # noqa: E402


class SessaoQueRegista:
    """Sessao falsa: qualquer pedido e registado e falha o teste se nao for esperado."""

    def __init__(self):
        self.pedidos = []

    def get(self, url, params=None, **kwargs):
        self.pedidos.append((url, params))
        raise AssertionError("nenhum pedido era esperado: %s %r" % (url, params))


def arvore(raiz):
    """Fotografia da arvore: caminhos relativos e conteudo de cada ficheiro."""
    out = {}
    for base, dirs, files in os.walk(raiz):
        for nome in dirs + files:
            caminho = Path(base) / nome
            rel = caminho.relative_to(raiz).as_posix()
            out[rel] = caminho.read_bytes() if caminho.is_file() else None
    return out


@pytest.fixture
def sem_rede(monkeypatch):
    """Conta as sessoes criadas; qualquer pedido rebenta."""
    criadas = []

    def fabrica():
        s = SessaoQueRegista()
        criadas.append(s)
        return s
    monkeypatch.setattr(digitarq, "_session", fabrica)
    return criadas


# --------------------------------------------------------------------------- #
# P1: fileId invalido e recusado antes de rede e de caminho
# --------------------------------------------------------------------------- #
IDS_INVALIDOS = ["", "12a", "../../x", "123\n", "²", "١٢", "1e3", " 12",
                 "1" * 16]


@pytest.mark.parametrize("file_id", IDS_INVALIDOS)
def test_p1_download_recusa_file_id_invalido(file_id, sem_rede, tmp_path, monkeypatch):
    trabalho = tmp_path / "a" / "b"
    trabalho.mkdir(parents=True)
    monkeypatch.chdir(trabalho)
    antes = arvore(tmp_path)
    assert digitarq.main(["download", file_id]) == 1
    # Nem a sessao chega a ser criada; nada e escrito em lado nenhum de tmp_path.
    assert sem_rede == []
    assert arvore(tmp_path) == antes


def test_p1_file_id_valido_passa():
    assert digitarq._file_id("0") == "0"
    assert digitarq._file_id("1" * 15) == "1" * 15
    with pytest.raises(digitarq.DigitarqError):
        digitarq._file_id(117)  # so texto: o argparse entrega sempre str


# --------------------------------------------------------------------------- #
# P2: GUID invalido e recusado antes de rede
# --------------------------------------------------------------------------- #
GUIDS_INVALIDOS = ["../x", "a?b", "-abc", "a" * 65, "", "a/b", "abc\n"]


@pytest.mark.parametrize("comando", ["details", "images"])
@pytest.mark.parametrize("guid", GUIDS_INVALIDOS)
def test_p2_guid_invalido_recusado(comando, guid, sem_rede, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def nao_chamar(*a, **k):
        pytest.fail("nao deve contactar rede")
    monkeypatch.setattr(digitarq, "_get_json", nao_chamar)
    # `--` faz o "-abc" chegar como posicional: prova que o GUID iniciado por
    # hifen e recusado pelo formato, nao por acaso do argparse.
    assert digitarq.main([comando, "--", guid]) == 1
    assert sem_rede == []
    assert arvore(tmp_path) == {}


def test_p2_guid_valido_passa():
    assert digitarq._guid("abc-123") == "abc-123"
    assert digitarq._guid("A" * 64) == "A" * 64


# --------------------------------------------------------------------------- #
# P3: pausas invalidas morrem no argparse (saida 2), sem nenhum pedido
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("valor", ["nan", "inf", "-1", "abc", "1e999", "61"])
@pytest.mark.parametrize("comando", [["search", "X"], ["images", "guid"]])
def test_p3_delay_invalido_e_erro_de_argparse(comando, valor, sem_rede, capsys):
    with pytest.raises(SystemExit) as e:
        digitarq.main(comando + ["--delay", valor])
    assert e.value.code == 2
    assert sem_rede == []
    assert "--delay" in capsys.readouterr().err


def test_p3_delay_valido_passa():
    conv = digitarq._segundos(0.0, 60.0)
    assert conv("0") == 0.0 and conv("0.5") == 0.5 and conv("60") == 60.0


# --------------------------------------------------------------------------- #
# P8 (parte unitaria): Retry-After
# --------------------------------------------------------------------------- #
AGORA = datetime(2026, 10, 21, 7, 28, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("valor, esperado", [
    ("5", 5.0),
    ("0", 0.0),
    ("Wed, 21 Oct 2026 07:28:30 GMT", 30.0),
    # sem fuso: tratada como UTC (antes, subtrair dava TypeError)
    ("Wed, 21 Oct 2026 07:28:30", 30.0),
])
def test_p8_retry_after_respeitado(valor, esperado):
    assert digitarq._espera_retry_after(valor, 2.0, agora=AGORA) == pytest.approx(esperado)


@pytest.mark.parametrize("valor", ["nan", "inf", "-inf", "-3", "abc", "", "   ", None,
                                   "1e999", "Wed, 21 Oct 2026 07:27:00 GMT"])
def test_p8_retry_after_ilegivel_da_padrao(valor):
    espera = digitarq._espera_retry_after(valor, 2.0, agora=AGORA)
    assert espera == 2.0 and math.isfinite(espera)


@pytest.mark.parametrize("valor", ["86400", "121", "Fri, 01 Jan 2099 00:00:00 GMT"])
def test_p8_retry_after_acima_do_teto_lanca(valor):
    with pytest.raises(digitarq.ServidorPediuEspera) as e:
        digitarq._espera_retry_after(valor, 2.0, agora=AGORA)
    assert e.value.segundos > digitarq.RETRY_AFTER_TETO
    assert "o servidor pediu espera de" in str(e.value)


class RespostaJson:
    def __init__(self, status, corpo=None, headers=None):
        self.status_code = status
        self.ok = 200 <= status < 400
        self._corpo = corpo
        self.headers = headers or {}

    def json(self):
        return self._corpo


class SessaoRoteiro:
    def __init__(self, respostas):
        self.respostas = list(respostas)
        self.pedidos = 0

    def get(self, url, params=None, **kwargs):
        self.pedidos += 1
        return self.respostas.pop(0)


@pytest.mark.parametrize("cabecalho", ["nan", "inf", "-3", "abc"])
def test_p8_get_json_nao_quebra_com_retry_after_absurdo(cabecalho, monkeypatch):
    dormidas = []
    monkeypatch.setattr(digitarq.time, "sleep", dormidas.append)
    sessao = SessaoRoteiro([RespostaJson(429, headers={"Retry-After": cabecalho}),
                            RespostaJson(200, {"ok": 1})])
    assert digitarq._get_json(sessao, "u", delay=0.5) == {"ok": 1}
    # Antes: max(nan, 0.5) devolvia nan e time.sleep(nan) lancava ValueError.
    assert dormidas == [0.5]


def test_p8_get_json_para_com_espera_longa(monkeypatch):
    dormidas = []
    monkeypatch.setattr(digitarq.time, "sleep", dormidas.append)
    sessao = SessaoRoteiro([RespostaJson(503, headers={"Retry-After": "86400"}),
                            RespostaJson(200, {"ok": 1})])
    with pytest.raises(digitarq.ServidorPediuEspera):
        digitarq._get_json(sessao, "u", delay=0.5)
    assert sessao.pedidos == 1 and dormidas == []


# --------------------------------------------------------------------------- #
# Imagens fabricadas e resposta falsa de imagem
# --------------------------------------------------------------------------- #
def jpeg_bom(n=4000, semente=0):
    """JPEG sintetico: assinatura, corpo qualquer, marcador final FF D9."""
    corpo = bytes((i * 7 + semente) % 251 for i in range(n))
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + corpo + b"\xff\xd9"


def jpeg_truncado_apos_exif():
    """
    Comeca bem, traz a miniatura EXIF (que tem o seu proprio FF D9) e corta a meio
    da imagem principal. A regra antiga ("FF D9 nos ultimos 64 KB") aceitava-o.
    """
    miniatura = b"\xff\xd8\xff\xdb" + b"\x11" * 300 + b"\xff\xd9"
    exif = b"\xff\xe1\x01\x40Exif\x00\x00" + miniatura
    return b"\xff\xd8" + exif + b"\xff\xdb\x00\x43" + b"\x22" * 2000


class RespostaImagem:
    def __init__(self, status=200, corpo=b"", ctype="image/jpeg", headers=None,
                 blocos=None, erro_no_bloco=None):
        self.status_code = status
        self.ok = 200 <= status < 400
        self.headers = {"Content-Type": ctype}
        self.headers.update(headers or {})
        self._corpo = corpo
        self._blocos = blocos
        self._erro = erro_no_bloco
        self.fechada = False

    def iter_content(self, chunk_size=65536):
        blocos = self._blocos or [self._corpo[i:i + chunk_size]
                                  for i in range(0, len(self._corpo), chunk_size)]
        for n, b in enumerate(blocos):
            if self._erro is not None and n == self._erro:
                raise digitarq.requests.exceptions.ChunkedEncodingError("ligacao caiu")
            yield b

    def close(self):
        self.fechada = True


class SessaoImagens:
    """Devolve as respostas por ordem e regista cada pedido (fileId)."""

    def __init__(self, respostas):
        self.respostas = list(respostas)
        self.pedidos = []
        self.cabecalhos = []

    def get(self, url, params=None, headers=None, **kwargs):
        self.pedidos.append(params["fileId"])
        self.cabecalhos.append(headers or {})
        r = self.respostas.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r


def so_o_destino(pasta, nomes):
    """Nada de temporario esquecido: a pasta tem exatamente estes ficheiros."""
    return sorted(p.name for p in Path(pasta).iterdir()) == sorted(nomes)


# --------------------------------------------------------------------------- #
# P4: so HTTP 200 grava
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("status", [204, 206, 302])
def test_p4_status_diferente_de_200_nao_grava(status, tmp_path, monkeypatch):
    resp = RespostaImagem(status=status, corpo=jpeg_bom())
    sessao = SessaoImagens([resp])
    monkeypatch.setattr(digitarq, "_session", lambda: sessao)
    destino = tmp_path / "f.jpg"
    # `resp.ok` aceitava 200 a 399: um 206 com JPEG valido virava ficheiro.
    assert digitarq.main(["download", "117", str(destino)]) == 1
    assert sessao.pedidos == ["117"]
    assert list(tmp_path.iterdir()) == []
    assert resp.fechada


# --------------------------------------------------------------------------- #
# P5: o que nao e JPEG inteiro nao e publicado
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("caso", ["html", "corpo_html", "clen_maior", "truncado_exif",
                                  "ligacao_caiu"])
def test_p5_resposta_invalida_nao_publica(caso, tmp_path):
    bom = jpeg_bom()
    resp = {
        "html": RespostaImagem(corpo=b"<html>manutencao</html>", ctype="text/html"),
        "corpo_html": RespostaImagem(corpo=b"<html>erro</html>" * 20),
        "clen_maior": RespostaImagem(corpo=bom[:500], headers={"Content-Length": "1000"}),
        "truncado_exif": RespostaImagem(corpo=jpeg_truncado_apos_exif()),
        "ligacao_caiu": RespostaImagem(blocos=[bom[:100], bom[100:]], erro_no_bloco=1),
    }[caso]
    destino = str(tmp_path / "117.jpg")
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([resp]), "117", destino, so_jpeg=True)
    esperado = {"html": "conteudo", "corpo_html": "conteudo", "clen_maior": "truncado",
                "truncado_exif": "truncado", "ligacao_caiu": "truncado"}[caso]
    assert e.value.motivo == esperado
    assert list(tmp_path.iterdir()) == [], "nem destino nem temporario"
    assert resp.fechada


def test_p5_regra_antiga_aceitaria_o_truncado():
    """Prova que o vetor do EXIF e o caso que a regra antiga deixava passar."""
    corpo = jpeg_truncado_apos_exif()
    assert b"\xff\xd9" in corpo[-65536:]
    assert not digitarq._jpeg_completo(corpo)


@pytest.mark.parametrize("caso", ["primeiro_bloco_de_2", "zeros_no_fim", "clen_certo"])
def test_p5_jpeg_bom_e_publicado(caso, tmp_path):
    import hashlib
    bom = jpeg_bom()
    corpo = bom + b"\x00" * 7 if caso == "zeros_no_fim" else bom
    resp = {
        "primeiro_bloco_de_2": RespostaImagem(blocos=[bom[:2], bom[2:10], bom[10:]]),
        "zeros_no_fim": RespostaImagem(corpo=corpo),
        "clen_certo": RespostaImagem(corpo=bom, headers={"Content-Length": str(len(bom))}),
    }[caso]
    sessao = SessaoImagens([resp])
    destino = tmp_path / "117.jpg"
    info = digitarq._baixar_imagem(sessao, "117", str(destino), so_jpeg=True)
    assert destino.read_bytes() == corpo
    assert info["sha256"] == hashlib.sha256(corpo).hexdigest()
    assert info["bytes"] == len(corpo)
    assert so_o_destino(tmp_path, ["117.jpg"])
    assert sessao.cabecalhos[0].get("Accept") == "image/*"
    assert resp.fechada


def test_p5_lote_so_aceita_jpeg(tmp_path):
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([RespostaImagem(corpo=png, ctype="image/png")]),
                                "117", str(tmp_path / "117.jpg"), so_jpeg=True)
    assert e.value.motivo == "conteudo"
    # O download avulso continua a aceitar outros formatos de imagem.
    digitarq._baixar_imagem(SessaoImagens([RespostaImagem(corpo=png, ctype="image/png")]),
                            "117", str(tmp_path / "117.png"))
    assert (tmp_path / "117.png").read_bytes() == png


# --------------------------------------------------------------------------- #
# P14: tetos de bytes e de tempo por imagem
# --------------------------------------------------------------------------- #
def test_p14_corpo_acima_do_teto_de_bytes(tmp_path):
    resp = RespostaImagem(corpo=jpeg_bom(5000))
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([resp]), "117", str(tmp_path / "117.jpg"),
                                so_jpeg=True, teto_bytes=1000)
    assert e.value.motivo == "limite"
    assert list(tmp_path.iterdir()) == [] and resp.fechada


def test_p14_relogio_passa_do_teto_a_meio_do_corpo(tmp_path):
    bom = jpeg_bom()
    tempos = iter([0.0, 1.0, 60.0, 121.0, 122.0, 123.0])
    resp = RespostaImagem(blocos=[bom[:100], bom[100:200], bom[200:]])
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([resp]), "117", str(tmp_path / "117.jpg"),
                                so_jpeg=True, relogio=lambda: next(tempos))
    assert e.value.motivo == "limite"
    assert list(tmp_path.iterdir()) == [] and resp.fechada


def test_p14_teto_padrao_e_o_declarado():
    assert digitarq.IMAGEM_TETO_BYTES == 64 * 1024 * 1024
    assert digitarq.IMAGEM_TETO_SEGUNDOS == 120.0


# --------------------------------------------------------------------------- #
# P12: images --json com ids e conferencia
# --------------------------------------------------------------------------- #
def test_p12_fnv_vetores_de_referencia():
    # Valores publicados do FNV-1a de 32 bits para "a" e "foobar"; o terceiro e o
    # vetor que o maestro JS e o Python tambem conferem.
    assert digitarq.conferencia_ids(["a"]) == "fnv1a32:e40c292c"
    assert digitarq.conferencia_ids(["foobar"]) == "fnv1a32:bf9cf968"
    assert digitarq.conferencia_ids(["101", "102", "103"]) == "fnv1a32:1ac63334"


def _imagens_falsas(ids):
    def fake(session, url, params=None, delay=0):
        return {"fromIndex": 0, "total": len(ids),
                "results": [{"id": i, "name": "m%s.jpg" % i} for i in ids]}
    return fake


def test_p12_images_json_traz_ids_e_conferencia(monkeypatch, capsys):
    import json
    monkeypatch.setattr(digitarq, "_get_json", _imagens_falsas([101, "102", 103]))
    assert digitarq.main(["images", "guid", "--json", "--delay", "0"]) == 0
    saida = json.loads(capsys.readouterr().out)
    assert saida["ids"] == ["101", "102", "103"]
    assert saida["conferencia"] == "fnv1a32:1ac63334"


def test_p12_id_nao_numerico_omite_as_chaves_e_avisa(monkeypatch, capsys):
    import json
    monkeypatch.setattr(digitarq, "_get_json", _imagens_falsas([101, "x7", 103]))
    assert digitarq.main(["images", "guid", "--json", "--delay", "0"]) == 0
    out = capsys.readouterr()
    saida = json.loads(out.out)
    assert "ids" not in saida and "conferencia" not in saida
    assert len(saida["results"]) == 3
    assert "nao numericos" in out.err
