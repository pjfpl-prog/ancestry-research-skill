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
