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
IDS_INVALIDOS = ["", "12a", "../../x", "123\n", "\u00b2", "\u0661\u0662", "1e3", " 12",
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
    # Antes: max(nan, 0.5) devolvia nan e time.sleep(nan) lancava ValueError. A espera
    # e o piso de 1 s (ESPERA_MINIMA_RETENTATIVA), que vale mesmo com --delay menor.
    assert dormidas == [digitarq.ESPERA_MINIMA_RETENTATIVA]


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
    """
    JPEG de verdade, gerado pelo Pillow: o download agora DECODIFICA antes de
    publicar, e um corpo so com os marcadores FF D8 e FF D9 e recusado. `n` da o
    tamanho aproximado da imagem; `semente` muda o conteudo (e o SHA-256).
    """
    import io

    from PIL import Image
    lado = max(8, int(n ** 0.5))
    dados = bytes((i * 7 + semente * 13) % 251 for i in range(lado * lado * 3))
    buf = io.BytesIO()
    Image.frombytes("RGB", (lado, lado), dados).save(buf, "JPEG", quality=90)
    return buf.getvalue()


def jpeg_so_marcadores():
    """Assinatura, zeros e FF D9: passava na regra dos marcadores, nao e imagem."""
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 1000 + b"\xff\xd9"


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
                                  "ligacao_caiu", "so_marcadores"])
def test_p5_resposta_invalida_nao_publica(caso, tmp_path):
    bom = jpeg_bom()
    resp = {
        "html": RespostaImagem(corpo=b"<html>manutencao</html>", ctype="text/html"),
        "corpo_html": RespostaImagem(corpo=b"<html>erro</html>" * 20),
        # JPEG inteiro e valido; so o Content-Length anunciado e maior. Assim e so a
        # conferencia do tamanho que pode recusar (antes o corpo tambem vinha sem
        # FF D9, e tirar a conferencia do tamanho passava despercebido).
        "clen_maior": RespostaImagem(corpo=bom,
                                     headers={"Content-Length": str(len(bom) + 500)}),
        "truncado_exif": RespostaImagem(corpo=jpeg_truncado_apos_exif()),
        "ligacao_caiu": RespostaImagem(blocos=[bom[:100], bom[100:]], erro_no_bloco=1),
        "so_marcadores": RespostaImagem(corpo=jpeg_so_marcadores()),
    }[caso]
    destino = str(tmp_path / "117.jpg")
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([resp]), "117", destino, so_jpeg=True)
    esperado = {"html": "conteudo", "corpo_html": "conteudo", "clen_maior": "truncado",
                "truncado_exif": "truncado", "ligacao_caiu": "truncado",
                "so_marcadores": "conteudo"}[caso]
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
    # Valores publicados do FNV-1a de 32 bits para "a" e "foobar"; os outros sao
    # os vetores que o maestro JS e o Python tambem conferem.
    assert digitarq.fnv1a32("a") == "fnv1a32:e40c292c"
    assert digitarq.fnv1a32("foobar") == "fnv1a32:bf9cf968"
    assert digitarq.fnv1a32("101,102,103") == "fnv1a32:1ac63334"
    ids = ["101", "102", "103"]
    assert digitarq.conferencia_lista("abc-123", 0, 3, ids) == "fnv1a32:8891673c"
    assert digitarq.conferencia_lista("guid", 5, 10, ["6"]) == "fnv1a32:b34cbb0e"


def test_p12_conferencia_prende_a_lista_ao_livro_a_janela_e_ao_total():
    # A mesma lista de ids com outro GUID, outro inicio ou outro total tem de dar
    # outra conferencia: so com os ids, a lista do livro B passava pelo livro A.
    ids = ["101", "102", "103"]
    base = digitarq.conferencia_lista("abc-123", 0, 3, ids)
    assert digitarq.conferencia_lista("abc-124", 0, 3, ids) != base
    assert digitarq.conferencia_lista("abc-123", 1, 3, ids) != base
    assert digitarq.conferencia_lista("abc-123", 0, 30, ids) != base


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
    assert saida["guid"] == "guid"
    assert saida["ids"] == ["101", "102", "103"]
    assert saida["conferencia"] == digitarq.conferencia_lista("guid", 0, 3, saida["ids"])
    assert saida["conferencia"] == "fnv1a32:5afe5e7e"


def test_p12_id_nao_numerico_omite_as_chaves_e_avisa(monkeypatch, capsys):
    import json
    monkeypatch.setattr(digitarq, "_get_json", _imagens_falsas([101, "x7", 103]))
    assert digitarq.main(["images", "guid", "--json", "--delay", "0"]) == 0
    out = capsys.readouterr()
    saida = json.loads(out.out)
    assert "ids" not in saida and "conferencia" not in saida
    assert len(saida["results"]) == 3
    assert "nao numericos" in out.err


# --------------------------------------------------------------------------- #
# download-lote: ferramentas dos testes
# --------------------------------------------------------------------------- #
class SessaoLote:
    """Sessao falsa do lote: `roteiro(file_id, n)` da a resposta do n-esimo pedido."""

    def __init__(self, roteiro):
        self.roteiro = roteiro
        self.pedidos = []

    def get(self, url, params=None, headers=None, **kwargs):
        self.pedidos.append(params["fileId"])
        r = self.roteiro(params["fileId"], len(self.pedidos))
        if isinstance(r, BaseException):
            raise r
        return r


def sempre_bom(file_id, n):
    return RespostaImagem(corpo=jpeg_bom(semente=int(file_id) % 200))


def rodar_lote(pasta, ids, roteiro=sempre_bom, orcamento=120, agora=None, thumb=False):
    sessao = SessaoLote(roteiro)
    sorteios, dormidas = [], []
    valores = iter([1.5, 2.5, 3.5, 4.5, 5.5] * 40)

    def sortear(a, b):
        sorteios.append((a, b))
        return next(valores)
    res = digitarq.baixar_lote(sessao, ids, str(pasta), orcamento=orcamento, thumb=thumb,
                               dormir=dormidas.append, sortear=sortear,
                               agora=agora or (lambda: AGORA))
    return res, sessao, sorteios, dormidas


def estados(res):
    return [i["estado"] for i in res["itens"]]


def sem_temporarios(pasta):
    return [p.name for p in Path(pasta).iterdir()
            if p.name.endswith(".part") or p.name.endswith(".tmp")] == []


# --------------------------------------------------------------------------- #
# P1 e P3 no download-lote
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("file_id", IDS_INVALIDOS)
def test_p1_download_lote_recusa_file_id_invalido(file_id, sem_rede, tmp_path, monkeypatch,
                                                  capsys):
    import json
    monkeypatch.chdir(tmp_path)
    antes = arvore(tmp_path)
    codigo = digitarq.main(["download-lote", "--pasta", str(tmp_path / "lote"), "--", "101",
                            file_id])
    assert codigo == 1
    # Nenhum pedido (a sessao falsa rebentaria) e a pasta do lote nem e criada.
    assert all(s.pedidos == [] for s in sem_rede)
    assert arvore(tmp_path) == antes
    assert json.loads(capsys.readouterr().out)["pedidos"] == 0


@pytest.mark.parametrize("valor", ["0", "-1", "abc", "1.5", "nan"])
def test_p3_orcamento_invalido_e_erro_de_argparse(valor, sem_rede, tmp_path):
    with pytest.raises(SystemExit) as e:
        digitarq.main(["download-lote", "--pasta", str(tmp_path), "--orcamento", valor, "1"])
    assert e.value.code == 2
    assert all(s.pedidos == [] for s in sem_rede)


# --------------------------------------------------------------------------- #
# P6: pausa sorteada antes de cada pedido; cache nao pede nem pausa
# --------------------------------------------------------------------------- #
def test_p6_pausa_sorteada_antes_de_cada_pedido(tmp_path):
    ids = ["101", "102", "103", "104", "105"]
    res, sessao, sorteios, dormidas = rodar_lote(tmp_path, ids)
    assert res["codigo"] == 0 and estados(res) == ["ok"] * 5
    assert sessao.pedidos == ids and res["pedidos"] == 5
    assert sorteios == [(1.0, 6.0)] * 5
    # dormir recebe exatamente os valores sorteados, um por pedido, e nada mais.
    assert dormidas == [1.5, 2.5, 3.5, 4.5, 5.5]
    for i in ids:
        assert (tmp_path / ("%s.jpg" % i)).read_bytes() == jpeg_bom(semente=int(i) % 200)
    assert sem_temporarios(tmp_path)

    res, sessao, sorteios, dormidas = rodar_lote(tmp_path, ids)
    assert estados(res) == ["cache"] * 5 and res["codigo"] == 0
    assert sessao.pedidos == [] and sorteios == [] and dormidas == []


# --------------------------------------------------------------------------- #
# P7: o orcamento conta retentativas
# --------------------------------------------------------------------------- #
def test_p7_orcamento_conta_retentativas(tmp_path):
    def roteiro(file_id, n):
        return RespostaImagem(status=503) if n <= 2 else sempre_bom(file_id, n)
    res, sessao, sorteios, dormidas = rodar_lote(
        tmp_path, ["101", "102", "103", "104", "105"], roteiro, orcamento=4)
    assert len(sessao.pedidos) == 4 and res["pedidos"] == 4
    assert sessao.pedidos == ["101", "101", "101", "102"]
    assert estados(res) == ["ok", "ok", "pendente", "pendente", "pendente"]
    assert res["parada"] == "orcamento" and res["codigo"] == digitarq.SAIDA_ORCAMENTO
    # 503 sem Retry-After: retentativa com 2 s e 4 s a mais, alem da pausa sorteada.
    assert dormidas == [1.5, 2.0, 2.5, 4.0, 3.5, 4.5]
    assert res["sinalServidor"] is None


# --------------------------------------------------------------------------- #
# P8: Retry-After dentro do lote
# --------------------------------------------------------------------------- #
def _429_depois_bom(cabecalho):
    def roteiro(file_id, n):
        if n == 1:
            hdr = {} if cabecalho is None else {"Retry-After": cabecalho}
            return RespostaImagem(status=429, headers=hdr)
        return sempre_bom(file_id, n)
    return roteiro


@pytest.mark.parametrize("cabecalho, espera", [
    ("5", 5.0),
    ("Wed, 21 Oct 2026 07:28:30 GMT", 30.0),
    ("Wed, 21 Oct 2026 07:28:30", 30.0),   # sem fuso: UTC, sem TypeError
    ("nan", 30.0), ("inf", 30.0), ("-3", 30.0), ("abc", 30.0), ("", 30.0), (None, 30.0),
    ("Wed, 21 Oct 2026 07:00:00 GMT", 30.0),  # no passado
])
def test_p8_429_espera_e_tenta_de_novo(cabecalho, espera, tmp_path):
    res, sessao, sorteios, dormidas = rodar_lote(tmp_path, ["101", "102"],
                                                 _429_depois_bom(cabecalho))
    assert estados(res) == ["ok", "ok"] and res["codigo"] == 0
    assert sessao.pedidos == ["101", "101", "102"]
    assert res["sinalServidor"] == "429"
    assert dormidas[1] == pytest.approx(espera)
    assert all(math.isfinite(d) and 0 <= d <= digitarq.RETRY_AFTER_TETO for d in dormidas)
    # Depois do 429 a pausa passa a 2 a 12 s, e nao dobra outra vez.
    assert sorteios == [(1.0, 6.0), (2.0, 12.0), (2.0, 12.0)]


@pytest.mark.parametrize("cabecalho", ["86400", "Fri, 01 Jan 2099 00:00:00 GMT"])
def test_p8_espera_longa_para_o_lote(cabecalho, tmp_path):
    import json
    res, sessao, _, dormidas = rodar_lote(tmp_path, ["101", "102", "103"],
                                          _429_depois_bom(cabecalho))
    assert res["codigo"] == digitarq.SAIDA_SERVIDOR and res["parada"] == "servidor"
    assert sessao.pedidos == ["101"], "zero pedidos depois do pedido de espera longa"
    assert estados(res) == ["pendente"] * 3
    assert "o servidor pediu espera de" in res["itens"][0]["erro"]
    assert all(d <= digitarq.RETRY_AFTER_TETO for d in dormidas)
    registo = json.loads((tmp_path / digitarq.REGISTO).read_text(encoding="utf-8"))
    assert registo["eventos"][-1]["status"] == 429
    assert registo["eventos"][-1]["retryAfter"] == cabecalho


# --------------------------------------------------------------------------- #
# P9: servidor em pane, 403, 404 isolado
# --------------------------------------------------------------------------- #
def test_p9_servidor_sempre_503_recebe_3_pedidos(tmp_path):
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102", "103"],
                                   lambda f, n: RespostaImagem(status=503))
    assert len(sessao.pedidos) == 3
    assert res["codigo"] == digitarq.SAIDA_SERVIDOR and res["parada"] == "servidor"
    assert estados(res) == ["falhou", "pendente", "pendente"]


def test_p9_403_para_no_primeiro_pedido(tmp_path):
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102"],
                                   lambda f, n: RespostaImagem(status=403))
    assert sessao.pedidos == ["101"]
    assert res["codigo"] == digitarq.SAIDA_SERVIDOR and res["sinalServidor"] == "403"


def test_p9_404_no_meio_nao_para_o_lote(tmp_path):
    def roteiro(file_id, n):
        return RespostaImagem(status=404) if file_id == "102" else sempre_bom(file_id, n)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102", "103"], roteiro)
    assert sessao.pedidos == ["101", "102", "103"], "404 nao tem nova tentativa"
    assert estados(res) == ["ok", "falhou", "ok"]
    assert res["codigo"] == digitarq.SAIDA_COM_FALHAS and res["parada"] is None


def test_p9_200_que_nao_e_jpeg_falha_sem_nova_tentativa(tmp_path):
    def roteiro(file_id, n):
        if file_id == "102":
            return RespostaImagem(corpo=b"\x89PNG\r\n\x1a\n" + b"\x00" * 50, ctype="image/png")
        return sempre_bom(file_id, n)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102", "103"], roteiro)
    assert sessao.pedidos == ["101", "102", "103"]
    assert estados(res) == ["ok", "falhou", "ok"] and res["codigo"] == 10


def test_p9_ligacao_que_cai_tenta_ate_3_vezes(tmp_path):
    def roteiro(file_id, n):
        if file_id == "101" and n <= 2:
            return digitarq.requests.exceptions.ConnectionError("caiu")
        return sempre_bom(file_id, n)
    res, sessao, _, dormidas = rodar_lote(tmp_path, ["101", "102"], roteiro)
    assert sessao.pedidos == ["101", "101", "101", "102"]
    assert estados(res) == ["ok", "ok"] and res["codigo"] == 0
    assert 2.0 in dormidas and 4.0 in dormidas


# --------------------------------------------------------------------------- #
# P10: cache so pelo registo; nada alheio e adotado
# --------------------------------------------------------------------------- #
def test_p10_arquivo_registado_alterado_nao_e_cache(tmp_path):
    rodar_lote(tmp_path, ["101", "102"])
    alvo = tmp_path / "101.jpg"
    truncado = alvo.read_bytes()[:-50]
    alvo.write_bytes(truncado)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102"])
    assert sessao.pedidos == []
    assert estados(res) == ["falhou", "cache"] and res["codigo"] == 10
    assert "sem registo ou alterado" in res["itens"][0]["erro"]
    assert alvo.read_bytes() == truncado, "o ficheiro fica intacto"


def test_p10_miniatura_sem_registo_nao_e_adotada(tmp_path):
    import json
    miniatura = jpeg_bom(300)  # JPEG valido, mas nao foi este programa que o baixou
    (tmp_path / "117.jpg").write_bytes(miniatura)
    res, sessao, _, _ = rodar_lote(tmp_path, ["117"])
    assert sessao.pedidos == [] and estados(res) == ["falhou"]
    assert (tmp_path / "117.jpg").read_bytes() == miniatura
    registo = json.loads((tmp_path / digitarq.REGISTO).read_text(encoding="utf-8"))
    assert "117" not in registo["itens"]


def test_p10_registo_de_outro_tipo_e_erro_sem_pedidos(tmp_path):
    rodar_lote(tmp_path, ["101"], thumb=True)
    res, sessao, _, _ = rodar_lote(tmp_path, ["102"])
    assert res["codigo"] == 1 and sessao.pedidos == []
    assert "miniatura" in res["erro"]


def test_p10_registo_ilegivel_e_erro_sem_pedidos(tmp_path):
    (tmp_path / digitarq.REGISTO).write_text("{nao e json", encoding="utf-8")
    res, sessao, _, _ = rodar_lote(tmp_path, ["101"])
    assert res["codigo"] == 1 and sessao.pedidos == [] and "ilegivel" in res["erro"]


def test_p10_registado_mas_apagado_e_baixado_de_novo(tmp_path):
    rodar_lote(tmp_path, ["101"])
    (tmp_path / "101.jpg").unlink()
    res, sessao, _, _ = rodar_lote(tmp_path, ["101"])
    assert sessao.pedidos == ["101"] and estados(res) == ["ok"]


# --------------------------------------------------------------------------- #
# P11: gravacao do registo e interrupcao
# --------------------------------------------------------------------------- #
def test_p11_registo_preso_duas_vezes_grava_na_terceira(tmp_path, monkeypatch):
    original = os.replace
    falhas = {"n": 0}

    def replace(src, dst):
        if str(dst).endswith(digitarq.REGISTO) and falhas["n"] < 2:
            falhas["n"] += 1
            raise PermissionError("preso")
        return original(src, dst)
    monkeypatch.setattr(digitarq.os, "replace", replace)
    res, _, _, dormidas = rodar_lote(tmp_path, ["101"])
    assert res["codigo"] == 0 and estados(res) == ["ok"]
    assert dormidas[1:3] == [0.05, 0.15]
    assert sem_temporarios(tmp_path)


def test_p11_registo_sempre_preso_preserva_o_anterior(tmp_path, monkeypatch):
    import json
    rodar_lote(tmp_path, ["101"])
    anterior = (tmp_path / digitarq.REGISTO).read_text(encoding="utf-8")
    original = os.replace

    def replace(src, dst):
        if str(dst).endswith(digitarq.REGISTO):
            raise PermissionError("preso")
        return original(src, dst)
    monkeypatch.setattr(digitarq.os, "replace", replace)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102"])
    assert res["codigo"] == 1 and "registo" in res["erro"]
    assert sessao.pedidos == ["102"]
    assert not (tmp_path / "102.jpg").exists(), "sem registo nao se publica"
    assert (tmp_path / digitarq.REGISTO).read_text(encoding="utf-8") == anterior
    json.loads(anterior)
    assert sem_temporarios(tmp_path)


def test_p11_interrupcao_entre_registar_e_publicar(tmp_path, monkeypatch):
    original = digitarq._gravar_registo
    vezes = {"n": 0}

    def gravar(pasta, registo, dormir):
        original(pasta, registo, dormir)
        vezes["n"] += 1
        if vezes["n"] == 1:
            raise KeyboardInterrupt
    monkeypatch.setattr(digitarq, "_gravar_registo", gravar)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102"])
    assert res["codigo"] == 130 and res["parada"] == "interrompido"
    assert sessao.pedidos == ["101"]
    assert not (tmp_path / "101.jpg").exists() and sem_temporarios(tmp_path)

    monkeypatch.setattr(digitarq, "_gravar_registo", original)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101"])
    assert sessao.pedidos == ["101"] and estados(res) == ["ok"]


# --------------------------------------------------------------------------- #
# P13: a linha de comandos imprime um unico JSON e devolve o codigo
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("cenario, codigo", [("ok", 0), ("falhas", 10), ("orcamento", 11),
                                             ("servidor", 12)])
def test_p13_um_json_e_o_codigo(cenario, codigo, tmp_path, monkeypatch, capsys):
    import json

    def roteiro(file_id, n):
        if cenario == "falhas" and file_id == "102":
            return RespostaImagem(status=404)
        if cenario == "servidor":
            return RespostaImagem(status=403)
        return sempre_bom(file_id, n)
    sessao = SessaoLote(roteiro)
    monkeypatch.setattr(digitarq, "_session", lambda: sessao)
    monkeypatch.setattr(digitarq.time, "sleep", lambda s: None)
    argv = ["download-lote", "--pasta", str(tmp_path), "101", "102", "103"]
    if cenario == "orcamento":
        argv[3:3] = ["--orcamento", "2"]
    assert digitarq.main(argv) == codigo
    out = capsys.readouterr()
    saida = json.loads(out.out)  # rebenta se houver mais que um JSON ou texto solto
    assert saida["codigo"] == codigo and len(saida["itens"]) == 3
    assert out.err.startswith("download-lote:")


def test_p13_51_ids_e_erro(tmp_path, monkeypatch, capsys, sem_rede):
    import json
    ids = [str(100 + i) for i in range(51)]
    assert digitarq.main(["download-lote", "--pasta", str(tmp_path / "x")] + ids) == 1
    saida = json.loads(capsys.readouterr().out)
    assert saida["pedidos"] == 0 and "ate 50" in saida["erro"]
    assert all(s.pedidos == [] for s in sem_rede)


# --------------------------------------------------------------------------- #
# P15: redirecionamento nao e seguido (servidor HTTP local, 127.0.0.1)
# --------------------------------------------------------------------------- #
# Os outros testes entregam o 302 pronto ao programa; aqui quem decide se segue o
# redirecionamento e o `requests` de verdade, contra um servidor local. Um 3xx
# seguido sozinho seria um segundo pedido sem pausa e fora do orcamento.
@pytest.fixture
def servidor_local():
    import http.server
    import threading

    visitas = []

    class Tratador(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - nome imposto pelo http.server
            visitas.append((self.path, self.headers.get("User-Agent")))
            if self.path.startswith("/destino"):
                corpo = jpeg_bom()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)
                return
            self.send_response(302)
            self.send_header("Location", "/destino")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Tratador)
    fio = threading.Thread(target=srv.serve_forever, daemon=True)
    fio.start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1], visitas
    finally:
        srv.shutdown()
        srv.server_close()


def test_p15_imagem_com_302_faz_um_pedido_so(servidor_local, tmp_path, monkeypatch):
    url, visitas = servidor_local
    monkeypatch.setattr(digitarq, "DISSEMINATION_URL", url + "/imagem")
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(digitarq._session(), "117", str(tmp_path / "117.jpg"),
                                so_jpeg=True)
    assert e.value.motivo == "status" and e.value.status == 302
    assert [v[0].split("?")[0] for v in visitas] == ["/imagem"], "o /destino nao e pedido"
    assert list(tmp_path.iterdir()) == []


def test_p15_metadados_com_302_param_sem_segundo_pedido(servidor_local):
    url, visitas = servidor_local
    with pytest.raises(digitarq.DigitarqError) as e:
        digitarq._get_json(digitarq._session(), url + "/api/docs", delay=0)
    assert "redirecionamento" in str(e.value)
    assert len(visitas) == 1


def test_p15_user_agent_honesto_sai_no_pedido_de_verdade(servidor_local, tmp_path,
                                                        monkeypatch):
    # Conferir a constante nao prova o que vai no fio; aqui e o cabecalho recebido.
    url, visitas = servidor_local
    monkeypatch.setattr(digitarq, "DISSEMINATION_URL", url + "/destino")
    digitarq._baixar_imagem(digitarq._session(), "117", str(tmp_path / "117.jpg"),
                            so_jpeg=True)
    assert visitas[0][1] == digitarq.USER_AGENT
    assert "Mozilla" not in visitas[0][1]


# --------------------------------------------------------------------------- #
# P16: destino que aparece durante o download nao e sobrescrito
# --------------------------------------------------------------------------- #
def test_p16_destino_criado_durante_o_download_fica_intacto(tmp_path):
    destino = tmp_path / "117.jpg"
    alheio = b"outro processo gravou isto"

    def outro_processo(info):
        destino.write_bytes(alheio)  # entre a conferencia e a publicacao
    resp = RespostaImagem(corpo=jpeg_bom())
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([resp]), "117", str(destino), so_jpeg=True,
                                antes_de_publicar=outro_processo)
    assert e.value.motivo == "existe"
    assert destino.read_bytes() == alheio
    assert so_o_destino(tmp_path, ["117.jpg"]), "o temporario foi apagado"


def test_p16_sem_hard_link_reconfere_antes_de_trocar(tmp_path, monkeypatch):
    # Caminho de fora do Windows (link e reserva exclusiva), forcado em qualquer sistema.
    def sem_link(origem, destino):
        raise PermissionError("sistema de ficheiros sem hard link")
    monkeypatch.setattr(digitarq, "_PUBLICAR_COM_RENAME", False)
    monkeypatch.setattr(digitarq.os, "link", sem_link)
    destino = tmp_path / "117.jpg"
    # Sem destino: publica pelo replace.
    corpo = jpeg_bom()
    digitarq._baixar_imagem(SessaoImagens([RespostaImagem(corpo=corpo)]), "117",
                            str(destino), so_jpeg=True)
    assert destino.read_bytes() == corpo and so_o_destino(tmp_path, ["117.jpg"])
    # Com destino que apareceu: recusa, sem tocar nele.
    outro = tmp_path / "118.jpg"

    def outro_processo(info):
        outro.write_bytes(b"alheio")
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([RespostaImagem(corpo=jpeg_bom())]), "118",
                                str(outro), so_jpeg=True, antes_de_publicar=outro_processo)
    assert e.value.motivo == "existe" and outro.read_bytes() == b"alheio"


def test_p16_force_do_download_avulso_continua_sobrescrevendo(tmp_path, monkeypatch):
    destino = tmp_path / "117.jpg"
    destino.write_bytes(b"velho")
    corpo = jpeg_bom()
    sessao = SessaoImagens([RespostaImagem(corpo=corpo)])
    monkeypatch.setattr(digitarq, "_session", lambda: sessao)
    assert digitarq.main(["download", "117", str(destino), "--force"]) == 0
    assert destino.read_bytes() == corpo


# --------------------------------------------------------------------------- #
# P17: erro de disco vira resultado, nunca traceback sem JSON
# --------------------------------------------------------------------------- #
def test_p17_pasta_que_e_ficheiro_da_erro_estruturado(tmp_path):
    arquivo = tmp_path / "nao_e_pasta"
    arquivo.write_bytes(b"x")
    res, sessao, _, _ = rodar_lote(arquivo, ["101", "102"])
    assert res["codigo"] == digitarq.SAIDA_ERRO and res["parada"] == "erro"
    assert "erro de disco" in res["erro"] and sessao.pedidos == []
    # O lote inteiro volta pendente, sem tentativa: o maestro sabe que nada foi baixado.
    assert [(i["estado"], i["tentativas"]) for i in res["itens"]] == [("pendente", 0)] * 2


def test_p17_falha_ao_gravar_o_registo_no_fim_da_erro_estruturado(tmp_path, monkeypatch):
    original = digitarq._gravar_registo
    chamadas = []

    def disco_cheio(pasta, registo, dormir):
        chamadas.append(1)
        if len(chamadas) > 1:  # o primeiro registo (do item) grava; o final nao
            raise OSError(28, "No space left on device")
        return original(pasta, registo, dormir)
    monkeypatch.setattr(digitarq, "_gravar_registo", disco_cheio)
    res, _, _, _ = rodar_lote(tmp_path, ["101"])
    assert res["codigo"] == digitarq.SAIDA_ERRO and res["parada"] == "erro"
    assert estados(res) == ["ok"], "o item ja publicado continua declarado"


def test_p17_resultado_diz_como_o_jpeg_foi_conferido(tmp_path):
    res, _, _, _ = rodar_lote(tmp_path, ["101"])
    assert res["validacaoJpeg"] == "decodificacao"


# --------------------------------------------------------------------------- #
# P6 numa cronologia unica: a pausa vem ANTES de cada pedido
# --------------------------------------------------------------------------- #
def test_p6_cronologia_pausa_antes_de_cada_pedido(tmp_path):
    # Listas separadas de pausas e pedidos nao provam a ordem: quem dormisse
    # DEPOIS de cada pedido passava. Aqui pausa e pedido entram na mesma fita.
    fita = []

    class Sessao(SessaoLote):
        def get(self, url, params=None, headers=None, **kwargs):
            fita.append(("pedido", params["fileId"]))
            return super().get(url, params=params, headers=headers, **kwargs)
    sessao = Sessao(sempre_bom)
    res = digitarq.baixar_lote(sessao, ["101", "102", "103"], str(tmp_path),
                               dormir=lambda s: fita.append(("pausa", s)),
                               sortear=lambda a, b: 2.0, agora=lambda: AGORA)
    assert res["codigo"] == 0
    assert fita == [("pausa", 2.0), ("pedido", "101"), ("pausa", 2.0), ("pedido", "102"),
                    ("pausa", 2.0), ("pedido", "103")]


# --------------------------------------------------------------------------- #
# P18: reparos da segunda revisao (disco, corrida no lote, cache, Pillow)
# --------------------------------------------------------------------------- #
def test_p18_disco_cheio_ao_gravar_a_imagem_para_sem_novos_pedidos(tmp_path, monkeypatch):
    # Antes: FalhaImagem "disco" contava como falha comum, o lote seguia para a imagem
    # seguinte e, com 3 seguidas, culpava o servidor ("falhas_seguidas").
    def sem_espaco(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(digitarq.tempfile, "mkstemp", sem_espaco)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102", "103"])
    assert sessao.pedidos == ["101"], "um pedido so"
    assert res["parada"] == "erro" and res["codigo"] == digitarq.SAIDA_ERRO
    assert res["sinalServidor"] is None
    assert estados(res) == ["falhou", "pendente", "pendente"]


def test_p18_destino_que_aparece_no_lote_sai_do_registo(tmp_path):
    import json
    alheio = b"copia de outro processo"

    def roteiro(file_id, n):
        if file_id == "102":
            (tmp_path / "102.jpg").write_bytes(alheio)  # depois da conferencia do cache
        return sempre_bom(file_id, n)
    res, _, _, _ = rodar_lote(tmp_path, ["101", "102"], roteiro=roteiro)
    assert estados(res) == ["ok", "falhou"]
    assert (tmp_path / "102.jpg").read_bytes() == alheio
    registo = json.loads((tmp_path / digitarq.REGISTO).read_text(encoding="utf-8"))
    assert "102" not in registo["itens"], "o registo da nossa copia nao vale para a dele"
    # Na rodada seguinte, o ficheiro alheio nao vira cache.
    res, sessao, _, _ = rodar_lote(tmp_path, ["102"])
    assert sessao.pedidos == [] and estados(res) == ["falhou"]


def _registo_sem_validacao(pasta, file_id, corpo):
    """Registo como o da versao antiga (sem o campo validacao) para um ficheiro."""
    import hashlib
    import json
    (pasta / ("%s.jpg" % file_id)).write_bytes(corpo)
    registo = {"versao": digitarq.REGISTO_VERSAO, "tipo": "alta", "eventos": [],
               "itens": {file_id: {"arquivo": "%s.jpg" % file_id, "bytes": len(corpo),
                                   "sha256": hashlib.sha256(corpo).hexdigest()}}}
    (pasta / digitarq.REGISTO).write_text(json.dumps(registo), encoding="utf-8")


def test_p18_cache_antigo_que_nao_decodifica_falha_sem_pedido(tmp_path):
    corpo = jpeg_so_marcadores()
    _registo_sem_validacao(tmp_path, "101", corpo)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101"])
    assert sessao.pedidos == [] and estados(res) == ["falhou"]
    assert "nao decodificou" in res["itens"][0]["erro"]
    assert (tmp_path / "101.jpg").read_bytes() == corpo, "nada sobrescrito"


def test_p18_cache_antigo_bom_e_reconferido_e_marcado(tmp_path):
    import json
    _registo_sem_validacao(tmp_path, "101", jpeg_bom())
    res, sessao, _, _ = rodar_lote(tmp_path, ["101"])
    assert sessao.pedidos == [] and estados(res) == ["cache"]
    registo = json.loads((tmp_path / digitarq.REGISTO).read_text(encoding="utf-8"))
    assert registo["itens"]["101"]["validacao"] == "decodificacao"


def test_p18_cache_alterado_com_o_mesmo_tamanho_nao_e_cache(tmp_path):
    # P10 mudava o tamanho; aqui so o SHA-256 pode apanhar a alteracao.
    rodar_lote(tmp_path, ["101"])
    alvo = tmp_path / "101.jpg"
    corpo = bytearray(alvo.read_bytes())
    corpo[len(corpo) // 2] ^= 0xFF
    alvo.write_bytes(bytes(corpo))
    res, sessao, _, _ = rodar_lote(tmp_path, ["101"])
    assert sessao.pedidos == [] and estados(res) == ["falhou"]


def test_p18_sem_pillow_o_force_nao_substitui_um_ficheiro_existente(tmp_path, monkeypatch):
    monkeypatch.setattr(digitarq, "_decodificador", lambda: None)
    destino = tmp_path / "117.jpg"
    bom = jpeg_bom()
    destino.write_bytes(bom)
    sessao = SessaoImagens([RespostaImagem(corpo=jpeg_so_marcadores())])
    monkeypatch.setattr(digitarq, "_session", lambda: sessao)
    assert digitarq.main(["download", "117", str(destino), "--force"]) == 1
    assert destino.read_bytes() == bom, "o original bom fica"


def test_p18_sem_pillow_o_avulso_avisa_que_so_viu_os_marcadores(tmp_path, monkeypatch,
                                                                capsys):
    monkeypatch.setattr(digitarq, "_decodificador", lambda: None)
    sessao = SessaoImagens([RespostaImagem(corpo=jpeg_bom())])
    monkeypatch.setattr(digitarq, "_session", lambda: sessao)
    assert digitarq.main(["download", "117", str(tmp_path / "117.jpg")]) == 0
    assert "so pelos marcadores" in capsys.readouterr().err


def test_p18_a_conferencia_decodifica_os_pixels(tmp_path):
    # O cabecalho abre; so a decodificacao (load) descobre que os dados acabam antes.
    # Sem o load() este caso passaria como "decodificado".
    corpo = jpeg_bom(14400)
    caminho = tmp_path / "x.jpg"
    caminho.write_bytes(corpo[:len(corpo) // 2])
    from PIL import Image
    with Image.open(caminho) as im:
        assert im.format == "JPEG"
    assert digitarq._conferir_imagem(str(caminho))[0] == "invalido"


def test_p18_imagem_grande_demais_e_limite_e_nao_conteudo(tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([RespostaImagem(corpo=jpeg_bom())]), "117",
                                str(tmp_path / "117.jpg"), so_jpeg=True)
    assert e.value.motivo == "limite"


def test_p18_load_truncated_de_quem_importa_nao_afrouxa_a_conferencia(tmp_path):
    from PIL import ImageFile
    corpo = jpeg_bom(14400)
    caminho = tmp_path / "x.jpg"
    caminho.write_bytes(corpo[:len(corpo) // 2])
    anterior = ImageFile.LOAD_TRUNCATED_IMAGES
    ImageFile.LOAD_TRUNCATED_IMAGES = True
    try:
        assert digitarq._conferir_imagem(str(caminho))[0] == "invalido"
        assert ImageFile.LOAD_TRUNCATED_IMAGES is True, "repoe o valor de quem importou"
    finally:
        ImageFile.LOAD_TRUNCATED_IMAGES = anterior


def test_p18_sem_hard_link_a_reserva_exclusiva_apanha_quem_chega_antes(tmp_path,
                                                                     monkeypatch):
    # O outro processo cria o destino imediatamente antes da reserva. Com "conferir se
    # existe e depois os.replace" (o caminho antigo sem link), um ficheiro criado depois
    # da conferencia era destruido; a reserva com O_EXCL falha em vez de substituir.
    destino = tmp_path / "117.jpg"
    real_open = os.open

    def sem_link(origem, alvo):
        raise PermissionError("sem hard link")

    def open_com_corrida(caminho, flags, *a, **k):
        if os.fspath(caminho) == str(destino) and not destino.exists():
            destino.write_bytes(b"alheio")
        return real_open(caminho, flags, *a, **k)
    monkeypatch.setattr(digitarq, "_PUBLICAR_COM_RENAME", False)
    monkeypatch.setattr(digitarq.os, "link", sem_link)
    monkeypatch.setattr(digitarq.os, "open", open_com_corrida)
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([RespostaImagem(corpo=jpeg_bom())]), "117",
                                str(destino), so_jpeg=True)
    assert e.value.motivo == "existe" and destino.read_bytes() == b"alheio"


def test_p18_com_hard_link_o_destino_existente_nao_e_substituido(tmp_path, monkeypatch):
    monkeypatch.setattr(digitarq, "_PUBLICAR_COM_RENAME", False)
    destino = tmp_path / "117.jpg"
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([RespostaImagem(corpo=jpeg_bom())]), "117",
                                str(destino), so_jpeg=True,
                                antes_de_publicar=lambda info: destino.write_bytes(b"alheio"))
    assert e.value.motivo == "existe" and destino.read_bytes() == b"alheio"
    assert so_o_destino(tmp_path, ["117.jpg"])


@pytest.mark.skipif(os.name != "nt", reason="o os.rename so recusa destino existente no Windows")
def test_p18_no_windows_o_rename_nao_substitui(tmp_path, monkeypatch):
    monkeypatch.setattr(digitarq, "_PUBLICAR_COM_RENAME", True)
    destino = tmp_path / "117.jpg"
    with pytest.raises(digitarq.FalhaImagem) as e:
        digitarq._baixar_imagem(SessaoImagens([RespostaImagem(corpo=jpeg_bom())]), "117",
                                str(destino), so_jpeg=True,
                                antes_de_publicar=lambda info: destino.write_bytes(b"alheio"))
    assert e.value.motivo == "existe" and destino.read_bytes() == b"alheio"
    assert so_o_destino(tmp_path, ["117.jpg"])


def test_p18_force_com_png_de_lixo_nao_substitui(tmp_path, monkeypatch):
    # Fora do ramo JPEG, a assinatura sozinha deixava lixo substituir um ficheiro bom.
    destino = tmp_path / "f.png"
    destino.write_bytes(b"original bom")
    lixo = b"\x89PNG\r\n\x1a\n" + b"\x00" * 500
    sessao = SessaoImagens([RespostaImagem(corpo=lixo, ctype="image/png")])
    monkeypatch.setattr(digitarq, "_session", lambda: sessao)
    assert digitarq.main(["download", "117", str(destino), "--force"]) == 1
    assert destino.read_bytes() == b"original bom"


def test_p18_falha_na_publicacao_desfaz_o_registo(tmp_path, monkeypatch):
    import json

    def disco_na_publicacao(temporario, destino, sobrescrever):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(digitarq, "_publicar", disco_na_publicacao)
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102"])
    assert res["parada"] == "erro" and sessao.pedidos == ["101"]
    registo = json.loads((tmp_path / digitarq.REGISTO).read_text(encoding="utf-8"))
    assert "101" not in registo["itens"], "nada certifica uma publicacao que nao houve"


def test_p18_memoria_insuficiente_e_erro_local_e_para(tmp_path, monkeypatch):
    # Falta de memoria ao decodificar e problema desta maquina: para o lote (erro), sem
    # contar como falha do servidor.
    monkeypatch.setattr(digitarq, "_conferir_imagem",
                        lambda caminho, formatos=("JPEG", "MPO"): ("local", "sem memoria"))
    res, sessao, _, _ = rodar_lote(tmp_path, ["101", "102", "103"])
    assert sessao.pedidos == ["101"] and res["parada"] == "erro"
    assert res["sinalServidor"] is None



# --------------------------------------------------------------------------- #
# P19 (issue #2): espera minima entre tentativas e ligacao que cai a meio
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("delay, esperas", [(0.0, [1.0, 2.0]), (0.5, [1.0, 2.0]),
                                            (5.0, [5.0, 10.0])])
def test_p19_delay_zero_nao_zera_a_espera_entre_tentativas(delay, esperas, monkeypatch):
    # Antes: com --delay 0, a espera comecava em 0 e dobrava para 0, e as tres
    # tentativas em 429 saiam em sequencia, justamente quando o servidor pedia calma.
    dormidas = []
    monkeypatch.setattr(digitarq.time, "sleep", dormidas.append)
    sessao = SessaoRoteiro([RespostaJson(429)] * digitarq.MAX_RETRIES)
    with pytest.raises(digitarq.DigitarqError):
        digitarq._get_json(sessao, "u", delay=delay)
    assert sessao.pedidos == digitarq.MAX_RETRIES
    # Piso de 1 s quando o --delay e menor; com --delay maior, vale o --delay (um piso
    # fixo de 1 s no lugar de max(delay, 1.0) falharia o caso de 5 s).
    assert dormidas == esperas


def test_p19_erro_de_rede_tambem_espera_o_piso(monkeypatch):
    dormidas = []
    monkeypatch.setattr(digitarq.time, "sleep", dormidas.append)
    erro = digitarq.requests.exceptions.ConnectionError("caiu")
    sessao = SessaoRoteiro([erro, erro, RespostaJson(200, {"ok": 1})])

    def get(url, params=None, **kwargs):
        sessao.pedidos += 1
        r = sessao.respostas.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r
    sessao.get = get
    assert digitarq._get_json(sessao, "u", delay=0.0) == {"ok": 1}
    assert dormidas == [1.0, 2.0]


@pytest.fixture(params=["pequeno", "grande"])
def servidor_que_corta(request):
    """Servidor HTTP local (127.0.0.1) que anuncia o corpo inteiro e fecha a ligacao
    a meio, como o teste do Marcos na issue #2. "pequeno" cabe no primeiro bloco de 64
    KB; "grande" (300 KB cortado em 200 KB) faz a falha cair nos blocos seguintes, onde
    a mensagem antiga dizia "erro ao gravar"."""
    import http.server
    import threading

    if request.param == "pequeno":
        corpo = jpeg_bom(14400)
        envia = len(corpo) // 2
    else:
        corpo = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 300000
        envia = 200000

    class Tratador(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - nome imposto pelo http.server
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo[:envia])
            self.wfile.flush()
            self.close_connection = True

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Tratador)
    fio = threading.Thread(target=srv.serve_forever, daemon=True)
    fio.start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("thumb", [False, True])
def test_p19_ligacao_que_cai_a_meio_e_erro_de_rede_sem_traceback(servidor_que_corta, thumb,
                                                                 tmp_path, monkeypatch, capsys):
    # Com rede de verdade (servidor local): sai ERRO com mensagem de rede, codigo 1, e
    # nada fica na pasta. Antes, o primeiro bloco era lido fora do try (traceback), e
    # nos seguintes a mensagem dizia "erro ao gravar", como se fosse o disco.
    monkeypatch.setattr(digitarq, "DISSEMINATION_URL", servidor_que_corta + "/img")
    monkeypatch.setattr(digitarq, "THUMB_URL", servidor_que_corta + "/thumb")
    argv = ["download", "117", str(tmp_path / "117.jpg")] + (["--thumb"] if thumb else [])
    assert digitarq.main(argv) == 1
    err = capsys.readouterr().err
    assert "117" in err and ("interrompida" in err or "anunciados" in err)
    assert "erro ao gravar" not in err and "Traceback" not in err
    assert list(tmp_path.iterdir()) == []
