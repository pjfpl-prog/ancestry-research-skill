"""Testes do auditor de GEDCOM.

Os ficheiros de teste sao ESCRITOS EM TEMPO DE EXECUCAO, nunca versionados: um
`.ged` no repositorio e o caminho mais curto para a arvore de alguem acabar
publica. Todos os nomes aqui sao inventados ou placeholders.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gedcom_audit as ga  # noqa: E402


def escrever(tmp_path, texto, nome="t.ged", encoding="utf-8"):
    p = tmp_path / nome
    p.write_text(texto, encoding=encoding)
    return str(p)


def auditar(tmp_path, texto, **kw):
    caminho = escrever(tmp_path, texto, **kw)
    texto_lido, enc = ga.read_gedcom(caminho)
    indis, fams, dup = ga.parse(texto_lido)
    return ga.audit(indis, fams, enc, dup)


# --------------------------------------------------------------------------- #
# Reconciliacao FAMC / CHIL
# --------------------------------------------------------------------------- #
CHIL_SEM_FAMC = """0 HEAD
0 @I1@ INDI
1 NAME Pai /Placeholder/
1 BIRT
2 DATE 1700
1 FAMS @F1@
0 @I2@ INDI
1 NAME Filho /Placeholder/
1 BIRT
2 DATE 1730
0 @F1@ FAM
1 HUSB @I1@
1 CHIL @I2@
0 TRLR
"""


def test_chil_sem_famc_nao_gera_muro_falso(tmp_path):
    """O defeito central da versao anterior.

    A familia declara @I2@ como filho, mas o INDI nao tem o FAMC reciproco. Antes,
    o teste de muros lia so FAMC (logo: "sem pais") e o teste de idade lia so CHIL
    (logo: "nasceu antes do pai"). O mesmo relatorio afirmava as duas coisas.
    """
    rep = auditar(tmp_path, CHIL_SEM_FAMC)
    muros = {w["id"] for w in rep["walls"]}
    assert "@I2@" not in muros, "quem tem pai declarado por CHIL nao e um muro"
    assert "@I1@" in muros, "o pai, esse, nao tem pais: continua muro"


def test_chil_sem_famc_e_reportado_como_assimetria(tmp_path):
    """Reconciliar nao pode APAGAR o defeito: o ficheiro continua partido."""
    rep = auditar(tmp_path, CHIL_SEM_FAMC)
    tipos = [i["tipo"] for i in rep["link_inconsistencies"]]
    assert "FAM.CHIL sem FAMC reciproco no INDI" in tipos
    assert "HUSB sem FAMS reciproco no INDI" not in tipos  # @I1@ tem FAMS


def test_ponteiros_para_registos_inexistentes(tmp_path):
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME A /B/
1 FAMC @FNAOEXISTE@
0 @F1@ FAM
1 CHIL @INAOEXISTE@
0 TRLR
""")
    tipos = [i["tipo"] for i in rep["link_inconsistencies"]]
    assert "FAMC aponta para FAM inexistente" in tipos
    assert "CHIL aponta para INDI inexistente" in tipos


def test_stat_disproven_nao_conta_como_ascendencia(tmp_path):
    """O ficheiro diz que a ligacao foi REFUTADA. Usa-la seria inventar linhagem."""
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME Suposto Pai /Placeholder/
1 FAMS @F1@
0 @I2@ INDI
1 NAME Refutado /Placeholder/
1 FAMC @F1@
2 STAT disproven
0 @F1@ FAM
1 HUSB @I1@
1 CHIL @I2@
0 TRLR
""")
    assert "@I2@" in {w["id"] for w in rep["walls"]}


def test_pedi_adotado_fica_fora_do_teste_biologico(tmp_path):
    """Pai adotivo pode ser mais novo que o filho. Nao e data trocada."""
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME Adotante /Placeholder/
1 BIRT
2 DATE 1700
1 FAMS @F1@
0 @I2@ INDI
1 NAME Adotado /Placeholder/
1 BIRT
2 DATE 1660
1 FAMC @F1@
2 PEDI adopted
0 @F1@ FAM
1 HUSB @I1@
1 CHIL @I2@
0 TRLR
""")
    assert rep["impossible_dates"] == []
    assert rep["birt_as_death"] == []
    assert "@I2@" not in {w["id"] for w in rep["walls"]}, "adotado tem pais, so nao biologicos"


# --------------------------------------------------------------------------- #
# Nomes
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("nome", [
    "Manuel /Testa/",      # apelido portugues real; a regex antiga marcava como lixo
    "Maria /Vide/",        # idem
    "Vide /Silva/",        # e mesmo em primeiro lugar
    "Joao /Vera/",
    "王小明",                # a versao antiga exigia letra latina
    "Иван /Петров/",
    "Δημήτριος /Παπαδόπουλος/",
])
def test_nomes_reais_nao_sao_lixo(nome):
    assert ga.looks_like_junk_name(nome) is False


@pytest.mark.parametrize("nome", [
    "??", "???", "teste", "N/A", "Living", "xxxx", "sem nome", "desconhecido",
    "ver livro 2", "ver fl. 34", "a confirmar", "FIXME", "duplicado", "12345",
])
def test_lembretes_continuam_a_ser_lixo(nome):
    assert ga.looks_like_junk_name(nome) is True


# --------------------------------------------------------------------------- #
# Datas
# --------------------------------------------------------------------------- #
def test_data_aproximada_nao_vira_impossibilidade(tmp_path):
    """"BEF 1900" contra obito em 1890 e coerente: nasceu antes de 1900."""
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME A /B/
1 BIRT
2 DATE BEF 1900
1 DEAT
2 DATE 1890
0 TRLR
""")
    assert rep["impossible_dates"] == []
    assert len(rep["suspicious_dates"]) == 1
    assert "aproximada" in rep["suspicious_dates"][0]["issue"]


def test_data_exata_impossivel_continua_impossivel(tmp_path):
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME A /B/
1 BIRT
2 DATE 1900
1 DEAT
2 DATE 1890
0 TRLR
""")
    assert len(rep["impossible_dates"]) == 1
    assert rep["suspicious_dates"] == []


def test_pai_velho_demais(tmp_path):
    """MAX_PARENT_AGE existia definido e nunca era usado."""
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME Pai /B/
1 BIRT
2 DATE 1700
1 FAMS @F1@
0 @I2@ INDI
1 NAME Filho /B/
1 BIRT
2 DATE 1790
1 FAMC @F1@
0 @F1@ FAM
1 HUSB @I1@
1 CHIL @I2@
0 TRLR
""")
    assert any("90 anos ao nascer" in d["issue"] for d in rep["impossible_dates"])


def test_data_da_fonte_nao_vira_data_do_nascimento(tmp_path):
    """DATE dentro de SOUR/DATA e a data da FONTE, nao a do evento."""
    caminho = escrever(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME A /B/
1 BIRT
2 DATE 1800
2 SOUR @S1@
3 DATA
4 DATE 1999
0 TRLR
""")
    texto, _ = ga.read_gedcom(caminho)
    indis, _, _ = ga.parse(texto)
    assert indis["@I1@"].birt_date == "1800"


# --------------------------------------------------------------------------- #
# Estrutura do ficheiro
# --------------------------------------------------------------------------- #
def test_conc_e_cont_sao_juntados(tmp_path):
    caminho = escrever(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME Joao Carlos de Menezes Albuquer
2 CONC que e Sousa /Placeholder/
1 BIRT
2 PLAC Freguesia X, Concelho
3 CONC  Y
0 TRLR
""")
    texto, _ = ga.read_gedcom(caminho)
    indis, _, _ = ga.parse(texto)
    assert "Albuquerque e Sousa" in indis["@I1@"].name
    assert indis["@I1@"].birt_place == "Freguesia X, Concelho Y"


def test_xref_duplicado_e_reportado(tmp_path):
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME Primeiro /B/
0 @I1@ INDI
1 NAME Segundo /B/
0 TRLR
""")
    assert len(rep["duplicate_xrefs"]) == 1
    assert rep["duplicate_xrefs"][0]["xref"] == "@I1@"


def test_utf16_e_lido_e_nao_devolve_arvore_vazia(tmp_path):
    p = tmp_path / "u16.ged"
    p.write_text("0 HEAD\n0 @I1@ INDI\n1 NAME Ana /Placeholder/\n0 TRLR\n", encoding="utf-16")
    texto, enc = ga.read_gedcom(str(p))
    indis, _, _ = ga.parse(texto)
    assert enc == "utf-16"
    assert len(indis) == 1


def test_ciclo_reporta_so_os_nos_do_ciclo(tmp_path):
    """D e descendente de A, mas nao faz parte do ciclo A -> B -> A."""
    rep = auditar(tmp_path, """0 HEAD
0 @D@ INDI
1 NAME D /B/
1 FAMC @FD@
0 @A@ INDI
1 NAME A /B/
1 FAMC @FA@
1 FAMS @FD@
1 FAMS @FB@
0 @B@ INDI
1 NAME B /B/
1 FAMC @FB@
1 FAMS @FA@
0 @FD@ FAM
1 HUSB @A@
1 CHIL @D@
0 @FA@ FAM
1 HUSB @B@
1 CHIL @A@
0 @FB@ FAM
1 HUSB @A@
1 CHIL @B@
0 TRLR
""")
    assert len(rep["ancestry_loops"]) == 1
    ciclo = set(rep["ancestry_loops"][0]["cycle"])
    assert ciclo == {"@A@", "@B@"}, "o descendente @D@ nao pertence ao ciclo"


def test_ficheiro_que_nao_e_gedcom_falha_em_vez_de_relatorio_vazio(tmp_path):
    """Relatorio vazio sobre lixo e pior que erro: parece que esta tudo bem."""
    caminho = escrever(tmp_path, "isto nao e um gedcom\nlinha qualquer\n")
    assert ga.main([caminho]) == 2


# --------------------------------------------------------------------------- #
# Issue #6
# --------------------------------------------------------------------------- #
def escrever_bytes(tmp_path, dados, nome="b.ged"):
    p = tmp_path / nome
    p.write_bytes(dados)
    return str(p)


def ler(tmp_path, dados, **kw):
    """(Leitura, indis, fams) de um GEDCOM dado em BYTES."""
    leitura = ga.read_gedcom_info(escrever_bytes(tmp_path, dados), **kw)
    indis, fams, _ = ga.parse(leitura.text)
    return leitura, indis, fams


def moji(texto):
    """UTF-8 lido como cp1252, como o Windows le: byte que o cp1252 nao define
    (0x81, 0x8D, 0x8F, 0x90, 0x9D) vira o controlo C1 do mesmo numero."""
    return "".join(bytes([b]).decode("cp1252") if b not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)
                   else chr(b) for b in texto.encode("utf-8"))


def gedcom_de_um_nome(char, nome_em_bytes):
    cabecalho = b"0 HEAD\n" + (b"1 CHAR " + char + b"\n" if char else b"")
    return cabecalho + b"0 @I1@ INDI\n1 NAME " + nome_em_bytes + b"\n0 TRLR\n"


# --------------------------------------------------------------------------- #
# 6.1 Encoding declarado no cabecalho
# --------------------------------------------------------------------------- #
def test_ansel_declarado_e_decodificado(tmp_path):
    """Antes: lido como cp1252, nome 'Jos\\xe2e /Concei\\xf0c\\xe4ao/' e nenhum aviso."""
    leitura, indis, _ = ler(tmp_path, gedcom_de_um_nome(
        b"ANSEL", b"Jos\xe2e /Concei\xf0c\xe4ao/"))
    assert leitura.encoding == "ansel"
    assert leitura.declarado == "ANSEL"
    assert leitura.avisos == []
    assert indis["@I1@"].name == "Jos\u00e9 /Concei\u00e7\u00e3o/"


@pytest.mark.parametrize("dados,esperado", [
    (b"\xa1\xe2od\xe2z", "\u0141\u00f3d\u017a"),          # slash L + agudos (exemplo da norma)
    (b"\xa2st, h\xb2j, sk\xb5g", "\u00d8st, h\u00f8j, sk\u00e6g"),
    (b"Preu\xcfen", "Preu\u00dfen"),                      # 0xCF: apendice C do GEDCOM 5.5.1
    (b"\xe8oppna h\xeaar", "\u00f6ppna h\u00e5r"),        # trema, anel
    (b"\xe2\xe3e", "\u1ebf"),                             # agudo SOBRE circunflexo: 2 diacriticos
    (b"\xf0c\xe2a", "\u00e7\u00e1"),
])
def test_ansel_tabela(dados, esperado):
    texto, anomalias = ga.decode_ansel(dados)
    assert texto == esperado
    assert anomalias == 0


def test_ansel_byte_fora_da_tabela_conta_como_anomalia():
    texto, anomalias = ga.decode_ansel(b"a\x99b\xe2\nc")
    assert texto == "a\ufffdb\ufffd\nc"
    assert anomalias == 2, "um byte sem lugar na tabela e um diacritico sem letra"


def test_cabecalho_ansel_com_conteudo_utf8_e_lido_como_utf8(tmp_path):
    """O cabecalho mente: UTF-8 valido com acentos nao e ANSEL por acaso."""
    leitura, indis, _ = ler(tmp_path, gedcom_de_um_nome(
        b"ANSEL", "Jos\u00e9 /Concei\u00e7\u00e3o/".encode("utf-8")))
    assert leitura.encoding == "utf-8-sig"
    assert indis["@I1@"].name == "Jos\u00e9 /Concei\u00e7\u00e3o/"
    assert len(leitura.avisos) == 1 and "UTF-8" in leitura.avisos[0]


def test_cabecalho_ansel_com_conteudo_cp1252_avisa_e_ensina_a_saida(tmp_path):
    """Nao da para provar que e cp1252, mas o ANSEL fica invalido: avisa."""
    dados = gedcom_de_um_nome(b"ANSEL", "Jos\u00e9 /S\u00e1/".encode("cp1252"))
    leitura, _, _ = ler(tmp_path, dados)
    assert leitura.encoding == "ansel"
    assert len(leitura.avisos) == 1
    assert "--encoding cp1252" in leitura.avisos[0]
    forcado, indis, _ = ler(tmp_path, dados, encoding="cp1252")
    assert forcado.encoding == "cp1252"
    assert indis["@I1@"].name == "Jos\u00e9 /S\u00e1/"


def test_char_ibmpc_e_lido_como_cp850_com_aviso(tmp_path):
    """Antes: cp1252, e o nome saia 'Jos\\u201a'. O IBMPC nao diz a pagina de codigo."""
    leitura, indis, _ = ler(tmp_path, gedcom_de_um_nome(
        b"IBMPC", "Jos\u00e9 /Concei\u00e7\u00e3o/".encode("cp850")))
    assert leitura.encoding == "cp850"
    assert indis["@I1@"].name == "Jos\u00e9 /Concei\u00e7\u00e3o/"
    assert len(leitura.avisos) == 1 and "IBMPC" in leitura.avisos[0]


def test_char_macintosh_e_lido_como_mac_roman(tmp_path):
    leitura, indis, _ = ler(tmp_path, gedcom_de_um_nome(
        b"MACINTOSH", "Jos\u00e9 /Concei\u00e7\u00e3o/".encode("mac_roman")))
    assert leitura.encoding == "mac_roman"
    assert indis["@I1@"].name == "Jos\u00e9 /Concei\u00e7\u00e3o/"
    assert leitura.avisos == []


@pytest.mark.parametrize("char,esperado", [(b"IBMPC", "cp850"), (b"ANSEL", "ansel")])
def test_ficheiro_so_ascii_nao_gera_aviso(tmp_path, char, esperado):
    leitura, indis, _ = ler(tmp_path, gedcom_de_um_nome(char, b"Jose /Silva/"))
    assert leitura.encoding == esperado
    assert leitura.avisos == []
    assert indis["@I1@"].name == "Jose /Silva/"


def test_char_utf8_com_bytes_invalidos_avisa(tmp_path):
    leitura, indis, _ = ler(tmp_path, gedcom_de_um_nome(
        b"UTF-8", "Jos\u00e9 /Silva/".encode("cp1252")))
    assert leitura.encoding == "cp1252"
    assert indis["@I1@"].name == "Jos\u00e9 /Silva/"
    assert len(leitura.avisos) == 1 and "UTF-8" in leitura.avisos[0]


def test_char_fora_do_head_nao_e_a_declaracao(tmp_path):
    dados = (b"0 HEAD\n0 @I1@ INDI\n1 NAME Jos\xc3\xa9 /Silva/\n1 CHAR ANSEL\n0 TRLR\n")
    leitura, indis, _ = ler(tmp_path, dados)
    assert leitura.declarado == ""
    assert indis["@I1@"].name == "Jos\u00e9 /Silva/"


@pytest.mark.parametrize("char,codec,esperado", [
    (b"", "utf-8", "utf-8-sig"),         # sem CHAR: a heuristica de sempre
    (b"", "cp1252", "cp1252"),
    (b"ANSI", "cp1252", "cp1252"),
    (b"UTF-8", "utf-8", "utf-8-sig"),
])
def test_leitura_que_ja_funcionava_nao_muda(tmp_path, char, codec, esperado):
    """Guarda: passa antes e depois."""
    caminho = escrever_bytes(tmp_path, gedcom_de_um_nome(
        char, "Jos\u00e9 /Concei\u00e7\u00e3o/".encode(codec)))
    texto, enc = ga.read_gedcom(caminho)
    assert enc == esperado
    assert "Jos\u00e9 /Concei\u00e7\u00e3o/" in texto


def test_cli_encoding_desconhecido_e_erro_e_nao_traceback(tmp_path, capsys):
    caminho = escrever_bytes(tmp_path, gedcom_de_um_nome(b"", b"A /B/"))
    assert ga.main([caminho, "--encoding", "nao-existe"]) == 2
    assert "encoding desconhecido" in capsys.readouterr().err


def test_cli_json_traz_o_declarado_e_o_aviso_vai_tambem_para_o_stderr(tmp_path, capsys):
    caminho = escrever_bytes(tmp_path, gedcom_de_um_nome(
        b"IBMPC", "Jos\u00e9 /Silva/".encode("cp850")))
    assert ga.main([caminho, "--json"]) == 0
    saida = capsys.readouterr()
    resumo = json.loads(saida.out)["summary"]
    assert resumo["encoding"] == "cp850"
    assert resumo["encoding_declared"] == "IBMPC"
    assert len(resumo["encoding_warnings"]) == 1
    assert "aviso:" in saida.err and "IBMPC" in saida.err


# --------------------------------------------------------------------------- #
# 6.2 NAME repetido
# --------------------------------------------------------------------------- #
DOIS_NOMES = """0 HEAD
0 @I1@ INDI
1 NAME Maria /Silva/
1 NAME Maria /Souza/
2 TYPE married
1 BIRT
2 DATE 1850
0 @I2@ INDI
1 NAME %s
1 BIRT
2 DATE 1850
0 TRLR
"""


def test_primeiro_name_e_o_principal(tmp_path):
    """Antes: o ULTIMO NAME vencia e o muro saia com o nome de casada."""
    caminho = escrever(tmp_path, DOIS_NOMES % "Outra /Pessoa/")
    texto, enc = ga.read_gedcom(caminho)
    indis, fams, dup = ga.parse(texto)
    assert indis["@I1@"].name == "Maria /Silva/"
    assert indis["@I1@"].alt_names == ["Maria /Souza/"]
    rep = ga.audit(indis, fams, enc, dup)
    assert {w["id"]: w["name"] for w in rep["walls"]}["@I1@"] == "Maria Silva"


@pytest.mark.parametrize("nome_do_outro", ["Maria /Silva/", "Maria /Souza/"])
def test_duplicado_e_achado_pelo_nome_principal_e_pelo_alternativo(tmp_path, nome_do_outro):
    rep = auditar(tmp_path, DOIS_NOMES % nome_do_outro)
    assert [d["ids"] for d in rep["duplicates"]] == [["@I1@", "@I2@"]]


def test_dois_names_iguais_nao_tornam_a_pessoa_duplicada_de_si_mesma(tmp_path):
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME Maria /Silva/
1 NAME Maria Silva
1 NAME MARIA /SILVA/
1 BIRT
2 DATE 1850
0 TRLR
""")
    assert rep["duplicates"] == []


def test_mesmo_par_com_dois_nomes_em_comum_e_listado_uma_vez(tmp_path):
    pessoa = "0 @I%d@ INDI\n1 NAME Maria /Silva/\n1 NAME Maria /Souza/\n1 BIRT\n2 DATE 1850\n"
    rep = auditar(tmp_path, "0 HEAD\n" + pessoa % 1 + pessoa % 2 + "0 TRLR\n")
    assert len(rep["duplicates"]) == 1


def test_conc_de_nome_alternativo_nao_cai_no_principal(tmp_path):
    caminho = escrever(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME Maria /Silva/
1 NAME Maria de Sou
2 CONC za /Albuquerque/
0 TRLR
""")
    indis, _, _ = ga.parse(ga.read_gedcom(caminho)[0])
    assert indis["@I1@"].name == "Maria /Silva/"
    assert indis["@I1@"].alt_names == ["Maria de Souza /Albuquerque/"]


# --------------------------------------------------------------------------- #
# 6.3 Mojibake
# --------------------------------------------------------------------------- #
def test_mojibake_de_maiusculas_e_apontado_com_sugestao(tmp_path):
    """Antes: 'JOS\\u00c3\\u2030' passava sem entrada nenhuma na lista."""
    certo = "JOS\u00c9 /DA CONCEI\u00c7\u00c3O/"
    rep = auditar(tmp_path, "0 HEAD\n0 @I1@ INDI\n1 NAME %s\n0 TRLR\n" % moji(certo))
    assert [(m["field"], m["suggested"]) for m in rep["mojibake"]] == [("name", certo)]


@pytest.mark.parametrize("certo", [
    "JOS\u00c9 /DA CONCEI\u00c7\u00c3O/",
    "\u00c1LVARO /\u00cdNDIO/",                    # C3 81 e C3 8D: bytes que o cp1252 nao define
    "S\u00e3o Paulo, S\u00c3O PAULO",              # minusculas e maiusculas no mesmo campo
    "Jo\u00e3o \u2013 Lisboa",                     # travessao: sequencia de 3 bytes
    "ANT\u00d4NIO, AV\u00d3 E AV\u00d4",
])
def test_fix_mojibake_recupera_o_texto(certo):
    estragado = moji(certo)
    assert estragado != certo
    assert ga.is_mojibake(estragado)
    assert ga.fix_mojibake(estragado) == certo


@pytest.mark.parametrize("texto", [
    moji("Jo\u00e3o") + " Jos\u00e9",              # parte estragada, parte certa
    moji("JOS\u00c9") + " /S\u00e1/",              # o mesmo, em maiusculas
    "JOS\u00c9 \u00abIRM\u00c3\u00bb",             # certo: aspas angulares formam um par
])
def test_texto_misto_ou_ambiguo_e_apontado_mas_nao_alterado(texto):
    """Trocar pares soltos fazia 'IRMA' (com til) entre aspas angulares virar
    'IRMu', e a troca entrava na assinatura dos duplicados."""
    assert ga.is_mojibake(texto) is True
    assert ga.fix_mojibake(texto) == texto


@pytest.mark.parametrize("texto", [
    "MARIA \u201cIRM\u00c3\u201d",      # A-til + aspas de fecho: igual ao mojibake de O circunflexo
    "S\u00e3o Jo\u00e3o, MA\u00c7\u00c3",
    "CRIST\u00c3 \u2013 NOVA",
    "JOS\u00c9 IRM\u00c3\u2020",       # cruz de obito colada ao A-til
    "Jos\u00e9 /Silva/",
])
def test_texto_legitimo_nao_e_acusado_de_mojibake(texto):
    assert ga.is_mojibake(texto) is False
    assert ga.fix_mojibake(texto) == texto


# --------------------------------------------------------------------------- #
# 6.7 CONC
# --------------------------------------------------------------------------- #
def test_conc_devolve_o_espaco_que_ficou_no_fim_do_pedaco_anterior(tmp_path):
    """Antes: 'Maria daSilva /Souza/' e 'Freguesia X,Concelho Y'."""
    caminho = escrever(tmp_path, "0 HEAD\n0 @I1@ INDI\n1 NAME Maria da \n"
                                 "2 CONC Silva /Souza/\n1 BIRT\n2 PLAC Freguesia X, \n"
                                 "3 CONC Concelho Y\n0 TRLR\n")
    indis, _, _ = ga.parse(ga.read_gedcom(caminho)[0])
    assert indis["@I1@"].name == "Maria da Silva /Souza/"
    assert indis["@I1@"].birt_place == "Freguesia X, Concelho Y"


def test_conc_sobre_valor_vazio_nao_ganha_espaco_a_frente(tmp_path):
    """Guarda: o espaco devolvido e o que separava duas palavras, nao um prefixo."""
    caminho = escrever(tmp_path, "0 HEAD\n0 @I1@ INDI\n1 NAME    \n2 CONC Maria /Silva/\n"
                                 "1 BIRT\n2 PLAC    \n3 CONC Freguesia X\n0 TRLR\n")
    indis, _, _ = ga.parse(ga.read_gedcom(caminho)[0])
    assert indis["@I1@"].name == "Maria /Silva/"
    assert indis["@I1@"].birt_place == "Freguesia X"


def test_valor_so_de_espacos_continua_a_contar_como_vazio(tmp_path):
    """Guarda: tirar o rstrip (a correcao de 'uma linha') quebrava isto."""
    rep = auditar(tmp_path, "0 HEAD\n0 @I1@ INDI\n1 NAME A /B/ \n1 SEX M  \n1 FAMC   \n"
                            "1 BIRT\n2 DATE 1850  \n2 PLAC   \n0 TRLR\n")
    assert rep["link_inconsistencies"] == []
    assert rep["walls"][0]["place_missing"] is True
    assert rep["walls"][0]["birth_date"] == "1850"
    assert [e["event"] for e in rep["empty"]["date_without_place"]] == ["BIRT"]


# --------------------------------------------------------------------------- #
# HUSB/WIFE repetido e FAMS sem reciproco
# --------------------------------------------------------------------------- #
DOIS_HUSB = """0 HEAD
0 @I1@ INDI
1 NAME Primeiro /B/
1 FAMS @F1@
0 @I2@ INDI
1 NAME Segundo /B/
1 BIRT
2 DATE 1900
1 FAMS @F1@
0 @I3@ INDI
1 NAME Filho /B/
1 BIRT
2 DATE 1895
1 FAMC @F1@
0 @F1@ FAM
1 HUSB @I1@
1 HUSB @I2@
1 CHIL @I3@
0 TRLR
"""


def test_segundo_husb_nao_apaga_o_primeiro_e_e_apontado(tmp_path):
    """Antes: o HUSB era @I2@, o @I1@ sumia e nada era dito."""
    caminho = escrever(tmp_path, DOIS_HUSB)
    texto, enc = ga.read_gedcom(caminho)
    indis, fams, dup = ga.parse(texto)
    assert fams["@F1@"].husb == "@I1@"
    assert [c for _, c, _ in fams["@F1@"].conjuges()] == ["@I1@", "@I2@"]
    rep = ga.audit(indis, fams, enc, dup)
    assert [(i["tipo"], i["indi"], i["line"]) for i in rep["link_inconsistencies"]] == [
        ("HUSB repetido na FAM", "@I2@", 17)]
    # o segundo nasceu 5 anos depois do filho, mas nao se sabe qual dos dois e o pai
    assert rep["impossible_dates"] == []
    assert ["@I2@" in d["issue"] for d in rep["suspicious_dates"]] == [True]
    assert ga.parents_of("@I3@", ga.build_child_links(indis, fams, {"link_inconsistencies": []}),
                         fams) == ["@I1@", "@I2@"]


def test_fams_sem_reciproco_e_para_familia_inexistente(tmp_path):
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME A /B/
1 FAMS @F9@
0 @I2@ INDI
1 NAME C /D/
1 FAMS @F1@
0 @F1@ FAM
0 TRLR
""")
    assert [(i["tipo"], i["indi"], i["fam"], i["line"]) for i in rep["link_inconsistencies"]] == [
        ("FAMS aponta para FAM inexistente", "@I1@", "@F9@", 4),
        ("FAMS sem HUSB/WIFE reciproco na FAM", "@I2@", "@F1@", 7)]


def test_fams_para_familia_inexistente_nao_esconde_o_orfao(tmp_path):
    rep = auditar(tmp_path, "0 HEAD\n0 @I1@ INDI\n1 FAMS @F9@\n0 @I2@ INDI\n1 NAME A /B/\n0 TRLR\n")
    assert [j["id"] for j in rep["junk_nodes"]] == ["@I1@"]


def test_pai_que_nao_existe_como_registo_nao_tira_o_filho_dos_muros(tmp_path):
    """Antes: um HUSB para um INDI inexistente bastava, e o --walls escondia o muro."""
    rep = auditar(tmp_path, """0 HEAD
0 @I1@ INDI
1 NAME Filho /B/
1 FAMC @F1@
0 @F1@ FAM
1 HUSB @INAOEXISTE@
1 CHIL @I1@
0 TRLR
""")
    assert [w["id"] for w in rep["walls"]] == ["@I1@"]


def pessoa(xref, nasc="", obito="", extra=""):
    linhas = ["0 %s INDI" % xref, "1 NAME P%s /B/" % xref.strip("@")]
    if nasc:
        linhas += ["1 BIRT", "2 DATE %s" % nasc]
    if obito:
        linhas += ["1 DEAT", "2 DATE %s" % obito]
    return "\n".join(linhas) + "\n" + extra


def gedcom(*blocos):
    return "0 HEAD\n" + "".join(blocos) + "0 TRLR\n"


# --------------------------------------------------------------------------- #
# 6.6 O que e data exata
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("data", [
    "1890", "JAN 1890", "1 JAN 1890", "12 mar 1820", "12 March 1820",
    "@#DGREGORIAN@ 1 JAN 1890", "@#DJULIAN@ 12 MAR 1620",   # calendario declarado
    "1890-05-03", "1890-05", "03/05/1890", "3.5.1890",      # ISO e numerica
    "12 Sept 1890", "3.\u00ba de maio de 1890", "3 de maio de 1890", "maio de 1890",
    "1\u00ba de mar\u00e7o de 1890", "3 mai 1890",
    "  1890  ",
])
def test_formas_exatas_continuam_exatas(data):
    """Guarda contra o 'tudo o que nao for [dia] MES ano e aproximado'."""
    assert ga.date_is_approximate(data) is False


@pytest.mark.parametrize("data", [
    "ABT 1890", "abt 1890", "BEF 1900", "AFT 1900", "EST 1890", "CAL 1890",
    "BET 1880 AND 1890", "FROM 1880 TO 1890", "INT 1890 (por volta da guerra)",
    "c. 1890", "ca. 1890", "c.1890", "cerca de 1890", "circa 1890", "aprox. 1890",
    "antes de 1890", "depois de 1890", "entre 1880 e 1890", "(entre 1880 e 1890)",
    "1890?", "~1890", "1699/00", "@#DHEBREW@ 5 TSH 5610", "inverno de 1890",
    "03/05-1900", "03.05/1900", "1890-95", "c1900", "1890aprox",
])
def test_o_que_nao_e_forma_exata_e_aproximado(data):
    assert ga.date_is_approximate(data) is True


def test_data_vazia_nao_e_aproximada():
    assert ga.date_is_approximate("") is False
    assert ga.date_is_approximate("   ") is False


def test_ano_de_outro_calendario_nao_e_comparado():
    assert ga.parse_year("@#DHEBREW@ 5 TSH 5610") is None
    assert ga.parse_year("@#DJULIAN@ 12 MAR 1620") == 1620
    assert ga.parse_year("1890-05-03") == 1890
    assert ga.parse_year("03/05/1890") == 1890


def test_qualificador_em_portugues_vira_suspeita_e_nao_impossibilidade(tmp_path):
    """Antes: 'idade ao morrer implausivel (119 anos)' em impossible_dates."""
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", "cerca de 1780", "c. 1899")))
    assert rep["impossible_dates"] == []
    assert len(rep["suspicious_dates"]) == 1
    assert "119 anos" in rep["suspicious_dates"][0]["issue"]


@pytest.mark.parametrize("nasc,obito", [
    ("1900-05-03", "1890-01-02"),
    ("3 de maio de 1900", "2 de janeiro de 1890"),
    ("@#DJULIAN@ 3 MAY 1900", "2 JAN 1890"),
])
def test_data_exata_noutro_formato_continua_a_sustentar_impossibilidade(tmp_path, nasc, obito):
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", nasc, obito)))
    assert len(rep["impossible_dates"]) == 1
    assert rep["suspicious_dates"] == []


# --------------------------------------------------------------------------- #
# 6.4 birt_as_death respeita a data aproximada
# --------------------------------------------------------------------------- #
def test_bef_contra_obito_anterior_nao_e_campo_trocado(tmp_path):
    """Antes: 'BIRT (1900) > DEAT (1890); campos possivelmente trocados'."""
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", "BEF 1900", "1890")))
    assert rep["birt_as_death"] == []
    assert len(rep["suspicious_dates"]) == 1, "a suspeita continua registada"


FAMILIA = ("0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n%s")


def test_nascimento_aproximado_do_pai_nao_vira_data_de_obito(tmp_path):
    """Antes: 'BIRT (1900) posterior ao filho mais velho (1870)' com ABT."""
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "ABT 1900", extra="1 FAMS @F1@\n"),
        pessoa("@I2@", "1870", extra="1 FAMC @F1@\n"),
        FAMILIA % ""))
    assert rep["birt_as_death"] == []
    assert len(rep["suspicious_dates"]) == 1, "fica em suspeitas, pela idade do pai"


def test_filho_de_data_aproximada_nao_esconde_o_de_data_exata(tmp_path):
    """Antes: so o minimo era guardado, e o minimo era o ano aproximado (1860)."""
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "1900", extra="1 FAMS @F1@\n"),
        pessoa("@I2@", "ABT 1860", extra="1 FAMC @F1@\n"),
        pessoa("@I3@", "1880", extra="1 FAMC @F1@\n"),
        FAMILIA % "1 CHIL @I3@\n"))
    assert [b["earliest_child_birth"] for b in rep["birt_as_death"]] == [1880]


# --------------------------------------------------------------------------- #
# 6.5 Adocao, por genitor
# --------------------------------------------------------------------------- #
def familia_adotiva(marca_no_chil="", marca_no_filho="", com_famc=True, filho="1890"):
    """Pai @I1@ (n. 1900), mae @I3@ (n. 1885), filho @I2@ (n. 1890 por omissao)."""
    return gedcom(
        pessoa("@I1@", "1900", extra="1 FAMS @F1@\n"),
        pessoa("@I3@", "1885", extra="1 FAMS @F1@\n"),
        pessoa("@I2@", filho, extra=("1 FAMC @F1@\n" if com_famc else "") + marca_no_filho),
        "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I3@\n1 CHIL @I2@\n" + marca_no_chil)


def genitores_acusados(rep):
    return sorted(x for d in rep["impossible_dates"] for x in ("@I1@", "@I3@")
                  if x in d["issue"])


def test_sem_marca_de_adocao_os_dois_genitores_sao_conferidos(tmp_path):
    """Guarda: passa antes e depois."""
    rep = auditar(tmp_path, familia_adotiva())
    assert genitores_acusados(rep) == ["@I1@", "@I3@"]
    rep = auditar(tmp_path, familia_adotiva(filho="1870"))
    assert [b["id"] for b in rep["birt_as_death"]] == ["@I1@", "@I3@"]


@pytest.mark.parametrize("marcas", [
    {"marca_no_chil": "2 _FREL Adopted\n2 _MREL Adopted\n"},
    {"marca_no_chil": "2 _FREL Adopted\n2 _MREL Adopted\n", "com_famc": False},
    {"marca_no_filho": "2 _FREL Adopted\n2 _MREL Step\n"},          # sob o FAMC do INDI
    {"marca_no_filho": "1 ADOP\n2 DATE 1895\n2 FAMC @F1@\n3 ADOP BOTH\n"},
    {"marca_no_filho": "1 ADOP\n2 FAMC @F1@\n"},                    # sem dizer qual: os dois
    {"marca_no_filho": "1 ADOP\n2 FAMC @F1@\n3 ADOP HUSB\n"        # um evento por genitor
                       "1 ADOP\n2 FAMC @F1@\n3 ADOP WIFE\n"},
    {"marca_no_filho": "2 PEDI adopted\n1 FAMC @F1@\n"},           # FAMC repetido, sem PEDI
    {"marca_no_filho": "1 FAMC @F1@\n2 PEDI adopted\n"},           # e na outra ordem
])
def test_adotado_pelos_dois_nao_gera_data_impossivel(tmp_path, marcas):
    """Antes: 'filho nasce -10 ano(s) depois do pai/mae @I1@'."""
    rep = auditar(tmp_path, familia_adotiva(filho="1870", **marcas))
    assert rep["impossible_dates"] == []
    assert rep["birt_as_death"] == []
    assert "@I2@" not in {w["id"] for w in rep["walls"]}, "adotado tem pais"


@pytest.mark.parametrize("marcas", [
    {"marca_no_chil": "2 _FREL Adopted\n2 _MREL Natural\n"},
    {"marca_no_filho": "1 ADOP\n2 FAMC @F1@\n3 ADOP HUSB\n"},
    # o PEDI fala da familia; o _MREL diz que a mae e a de nascimento
    {"marca_no_filho": "2 PEDI adopted\n2 _FREL Adopted\n2 _MREL Natural\n"},
])
def test_adotado_so_pelo_pai_mantem_a_conferencia_da_mae_biologica(tmp_path, marcas):
    """A mae nasceu 5 anos antes do filho: isso continua a ser apontado."""
    rep = auditar(tmp_path, familia_adotiva(**marcas))
    assert genitores_acusados(rep) == ["@I3@"]


def test_adotivo_mais_novo_nao_ganha_birt_que_parece_obito(tmp_path):
    """Antes: 'BIRT (1900) posterior ao filho mais velho (1870)' no pai adotivo."""
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "1900", extra="1 FAMS @F1@\n"),
        pessoa("@I2@", "1870", extra="1 FAMC @F1@\n"),
        "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n2 _FREL Adopted\n"))
    assert rep["birt_as_death"] == []
    assert rep["impossible_dates"] == []


def test_pedi_other_do_gedcom7_fica_fora_do_teste_biologico(tmp_path):
    rep = auditar(tmp_path, familia_adotiva(marca_no_filho="2 PEDI OTHER\n"))
    assert rep["impossible_dates"] == []


# --------------------------------------------------------------------------- #
# Batismo (CHR/BAPM) nao e nascimento (BIRT)
# --------------------------------------------------------------------------- #
def test_chr_antes_do_birt_nao_vira_data_de_nascimento(tmp_path):
    """Antes: birt_date ficava com '10 JAN 1850', a data do batismo."""
    caminho = escrever(tmp_path, gedcom(
        "0 @I1@ INDI\n1 NAME A /B/\n1 CHR\n2 DATE 10 JAN 1850\n2 PLAC Freguesia X\n"
        "1 BIRT\n2 DATE 1 JAN 1850\n"))
    indis, _, _ = ga.parse(ga.read_gedcom(caminho)[0])
    i = indis["@I1@"]
    assert (i.birt_date, i.birt_place) == ("1 JAN 1850", "")
    assert (i.bapt_date, i.bapt_place, i.bapt_tag) == ("10 JAN 1850", "Freguesia X", "CHR")


def test_muro_so_com_batismo_mostra_batismo_e_nao_nascimento(tmp_path, capsys):
    """Antes: a data do batismo saia em birth_date e como 'n.' na lista."""
    caminho = escrever(tmp_path, gedcom(
        "0 @I1@ INDI\n1 NAME A /B/\n1 BAPM\n2 DATE 10 JAN 1850\n2 PLAC Freguesia X\n"))
    rep = auditar(tmp_path, open(caminho, encoding="utf-8").read())
    w = rep["walls"][0]
    assert (w["birth_date"], w["birth_place"]) == ("", "")
    assert (w["baptism_date"], w["baptism_place"]) == ("10 JAN 1850", "Freguesia X")
    assert w["place_missing"] is False, "o lugar do batismo diz onde procurar"
    assert ga.main([caminho, "--walls"]) == 0
    saida = capsys.readouterr().out
    assert "bat. 10 JAN 1850" in saida and "n. 10 JAN" not in saida


def test_data_de_um_evento_nao_se_junta_ao_lugar_do_outro(tmp_path):
    """Antes: BIRT com data e CHR com lugar passavam por 'evento completo'."""
    rep = auditar(tmp_path, gedcom(
        "0 @I1@ INDI\n1 NAME A /B/\n1 BIRT\n2 DATE 1850\n1 CHR\n2 DATE 1850\n"
        "2 PLAC Freguesia X\n0 @I2@ INDI\n1 NAME C /D/\n1 CHR\n2 DATE 1851\n"))
    assert [(e["id"], e["event"]) for e in rep["empty"]["date_without_place"]] == [
        ("@I1@", "BIRT"), ("@I2@", "CHR")]


def test_data_da_fonte_nao_preenche_evento_sem_data(tmp_path):
    """Guarda. O teste antigo deste ponto passava mesmo sem a protecao de nivel,
    porque a data do evento vinha antes e 'o primeiro vale' ja barrava a outra."""
    caminho = escrever(tmp_path, gedcom(
        "0 @I1@ INDI\n1 NAME A /B/\n1 BIRT\n2 SOUR @S1@\n3 DATA\n4 DATE 1999\n"
        "1 CHR\n2 SOUR @S1@\n3 DATA\n4 DATE 1998\n"))
    indis, _, _ = ga.parse(ga.read_gedcom(caminho)[0])
    assert (indis["@I1@"].birt_date, indis["@I1@"].bapt_date) == ("", "")


def test_batismo_depois_do_obito_e_impossivel(tmp_path):
    rep = auditar(tmp_path, gedcom(
        "0 @I1@ INDI\n1 NAME A /B/\n1 CHR\n2 DATE 1900\n1 DEAT\n2 DATE 1890\n"))
    assert [d["issue"] for d in rep["impossible_dates"]] == ["batismo depois do obito"]
    assert rep["impossible_dates"][0]["birth_is_baptism"] is True
    assert rep["birt_as_death"] == [], "nao ha BIRT nenhum para parecer obito"


def bat(xref, ano, extra=""):
    return "0 %s INDI\n1 NAME P /B/\n1 CHR\n2 DATE %s\n%s" % (xref, ano, extra)


@pytest.mark.parametrize("pai,filho,onde", [
    # filho batizado 5 anos depois de o pai NASCER: nasceu ainda antes. Impossivel.
    (pessoa("@I1@", "1800", extra="1 FAMS @F1@\n"), bat("@I2@", "1805", "1 FAMC @F1@\n"),
     "impossible_dates"),
    # filho nascido 5 anos depois do BATISMO do pai, que pode ter sido em adulto.
    (bat("@I1@", "1800", "1 FAMS @F1@\n"), pessoa("@I2@", "1805", extra="1 FAMC @F1@\n"),
     "suspicious_dates"),
    # filho BATIZADO 90 anos depois de o pai nascer: pode ter sido batizado tarde.
    (pessoa("@I1@", "1700", extra="1 FAMS @F1@\n"), bat("@I2@", "1790", "1 FAMC @F1@\n"),
     "suspicious_dates"),
    # filho nascido 90 anos depois do batismo do pai: o pai era ainda mais velho.
    (bat("@I1@", "1700", "1 FAMS @F1@\n"), pessoa("@I2@", "1790", extra="1 FAMC @F1@\n"),
     "impossible_dates"),
])
def test_batismo_so_sustenta_impossibilidade_quando_aperta_a_conta(tmp_path, pai, filho, onde):
    rep = auditar(tmp_path, gedcom(pai, filho, "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n"))
    outro = "suspicious_dates" if onde == "impossible_dates" else "impossible_dates"
    assert len(rep[onde]) == 1 and rep[outro] == []
    if onde == "suspicious_dates":
        assert "batismo" in rep[onde][0]["issue"]


def test_duplicado_continua_a_ser_achado_pelo_ano_do_batismo(tmp_path):
    """Guarda: quem so tem batismo nao pode sair da conferencia de duplicados."""
    um = "0 @I%d@ INDI\n1 NAME Maria /Silva/\n1 CHR\n2 DATE 3 MAR 1850\n"
    outro_ano = "0 @I3@ INDI\n1 NAME Maria /Silva/\n1 CHR\n2 DATE 3 MAR 1851\n"
    rep = auditar(tmp_path, gedcom(um % 1, um % 2, outro_ano))
    assert [(d["ids"], d["birth_year"]) for d in rep["duplicates"]] == [(["@I1@", "@I2@"], 1850)]


# --------------------------------------------------------------------------- #
# Casos da revisao adversarial do plano
# --------------------------------------------------------------------------- #
def test_diacritico_sem_letra_nao_acentua_a_letra_anterior():
    """O NFC colava o acento solto ao 'a' que vinha ANTES dele."""
    assert ga.decode_ansel(b"a\xe2\ne\xe2") == ("a\ufffd\ne\ufffd", 2)


def test_ansel_dois_diacriticos_de_baixo_ficam_na_ordem_do_ficheiro():
    """De cima para baixo, o primeiro sinal de baixo e o mais perto da letra."""
    assert ga.decode_ansel(b"\xf2\xf6x")[0] == "x\u0323\u0332"


def test_char_sem_head_nao_e_declaracao():
    assert ga.declared_charset(b"1 CHAR ANSEL\n0 @I1@ INDI\n") == ""
    assert ga.declared_charset(b"\xef\xbb\xbf0 HEAD\n1 CHAR ANSEL\n") == "ANSEL"


@pytest.mark.parametrize("inicio", [b"0 HEAD\n1 CHAR UTF-8\n", b"\xef\xbb\xbf0 HEAD\n"])
def test_utf8_declarado_e_valido_nunca_e_lido_como_cp1252(tmp_path, inicio):
    """A heuristica preferia o cp1252 e o aviso dizia haver bytes invalidos."""
    leitura, _, _ = ler(tmp_path, inicio + b"0 @I1@ INDI\n1 NAME \xc3\x83\xc2\x89\n")
    assert (leitura.encoding, leitura.avisos) == ("utf-8-sig", [])


def test_utf16_com_cabecalho_que_diz_outra_coisa_avisa(tmp_path):
    dados = "0 HEAD\n1 CHAR %s\n0 @I1@ INDI\n1 NAME Jos\u00e9 /B/\n"
    leitura, indis, _ = ler(tmp_path, (dados % "ANSEL").encode("utf-16"))
    assert (leitura.encoding, leitura.declarado) == ("utf-16", "ANSEL")
    assert len(leitura.avisos) == 1 and "UTF-16" in leitura.avisos[0]
    assert indis["@I1@"].name == "Jos\u00e9 /B/"
    leitura, _, _ = ler(tmp_path, (dados % "UNICODE").encode("utf-16"))
    assert leitura.avisos == []
    leitura, _, _ = ler(tmp_path, (dados % "ANSEL").encode("utf-16"), encoding="utf-16")
    assert leitura.declarado == "ANSEL"


def test_continuacao_vazia_nao_deixa_espaco_nem_preenche_o_lugar(tmp_path):
    rep = auditar(tmp_path, gedcom("0 @I1@ INDI\n1 NAME Maria \n2 CONC\n1 BIRT\n2 DATE 1850\n"
                                   "2 PLAC\n3 CONT\n"))
    assert rep["walls"][0]["place_missing"] is True
    assert [e["event"] for e in rep["empty"]["date_without_place"]] == ["BIRT"]
    indis, _, _ = ga.parse("0 @I1@ INDI\n1 NAME Maria \n2 CONC\n2 CONC da Silva\n"
                           "0 @I2@ INDI\n1 NAME Ana \n2 CONC\n")
    assert [i.name for i in indis.values()] == ["Maria da Silva", "Ana"]


def test_primeiro_name_vazio_nao_conta_como_preferido():
    indis, _, _ = ga.parse("0 @I1@ INDI\n1 NAME\n1 NAME Maria /Souza/\n1 NAME\n")
    assert (indis["@I1@"].name, indis["@I1@"].alt_names) == ("Maria /Souza/", [])


def test_ordem_posicional_das_dataclasses_nao_mudou():
    """Campo novo no meio deslocava os dados de quem constroi por posicao."""
    ind = ga.Indi("@I@", 1, "Maria", "F", "1850")
    assert (ind.sex, ind.birt_date) == ("F", "1850")
    assert ga.Fam("@F@", 1, "@P@", "@M@", [("@C@", 5)]).chil == [("@C@", 5)]


def test_vinculo_disproven_repetido_continua_refutado(tmp_path):
    """O segundo FAMC, sem STAT, ressuscitava o vinculo; e a repeticao calava."""
    rep = auditar(tmp_path, familia_adotiva(marca_no_filho="2 STAT disproven\n1 FAMC @F1@\n"))
    assert "@I2@" in {w["id"] for w in rep["walls"]}
    assert [i["tipo"] for i in rep["link_inconsistencies"]] == ["FAMC repetido para a mesma FAM"]


@pytest.mark.parametrize("no_filho,na_familia", [("Natural", "Adopted"), ("Adopted", "Natural")])
def test_filiacao_contraditoria_e_apontada_e_nao_acusa(tmp_path, no_filho, na_familia):
    rep = auditar(tmp_path, familia_adotiva(
        marca_no_filho="2 _FREL %s\n" % no_filho, marca_no_chil="2 _FREL %s\n" % na_familia))
    assert genitores_acusados(rep) == ["@I3@"]
    assert [i["tipo"] for i in rep["link_inconsistencies"]] == ["_FREL contraditorio (FAMC x CHIL)"]


@pytest.mark.parametrize("marca", [
    "2 NOTE importado\n3 _FREL Adopted\n",                        # nao e filho direto do FAMC
    "1 ADOP\n2 FAMC @F1@\n3 ADOP WIFE\n2 NOTE x\n3 ADOP HUSB\n",  # o ultimo e da NOTE
])
def test_marca_dentro_de_nota_nao_muda_a_filiacao(tmp_path, marca):
    assert "@I1@" in genitores_acusados(auditar(tmp_path, familia_adotiva(marca_no_filho=marca)))


def test_parents_of_so_biologicos_filtra_por_genitor():
    indis, fams, _ = ga.parse(familia_adotiva(marca_no_chil="2 _FREL Adopted\n2 _MREL Natural\n"))
    links = ga.build_child_links(indis, fams, {"link_inconsistencies": []})
    assert ga.parents_of("@I2@", links, fams, so_biologicos=True) == ["@I3@"]
    assert ga.parents_of("@I2@", links, fams) == ["@I1@", "@I3@"]


def test_mesmo_husb_duas_vezes_acusa_uma_vez_so(tmp_path):
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "1900", extra="1 FAMS @F1@\n"),
        pessoa("@I2@", "1895", extra="1 FAMC @F1@\n"),
        "0 @F1@ FAM\n1 HUSB @I1@\n1 HUSB @I1@\n1 CHIL @I2@\n"))
    assert len(rep["impossible_dates"]) == 1 and rep["suspicious_dates"] == []
    assert [i["tipo"] for i in rep["link_inconsistencies"]] == ["HUSB repetido na FAM"]


def test_husb_inexistente_traz_a_linha_do_proprio_husb(tmp_path):
    rep = auditar(tmp_path, "0 HEAD\n0 @F1@ FAM\n1 MARR\n1 HUSB @INAOEXISTE@\n0 TRLR\n")
    assert [i["line"] for i in rep["link_inconsistencies"]] == [4]


def test_conjuge_conhecido_so_pela_familia_nao_e_orfao(tmp_path):
    rep = auditar(tmp_path, gedcom("0 @I1@ INDI\n1 FAMS @F9@\n0 @F1@ FAM\n1 HUSB @I1@\n"))
    assert rep["junk_nodes"] == []


def test_batismo_depois_do_obito_e_apontado_mesmo_havendo_birt(tmp_path):
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", "1850", "1890", "1 CHR\n2 DATE 1900\n")))
    assert [d["issue"] for d in rep["impossible_dates"]] == ["batismo depois do obito"]


def test_birt_ilegivel_nao_esconde_o_batismo(tmp_path):
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", "desconhecido", "1840", "1 CHR\n2 DATE 1850\n")))
    assert [d["issue"] for d in rep["impossible_dates"]] == ["batismo depois do obito"]
    assert rep["walls"][0]["birth_date"] == "desconhecido"
    # aqui o resultado depende de a referencia passar para o batismo
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", "desconhecido", "1917", "1 CHR\n2 DATE 1800\n")))
    assert [d["birth_is_baptism"] for d in rep["impossible_dates"]] == [True]


def test_data_e_lugar_vem_da_mesma_ocorrencia_do_evento():
    """CHR com data e BAPM com lugar nao fazem um batismo completo."""
    indis, _, _ = ga.parse(
        "0 @I1@ INDI\n1 CHR\n2 DATE 1850\n1 BAPM\n2 PLAC Lisboa\n"
        "1 BIRT\n2 PLAC Porto\n1 BIRT\n2 DATE 1849\n1 DEAT\n1 DEAT\n2 PLAC Braga\n")
    i = indis["@I1@"]
    assert (i.bapt_tag, i.bapt_date, i.bapt_place) == ("CHR", "1850", "")
    assert (i.birt_date, i.birt_place, i.birt_lineno) == ("1849", "", 8)
    assert (i.deat_date, i.deat_place) == ("", "Braga")


def test_relatorio_poe_cada_lugar_junto_da_sua_data(tmp_path, capsys):
    caminho = escrever(tmp_path, gedcom(
        pessoa("@I1@", "1845", extra="1 CHR\n2 DATE 1850\n2 PLAC Lisboa\n")))
    for opcoes in ([], ["--walls"]):
        assert ga.main([caminho] + opcoes) == 0
        assert "n. 1845  bat. 1850  Lisboa" in capsys.readouterr().out


def test_mojibake_no_lugar_do_batismo_e_apontado(tmp_path):
    certo = "S\u00e3o Paulo"
    rep = auditar(tmp_path, gedcom(
        "0 @I1@ INDI\n1 NAME A /B/\n1 CHR\n2 PLAC %s\n" % moji(certo)))
    assert [(m["field"], m["suggested"]) for m in rep["mojibake"]] == [("baptism_place", certo)]


@pytest.mark.parametrize("obito,onde", [("31 DEC 1899", None),
                                        ("31 DEC 1890", "impossible_dates")])
def test_um_ano_entre_calendarios_diferentes_nao_prova_a_ordem(tmp_path, obito, onde):
    """31 DEC 1899 juliano e 12 JAN 1900: nasceu a 1 e morreu a 12, e nada ha a apontar."""
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "@#DGREGORIAN@ 1 JAN 1900", "@#DJULIAN@ " + obito)))
    assert [len(rep[s]) for s in ("impossible_dates", "suspicious_dates")] == (
        [1, 0] if onde else [0, 0])
    assert len(rep["birt_as_death"]) == (1 if onde else 0)


def test_ano_colado_ao_qualificador_vira_suspeita_e_nao_some(tmp_path):
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", "c1900", "1890")))
    assert len(rep["suspicious_dates"]) == 1 and rep["impossible_dates"] == []


def test_filho_mais_velho_por_batismo_vem_identificado(tmp_path):
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", "1900", extra="1 FAMS @F1@\n"),
                                   bat("@I2@", "1870", "1 FAMC @F1@\n"), FAMILIA % ""))
    achado = rep["birt_as_death"][0]
    assert (achado["earliest_child_birth"], achado["earliest_child_is_baptism"]) == (1870, True)
    assert "batismo" in achado["reasons"][0]


# --------------------------------------------------------------------------- #
# Casos da revisao adversarial do codigo
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("marcas", [
    {"marca_no_filho": "2 PEDI OTHER\n2 _FREL Natural\n2 _MREL Natural\n"},
    {"marca_no_filho": "2 PEDI OTHER\n2 PEDI adopted\n2 _FREL Natural\n2 _MREL Natural\n"},
    {"marca_no_filho": "2 PEDI adopted\n2 PEDI OTHER\n2 _FREL Natural\n2 _MREL Natural\n"},
    {"marca_no_filho": "2 PEDI OTHER\n", "marca_no_chil": "2 _FREL Natural\n2 _MREL Natural\n"},
])
def test_pedi_other_nao_volta_ao_teste_por_causa_do_frel(tmp_path, marcas):
    rep = auditar(tmp_path, familia_adotiva(filho="1870", **marcas))
    assert rep["impossible_dates"] == rep["birt_as_death"] == []


@pytest.mark.parametrize("nasc_pai,onde,n", [("@#DJULIAN@ 31 DEC 1899", "suspicious_dates", 0),
                                             ("@#DJULIAN@ 31 DEC 1898", "impossible_dates", 2)])
def test_limite_de_idade_passado_por_um_ano_entre_calendarios(tmp_path, nasc_pai, onde, n):
    """31 DEC 1899 juliano e 12 JAN 1900: 70 e 115 anos, e nao 71 e 116. A conta ve
    o dia nos dois calendarios, e por isso o que passa do limite e impossivel."""
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", nasc_pai, "20 JAN 2015", "1 FAMS @F1@\n"),
        pessoa("@I2@", "20 JAN 1970", extra="1 FAMC @F1@\n"), FAMILIA % ""))
    assert len(rep[onde]) == n
    assert len(rep["impossible_dates"]) + len(rep["suspicious_dates"]) == n


def test_birt_aproximado_nao_esconde_o_que_o_batismo_prova(tmp_path):
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", "BEF 1806", "1917", "1 CHR\n2 DATE 1800\n")))
    assert [d["birth"] for d in rep["impossible_dates"]] == ["1800"]
    assert rep["suspicious_dates"] == []


def test_batismo_exato_do_pai_prova_a_idade_e_o_do_filho_a_data_trocada(tmp_path):
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "BEF 1806", extra="1 CHR\n2 DATE 1800\n1 FAMS @F1@\n"),
        pessoa("@I2@", "1875", extra="1 FAMC @F1@\n"), FAMILIA % ""))
    assert [d["parent_birth_is_baptism"] for d in rep["impossible_dates"]] == [True]
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "1900", extra="1 FAMS @F1@\n"),
        pessoa("@I2@", "ABT 1870", extra="1 CHR\n2 DATE 1870\n1 FAMC @F1@\n"), FAMILIA % ""))
    assert [b["earliest_child_is_baptism"] for b in rep["birt_as_death"]] == [True]
    assert len(rep["impossible_dates"]) == 1 and rep["suspicious_dates"] == []


def test_batismo_de_adulto_nao_cria_suspeita_quando_ha_birt(tmp_path):
    """O batismo de quem tem BIRT so entra se provar alguma coisa."""
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "ABT 1850", extra="1 BAPM\n2 DATE 1875\n1 FAMS @F1@\n"),
        pessoa("@I2@", "1880", extra="1 FAMC @F1@\n"), FAMILIA % ""))
    assert rep["impossible_dates"] == rep["suspicious_dates"] == []


@pytest.mark.parametrize("stats", ["2 STAT disproven\n2 STAT proven\n",
                                   "2 STAT proven\n2 STAT disproven\n"])
def test_stat_repetido_no_mesmo_vinculo_continua_refutado(tmp_path, stats):
    rep = auditar(tmp_path, familia_adotiva(marca_no_filho=stats, filho="1870"))
    assert rep["impossible_dates"] == rep["birt_as_death"] == []
    assert "@I2@" in {w["id"] for w in rep["walls"]}
    assert [i["tipo"] for i in rep["link_inconsistencies"]] == [
        "STAT contraditorio no mesmo vinculo"]


@pytest.mark.parametrize("certo", ["\u00c5sa /Lund/", "Norra \u00c5", "Pra\u00e7a \u00e0"])
def test_metade_de_letra_que_parece_quebra_ou_espaco_nao_se_perde(tmp_path, certo):
    """U+0085 e quebra de linha para o str.splitlines(), e espaco para o rstrip."""
    estragado = certo.encode("utf-8").decode("latin-1")
    rep = auditar(tmp_path, gedcom("0 @I1@ INDI\n1 NAME A /B/\n1 BIRT\n2 PLAC %s\n" % estragado))
    assert [(m["raw"], m["suggested"]) for m in rep["mojibake"]] == [(estragado, certo)]


def test_mojibake_no_nome_alternativo_e_apontado(tmp_path):
    certo = "Maria /Concei\u00e7\u00e3o/"
    rep = auditar(tmp_path, gedcom("0 @I1@ INDI\n1 NAME Maria /Silva/\n1 NAME %s\n" % moji(certo)))
    assert [(m["field"], m["suggested"]) for m in rep["mojibake"]] == [("alt_name", certo)]


@pytest.mark.parametrize("vazio", ["1 NAME\n2 CONT\n", "1 NAME //\n"])
def test_nome_sem_conteudo_nao_vence_o_verdadeiro(vazio):
    indis, _, _ = ga.parse("0 @I1@ INDI\n%s1 NAME Maria /Silva/\n" % vazio)
    assert (indis["@I1@"].name, indis["@I1@"].alt_names) == ("Maria /Silva/", [])


@pytest.mark.parametrize("data", ["00/00/1900", "99/99/1900", "31 FEB 1900", "31 de abril de 1900",
                                  "1900-05-99", "0 JAN 1900", "29 FEB 1901",
                                  "@#DGREGORIAN@ 29 FEB 1900", "3 MA\u0130O 1900"])
def test_dia_ou_mes_que_nao_existe_so_levanta_suspeita(tmp_path, data):
    rep = auditar(tmp_path, gedcom(pessoa("@I1@", data, "1890")))
    assert rep["impossible_dates"] == rep["birt_as_death"] == []
    assert len(rep["suspicious_dates"]) == 1


@pytest.mark.parametrize("data", ["29 FEB 1900", "13/05/1900", "05/13/1900",
                                  "@#DGREGORIAN@ 3 de maio de 1900"])
def test_datas_que_existem_continuam_exatas(data):
    assert ga.date_is_approximate(data) is False


def test_duas_auditorias_do_mesmo_ficheiro_dao_o_mesmo_relatorio():
    """A juncao gravava no INDI a relacao da FAM, e a segunda ja nao a via."""
    indis, fams, dup = ga.parse(familia_adotiva(marca_no_filho="2 _FREL Natural\n",
                                                marca_no_chil="2 _FREL Adopted\n"))
    primeiro = ga.audit(indis, fams, "utf-8", dup)
    assert "_FREL contraditorio (FAMC x CHIL)" in {
        i["tipo"] for i in primeiro["link_inconsistencies"]}
    assert ga.audit(indis, fams, "utf-8", dup) == primeiro


@pytest.mark.parametrize("papeis", [("BOTH", "WIFE"), ("WIFE", "BOTH"), ("HUSB", "WIFE")])
def test_dois_papeis_no_mesmo_evento_adop_somam_se(tmp_path, papeis):
    rep = auditar(tmp_path, familia_adotiva(
        filho="1870", marca_no_filho="1 ADOP\n2 FAMC @F1@\n3 ADOP %s\n3 ADOP %s\n" % papeis))
    assert rep["impossible_dates"] == rep["birt_as_death"] == []
    assert [i["tipo"] for i in rep["link_inconsistencies"]] == [
        "ADOP contraditorio no mesmo vinculo"]


def test_casamento_vem_de_uma_ocorrencia_so():
    _, fams, _ = ga.parse("0 @F1@ FAM\n1 MARR\n2 PLAC Porto\n1 MARR\n2 DATE 1900\n"
                          "2 PLAC Lis\n3 CONC boa\n")
    assert (fams["@F1@"].marr_date, fams["@F1@"].marr_place) == ("1900", "Lisboa")


@pytest.mark.parametrize("declarado,nome,n", [("ASCII", "Jos\u00e9", 1), ("ASCII", "Jose", 0),
                                              ("UNICODE", "Jose", 1), ("ANSEL", "Jos\u00e9", 1),
                                              ("UTF-8", "Jos\u00e9", 0)])
def test_bom_utf8_contra_o_cabecalho_avisa(tmp_path, declarado, nome, n):
    dados = "0 HEAD\n1 CHAR %s\n0 @I1@ INDI\n1 NAME %s\n" % (declarado, nome)
    leitura, _, _ = ler(tmp_path, dados.encode("utf-8-sig"))
    assert (leitura.encoding, len(leitura.avisos)) == ("utf-8-sig", n)


def test_bom_utf8_com_conteudo_cp1252_avisa_e_nao_suja_o_texto(tmp_path):
    dados = b"\xef\xbb\xbf0 HEAD\n1 CHAR ANSI\n0 @I1@ INDI\n1 NAME Jos\xe9\n"
    leitura, indis, _ = ler(tmp_path, dados)
    assert (leitura.encoding, indis["@I1@"].name) == ("cp1252", "Jos\u00e9")
    assert leitura.text.startswith("0 HEAD")
    assert len(leitura.avisos) == 1 and "BOM" in leitura.avisos[0]


@pytest.mark.parametrize("metade,certo", [("\u0085", "Norra \u00c5"), ("\u00a0", "Norra \u00e0")])
def test_metade_de_letra_sozinha_num_conc_nao_se_perde(metade, certo):
    indis, _, _ = ga.parse("0 @I1@ INDI\n1 NAME Norra \u00c3\n2 CONC %s\n" % metade)
    assert ga.fix_mojibake(indis["@I1@"].name) == certo


@pytest.mark.parametrize("ordem", [("@#DJULIAN@ 1900", "1900"), ("1900", "@#DJULIAN@ 1900")])
def test_filhos_do_mesmo_ano_nao_dependem_da_ordem(tmp_path, ordem):
    rep = auditar(tmp_path, gedcom(
        pessoa("@I1@", "1912", extra="1 FAMS @F1@\n"),
        pessoa("@I2@", ordem[0], extra="1 FAMC @F1@\n"),
        pessoa("@I3@", ordem[1], extra="1 FAMC @F1@\n"), FAMILIA % "1 CHIL @I3@\n"))
    assert [b["id"] for b in rep["birt_as_death"]] == ["@I1@"]


@pytest.mark.parametrize("linha", ["2 CONT \u00a0", "2 CONC \u00a0", "2 CONC \u0085"])
def test_espaco_inseparavel_no_fim_nao_impede_a_correcao(tmp_path, linha):
    """A metade de letra guardada num CONC nao pode estragar um nome ja inteiro."""
    rep = auditar(tmp_path, gedcom("0 @I1@ INDI\n1 NAME JOS\u00c3\u2030\n%s\n" % linha))
    assert [m["suggested"] for m in rep["mojibake"]] == ["JOS\u00c9"]


def test_lugar_so_com_espaco_inseparavel_nao_esconde_o_seguinte():
    lugar = "2 PLAC\n3 CONC \u00a0\n2 PLAC Porto\n"
    indis, fams, _ = ga.parse("0 @I1@ INDI\n1 BIRT\n2 DATE 1900\n" + lugar
                              + "0 @F1@ FAM\n1 MARR\n2 DATE 1900\n" + lugar)
    assert (indis["@I1@"].birt_place, fams["@F1@"].marr_place) == ("Porto", "Porto")


def test_espaco_inseparavel_no_fim_nao_cria_alerta_em_par_ambiguo():
    texto = "ITAPO\u00c3\u2026\u00a0"      # reticencias legitimas depois do A-til
    assert not ga.is_mojibake(texto)
    assert ga.fix_mojibake(texto) == texto


# --------------------------------------------------------------------------- #
# Nascimento depois da morte do pai ou da mae, mae acima dos 55, irmaos proximos
# --------------------------------------------------------------------------- #
def _familia(filhos, mae=(), pai=(), famc="", fams_a_mais="", indis_a_mais=""):
    """`filhos`, `mae` e `pai` sao listas de (tag, data). Nomes inventados."""
    def eventos(evs):
        return "".join("1 %s\n2 DATE %s\n" % e for e in evs)
    texto = ("0 HEAD\n0 @P@ INDI\n1 NAME Bento /Jatoba/\n%s1 FAMS @F@\n"
             "0 @M@ INDI\n1 NAME Rita /Curio/\n%s1 FAMS @F@\n" % (eventos(pai), eventos(mae)))
    for i, evs in enumerate(filhos):
        texto += "0 @C%d@ INDI\n1 NAME Filho%d /Jatoba/\n%s1 FAMC @F@\n%s" % (
            i, i, eventos(evs), famc)
    texto += "0 @F@ FAM\n1 HUSB @P@\n1 WIFE @M@\n" + "".join(
        "1 CHIL @C%d@\n" % i for i in range(len(filhos)))
    return texto + fams_a_mais + indis_a_mais + "0 TRLR\n"


def _achados(rep, regra):
    return ([("impossivel", i) for i in rep["impossible_dates"] if i.get("rule") == regra]
            + [("suspeita", i) for i in rep["suspicious_dates"] if i.get("rule") == regra])


def _nivel(tmp_path, regra="parent_death", **kw):
    achados = _achados(auditar(tmp_path, _familia(**kw)), regra)
    assert len(achados) <= 1, achados
    return achados[0][0] if achados else None


@pytest.mark.parametrize("morte,nasc,esperado", [
    ("5 JAN 1882", "7 MAR 1890", "impossivel"),
    ("1882", "1890", "impossivel"),                # nenhum dia de 1882 o desfaz
    ("5 JAN 1890", "5 JAN 1890", None),            # morte no parto
    ("5 JAN 1890", "6 JAN 1890", "suspeita"),
    ("1890", "1890", None),
    ("1889", "1890", "suspeita"),
    ("JAN 1900", "15 JAN 1900", None),             # pode ter morrido a 30
    ("ABT 1882", "1886", None),                    # ABT leva 5 anos de folga
    ("ABT 1882", "1890", "suspeita"),
    ("ABT 1882", "1899", "suspeita"),
    ("AFT 1880", "1890", None),
    ("BEF 1880", "1890", "impossivel"),
    ("1890", "BEF 1900", None),
    ("1890", "BET 1885 AND 1895", None),
    ("BET 1880 AND 1900", "1890", None),
    ("BET 1860 AND 1870", "BET 1880 AND 1885", "impossivel"),
    ("03/04/1890", "10 MAR 1890", None),           # 4 de marco ou 3 de abril
    ("30 JAN 1648/49", "1 FEB 1700", None),        # ano duplo: nao se le, nao se acusa
    ("@#DJULIAN@ 31 DEC 1899", "5 JAN 1900", None),           # e 12 JAN no gregoriano
    ("31 DEC 1899", "@#DGREGORIAN@ 5 JAN 1900", None),        # sem calendario: pode ser juliana
    ("@#DJULIAN@ 31 DEC 1899", "@#DGREGORIAN@ 14 JAN 1900", "suspeita"),
    ("@#DJULIAN@ 1 JAN 1800", "@#DJULIAN@ 3 JAN 1800", "suspeita"),
    ("5 JAN 2001", "7 MAR 2003", "suspeita"),      # reproducao assistida
])
def test_filho_depois_da_morte_da_mae(tmp_path, morte, nasc, esperado):
    assert _nivel(tmp_path, filhos=[[("BIRT", nasc)]], mae=[("DEAT", morte)]) == esperado


@pytest.mark.parametrize("nasc,esperado", [
    ("1 JAN 1890", None), ("2 JAN 1890", None),
    ("7 NOV 1890", None),                          # 310 dias
    ("8 NOV 1890", "suspeita"),                    # 311
    ("1 JAN 1891", "suspeita"),                    # 365
    ("2 JAN 1891", "impossivel"),                  # 366
])
def test_filho_postumo_do_pai(tmp_path, nasc, esperado):
    assert _nivel(tmp_path, filhos=[[("BIRT", nasc)]],
                  pai=[("DEAT", "1 JAN 1890")]) == esperado


@pytest.mark.parametrize("evs,esperado", [
    ([("CHR", "20 JAN 1800")], None),              # batizar depois da morte e normal
    ([("CHR", "1804")], "suspeita"),
    ([("BIRT", "BEF 1805"), ("CHR", "1804")], None),
    ([("BIRT", "1799"), ("CHR", "1804")], None),
])
def test_batismo_nunca_prova_nascimento_depois_da_morte(tmp_path, evs, esperado):
    assert _nivel(tmp_path, filhos=[evs], mae=[("DEAT", "10 JAN 1800")]) == esperado


@pytest.mark.parametrize("famc,esperado", [
    ("2 PEDI adopted\n", None), ("2 STAT disproven\n", None),
    ("2 STAT challenged\n", "suspeita"), ("2 PEDI birth\n", "impossivel"),
    ("2 _MREL Adopted\n", None), ("2 _FREL Adopted\n", "impossivel"),
])
def test_vinculo_que_nao_e_certo_nao_acusa(tmp_path, famc, esperado):
    assert _nivel(tmp_path, filhos=[[("BIRT", "1890")]], mae=[("DEAT", "1882")],
                  famc=famc) == esperado


OUTRA_FAMILIA = ("0 @F2@ FAM\n1 WIFE @M2@\n1 CHIL @C0@\n",
                 "0 @M2@ INDI\n1 NAME Ana /Ipe/\n1 BIRT\n2 DATE 1860\n1 FAMS @F2@\n")


def test_duas_maes_em_familias_diferentes_e_so_suspeita(tmp_path):
    """`unico` olhava so para dentro de uma FAM: com uma mae em cada, as duas eram dadas
    como certas e a hipotese errada saia como data impossivel."""
    fam2, mae2 = OUTRA_FAMILIA
    kw = {"filhos": [[("BIRT", "1890")]], "famc": "1 FAMC @F2@\n",
          "fams_a_mais": fam2, "indis_a_mais": mae2}
    assert _nivel(tmp_path, mae=[("DEAT", "1882")], **kw) == "suspeita"
    # e o mesmo no teste antigo, o da idade
    rep = auditar(tmp_path, _familia(mae=[("BIRT", "1885")], **kw))
    assert not [i for i in rep["impossible_dates"] if "@M@" in i["issue"]]
    assert [i for i in rep["suspicious_dates"] if "@M@" in i["issue"]]


def test_a_mesma_mae_em_duas_familias_conta_uma_vez(tmp_path):
    fam2 = "0 @F2@ FAM\n1 WIFE @M@\n1 CHIL @C0@\n"
    assert _nivel(tmp_path, filhos=[[("BIRT", "1890")]], mae=[("DEAT", "1882")],
                  famc="1 FAMC @F2@\n", fams_a_mais=fam2) == "impossivel"


def test_dois_obitos_dao_o_mesmo_em_qualquer_ordem(tmp_path):
    um, dois = ("DEAT", "1790"), ("DEAT", "1810")
    for mae in ([um, dois], [dois, um]):
        assert _nivel(tmp_path, filhos=[[("BIRT", "1800")]], mae=mae) is None


@pytest.mark.parametrize("nasc,mae,esperado", [
    ("1 JAN 1856", [("BIRT", "31 DEC 1800")], None),    # 55 anos completos
    ("1 JAN 1857", [("BIRT", "31 DEC 1800")], "suspeita"),
    ("1856", [("BIRT", "1800")], None),                 # pode ter 55
    ("1858", [("CHR", "1800")], "suspeita"),
    ("1880", [("BIRT", "1800")], None),                 # ja sai na regra dos 70
])
def test_mae_acima_dos_55(tmp_path, nasc, mae, esperado):
    assert _nivel(tmp_path, "mother_age", filhos=[[("BIRT", nasc)]], mae=mae) == esperado


@pytest.mark.parametrize("a,b,esperado", [
    ("1 JAN 1890", "1 JAN 1890", None), ("1 JAN 1890", "2 JAN 1890", None),
    ("1 JAN 1890", "3 JAN 1890", "suspeita"),
    ("1 JAN 1890", "28 AUG 1890", "suspeita"),          # 239 dias
    ("1 JAN 1890", "29 AUG 1890", None),                # 240
    ("1 JAN 1890", "MAY 1890", None), ("1890", "1890", None),
])
def test_irmaos_da_mesma_mae(tmp_path, a, b, esperado):
    assert _nivel(tmp_path, "sibling_gap",
                  filhos=[[("BIRT", b)], [("BIRT", a)]]) == esperado


def test_irmaos_diz_quem_e_o_outro(tmp_path):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", "3 MAY 1890")], [("BIRT", "1 JAN 1890")]]))
    (_, item), = _achados(rep, "sibling_gap")
    assert (item["id"], item["sibling"], item["parent"]) == ("@C0@", "@C1@", "@M@")
    assert item["days_after"] == 122 and item["line"] and item["sibling_line"]


def test_numero_do_dia_nos_dois_calendarios():
    from datetime import date
    for ano in range(1500, 2101, 7):
        for mes in (1, 2, 3, 12):
            assert (ga._numero_do_dia(ano, mes, 28, "") - date(ano, mes, 28).toordinal()
                    == 1721425)
    # o dia seguinte a 4 OUT 1582 (juliano) foi 15 OUT 1582 (gregoriano)
    assert (ga._numero_do_dia(1582, 10, 15, "GREGORIAN")
            - ga._numero_do_dia(1582, 10, 4, "JULIAN")) == 1
    assert (ga._numero_do_dia(1899, 12, 31, "JULIAN")
            == ga._numero_do_dia(1900, 1, 12, "GREGORIAN"))


def test_familia_possivel_nunca_e_acusada(tmp_path):
    """Sorteia familias verdadeiras, escreve as datas com precisao e qualificadores ao
    acaso, e exige silencio: perder precisao nao pode criar uma acusacao."""
    import random
    from datetime import date, timedelta
    rng = random.Random(20261231)
    meses = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()

    def juliana(d):
        n = d.toordinal() + 1721425 + 32082
        b = (4 * n + 3) // 1461
        e = n - 1461 * b // 4
        m = (5 * e + 2) // 153
        return b - 4800 + m // 10, m + 3 - 12 * (m // 10), e - (153 * m + 2) // 5 + 1

    def escrita(d):
        ano, mes, dia, cal = d.year, d.month, d.day, ""
        if rng.random() < 0.25:
            (ano, mes, dia), cal = juliana(d), rng.choice(["@#DJULIAN@ ", "@#DJULIAN@ ", ""])
        elif rng.random() < 0.3:
            cal = "@#DGREGORIAN@ "
        mostrar = rng.choice(["%d %s %d" % (dia, meses[mes - 1], ano),
                              "%s %d" % (meses[mes - 1], ano), "%d" % ano])
        folga = rng.randint(1, 9)
        return rng.choice([cal + mostrar] * 4 + [
            "BEF %d" % (ano + folga), "AFT %d" % (ano - folga),
            "ABT %d" % (ano + rng.randint(-3, 3)),
            "BET %d AND %d" % (ano - folga, ano + folga)])

    for _ in range(600):
        parto = date(rng.randint(1600, 1940), 1, 1) + timedelta(days=rng.randint(0, 364))
        mae = parto + timedelta(days=rng.choice([0, 1, 20, 400, 9000]) + 14)
        pai = parto - timedelta(days=rng.choice([0, 100, 280, -500]))
        rep = auditar(tmp_path, _familia(
            filhos=[[("BIRT", escrita(parto))]],
            mae=[("DEAT", escrita(mae))], pai=[("DEAT", escrita(pai))]))
        assert not _achados(rep, "parent_death"), _achados(rep, "parent_death")


# Casos levantados na revisao adversarial antes de publicar.
@pytest.mark.parametrize("morte,nasc,esperado", [
    ("BEF 1900", "1 JAN 1900", "suspeita"),            # morreu ate 31 DEC 1899
    ("BEF 1900", "1 JAN 1901", "impossivel"),
    ("BEF JAN 1900", "31 DEC 1899", None),
    ("TO 1900", "1 JAN 1901", "suspeita"),             # TO inclui o ano
    ("1900", "AFT 1900", "suspeita"),
    ("1900", "FROM 1900", None),
    ("29 FEB 1900", "2 MAR 1900", None),               # so juliano: 13 MAR no gregoriano
    ("1900-02-29", "2 MAR 1900", None),
])
def test_limites_do_qualificador_e_dia_que_so_existe_no_juliano(tmp_path, morte, nasc, esperado):
    assert _nivel(tmp_path, filhos=[[("BIRT", nasc)]], mae=[("DEAT", morte)]) == esperado


@pytest.mark.parametrize("a,b", [("@#DGREGORIAN@ 1 JAN 1901", "8 SEP 1901"),
                                 ("@#DJULIAN@ 1 JAN 1901", "8 SEP 1901")])
def test_irmaos_com_calendario_incerto_so_se_nenhuma_leitura_couber(tmp_path, a, b):
    """250 dias viravam 237: a margem de 13 dias encurtava o que ja era possivel."""
    assert _nivel(tmp_path, "sibling_gap", filhos=[[("BIRT", a)], [("BIRT", b)]]) is None


@pytest.mark.parametrize("stats", [("proven", "challenged"), ("challenged", "proven")])
def test_ordem_do_stat_nao_muda_o_resultado(tmp_path, stats):
    famc = "2 STAT %s\n1 FAMC @F@\n2 STAT %s\n" % stats
    assert _nivel(tmp_path, filhos=[[("BIRT", "1890")]], mae=[("DEAT", "1880")],
                  famc=famc) == "suspeita"


@pytest.mark.parametrize("nasc,mae,anos", [
    ("1 JAN 1906", [("BIRT", "1 JAN 1850")], 56),      # no proprio dia dos 56
    ("31 DEC 1905", [("BIRT", "1 JAN 1850")], None),
    ("31 DEC 1860", [("BIRT", "1 JAN 1804")], 56),     # e nao 57
    ("1860", [("BIRT", "AFT 1800"), ("CHR", "1801")], 58),
])
def test_idade_da_mae_conta_aniversarios(tmp_path, nasc, mae, anos):
    achados = _achados(auditar(tmp_path, _familia(filhos=[[("BIRT", nasc)]], mae=mae)),
                       "mother_age")
    assert [("%d anos" % anos) in i["issue"] for _, i in achados] == ([True] if anos else [])


@pytest.mark.parametrize("nasc,n", [("1 JAN 1901", 0), ("31 DEC 1901", 1)])
def test_pai_de_70_anos_completos_nao_e_acusado(tmp_path, nasc, n):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", nasc)]], pai=[("BIRT", "31 DEC 1830")]))
    assert len(rep["impossible_dates"] + rep["suspicious_dates"]) == n


def test_relatorio_cita_o_obito_que_usou_na_conta(tmp_path):
    texto = _familia(filhos=[[("BIRT", "1 JAN 1890")]],
                     mae=[("DEAT", "1 JAN 1880"), ("DEAT", "31 DEC 1889")])
    (_, item), = _achados(auditar(tmp_path, texto), "parent_death")
    assert (item["parent_death"], item["days_after"]) == ("31 DEC 1889", 1)
    n = item["parent_line"]
    assert texto.splitlines()[n - 1:n + 1] == ["1 DEAT", "2 DATE 31 DEC 1889"]


@pytest.mark.parametrize("stat", ["", "2 STAT challenged\n"])
def test_idade_da_mesma_mae_em_duas_familias_conta_uma_vez(tmp_path, stat):
    rep = auditar(tmp_path, _familia(
        filhos=[[("BIRT", "1890")]], mae=[("BIRT", "1885")],
        famc="1 FAMC @F2@\n" + stat, fams_a_mais="0 @F2@ FAM\n1 WIFE @M@\n1 CHIL @C0@\n"))
    assert (len(rep["impossible_dates"]), len(rep["suspicious_dates"])) == (1, 0)


@pytest.mark.parametrize("quem,batismo,esperado", [
    ("mae", "1 JAN 1891", None), ("mae", "2 JAN 1891", "suspeita"),     # 365 e 366 dias
    ("pai", "7 NOV 1891", None), ("pai", "8 NOV 1891", "suspeita"),     # 675 e 676
])
def test_limite_exato_so_com_batismo(tmp_path, quem, batismo, esperado):
    assert _nivel(tmp_path, filhos=[[("CHR", batismo)]],
                  **{quem: [("DEAT", "1 JAN 1890")]}) == esperado


def test_anos_completos_contra_o_calendario_do_python():
    import random
    from datetime import date
    rng = random.Random(5)
    for _ in range(3000):
        a, b = sorted(date.fromordinal(rng.randint(550000, 740000)) for _ in range(2))
        assert (ga._anos_completos(a.toordinal() + 1721425, b.toordinal() + 1721425)
                == b.year - a.year - ((b.month, b.day) < (a.month, a.day)))


def test_vinculo_contestado_nao_cala_o_que_o_batismo_prova(tmp_path):
    """BEF 1922 fecha com a mae; o batismo, 44 anos antes dela, nao. Contestado o
    vinculo, o achado sumia em vez de descer a suspeita."""
    for famc, esperado in (("", "impossible_dates"), ("2 STAT challenged\n", "suspicious_dates")):
        rep = auditar(tmp_path, _familia(
            filhos=[[("BIRT", "BEF 1922"), ("BAPM", "JUN 1855")]], mae=[("BIRT", "1899")],
            famc=famc))
        assert ["@M@" in i["issue"] for i in rep[esperado]] == [True]


# Segunda revisao: cada leitura da data conta sozinha.
@pytest.mark.parametrize("morte,nasc,esperado", [
    ("BEF 01/12/1899", "12 JAN 1900", None),           # 30 NOV, e nao 11 JAN 1899
    ("1 DEC 1898", "AFT 01/12/1899", None),
    ("BEF 13/12/1898", "12 JAN 1900", "impossivel"),   # so 13 de dezembro
])
def test_qualificador_sobre_data_de_duas_leituras(tmp_path, morte, nasc, esperado):
    assert _nivel(tmp_path, filhos=[[("BIRT", nasc)]], pai=[("DEAT", morte)]) == esperado


@pytest.mark.parametrize("pai,filho,n", [
    ("@#DJULIAN@ 17 FEB 1825", "@#DJULIAN@ 17 FEB 1896", 1),    # 71 no proprio dia
    ("@#DJULIAN@ 1 MAR 1830", "@#DJULIAN@ 28 FEB 1901", 0),
    ("DEC 1830", "JAN 1901", 0), ("JAN 1830", "FEB 1901", 1),
])
def test_71_anos_contados_no_calendario_das_datas(tmp_path, pai, filho, n):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", filho)]], pai=[("BIRT", pai)]))
    assert len(rep["impossible_dates"]) == n


@pytest.mark.parametrize("nasc,mae,esperado", [
    ("@#DJULIAN@ 28 FEB 1906", [("BIRT", "@#DJULIAN@ 1 MAR 1850")], None),
    ("@#DJULIAN@ 1 MAR 1906", [("BIRT", "@#DJULIAN@ 1 MAR 1850")], "suspeita"),
    ("1 JAN 1860", [("BIRT", "1 JAN 1820"), ("CHR", "1 JAN 1800")], None),   # contradicao
])
def test_mae_acima_dos_55_outros_casos(tmp_path, nasc, mae, esperado):
    assert _nivel(tmp_path, "mother_age", filhos=[[("BIRT", nasc)]], mae=mae) == esperado


def test_suspeita_de_mae_jovem_cede_ao_batismo_que_prova_o_contrario(tmp_path):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", "1860")]],
                                     mae=[("BIRT", "BEF 1855"), ("CHR", "1801")]))
    (item,) = rep["impossible_dates"] + rep["suspicious_dates"]
    assert item["rule"] == "mother_age" and "58 anos" in item["issue"]
    assert (item["parent_birth"], item["parent_birth_is_baptism"]) == ("1801", True)


@pytest.mark.parametrize("morte,nasc,texto", [
    ("1 JAN 1880", "31 DEC 1892", "12 anos"), ("1 JAN 1901", "1 JAN 1904", "3 anos")])
def test_anos_depois_da_morte_sao_completos(tmp_path, morte, nasc, texto):
    (_, item), = _achados(auditar(tmp_path, _familia(
        filhos=[[("BIRT", nasc)]], mae=[("DEAT", morte)])), "parent_death")
    assert "pelo menos %s depois" % texto in item["issue"]


@pytest.mark.parametrize("datas,dias", [
    (["@#DGREGORIAN@ 1 JAN 1901", "1 APR 1901"], [90]),                  # 90 ou 103
    (["@#DGREGORIAN@ 1 JAN 1901", "25 FEB 1901", "@#DGREGORIAN@ 1 MAR 1901"], [55, 59]),
    (["@#DGREGORIAN@ 1 JAN 1901", "5 AUG 1901", "@#DGREGORIAN@ 10 AUG 1901"], [216, 221]),
    (["1 JAN 1901", "2 JAN 1901", "1 MAR 1901"], [58]),                  # gemeos e outro
])
def test_irmao_do_meio_nao_esconde_os_outros(tmp_path, datas, dias):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", d)] for d in datas]))
    assert sorted(i["days_after"] for _, i in _achados(rep, "sibling_gap")) == dias


def test_mesmo_obito_nos_dois_calendarios_nao_perde_dias(tmp_path):
    (nivel, item), = _achados(auditar(tmp_path, _familia(
        filhos=[[("BIRT", "@#DGREGORIAN@ 2 JAN 1902")]],
        mae=[("DEAT", "@#DJULIAN@ 19 DEC 1900"), ("DEAT", "@#DGREGORIAN@ 1 JAN 1901")])),
        "parent_death")
    assert (nivel, item["days_after"]) == ("impossivel", 366)


def test_anos_completos_no_juliano():
    n = ga._numero_do_dia
    for ano in range(1500, 1900, 7):
        for mes, dia in ((1, 1), (2, 28), (3, 1), (12, 31)):
            de = n(ano, mes, dia, "JULIAN")
            assert ga._anos_completos(de, n(ano + 60, mes, dia, "JULIAN"), "JULIAN") == 60
            assert ga._anos_completos(de, n(ano + 60, mes, dia, "JULIAN") - 1, "JULIAN") == 59


# Terceira revisao: fronteiras de calendario, e batismo que contradiz o nascimento.
@pytest.mark.parametrize("pai,filho,anos", [
    ("@#DJULIAN@ 31 DEC 1898", "@#DGREGORIAN@ 1 JAN 1970", None),       # 72 na conta, 70
    ("1 JAN 1801", "@#DGREGORIAN@ 13 JAN 1872", 71),                    # 12 dias, e nao 13
    ("1 JAN 1801", "@#DGREGORIAN@ 12 JAN 1872", None),
])
def test_idade_do_pai_entre_calendarios(tmp_path, pai, filho, anos):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", filho)]], pai=[("BIRT", pai)]))
    assert ["teria %s anos" % anos in i["issue"] for i in rep["impossible_dates"]] == (
        [True] if anos else [])
    assert rep["suspicious_dates"] == []


@pytest.mark.parametrize("regra,mae,nasc", [
    ("parent_death", ("DEAT", "BET @#DGREGORIAN@ JAN 1901 AND 25 JAN 1901"),
     "@#DGREGORIAN@ 1 FEB 1901"),
    ("mother_age", ("BIRT", "BET @#DGREGORIAN@ JAN 1850 AND 25 JAN 1850"),
     "@#DGREGORIAN@ 1 FEB 1906"),
])
def test_bet_com_uma_ponta_sem_calendario(tmp_path, regra, mae, nasc):
    assert _nivel(tmp_path, regra, filhos=[[("BIRT", nasc)]], mae=[mae]) is None


def test_irmaos_com_240_dias_no_juliano_nao_sao_acusados(tmp_path):
    assert _nivel(tmp_path, "sibling_gap",
                  filhos=[[("BIRT", "1 JAN 1900")], [("BIRT", "28 AUG 1900")]]) is None


@pytest.mark.parametrize("nasc,morte,n", [
    ("31 DEC 1800", "1 JAN 1916", 0), ("31 DEC 1800", "31 DEC 1916", 1), ("1800", "1916", 0)])
def test_quem_morreu_com_115_anos_nao_e_acusado(tmp_path, nasc, morte, n):
    for tag in ("BIRT", "CHR"):
        rep = auditar(tmp_path, _familia(filhos=[[(tag, nasc), ("DEAT", morte)]]))
        assert len(rep["impossible_dates"] + rep["suspicious_dates"]) == n


def test_batismo_anterior_ao_nascimento_nao_prova_idade(tmp_path):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", "1860")]],
                                     mae=[("BIRT", "BET 1819 AND 1821"), ("CHR", "1780")]))
    assert rep["impossible_dates"] == []
    (item,) = rep["suspicious_dates"]
    assert "batismo e anterior ao nascimento" in item["issue"]


def test_empate_entre_dois_obitos_nao_depende_da_ordem(tmp_path):
    obitos = [("DEAT", "5 JAN 1900"), ("DEAT", "ABT 1 JAN 1895")]
    for mae in (obitos, obitos[::-1]):
        assert _nivel(tmp_path, filhos=[[("BIRT", "6 JAN 1901")]], mae=mae) == "suspeita"


def test_corte_de_1950_conta_com_os_dois_calendarios(tmp_path):
    assert _nivel(tmp_path, filhos=[[("BIRT", "31 DEC 1949")]],
                  pai=[("DEAT", "@#DGREGORIAN@ 1 JAN 1948")]) == "suspeita"


# Quarta revisao: as regras antigas passam a usar a mesma conta das novas.
def test_batismo_aperta_o_nascimento_que_so_tem_ano(tmp_path):
    """1800 podia ser dezembro, mas ele ja estava batizado a 2 de janeiro."""
    rep = auditar(tmp_path, _familia(
        filhos=[[("BIRT", "3 JAN 1871")]],
        pai=[("BIRT", "1800"), ("CHR", "2 JAN 1800"), ("DEAT", "3 JAN 1916")]))
    assert sorted("71 anos" in i["issue"] or "116 anos" in i["issue"]
                  for i in rep["impossible_dates"]) == [True, True]


def test_anos_contam_no_calendario_do_nascimento_e_nao_no_do_batismo(tmp_path):
    assert _nivel(tmp_path, "mother_age", filhos=[[("BIRT", "@#DGREGORIAN@ 13 MAR 1906")]],
                  mae=[("BIRT", "@#DJULIAN@ MAR 1850"), ("CHR", "@#DGREGORIAN@ 13 MAR 1850")]
                  ) is None


def test_outra_data_do_mesmo_evento_tira_a_certeza(tmp_path):
    filho = [("BIRT", "@#DGREGORIAN@ 20 JAN 1872"), ("BIRT", "@#DGREGORIAN@ 20 JAN 1871")]
    morte = [("DEAT", "@#DGREGORIAN@ 20 JAN 1917"), ("DEAT", "@#DGREGORIAN@ 20 JAN 1916")]
    for passo in (1, -1):
        rep = auditar(tmp_path, _familia(
            filhos=[filho[::passo]], pai=[("BIRT", "@#DJULIAN@ 1 JAN 1801")] + morte[::passo]))
        assert rep["impossible_dates"] == []
        assert len(rep["suspicious_dates"]) == (2 if passo == 1 else 0)


@pytest.mark.parametrize("nasc,n", [("31 DEC 1900", 0), ("31 DEC 1899", 1)])
def test_pai_de_11_anos_num_dos_calendarios(tmp_path, nasc, n):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", nasc)]],
                                     pai=[("BIRT", "@#DGREGORIAN@ 1 JAN 1890")]))
    assert (len(rep["impossible_dates"]), rep["suspicious_dates"]) == (n, [])


@pytest.mark.parametrize("tag", ["BIRT", "CHR"])
@pytest.mark.parametrize("morte,n", [("31 DEC 1900", 0), ("30 DEC 1899", 1)])
def test_morte_antes_do_nascimento_em_nenhum_calendario(tmp_path, tag, morte, n):
    rep = auditar(tmp_path, _familia(
        filhos=[[(tag, "@#DGREGORIAN@ 1 JAN 1901"), ("DEAT", morte)]]))
    assert (len(rep["impossible_dates"]), rep["suspicious_dates"]) == (n, [])
    assert len(rep["birt_as_death"]) == (n if tag == "BIRT" else 0)


def test_segunda_data_dentro_do_mesmo_evento_nao_se_perde(tmp_path):
    for datas in ("1890\n2 DATE 1880", "1880\n2 DATE 1890"):
        assert _nivel(tmp_path, filhos=[[("BIRT", datas)]], mae=[("DEAT", "1885")]) is None


def test_impossivel_nao_depende_da_ordem_das_datas(tmp_path):
    for passo in (1, -1):
        rep = auditar(tmp_path, _familia(filhos=[
            [("BIRT", "10 MAY 1900"), *[("DEAT", "1899"), ("DEAT", "1 APR 1900")][::passo]]]))
        assert (len(rep["impossible_dates"]), rep["suspicious_dates"]) == (1, [])
        rep = auditar(tmp_path, _familia(
            filhos=[[("BIRT", "1930"), ("BIRT", "ABT 1930")][::passo]], pai=[("BIRT", "1850")]))
        assert (rep["impossible_dates"], len(rep["suspicious_dates"])) == ([], 1)
        rep = auditar(tmp_path, _familia(filhos=[
            [("BIRT", "1900"), *[("DEAT", "1890"), ("DEAT", "1950")][::passo]]]))
        assert rep["impossible_dates"] == rep["birt_as_death"] == []


@pytest.mark.parametrize("nasc,morte,n", [
    ("10 MAY 1900", "1 APR 1900", 1), ("1 APR 1900", "1 APR 1900", 0), ("1900", "1900", 0),
    ("MAY 1900", "1900", 0), ("ABT 1900", "1900", 0)])
def test_ordem_dentro_do_mesmo_ano(tmp_path, nasc, morte, n):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", nasc), ("DEAT", morte)]]))
    assert (len(rep["impossible_dates"]), rep["suspicious_dates"]) == (n, [])


def test_uma_data_aproximada_entre_varias_tira_a_certeza_em_qualquer_ordem(tmp_path):
    for passo in (1, -1):
        assert _nivel(tmp_path, filhos=[[("BIRT", "1890")]],
                      mae=[("DEAT", "1886"), ("DEAT", "ABT 1880")][::passo]) == "suspeita"
        rep = auditar(tmp_path, _familia(filhos=[[("BIRT", "1902")]], pai=[
            *[("BIRT", "1830"), ("BIRT", "ABT 1830")][::passo], ("CHR", "1830")]))
        assert (len(rep["impossible_dates"]), rep["suspicious_dates"]) == (1, [])


def test_batismo_exato_prova_a_idade_com_dois_nascimentos_aproximados(tmp_path):
    for passo in (1, -1):
        rep = auditar(tmp_path, _familia(filhos=[[("BIRT", "1902")]], pai=[
            *[("BIRT", "ABT 1832"), ("BIRT", "ABT 1823")][::passo], ("CHR", "1830")]))
        assert (len(rep["impossible_dates"]), rep["suspicious_dates"]) == (1, [])


@pytest.mark.parametrize("pai,filho,n", [
    ("31 DEC 1880", "1 JAN 1891", 1), ("31 DEC 1880", "31 DEC 1891", 0), ("1880", "1891", 0)])
def test_pai_de_10_anos_na_vespera_dos_11(tmp_path, pai, filho, n):
    rep = auditar(tmp_path, _familia(filhos=[[("BIRT", filho)]], pai=[("BIRT", pai)]))
    assert ["10 ano" in i["issue"] for i in rep["impossible_dates"]] == [True] * n
    assert rep["suspicious_dates"] == []


def test_familia_coerente_escrita_de_qualquer_jeito_fica_limpa(tmp_path):
    """Familias possiveis, muitas no limite de cada regra: nada pode ser apontado, com
    datas em dia, mes, ano, numeros trocaveis, BEF, AFT, BET, ABT e os dois calendarios. As
    datas sem calendario sao todas do mesmo, um ou outro, em cada familia."""
    import random
    from datetime import date, timedelta
    rng = random.Random(31121)
    meses = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()

    def anos_depois(d, anos, dias):
        return date(d.year + anos, d.month, min(d.day, 28)) + timedelta(days=dias)

    def rotulo(d, solto):
        declara = rng.random() < 0.5
        juliano = rng.random() < 0.5 if declara else solto == "JULIAN"
        if juliano:
            n = d.toordinal() + 1721425
            cal = "@#DJULIAN@ " if declara else ""
            ano, mes, dia = next((a, m, x) for a in (d.year, d.year - 1) for m in range(1, 13)
                                 for x in range(1, 32) if ga._dia_existe(x, m, a, "JULIAN")
                                 and ga._numero_do_dia(a, m, x, "JULIAN") == n)
        else:
            ano, mes, dia, cal = d.year, d.month, d.day, "@#DGREGORIAN@ " if declara else ""
        formas = ["%d %s %d" % (dia, meses[mes - 1], ano), "%s %d" % (meses[mes - 1], ano),
                  "%d" % ano]
        if not cal:
            formas += ["%02d/%02d/%d" % (dia, mes, ano), "%d-%02d-%02d" % (ano, mes, dia)]
        return cal + rng.choice(formas)

    for _ in range(400):
        solto = rng.choice(["GREGORIAN", "JULIAN"])

        def escrita(d, solto=solto):
            k, antes, depois = rng.random(), *(timedelta(days=rng.choice([1, 9, 40, 900]))
                                               for _ in range(2))
            if k < 0.7:
                return rotulo(d, solto)
            if k < 0.77:
                return "TO " + rotulo(d + depois, solto)
            if k < 0.84:
                return "FROM " + rotulo(d - antes, solto)
            if k < 0.9:
                return "ABT " + rotulo(d, solto)
            return "BET %s AND %s" % (rotulo(d - antes, solto), rotulo(d + depois, solto))

        mae = date(rng.randint(1600, 1800), rng.randint(1, 12), rng.randint(1, 28))
        # o mais novo nasce ate a vespera dos 56 da mae
        partos = [anos_depois(mae, 56, -rng.choice([15, 16, 40, 5000, 9000]))]
        while len(partos) < 3:
            partos.append(partos[-1] - timedelta(days=rng.choice([242, 243, 260, 700])))
        # e o pai morre ate 310 dias antes, com 70 anos quando muito
        pai = anos_depois(partos[0], -71, rng.choice([15, 16, 40, 5000]))
        filhos = [[("BIRT", escrita(p))] for p in partos]
        eventos_mae = [("BIRT", escrita(mae)), ("CHR", escrita(mae + timedelta(days=20))),
                       ("DEAT", escrita(rng.choice([partos[0] + timedelta(days=rng.choice([0, 1])),
                                                    anos_depois(mae, 116, -15)])))]
        eventos_pai = [("BIRT", escrita(pai)),
                       ("DEAT", escrita(partos[0] - timedelta(days=rng.choice([310, 270, 0]))))]
        isca = rng.random() < 0.4
        if isca:      # uma segunda data, errada, para um dos eventos: nunca passa de suspeita
            alvo = rng.choice([*filhos, eventos_mae, eventos_pai])
            tag = rng.choice(alvo)[0]
            alvo.insert(rng.randint(0, len(alvo)), (tag, escrita(
                mae + timedelta(days=rng.randint(-20000, 60000)))))
        rep = auditar(tmp_path, _familia(filhos=filhos, mae=eventos_mae, pai=eventos_pai))
        if isca:
            assert rep["impossible_dates"] == [], (alvo, rep["impossible_dates"])
            continue
        duvidas = [i for i in rep["suspicious_dates"] if "aproximada" not in i["issue"]]
        assert rep["impossible_dates"] == duvidas == [], (rep["impossible_dates"], duvidas)
