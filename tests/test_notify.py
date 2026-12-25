"""Testes do notificador.

O ponto central: o token do bot viaja NO CAMINHO do URL da Bot API, e as
excecoes do `requests` trazem o URL. Qualquer caminho que deixe a mensagem de
erro chegar ao stderr ou a um log tem de estar redigido.

O token abaixo e inventado e tem a forma de um token do BotFather so para que a
substituicao seja testada a serio.
"""
import logging
import sys
import time
import traceback
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import notify  # noqa: E402

TOKEN_FALSO = "123456789:AAFAKE-token-de-teste-NUNCA-real-abcdefghijklmn"


@pytest.fixture
def credenciais(monkeypatch):
    monkeypatch.setenv("NOTIFY_TELEGRAM_TOKEN", TOKEN_FALSO)
    monkeypatch.setenv("NOTIFY_TELEGRAM_CHAT", "1")


def falhar_com_url(*a, **k):
    import requests
    raise requests.exceptions.ConnectionError(
        "HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries exceeded "
        "with url: /bot%s/sendMessage (Caused by NewConnectionError)" % TOKEN_FALSO)


def _rastreio(exc):
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))


def test_send_message_nao_vaza_o_token(credenciais, monkeypatch):
    monkeypatch.setattr(notify.requests, "post", falhar_com_url)
    with pytest.raises(notify.NotifyError) as e:
        notify.send_message("oi")
    assert TOKEN_FALSO not in str(e.value)
    assert TOKEN_FALSO not in _rastreio(e.value)


def test_send_document_nao_vaza_o_token(credenciais, monkeypatch, tmp_path):
    """O caminho que a correcao original tinha esquecido."""
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    monkeypatch.setattr(notify.requests, "post", falhar_com_url)
    with pytest.raises(notify.NotifyError) as e:
        notify.send_document(str(f))
    assert TOKEN_FALSO not in str(e.value)
    assert TOKEN_FALSO not in _rastreio(e.value)


@pytest.mark.parametrize("fn,args", [("send_message", ("oi",)), ("send_document", None)])
def test_excecao_original_nao_fica_encadeada(credenciais, monkeypatch, tmp_path, fn, args):
    """`from None` limpa `__cause__` mas NAO `__context__`.

    Um logger que percorra `__context__` encontraria a excecao do requests, com o
    URL e o token dentro. Por isso o erro e levantado FORA do bloco except.
    """
    if args is None:
        f = tmp_path / "a.txt"
        f.write_text("x", encoding="utf-8")
        args = (str(f),)
    monkeypatch.setattr(notify.requests, "post", falhar_com_url)
    with pytest.raises(notify.NotifyError) as e:
        getattr(notify, fn)(*args)
    assert e.value.__cause__ is None
    assert e.value.__context__ is None


def test_erro_preserva_o_motivo_da_falha(credenciais, monkeypatch):
    """Redigir nao pode virar mensagem inutil: a classe da excecao tem de sobrar."""
    monkeypatch.setattr(notify.requests, "post", falhar_com_url)
    with pytest.raises(notify.NotifyError) as e:
        notify.send_message("oi")
    assert "ConnectionError" in str(e.value)


def test_corpo_remoto_tambem_e_redigido():
    """Um 502 de intermediario costuma ecoar o URL pedido."""
    class R:
        status_code = 502
        text = ("Bad Gateway while requesting "
                "https://api.telegram.org/bot%s/sendMessage" % TOKEN_FALSO)

        def json(self):
            raise ValueError
    with pytest.raises(notify.NotifyError) as e:
        notify._handle_response(R(), TOKEN_FALSO)
    assert TOKEN_FALSO not in str(e.value)
    assert "<token-redigido>" in str(e.value)


def test_token_percent_encoded_tambem_e_redigido():
    codificado = TOKEN_FALSO.replace(":", "%3A")
    saida = notify._redact("url: /bot%s/x" % codificado, TOKEN_FALSO)
    assert codificado not in saida


def test_credenciais_ausentes_dizem_quais(monkeypatch):
    monkeypatch.delenv("NOTIFY_TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("NOTIFY_TELEGRAM_CHAT", raising=False)
    with pytest.raises(notify.NotifyError) as e:
        notify.send_message("oi")
    assert "NOTIFY_TELEGRAM_TOKEN" in str(e.value)
    assert "NOTIFY_TELEGRAM_CHAT" in str(e.value)


def test_ficheiro_grande_demais_nem_tenta_enviar(credenciais, monkeypatch, tmp_path):
    f = tmp_path / "grande.bin"
    f.write_bytes(b"0")
    monkeypatch.setattr(notify.os.path, "getsize", lambda _p: notify.TELEGRAM_FILE_LIMIT + 1)

    def nao_deve_ser_chamado(*a, **k):
        raise AssertionError("nao devia ter chegado a rede")
    monkeypatch.setattr(notify.requests, "post", nao_deve_ser_chamado)
    with pytest.raises(notify.NotifyError) as e:
        notify.send_document(str(f))
    assert "50 MB" in str(e.value)


@pytest.mark.parametrize("entrada,esperado", [
    ("a -> b", "a -> b"),
    ("Conceicao", "Conceicao"),
    ("acao ção", "acao ção"),
])
def test_strip_emoji_preserva_texto_util(entrada, esperado):
    assert notify.strip_emoji(entrada) == esperado


def test_strip_emoji_remove_pictogramas():
    assert "\U0001F600" not in notify.strip_emoji("ola \U0001F600")


# --------------------------------------------------------------------------- #
# Issue #7: simbolos, texto longo, legenda, redacao do token
# --------------------------------------------------------------------------- #
class _Resposta:
    """Resposta minima do Telegram; `ok=False` simula uma recusa da API."""

    def __init__(self, ok=True, status=200, descricao=""):
        self.status_code = status
        self.text = ""
        self._corpo = {"ok": ok, "description": descricao}

    def json(self):
        return self._corpo


@pytest.fixture
def rede(monkeypatch):
    """Substitui requests.post e time.sleep; devolve a lista de pedidos feitos.

    `rede.falhar_no` (1 = primeiro pedido) faz esse pedido ser recusado.
    """
    class Rede(list):
        falhar_no = None
        descricao = "Bad Request: recusado"
        ordem = []
    pedidos = Rede()
    pedidos.ordem = []

    def post(url, data=None, files=None, timeout=None):
        pedidos.append({"metodo": url.rsplit("/", 1)[-1], "data": dict(data or {}),
                        "files": files})
        pedidos.ordem.append(pedidos[-1]["metodo"])
        if pedidos.falhar_no == len(pedidos):
            return _Resposta(ok=False, status=400, descricao=pedidos.descricao)
        return _Resposta()
    monkeypatch.setattr(notify.requests, "post", post)
    if hasattr(notify, "time"):
        monkeypatch.setattr(notify.time, "sleep", lambda s: pedidos.ordem.append(
            "pausa" if s >= 1 else "pausa curta demais"))
    return pedidos


def _u16(texto):
    return len(texto.encode("utf-16-le")) // 2


@pytest.mark.parametrize("texto", [
    "Livro 3\u00b0, fl. 12 \u26ad 1850 \u271d 1890 \u00a9 \u2116 5",  # grau, casamento, cruz
    # sinais de sexo, urna, punhal (obito) e espadas (morto em combate)
    "\u2640 Maria, \u2642 Jose, \u26b0 1890, \u2020 1891, \u2694 1640",
    "\u738b\U00020000\u660e",        # ideograma do plano 2: e LETRA, a versao antiga apagava
    "\u0915\u094d\u200d\u0937",      # devanagari com ZWJ: faz parte da palavra
    "Arquivo \U0001F130, serie \U0001F103 \U0001F170",   # enquadrados
    "\U0001F546 1890, \U0001F547 1901",       # cruzes do plano suplementar
])
def test_strip_emoji_preserva_simbolos_e_letras(texto):
    """So = "Symbol, other" nao e sinonimo de emoji: a categoria inteira saia."""
    assert notify.strip_emoji(texto) == texto


@pytest.mark.parametrize("entrada,esperado", [
    ("ok \u2705 feito \U0001F389\U0001F389 fim", "ok  feito  fim"),
    ("\u271d\ufe0f 1890", "\u271d 1890"),            # cruz vinda do teclado de emoji
    ("\u2764\ufe0f", "\u2764"),                      # simbolo fica; sai o seletor
    ("a \U0001F468\u200d\U0001F469\u200d\U0001F467 b", "a  b"),   # familia (ZWJ)
    ("\U0001F1E7\U0001F1F7 Brasil", " Brasil"),      # bandeira
    ("item 1\ufe0f\u20e3", "item 1"),                # tecla: o algarismo fica
    ("\U0001F44D\U0001F3FD", ""),                    # polegar com tom de pele
    ("\U0001F642\u200d\u2194\ufe0f", ""),             # carinha que abana: a seta e do emoji
    ("a \U0001F3C3\u200d\u2642\ufe0f b", "a  b"),    # corredor: o sinal masculino e do emoji
])
def test_strip_emoji_remove_so_emoji(entrada, esperado):
    assert notify.strip_emoji(entrada) == esperado


def test_mensagem_so_de_emojis_e_recusada_sem_ir_a_rede(credenciais, rede):
    """A conferencia de vazio rodava ANTES da limpeza e o texto seguia vazio."""
    with pytest.raises(notify.NotifyError) as e:
        notify.send_message("\U0001F389 \U0001F389")
    assert "emoji" in str(e.value)
    assert rede == []


def test_mensagem_longa_e_dividida_e_nada_se_perde(credenciais, rede):
    """Antes: 9000 caracteres viravam 4096 e a CLI dizia OK."""
    linhas = ["linha %04d %s" % (i, "x" * 60) for i in range(130)]   # ~9.2 mil
    texto = "\n".join(linhas)
    respostas = notify.send_message_parts(texto)
    enviados = [p["data"]["text"] for p in rede]
    assert len(enviados) == len(respostas) == 3
    assert all(_u16(t) <= 4096 for t in enviados)
    assert [t.split("\n", 1)[0] for t in enviados] == ["[1/3]", "[2/3]", "[3/3]"]
    assert "".join(t.split("\n", 1)[1] for t in enviados) == texto
    assert rede.ordem == ["sendMessage", "pausa", "sendMessage", "pausa", "sendMessage"]


@pytest.mark.parametrize("texto", [
    "A" * 4083 + " " + "B" * 13,           # corte num espaco
    "A" * 4083 + "\n" + "B" * 13,          # o mesmo, numa quebra de linha
    "A" * 9000,                            # corte seco
    "a  b\n\n  c   " * 700 + "fim",        # espacos e quebras seguidos
    "A" * 4080 + " " * 50 + "B" * 500,     # espacos a cavalo do limite
])
def test_divisao_e_reversivel(credenciais, rede, texto):
    """Juntar os corpos SEM acrescentar nada devolve o texto: quem recebe sabe se
    ali havia um espaco ou uma mudanca de linha. O rstrip faz o que o Telegram
    faz a cada mensagem: um separador no fim da parte nao chegaria."""
    notify.send_message(texto)
    enviados = [p["data"]["text"] for p in rede]
    assert len(enviados) > 1
    assert all(_u16(t) <= 4096 for t in enviados)
    assert "".join(t.rstrip().split("\n", 1)[1] for t in enviados) == texto


def test_texto_que_cabe_em_dez_partes_nao_e_recusado(credenciais, rede):
    """Linhas de meia janela gastavam 11 partes para 22 mil caracteres."""
    texto = ("A" * 2042 + "\n") * 10 + "B" * 2042
    notify.send_message(texto)
    enviados = [p["data"]["text"] for p in rede]
    assert len(enviados) == 6
    assert "".join(t.rstrip().split("\n", 1)[1] for t in enviados) == texto


def test_caractere_invalido_e_recusado_antes_de_enviar_o_arquivo(credenciais, rede, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(notify.NotifyError) as e:
        notify.send_document(str(f), caption="a" * 1024 + "\udce9", no_emoji=False)
    assert "Nada foi enviado" in str(e.value) and rede == []


@pytest.mark.parametrize("modulo", ["urllib3.connectionpool", "urllib3.connection"])
def test_log_do_urllib3_nao_traz_o_token(caplog, modulo):
    """O urllib3 regista o caminho do URL em DEBUG, a cada pedido."""
    with caplog.at_level(logging.DEBUG, logger=modulo):
        logging.getLogger(modulo).debug('%s://%s "%s %s" %s', "https", "api.telegram.org",
                                        "POST", "/bot%s/sendMessage" % TOKEN_FALSO, 200)
    assert "/bot<token-redigido>/sendMessage" in caplog.text
    assert TOKEN_FALSO not in caplog.text


def test_espacos_no_fim_nao_criam_parte_vazia_nem_rotulo_um_de_um(credenciais, rede):
    notify.send_message("A" * 4084 + " " * 13)
    assert [p["data"]["text"] for p in rede] == ["A" * 4084]


def test_limpeza_e_divisao_sao_lineares(credenciais, rede):
    """Meio milhao de ZWJ soltos e dez milhoes de letras: em tempo quadratico,
    qualquer um dos dois levaria minutos ou horas."""
    inicio = time.perf_counter()
    assert notify.strip_emoji("\u200d" * 500_000 + "X").endswith("X")
    with pytest.raises(notify.NotifyError):
        notify.send_message("x" * 10_000_000, no_emoji=False)
    assert time.perf_counter() - inicio < 30
    assert rede == []


def test_divisao_conta_unidades_utf16_e_nao_parte_caractere(credenciais, rede):
    """Um caractere fora do plano basico conta 2 no limite do Telegram."""
    texto = "\U00020000" * 3000          # 3000 caracteres, 6000 unidades UTF-16
    notify.send_message_parts(texto, no_emoji=False)
    enviados = [p["data"]["text"] for p in rede]
    assert len(enviados) == 2
    assert all(_u16(t) <= 4096 for t in enviados)
    assert "".join(t.split("\n", 1)[1] for t in enviados) == texto


def test_mensagem_no_limite_segue_inteira_e_sem_rotulo(credenciais, rede):
    notify.send_message("y" * 4096)
    assert [p["data"]["text"] for p in rede] == ["y" * 4096]


def test_falha_no_meio_diz_o_que_ja_foi_entregue(credenciais, rede):
    rede.falhar_no = 2
    rede.descricao = "Bad Request: /bot%s/sendMessage" % TOKEN_FALSO
    with pytest.raises(notify.NotifyError) as e:
        notify.send_message("palavra " * 1500)        # 12 mil caracteres, 3 partes
    msg = str(e.value)
    assert "parte 2 falhou" in msg
    assert "partes 1 a 1 JA foram entregues" in msg
    assert len(rede) == 2, "a parte 3 nao pode ser tentada depois da falha"
    assert "<token-redigido>" in msg and TOKEN_FALSO not in msg
    assert e.value.__context__ is None and e.value.__cause__ is None


@pytest.mark.parametrize("corpo", [[1], {"ok": "false"}, "ok", {"ok": False, "description": 7}])
def test_resposta_que_nao_e_da_bot_api_e_falha_e_nao_traceback(credenciais, monkeypatch, corpo):
    """Uma lista dava AttributeError, e {"ok": "false"} passava por entregue."""
    resposta = _Resposta()
    resposta._corpo = corpo
    monkeypatch.setattr(notify.requests, "post", lambda *a, **k: resposta)
    with pytest.raises(notify.NotifyError):
        notify.send_message("oi")


def test_texto_grande_demais_e_recusado_antes_de_enviar(credenciais, rede):
    with pytest.raises(notify.NotifyError) as e:
        notify.send_message("z " * 30000)             # 60 mil caracteres
    assert "Nada foi enviado" in str(e.value)
    assert rede == []


def test_cli_diz_em_quantas_partes_foi(credenciais, rede, capsys):
    assert notify.main(["msg", "palavra " * 1500]) == 0
    assert "em 3 partes" in capsys.readouterr().out
    assert len(rede) == 3


def test_legenda_longa_segue_inteira_depois_do_arquivo(credenciais, rede, tmp_path):
    """Antes: a legenda era cortada em 1024 sem aviso."""
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    legenda = "transcricao " * 200                      # 2400 caracteres
    notify.send_document(str(f), caption=legenda)
    assert rede.ordem == ["sendDocument", "pausa", "sendMessage"]
    assert _u16(rede[0]["data"]["caption"]) <= 1024
    assert "mensagem seguinte" in rede[0]["data"]["caption"]
    assert rede[1]["data"]["text"] == legenda


def test_legenda_no_limite_vai_no_proprio_arquivo(credenciais, rede, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    notify.send_document(str(f), caption="c" * 1024)
    assert [p["metodo"] for p in rede] == ["sendDocument"]
    assert rede[0]["data"]["caption"] == "c" * 1024


def test_falha_da_legenda_a_parte_diz_que_o_arquivo_chegou(credenciais, rede, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    rede.falhar_no = 2
    with pytest.raises(notify.NotifyError) as e:
        notify.send_document(str(f), caption="t" * 2000)
    assert "O arquivo FOI entregue" in str(e.value)


def test_legenda_so_de_emojis_nao_e_enviada(credenciais, rede, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    notify.send_document(str(f), caption="\U0001F389 \U0001F389")
    assert "caption" not in rede[0]["data"]


def test_corte_do_corpo_remoto_nao_deixa_pedaco_do_token():
    """O corte em 300 vinha ANTES da redacao: um token atravessado pelo corte saia."""
    class R:
        status_code = 502
        text = "y" * 285 + TOKEN_FALSO + " fim"

        def json(self):
            raise ValueError
    with pytest.raises(notify.NotifyError) as e:
        notify._handle_response(R(), TOKEN_FALSO)
    assert TOKEN_FALSO[:12] not in str(e.value)


@pytest.mark.parametrize("forma", [
    TOKEN_FALSO.replace(":", "%3a"),
    TOKEN_FALSO.replace(":", "%253A"),               # codificado duas vezes
    TOKEN_FALSO.replace(":", "&#58;"),               # entidade HTML
    TOKEN_FALSO.replace(":", "%3A").replace("-", "%2D"),
    TOKEN_FALSO[:30],                                # ja cortado por quem respondeu
])
def test_token_noutras_formas_tambem_e_redigido(forma):
    saida = notify._redact("url: /bot%s/sendMessage" % forma, TOKEN_FALSO)
    assert saida == "url: /bot<token-redigido>/sendMessage"


def test_metade_secreta_do_token_sozinha_e_redigida():
    segredo = TOKEN_FALSO.split(":")[1]
    assert segredo not in notify._redact("chave %s recusada" % segredo, TOKEN_FALSO)


def test_docstring_nao_ensina_opcao_inexistente_nem_token_na_linha_de_comando():
    doc = notify.__doc__
    assert "--no-emoji" not in doc and "strip_emoji=True" not in doc
    assert "--keep-emoji" in doc
    assert 'NOTIFY_TELEGRAM_TOKEN="' not in doc and "NOTIFY_TELEGRAM_TOKEN = \"" not in doc
    assert ".ged --caption" not in doc
