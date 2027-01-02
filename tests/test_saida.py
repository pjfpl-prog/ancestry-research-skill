"""
A saida dos programas quando outro programa a le.

No Windows, a saida redirecionada pode sair na tabela da maquina (cp1252). Quem le o
`--json` como UTF-8 recebia erro com um simples "Ze" acentuado, e letra polaca
virava "?" sem aviso. `PYTHONIOENCODING=cp1252` reproduz essa saida em qualquer
sistema; nao imita o resto do Windows (o que o PowerShell faz depois esta no guia 07).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
NOMES = "Z\u00e9 Wa\u015bniewski"


def _correr(*args, cwd=None, codigo=None):
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONUTF8", None)
    cmd = [sys.executable]
    if codigo is not None:
        cmd += ["-c", codigo, str(SCRIPTS)]
    return subprocess.run(cmd + [str(a) for a in args], cwd=cwd, env=env,
                          capture_output=True, timeout=60)


def test_auditor_json_sai_em_utf8(tmp_path):
    ged = tmp_path / "a.ged"
    ged.write_text("0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Z\u00e9 /Wa\u015bniewski/\n"
                   "0 TRLR\n", encoding="utf-8")
    r = _correr(SCRIPTS / "gedcom_audit.py", ged, "--json")
    assert r.returncode == 0, r.stderr
    texto = r.stdout.decode("utf-8")
    json.loads(texto)
    assert "Z\u00e9" in texto and "Wa\u015bniewski" in texto


@pytest.mark.parametrize("modulo", ["digitarq", "hemeroteca_bn"])
def test_consultas_escrevem_em_utf8(modulo):
    codigo = ("import sys; sys.path.insert(0, sys.argv[1]); import %s as m; "
              "m._safe_stdout(); print(%s); print(%s, file=sys.stderr)"
              % (modulo, ascii(NOMES), ascii(NOMES)))
    r = _correr(codigo=codigo)
    assert r.returncode == 0, r.stderr
    assert r.stdout.decode("utf-8").strip() == NOMES
    assert r.stderr.decode("utf-8").strip() == NOMES


def test_imagem_com_nome_estrangeiro_grava_e_diz_que_gravou(tmp_path):
    """A imagem era gravada, o programa respondia ERRO e, na repeticao, dizia que ja existia."""
    Image.new("RGB", (20, 10), "white").save(tmp_path / "Wa\u015bniewski.png")
    r = _correr(SCRIPTS / "image_tools.py", "enhance", "Wa\u015bniewski.png", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert Path(r.stdout.decode("utf-8").strip()).name == "Wa\u015bniewski_realce.png"
    assert r.stderr == b""
    with Image.open(tmp_path / "Wa\u015bniewski_realce.png") as im:
        assert im.size == (20, 10)
    r = _correr(SCRIPTS / "image_tools.py", "enhance", "Wa\u015bniewski.png", cwd=tmp_path)
    assert r.returncode == 2, "a segunda vez tem de recusar sem --force"
    assert "Wa\u015bniewski" in r.stderr.decode("utf-8")


def test_aviso_enviado_nao_termina_em_erro():
    """O arquivo ja tinha seguido quando o programa caia ao escrever o nome: quem
    repetisse o comando mandava duas vezes. Nada e enviado neste teste."""
    codigo = ("import sys; sys.path.insert(0, sys.argv[1]); import notify as n; "
              "n._send_document = lambda *a, **k: ({}, 0); "
              "sys.exit(n.main(['file', %s]))" % ascii(NOMES + ".pdf"))
    r = _correr(codigo=codigo)
    assert r.returncode == 0, r.stderr
    assert NOMES in r.stdout.decode("utf-8")
