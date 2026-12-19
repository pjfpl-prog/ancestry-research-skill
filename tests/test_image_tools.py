"""Testes das ferramentas de imagem."""
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import image_tools as it  # noqa: E402


@pytest.fixture
def img():
    return Image.new("RGB", (200, 100), "white")


@pytest.mark.parametrize("box,esperado", [
    ((0.0, 0.0, 0.5, 1.0), (100, 100)),
    ((0.5, 0.0, 1.0, 1.0), (100, 100)),
    ((0.999, 0.0, 1.0, 1.0), (1, 100)),   # cai na borda direita
    ((0.0, 0.999, 1.0, 1.0), (200, 1)),   # cai na borda inferior
    ((0.9999, 0.9999, 1.0, 1.0), (1, 1)),
])
def test_recorte_nunca_sai_com_zero_pixeis(img, box, esperado):
    """O docstring promete "pelo menos 1 px"; a versao anterior devolvia 0x100."""
    assert it.crop_region(img, box).size == esperado


def test_split_divide_ao_meio(img):
    assert it.split_page(img, "left").size == (100, 100)
    assert it.split_page(img, "right").size == (100, 100)


def test_split_recusa_lado_invalido(img):
    with pytest.raises(ValueError):
        it.split_page(img, "meio")


@pytest.mark.parametrize("texto", ["0.6,0,0.5,1", "0,0.9,1,0.2", "1,2,3", "a,b,c,d", "0,0,2,1"])
def test_parse_box_recusa_caixa_invalida(texto):
    with pytest.raises(ValueError):
        it.parse_box(texto)


def test_parse_box_aceita_ponto_e_virgula():
    assert it.parse_box("0.1; 0.2; 0.6; 0.45") == (0.1, 0.2, 0.6, 0.45)


def test_folio_recorta_o_canto_superior_direito(img):
    out = it.folio_corner(img, zoom=1.0, frac=0.2)
    assert out.size == (40, 20)


def test_enhance_binariza(img):
    out = it.enhance(img, threshold=128)
    assert out.mode == "L"


def test_zoom_amplia(img):
    assert it._apply_zoom(img, 3).size == (600, 300)


# --------------------------------------------------------------------------- #
# download
# --------------------------------------------------------------------------- #
class RespostaFalsa:
    def __init__(self, corpo):
        self._corpo = corpo

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_html_de_erro_nao_destroi_ficheiro_existente(monkeypatch, tmp_path):
    """A versao anterior gravava PRIMEIRO e so depois validava com o PIL."""
    destino = tmp_path / "folio.jpg"
    Image.new("RGB", (10, 10), "blue").save(destino)
    antes = destino.read_bytes()
    monkeypatch.setattr(it.urllib.request, "urlopen",
                        lambda *a, **k: RespostaFalsa(b"<html>erro</html>"))
    # Com --force (sem ele a recusa vem antes do pedido): o HTML de erro nao chega a
    # substituir o ficheiro bom.
    with pytest.raises(RuntimeError) as e:
        it.download("https://exemplo/x.jpg", str(destino), force=True)
    assert "nao e uma imagem valida" in str(e.value)
    assert destino.read_bytes() == antes, "o ficheiro bom tem de sobreviver"


def test_imagem_valida_e_gravada(monkeypatch, tmp_path):
    import io as _io
    buf = _io.BytesIO()
    Image.new("RGB", (5, 5), "red").save(buf, format="JPEG")
    corpo = buf.getvalue()
    destino = tmp_path / "sub" / "folio.jpg"
    monkeypatch.setattr(it.urllib.request, "urlopen", lambda *a, **k: RespostaFalsa(corpo))
    it.download("https://exemplo/x.jpg", str(destino))
    assert destino.read_bytes() == corpo
    assert list(destino.parent.glob(".dl_*")) == [], "temporario tem de sumir"


def test_download_vazio_falha(monkeypatch, tmp_path):
    monkeypatch.setattr(it.urllib.request, "urlopen", lambda *a, **k: RespostaFalsa(b""))
    with pytest.raises(RuntimeError):
        it.download("https://exemplo/x.jpg", str(tmp_path / "a.jpg"))


@pytest.mark.parametrize("fid", ["abc", "12a", ""])
def test_file_id_tem_de_ser_numerico(fid, tmp_path):
    with pytest.raises(ValueError):
        it.download(fid, str(tmp_path / "a.jpg"), is_file_id=True)


def test_url_tem_de_ser_http(tmp_path):
    with pytest.raises(ValueError):
        it.download("ftp://exemplo/x.jpg", str(tmp_path / "a.jpg"))



# --------------------------------------------------------------------------- #
# Issue #2: ligacao que cai a meio do download
# --------------------------------------------------------------------------- #
@pytest.fixture
def servidor_que_corta():
    """Servidor HTTP local (127.0.0.1) que anuncia o corpo inteiro e fecha a ligacao a
    meio, como o teste do Marcos na issue #2."""
    import http.server
    import io as _io
    import threading

    buf = _io.BytesIO()
    Image.new("RGB", (60, 60), "red").save(buf, format="JPEG")
    corpo = buf.getvalue()

    class Tratador(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - nome imposto pelo http.server
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo[:len(corpo) // 2])
            self.wfile.flush()
            self.close_connection = True

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Tratador)
    fio = threading.Thread(target=srv.serve_forever, daemon=True)
    fio.start()
    try:
        yield "http://127.0.0.1:%d/x.jpg" % srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()


def test_ligacao_que_cai_a_meio_e_erro_sem_traceback(servidor_que_corta, tmp_path, capsys):
    # Antes: http.client.IncompleteRead (que nao e OSError) escapava do main() e saia
    # traceback em vez da linha ERRO: e do codigo 2.
    destino = tmp_path / "trunc.jpg"
    url = servidor_que_corta + "?token=SEGREDO"
    assert it.main(["download", "--url", url, "-o", str(destino)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("ERRO: download incompleto")
    assert "SEGREDO" not in err, "a parte da URL com a chave nao vai para a mensagem"
    assert list(tmp_path.iterdir()) == []


class RespostaComCabecalhos(RespostaFalsa):
    def __init__(self, corpo, cabecalhos):
        super().__init__(corpo)
        self.headers = cabecalhos


def test_corpo_menor_que_o_content_length_nao_e_gravado(monkeypatch, tmp_path):
    import io as _io
    buf = _io.BytesIO()
    Image.new("RGB", (5, 5), "red").save(buf, format="JPEG")
    corpo = buf.getvalue()
    resp = RespostaComCabecalhos(corpo, {"Content-Length": str(len(corpo) + 50)})
    monkeypatch.setattr(it.urllib.request, "urlopen", lambda *a, **k: resp)
    with pytest.raises(RuntimeError) as e:
        it.download("https://exemplo/x.jpg", str(tmp_path / "a.jpg"))
    assert "anunciados" in str(e.value)
    assert list(tmp_path.iterdir()) == []



# --------------------------------------------------------------------------- #
# Issue #1: sobrescrita, nomes, permissao, threshold com zoom, modos de cor
# --------------------------------------------------------------------------- #
def _jpeg(cor="red", tamanho=(40, 30)):
    import io as _io
    buf = _io.BytesIO()
    Image.new("RGB", tamanho, cor).save(buf, format="JPEG")
    return buf.getvalue()


def test_1_download_recusa_destino_existente_antes_do_pedido(monkeypatch, tmp_path):
    destino = tmp_path / "117.jpg"
    destino.write_bytes(b"original")

    def nao_pedir(*a, **k):
        pytest.fail("nao deve contactar a rede")
    monkeypatch.setattr(it.urllib.request, "urlopen", nao_pedir)
    with pytest.raises(FileExistsError):
        it.download("117", str(destino), is_file_id=True)
    assert destino.read_bytes() == b"original"


def test_1_download_com_force_substitui(monkeypatch, tmp_path):
    destino = tmp_path / "117.jpg"
    destino.write_bytes(b"velho")
    corpo = _jpeg()
    monkeypatch.setattr(it.urllib.request, "urlopen", lambda *a, **k: RespostaFalsa(corpo))
    it.download("117", str(destino), is_file_id=True, force=True)
    assert destino.read_bytes() == corpo


@pytest.mark.parametrize("args, nome", [(["--file-id", "117"], "117.jpg"),
                                        (["--file-id", "117", "--thumb"], "thumb_117.jpg")])
def test_1_download_nome_padrao_e_o_file_id(args, nome, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(it.urllib.request, "urlopen", lambda *a, **k: RespostaFalsa(_jpeg()))
    assert it.main(["download"] + args) == 0
    assert [p.name for p in tmp_path.iterdir()] == [nome]
    # a segunda vez, sem --force, recusa (antes gravava "imagem.jpg" por cima)
    assert it.main(["download"] + args) == 2


def test_1_download_por_url_exige_saida(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)

    def nao_pedir(*a, **k):
        pytest.fail("nao deve contactar a rede")
    monkeypatch.setattr(it.urllib.request, "urlopen", nao_pedir)
    assert it.main(["download", "--url", "https://exemplo/x.jpg"]) == 2
    assert "-o" in capsys.readouterr().err and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("cmd", [["crop", "--box", "0,0,0.5,0.5"], ["folio"], ["enhance"],
                                 ["split", "--side", "left"]])
@pytest.mark.parametrize("force", [False, True])
def test_1_saida_igual_a_entrada_e_sempre_recusada(cmd, force, tmp_path, capsys):
    entrada = tmp_path / "orig.png"
    Image.new("RGB", (100, 100), "blue").save(entrada)
    antes = entrada.read_bytes()
    argv = [cmd[0], str(entrada)] + cmd[1:] + ["-o", str(entrada)] + (["--force"] if force else [])
    assert it.main(argv) == 2
    assert "propria entrada" in capsys.readouterr().err
    assert entrada.read_bytes() == antes, "o original nunca e trocado pelo derivado"


@pytest.mark.parametrize("cmd, nome", [(["crop", "--box", "0,0,0.5,0.5"], "117_recorte.png"),
                                       (["folio"], "117_folio.png"),
                                       (["enhance"], "117_realce.png"),
                                       (["split", "--side", "right"], "117_pagina-right.png")])
def test_1_nome_padrao_dos_derivados_vem_da_entrada(cmd, nome, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Image.new("RGB", (100, 100), "blue").save(tmp_path / "117.jpg")
    Image.new("RGB", (100, 100), "green").save(tmp_path / "118.jpg")
    assert it.main([cmd[0], "117.jpg"] + cmd[1:]) == 0
    assert it.main([cmd[0], "118.jpg"] + cmd[1:]) == 0, "outra pagina, outro nome"
    assert (tmp_path / nome).exists() and (tmp_path / nome.replace("117", "118")).exists()
    assert it.main([cmd[0], "117.jpg"] + cmd[1:]) == 2, "a mesma pagina, sem --force"
    antes = (tmp_path / nome).read_bytes()
    Image.new("RGB", (100, 100), "red").save(tmp_path / "117.jpg")  # outra imagem
    assert it.main([cmd[0], "117.jpg"] + cmd[1:] + ["--force"]) == 0
    assert (tmp_path / nome).read_bytes() != antes, "com --force o derivado e regravado"


def test_1_publicacao_nao_substitui_o_que_aparece_durante_a_gravacao(tmp_path, monkeypatch):
    destino = tmp_path / "d.png"
    import os as _os

    def com_corrida(real):
        def op(origem, alvo, *a, **k):
            if _os.fspath(alvo) == str(destino) and not destino.exists():
                destino.write_bytes(b"de outro processo")
            return real(origem, alvo, *a, **k)
        return op
    for nome in ("replace", "rename", "link"):
        monkeypatch.setattr(it.os, nome, com_corrida(getattr(_os, nome)))
    with pytest.raises(FileExistsError):
        it.save_image(Image.new("RGB", (5, 5)), str(destino))
    assert destino.read_bytes() == b"de outro processo"
    assert [p.name for p in tmp_path.iterdir()] == ["d.png"], "temporario nao fica"


@pytest.mark.skipif(sys.platform.startswith("win"), reason="permissao POSIX")
@pytest.mark.parametrize("umask, modo", [(0o022, 0o644), (0o077, 0o600), (0o002, 0o664)])
def test_2_download_grava_com_a_permissao_do_umask(umask, modo, monkeypatch, tmp_path):
    import os as _os
    monkeypatch.setattr(it.urllib.request, "urlopen", lambda *a, **k: RespostaFalsa(_jpeg()))
    anterior = _os.umask(umask)
    try:
        it.download("117", str(tmp_path / "117.jpg"), is_file_id=True)
        it.save_image(Image.new("RGB", (5, 5)), str(tmp_path / "d.png"))
    finally:
        _os.umask(anterior)
    assert (tmp_path / "117.jpg").stat().st_mode & 0o777 == modo
    assert (tmp_path / "d.png").stat().st_mode & 0o777 == modo


def test_3_threshold_com_zoom_fica_binario():
    im = Image.new("L", (40, 40), 230)
    for x in range(10, 30):
        for y in range(18, 22):
            im.putpixel((x, y), 40)
    r = it.enhance(im, threshold=128, zoom=4)
    assert r.size == (160, 160)
    assert set(v for _, v in r.getcolors()) == {0, 255}, "so preto e branco"


def test_4_cmyk_para_png(tmp_path):
    entrada = tmp_path / "in.jpg"
    Image.new("CMYK", (40, 40), (0, 255, 255, 0)).save(entrada)  # vermelho em CMYK
    saida = tmp_path / "out.png"
    assert it.main(["crop", str(entrada), "--box", "0,0,1,1", "-o", str(saida)]) == 0
    with Image.open(saida) as im:
        r, g, b = im.convert("RGB").getpixel((20, 20))
    assert r > 200 and g < 60 and b < 60, (r, g, b)


def test_4_dezesseis_bits_para_jpeg_guarda_o_tom(tmp_path):
    entrada = tmp_path / "in.tif"
    Image.new("I;16", (40, 40), 30000).save(entrada)
    saida = tmp_path / "out.jpg"
    assert it.main(["folio", str(entrada), "-o", str(saida)]) == 0
    with Image.open(saida) as im:
        valor = im.convert("L").getpixel((5, 5))
    assert abs(valor - 30000 / 256) <= 3, valor


def test_4_ponto_flutuante_de_0_a_1_nao_vira_preto(tmp_path):
    # Dividir por 256 deixava um TIFF float (0..1) inteiramente preto.
    im = Image.new("F", (64, 8))
    for x in range(64):
        for y in range(8):
            im.putpixel((x, y), x / 63.0)
    saida = tmp_path / "out.jpg"
    it.save_image(im, str(saida))
    with Image.open(saida) as r:
        baixo, alto = r.convert("L").getextrema()
    assert baixo <= 10 and alto >= 245, (baixo, alto)


def test_4_rgba_para_jpeg_continua(tmp_path):
    # Ja funcionava antes; fica como regressao.
    entrada = tmp_path / "in.png"
    Image.new("RGBA", (40, 40), (0, 0, 255, 255)).save(entrada)
    saida = tmp_path / "out.jpg"
    assert it.main(["folio", str(entrada), "-o", str(saida)]) == 0
    with Image.open(saida) as im:
        assert im.mode == "RGB"


def test_1_fora_do_windows_a_reserva_exclusiva_apanha_quem_chega_antes(tmp_path,
                                                                     monkeypatch):
    destino = tmp_path / "d.png"
    import os as _os
    real_open = _os.open

    def sem_link(origem, alvo):
        raise PermissionError("sem hard link")

    def open_com_corrida(caminho, flags, *a, **k):
        if _os.fspath(caminho) == str(destino) and not destino.exists():
            destino.write_bytes(b"de outro processo")
        return real_open(caminho, flags, *a, **k)
    monkeypatch.setattr(it, "_PUBLICAR_COM_RENAME", False)
    monkeypatch.setattr(it.os, "link", sem_link)
    monkeypatch.setattr(it.os, "open", open_com_corrida)
    with pytest.raises(FileExistsError):
        it.save_image(Image.new("RGB", (5, 5)), str(destino))
    assert destino.read_bytes() == b"de outro processo"
    assert [p.name for p in tmp_path.iterdir()] == ["d.png"], "temporario nao fica"


def test_1_extensao_desconhecida_e_erro_sem_ficheiro(tmp_path):
    with pytest.raises(ValueError):
        it.save_image(Image.new("RGB", (5, 5)), str(tmp_path / "x.naoexiste"))
    assert list(tmp_path.iterdir()) == []
