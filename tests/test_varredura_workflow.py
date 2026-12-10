"""Testes do maestro de varredura: templates/varredura.workflow.js (Claude Code) e
templates/varredura_workflow.py (Antigravity).

Nada aqui toca na rede nem num agente real. O JS corre no Node, dentro de um
contexto `vm` sem fetch, require, process nem setTimeout, e com Date.now e
Math.random a lancar (como no Claude Code); o Python corre com as primitivas do
Antigravity substituidas por falsos. Os mesmos VETORES (funcoes puras) e os
mesmos CENARIOS (workflow inteiro) correm nas duas linguagens com as mesmas
assercoes; e assim que se prova que os dois maestros nao divergem.

Os agentes falsos NAO usam relogio: cada agente fica pendente ate o teste o
soltar, segundo uma politica deterministica. Com relogio (sleep) o pico de
agentes dependia da resolucao do temporizador do sistema e oscilava.

O que estes testes NAO provam: que um agente real copia o JSON sem erro, roda o
comando uma vez so, ou obedece a instrucao do leitor. Isso e o teste ao vivo.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
JS = RAIZ / "templates" / "varredura.workflow.js"
PY = RAIZ / "templates" / "varredura_workflow.py"
MARCA_JS = "\n// --- execucao ---\n"
MARCA_PY = "\n# --- execucao ---\n"

NODE = shutil.which("node")
# Fora do CI o Node e opcional; no CI (CI=true) a falta dele e defeito do ambiente.
if NODE is None and os.environ.get("CI", "").lower() == "true":
    pytest.fail("CI=true e o Node nao esta no PATH: os testes do maestro JS nao podem "
                "saltar no CI", pytrace=False)
precisa_node = pytest.mark.skipif(NODE is None, reason="Node opcional fora do CI")

ERRO = object()  # vetor que tem de lancar

# --------------------------------------------------------------------------- #
# Ponte para o Node
# --------------------------------------------------------------------------- #
PRELUDIO_JS = r"""
const fs = require('fs'), vm = require('vm');
const CAMINHO = process.argv[1];
const src = fs.readFileSync(CAMINHO, 'utf8');
function contexto() {
  const ctx = vm.createContext({});
  vm.runInContext("Date.now = () => { throw new Error('Date.now proibido') };" +
    "Math.random = () => { throw new Error('Math.random proibido') };", ctx);
  return ctx;
}
function corpo() {
  if (!src.startsWith('export const meta = {')) throw new Error('nao comeca por export const meta');
  return src.replace(/^export const meta/, 'const meta');
}
function definicoes(nomes) {
  const partes = corpo().split('\n// --- execucao ---\n');
  if (partes.length !== 2) throw new Error('marcador de execucao ausente ou repetido');
  const ctx = contexto();
  vm.runInContext(partes[0] + '\n;globalThis.__api = {' + nomes.join(',') + '};', ctx);
  return ctx.__api;
}
function dec(v) {
  if (Array.isArray(v)) return v.map(dec);
  if (v && typeof v === 'object') {
    if ('$nan' in v) return NaN;
    if ('$inf' in v) return Infinity;
    if ('$ninf' in v) return -Infinity;
    const o = {};
    for (const k of Object.keys(v)) { if (!(v[k] && v[k].$undef)) o[k] = dec(v[k]); }
    return o;
  }
  return v;
}
function lerEntrada() { return JSON.parse(fs.readFileSync(0, 'utf8')); }
function sair(obj) { process.stdout.write(JSON.stringify(obj) + '\nFIM_OK\n'); }
"""


def node(codigo, entrada):
    """Corre PRELUDIO_JS + codigo no Node; exige FIM_OK (promessa pendente sai com 0 e
    sem saida, e um teste que so olhasse o codigo de saida passaria sem ter corrido)."""
    r = subprocess.run([NODE, "-e", PRELUDIO_JS + codigo, str(JS)],
                       input=json.dumps(entrada), capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    linhas = r.stdout.strip().splitlines()
    assert r.returncode == 0 and linhas and linhas[-1] == "FIM_OK", (
        "Node falhou (codigo %s)\nstdout: %s\nstderr: %s" % (r.returncode, r.stdout[-2000:],
                                                           r.stderr[-4000:]))
    return json.loads(linhas[-2])


CHAMAR_JS = r"""
const e = lerEntrada();
const api = definicoes(e.nomes);
const out = [];
for (const c of e.chamadas) {
  try {
    const v = api[c.fn](...dec(c.args));
    out.push({ ok: v === undefined ? null : v });
  } catch (err) {
    // So o Error do proprio maestro (falha) conta como recusa; TypeError e defeito.
    out.push(err && err.name === 'Error' ? { erro: String(err.message) }
      : { estranho: String(err) });
  }
}
sair(out);
"""


def chamar_js(chamadas):
    """[(fn, args)] -> [{"ok": valor} | {"erro": msg}] numa so execucao do Node."""
    nomes = sorted({fn for fn, _ in chamadas})
    return node(CHAMAR_JS, {"nomes": nomes,
                            "chamadas": [{"fn": fn, "args": a} for fn, a in chamadas]})


LINGUAGENS = ["js"]


def chamar(ling, chamadas):
    return chamar_js(chamadas)


def fnv(ids):
    h = 0x811C9DC5
    for c in ",".join(ids).encode("ascii"):
        h = ((h ^ c) * 16777619) & 0xFFFFFFFF
    return "fnv1a32:%08x" % h


NAN = {"$nan": 1}
INF = {"$inf": 1}
UNDEF = {"$undef": 1}

# --------------------------------------------------------------------------- #
# VETORES: (funcao em camelCase, argumentos, esperado | ERRO | verificador)
# --------------------------------------------------------------------------- #
ALVO_EXEMPLO = {"nome": "TERMO", "naturalidade": "Lugar-X", "anoEvento": None,
                "margemAnos": 5, "conjuge": "TERMO"}
CFG_CMD_WIN = {"python": "python", "raizSkill": "C:\\skill", "pasta": "C:\\dados\\livro 1",
               "guid": "abc-123", "inicio": 0, "quantos": 120}
CFG_CMD_POSIX = {"python": "python3", "raizSkill": "/opt/skill", "pasta": "/dados/livro 1",
                 "guid": "abc-123", "inicio": 24, "quantos": 12}
LISTA_BOA = {"fromIndex": 0, "total": 3, "returned": 3, "ids": ["101", "102", "103"],
             "conferencia": "fnv1a32:1ac63334"}
CFG_LISTA = {"inicio": 0, "quantos": 120}
INVALIDO_12 = {"ok": [], "falhou": ["1", "2"], "pendente": [], "pedidos": 6, "sinal": None,
               "valido": False}


def _com(base, **mudancas):
    novo = dict(base)
    novo.update(mudancas)
    return novo


def _leitor_vazio(*problemas):
    return {"paginas": [], "semRetorno": ["117", "118"], "foraDoLote": [],
            "problemas": list(problemas)}


def _pag(estado="lida", **kw):
    p = {"fileId": "117", "estado": estado,
         "assentos": [{"tipoAssento": "batismo", "transcricao": "t", "pessoas": [{"nome": "X"}]}]}
    p.update(kw)
    return p


PESSOA_X = {"nome": "X", "papel": "", "pais": [], "avos": [], "naturalidade": "", "data": ""}
ASSENTO_X = {"tipoAssento": "batismo", "transcricao": "t", "pessoas": [PESSOA_X],
             "isAlvo": "", "isHomonimo": "", "confianca": "", "notas": ""}


def _assento(file_id, pessoas, ano=None, notas=""):
    return {"fileId": file_id, "folio": "", "anoCabecalho": ano, "tipoAssento": "casamento",
            "transcricao": "t", "isAlvo": "", "isHomonimo": "", "confianca": "", "notas": notas,
            "pessoas": [_com(PESSOA_X, **p) for p in pessoas]}


NOTA = "possivel homonimo (nome repetido, naturalidade divergente)"
ALVO_RANK = {"nome": "Jose da Silva", "naturalidade": "Lugar-A", "anoEvento": 1718,
             "margemAnos": 5, "conjuge": "Maria Souza"}
ASSENTOS_RANK = [
    # so o nome bate: 2
    _assento("1", [{"nome": "JOSE DA SILVA", "naturalidade": "Lugar-B"}]),
    # nome + naturalidade + conjuge + ano, com quatro pessoas no assento: 2+2+3+1 = 8,
    # pontuado uma vez por assento (por pessoa daria mais)
    _assento("2", [{"nome": "Jos\u00e9 da Silva", "naturalidade": "Lugar-A"},
                   {"nome": "Maria Souza"}, {"nome": "Maria Souza"}, {"nome": "Pedro"}],
             ano=1720),
    # conjuge sem o alvo nao conta; ano sozinho conta 1
    _assento("3", [{"nome": "Maria Souza"}], ano=1716),
    # empate com o assento 1 (2 pontos): a ordem do livro se mantem
    _assento("4", [{"nome": " jose da silva "}]),
    _assento("5", [{"nome": "Outro"}], ano=1600),
]


def _projecao_rank(res):
    return [[x["pontos"], x["assento"]["fileId"]] for x in res]


PAGINAS_COB = [
    {"fileId": "1", "estado": "lida", "folio": "", "anoCabecalho": 1718, "notas": "",
     "assentos": [ASSENTO_X, ASSENTO_X]},
    {"fileId": "2", "estado": "sem_assento", "folio": "", "anoCabecalho": None, "notas": "",
     "assentos": []},
    {"fileId": "3", "estado": "sem_assento", "folio": "", "anoCabecalho": 1716, "notas": "",
     "assentos": []},
]
COB_BASE = {"imagensAtribuidas": 4, "paginasComRetorno": 3, "paginasLidas": 1,
            "paginasSemAssento": 2, "ilegiveis": [], "precisaRealce": [], "falhaArquivo": [],
            "semRetorno": ["4"], "falhaDownload": [], "naoDespachadas": [], "assentos": 2,
            "anosCobertos": [1716, 1718], "janelaCobreLivro": False, "coberturaCompleta": False}


def _texto_leitor_ok(texto):
    """N6: onde o texto fica. Nao prova que o modelo obedeca."""
    for proibido in ("curl", "python", "http"):
        assert proibido not in texto.lower(), proibido
    assert "abc-123" not in texto and "PT/TT" not in texto, "nem GUID nem cota"
    linhas = texto.split("\n")
    i, j = linhas.index("<<<ALVO"), linhas.index("ALVO>>>")
    assert j == i + 2, "o bloco de dados tem uma linha so"
    assert json.loads(linhas[i + 1]) == ALVO_RANK
    assert texto.count("Jose da Silva") == 1 and texto.count("Lugar-A") == 1, (
        "o ALVO so aparece dentro do bloco de dados")
    assert [x for x in linhas if x.startswith("- ")] == [
        "- C:\\dados\\livro 1\\117.jpg", "- C:\\dados\\livro 1\\118.jpg"]
    return True


VETORES = [
    # N1 normalizarId
    ("normalizarId", [117], "117"),
    ("normalizarId", ["117"], "117"),
    ("normalizarId", ["0"], "0"),
    ("normalizarId", ["00117"], "00117"),
    ("normalizarId", ["102' ; touch x"], ERRO),
    ("normalizarId", ["../../a"], ERRO),
    ("normalizarId", ["123\n"], ERRO),
    ("normalizarId", [1.5], ERRO),
    ("normalizarId", [-1], ERRO),
    ("normalizarId", [2 ** 53], ERRO),
    ("normalizarId", [""], ERRO),
    ("normalizarId", [None], ERRO),
    ("normalizarId", [[123]], ERRO),
    ("normalizarId", [True], ERRO),
    ("normalizarId", ["\u0661\u0662"], ERRO),
    ("normalizarId", ["\u00b2"], ERRO),
    ("normalizarId", ["1" * 16], ERRO),
    ("normalizarId", [NAN], ERRO),
    # N2 guidValido e caminhoSeguro
    ("guidValido", ["abc-123"], "abc-123"),
    ("guidValido", ["-abc"], ERRO),
    ("guidValido", ["a" * 65], ERRO),
    ("guidValido", ["abc\n"], ERRO),
    ("guidValido", ["a b"], ERRO),
    ("caminhoSeguro", ["C:\\dados\\livro 1"], "C:\\dados\\livro 1"),
    ("caminhoSeguro", ["/dados/livro"], "/dados/livro"),
    ("caminhoSeguro", ["C:/dados/livro_1.v2"], "C:/dados/livro_1.v2"),
    ("caminhoSeguro", ["/dados/\u00c1rea"], "/dados/\u00c1rea"),
    ("caminhoSeguro", ["dados/livro"], ERRO),
    ("caminhoSeguro", ["C:\\dados\\..\\x"], ERRO),
    ("caminhoSeguro", ["C:\\dados\\$x"], ERRO),
    ("caminhoSeguro", ["C:\\dados\\\"x"], ERRO),
    ("caminhoSeguro", ["C:\\dados\\`x"], ERRO),
    ("caminhoSeguro", ["/dados/a;b"], ERRO),
    ("caminhoSeguro", ["/dados/a&b"], ERRO),
    ("caminhoSeguro", ["/dados/livro/"], ERRO),
    ("caminhoSeguro", ["C:\\dados\\livro\\"], ERRO),
    ("caminhoSeguro", ["\\\\servidor\\partilha\\x"], ERRO),
    ("caminhoSeguro", ["/dados/-x"], ERRO),
    ("caminhoSeguro", ["C:\\dados\\a:b"], ERRO),
    ("caminhoSeguro", ["/dados//x"], ERRO),
    ("caminhoSeguro", ["/dados/a\nb"], ERRO),
    ("caminhoSeguro", ["/dados/" + "a" * 200], ERRO),
    ("caminhoSeguro", [None], ERRO),
    # N3 validarAlvo
    ("validarAlvo", [ALVO_EXEMPLO], ALVO_EXEMPLO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, anoEvento=1718)], _com(ALVO_EXEMPLO, anoEvento=1718)),
    ("validarAlvo", [{"nome": "TERMO"}],
     {"nome": "TERMO", "naturalidade": None, "anoEvento": None, "margemAnos": 5,
      "conjuge": None}),
    ("validarAlvo", [_com(ALVO_EXEMPLO, anoEvento="1718")], ERRO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, anoEvento=99999)], ERRO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, margemAnos=-1)], ERRO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, nome="")], ERRO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, nome="a\nb")], ERRO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, nome="a\u2028b")], ERRO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, nome="x" * 500)], ERRO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, conjuge=7)], ERRO),
    ("validarAlvo", [None], ERRO),
    # N4 conferenciaIds e validarLista
    ("conferenciaIds", [["a"]], "fnv1a32:e40c292c"),
    ("conferenciaIds", [["foobar"]], "fnv1a32:bf9cf968"),
    ("conferenciaIds", [["101", "102", "103"]], "fnv1a32:1ac63334"),
    ("validarLista", [LISTA_BOA, CFG_LISTA],
     {"inicio": 0, "total": 3, "ids": ["101", "102", "103"], "conferencia": "fnv1a32:1ac63334"}),
    ("validarLista", [{"fromIndex": 10, "total": 50, "returned": 2, "ids": ["7", 8],
                       "conferencia": fnv(["7", "8"])}, {"inicio": 10, "quantos": 2}],
     {"inicio": 10, "total": 50, "ids": ["7", "8"], "conferencia": fnv(["7", "8"])}),
    # um digito trocado: contagem, formato e unicidade passam, so a conferencia apanha
    ("validarLista", [_com(LISTA_BOA, ids=["101", "102", "113"]), CFG_LISTA], ERRO),
    ("validarLista", [_com(LISTA_BOA, ids=["101", "101", "103"],
                           conferencia=fnv(["101", "101", "103"])), CFG_LISTA], ERRO),
    ("validarLista", [_com(LISTA_BOA, returned=2), CFG_LISTA], ERRO),
    ("validarLista", [_com(LISTA_BOA, fromIndex=1), CFG_LISTA], ERRO),
    ("validarLista", [_com(LISTA_BOA, total=5), CFG_LISTA], ERRO),
    ("validarLista", [_com(LISTA_BOA, ids="101,102,103"), CFG_LISTA], ERRO),
    ("validarLista", [_com(LISTA_BOA, ids=["101", "102", "10x"]), CFG_LISTA], ERRO),
    # N5 linhas de comando
    ("montarComandoDownload", [CFG_CMD_WIN, ["101", "102"], 6],
     'python "C:\\skill\\scripts\\digitarq.py" download-lote --pasta "C:\\dados\\livro 1"'
     ' --orcamento 6 101 102'),
    ("montarComandoDownload", [CFG_CMD_POSIX, ["101", "102"], 6],
     'python3 "/opt/skill/scripts/digitarq.py" download-lote --pasta "/dados/livro 1"'
     ' --orcamento 6 101 102'),
    ("montarInstrucaoListagem", [CFG_CMD_POSIX],
     lambda t: 'python3 "/opt/skill/scripts/digitarq.py" images "abc-123" --start 24 --max 12'
               ' --json' in t.split("\n") and "curl" not in t),
    ("montarInstrucaoDownload", [CFG_CMD_WIN, ["101", "102"], 6],
     lambda t: 'python "C:\\skill\\scripts\\digitarq.py" download-lote --pasta "C:\\dados\\livro'
               ' 1" --orcamento 6 101 102' in t.split("\n") and "curl" not in t
               and "UMA unica vez" in t and "10 minutos" in t),
    # N6 instrucao do leitor
    ("montarInstrucaoLeitor", [{"arquivos": ["C:\\dados\\livro 1\\117.jpg",
                                             "C:\\dados\\livro 1\\118.jpg"],
                                "alvo": ALVO_RANK}], _texto_leitor_ok),
    # N7 validarRetornoDownload: nunca lanca; invalido debita a concessao inteira
    ("validarRetornoDownload", [None, ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", ["texto", ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [[], ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": 1, "itens": "x"}, ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": 2, "itens": [{"id": "1", "estado": "ok"},
                                                          {"id": "3", "estado": "ok"}]},
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": 2, "itens": [{"id": "1", "estado": "ok"},
                                                          {"id": "2", "estado": "feito"}]},
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": 2, "itens": [{"id": "1", "estado": "ok"}]},
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": 2, "itens": [{"id": "1", "estado": "ok"},
                                                          {"id": "1", "estado": "ok"}]},
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": -1, "itens": []}, ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": 999, "itens": [{"id": "1", "estado": "ok"},
                                                            {"id": "2", "estado": "ok"}]},
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": "12", "itens": [{"id": "1", "estado": "ok"},
                                                             {"id": "2", "estado": "ok"}]},
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": 2, "sinalServidor": 429,
                                 "itens": [{"id": "1", "estado": "ok"},
                                           {"id": "2", "estado": "ok"}]}, ["1", "2"], 6],
     INVALIDO_12),
    ("validarRetornoDownload", [{"pedidos": 4, "sinalServidor": None, "parada": None,
                                 "itens": [{"id": 2, "estado": "falhou"},
                                           {"id": "1", "estado": "cache"}]}, ["1", "2"], 6],
     {"ok": ["1"], "falhou": ["2"], "pendente": [], "pedidos": 4, "sinal": None,
      "valido": True}),
    ("validarRetornoDownload", [{"pedidos": 6, "sinalServidor": "429", "parada": None,
                                 "itens": [{"id": "1", "estado": "ok"},
                                           {"id": "2", "estado": "pendente"}]}, ["1", "2"], 6],
     {"ok": ["1"], "falhou": [], "pendente": ["2"], "pedidos": 6, "sinal": "429",
      "valido": True}),
    ("validarRetornoDownload", [{"pedidos": 3, "sinalServidor": None, "parada": "servidor",
                                 "itens": [{"id": "1", "estado": "falhou"},
                                           {"id": "2", "estado": "pendente"}]}, ["1", "2"], 6],
     {"ok": [], "falhou": ["1"], "pendente": ["2"], "pedidos": 3, "sinal": "servidor",
      "valido": True}),
    # N8 validarRetornoLeitor com retorno malformado: nunca lanca
    ("validarRetornoLeitor", [None, ["117", "118"]],
     _leitor_vazio("retorno do leitor nao e objeto")),
    ("validarRetornoLeitor", [[_pag()], ["117", "118"]],
     _leitor_vazio("retorno do leitor nao e objeto")),
    ("validarRetornoLeitor", [{"paginas": "nenhuma"}, ["117", "118"]],
     _leitor_vazio("retorno do leitor sem vetor paginas")),
    ("validarRetornoLeitor", [{"paginas": [None]}, ["117", "118"]],
     _leitor_vazio("pagina que nao e objeto")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos="nenhum")]}, ["117", "118"]],
     _leitor_vazio("pagina 117: assentos nao e vetor")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": "t",
                                                            "pessoas": "nenhuma"}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": "t",
                                                            "pessoas": [None]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(estado="inventado")]}, ["117", "118"]],
     _leitor_vazio("pagina 117: estado invalido")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[])]}, ["117", "118"]],
     _leitor_vazio("pagina 117: lida sem assentos")),
    ("validarRetornoLeitor", [{"paginas": [{"fileId": "117", "estado": "lida"}]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: lida sem assentos")),
    ("validarRetornoLeitor", [{"paginas": [{"fileId": "../117", "estado": "lida"}]},
                              ["117", "118"]],
     _leitor_vazio("pagina com fileId invalido")),
    ("validarRetornoLeitor", [{"paginas": [
        {"fileId": 117, "estado": "sem_assento"},
        {"fileId": "999", "estado": "sem_assento"},
        _pag(fileId="118", folio="12v", anoCabecalho=1718, notas="n"),
        {"fileId": "118", "estado": "ilegivel"}]}, ["117", "118"]],
     {"paginas": [{"fileId": "117", "estado": "sem_assento", "folio": "", "anoCabecalho": None,
                   "notas": "", "assentos": []},
                  {"fileId": "118", "estado": "lida", "folio": "12v", "anoCabecalho": 1718,
                   "notas": "n", "assentos": [ASSENTO_X]}],
      "semRetorno": [], "foraDoLote": ["999"],
      "problemas": ["pagina 118 repetida; ficou a primeira"]}),
    # N9 markHomonyms e rankCandidates (acentos, ponto por assento, ordem estavel)
    ("markHomonyms", [[_assento("1", [{"nome": "Jos\u00e9 da Silva", "naturalidade": "Lugar-A"}]),
                       _assento("2", [{"nome": "JOSE DA SILVA", "naturalidade": "lugar-b"}],
                                notas="tinta fraca"),
                       _assento("3", [{"nome": "Maria", "naturalidade": "Lugar-A"}]),
                       _assento("4", [{"nome": "Maria", "naturalidade": "Lug\u00e1r-a"}])]],
     lambda r: [a["notas"] for a in r] == [NOTA, "tinta fraca; " + NOTA, "", ""]),
    ("rankCandidates", [ASSENTOS_RANK, ALVO_RANK],
     lambda r: _projecao_rank(r) == [[8, "2"], [2, "1"], [2, "4"], [1, "3"]]),
    ("rankCandidates", [ASSENTOS_RANK, _com(ALVO_RANK, naturalidade=None, anoEvento=None)],
     lambda r: _projecao_rank(r) == [[5, "2"], [2, "1"], [2, "4"]]),
    # N10 coverageSummary: conta por pagina, preserva semRetorno
    ("coverageSummary", [PAGINAS_COB, ["1", "2", "3", "4"], {}], COB_BASE),
    ("coverageSummary", [PAGINAS_COB, ["1", "2", "3"], {"janelaCobreLivro": True}],
     _com(COB_BASE, imagensAtribuidas=3, semRetorno=[], janelaCobreLivro=True,
          coberturaCompleta=True)),
    ("coverageSummary", [PAGINAS_COB, ["1", "2", "3", "4"], {"falhaDownload": ["4"]}],
     _com(COB_BASE, semRetorno=[], falhaDownload=["4"])),
    ("coverageSummary", [PAGINAS_COB, ["1", "2", "3", "4"], {"naoDespachadas": ["4"]}],
     _com(COB_BASE, semRetorno=[], naoDespachadas=["4"])),
    ("coverageSummary", [PAGINAS_COB + [_com(PAGINAS_COB[1], fileId="4",
                                              estado="precisa_realce")],
                         ["1", "2", "3", "4"], {}],
     _com(COB_BASE, paginasComRetorno=4, semRetorno=[], precisaRealce=["4"])),
    ("coverageSummary", [PAGINAS_COB + [_com(PAGINAS_COB[1], fileId="4",
                                              estado="falha_arquivo")],
                         ["1", "2", "3", "4"], {}],
     _com(COB_BASE, paginasComRetorno=4, semRetorno=[], falhaArquivo=["4"])),
    ("coverageSummary", [PAGINAS_COB + [_com(PAGINAS_COB[1], fileId="4", estado="ilegivel")],
                         ["1", "2", "3", "4"], {}],
     _com(COB_BASE, paginasComRetorno=4, semRetorno=[], ilegiveis=["4"],
          coberturaCompleta=True)),
    ("chunk", [[1, 2, 3, 4, 5], 2], [[1, 2], [3, 4], [5]]),
]

_ARGS_BASE = {"guid": "abc-123", "pasta": "C:\\dados\\livro 1", "raizSkill": "C:\\skill",
              "alvo": ALVO_EXEMPLO}
VETORES += [
    ("validarArgs", [_ARGS_BASE],
     {"guid": "abc-123", "lista": None, "pasta": "C:\\dados\\livro 1",
      "raizSkill": "C:\\skill", "alvo": ALVO_EXEMPLO, "inicio": 0, "quantos": 120,
      "orcamento": 120, "leitores": 4, "tamanhoLote": 12, "python": "python",
      "agenteLeitor": None}),
    ("validarArgs", [_com(_ARGS_BASE, guid=UNDEF, lista=LISTA_BOA, agenteLeitor="leitor-folios",
                          python="py", leitores=1, tamanhoLote=13, orcamento=2000)],
     lambda c: (c["inicio"], c["quantos"], c["guid"], c["agenteLeitor"], c["python"],
                c["leitores"], c["tamanhoLote"], c["orcamento"])
     == (0, 3, None, "leitor-folios", "py", 1, 13, 2000)),
] + [("validarArgs", [_com(_ARGS_BASE, **{campo: valor})], ERRO) for campo, valor in [
    ("leitores", 0), ("leitores", NAN), ("leitores", "2"), ("leitores", 2.5),
    ("leitores", INF), ("leitores", 9), ("leitores", True), ("tamanhoLote", 14),
    ("orcamento", 0), ("orcamento", 2001), ("quantos", 0), ("quantos", 501), ("inicio", -1),
    ("pasta", "dados\\livro"), ("raizSkill", "C:\\skill\\"), ("python", "python.exe"),
    ("python", "python; rm"), ("agenteLeitor", "Leitor Folios"), ("guid", "-x"),
    ("alvo", None),
]] + [
    ("validarArgs", [_com(_ARGS_BASE, guid=UNDEF)], ERRO),
    ("validarArgs", [None], ERRO),
    ("validarArgs", [_com(_ARGS_BASE, lista=_com(LISTA_BOA, ids="x"))], ERRO),
    ("validarArgs", [_com(_ARGS_BASE, lista=LISTA_BOA, inicio=5)], ERRO),
]


_CACHE = {}


def resultados(ling):
    """Todos os vetores numa so ida ao Node (ou ao Python), guardados para os testes."""
    if ling not in _CACHE:
        _CACHE[ling] = chamar(ling, [(fn, args) for fn, args, _ in VETORES])
    return _CACHE[ling]


def _id_vetor(n):
    fn, args, _ = VETORES[n]
    return "%02d-%s" % (n, fn)


@pytest.mark.parametrize("ling", LINGUAGENS)
@pytest.mark.parametrize("n", range(len(VETORES)), ids=_id_vetor)
def test_vetor(ling, n):
    if ling == "js" and NODE is None:
        pytest.skip("Node opcional fora do CI")
    fn, args, esperado = VETORES[n]
    obtido = resultados(ling)[n]
    assert "estranho" not in obtido, "excecao inesperada (defeito, nao recusa): %r" % obtido
    if esperado is ERRO:
        assert "erro" in obtido, "%s(%r) devia recusar e devolveu %r" % (fn, args, obtido)
    elif callable(esperado):
        assert "ok" in obtido, obtido
        assert esperado(obtido["ok"]), obtido["ok"]
    else:
        assert obtido == {"ok": esperado}


# --------------------------------------------------------------------------- #
# Formato do ficheiro JS
# --------------------------------------------------------------------------- #
def _texto_js():
    return JS.read_text(encoding="utf-8")


def test_js_comeca_por_meta_literal_puro():
    src = _texto_js()
    assert src.startswith("export const meta = {\n")
    literal = src[:src.index("\n}\n") + 3]
    # O Claude Code exige um literal puro: sem interpolacao, chamada nem espalhamento.
    for proibido in ("`", "${", "(", ")", "..."):
        assert proibido not in literal, "meta contem %r" % proibido


def test_js_tem_um_marcador_e_uma_instrucao_de_execucao():
    src = _texto_js()
    assert src.count(MARCA_JS) == 1
    execucao = [x for x in src.split(MARCA_JS)[1].splitlines() if x.strip()]
    assert execucao == ["return await maestro({ agent, parallel, phase, log, args })"]


def test_js_fases_usadas_estao_em_meta():
    src = _texto_js()
    titulos = re.findall(r"\{ title: '([^']+)'", src[:src.index("\n}\n")])
    usadas = set(re.findall(r"phase\('([^']+)'\)", src)) | set(
        re.findall(r"phase: '([^']+)'", src))
    assert titulos == ["Listar", "Baixar", "Ler", "Consolidar"]
    assert usadas <= set(titulos), usadas - set(titulos)
    assert "const FASES = ['Listar', 'Baixar', 'Ler', 'Consolidar']" in src


def test_js_sem_rede_relogio_nem_sorteio():
    """C8, parte estatica. A parte dinamica e o contexto vm dos cenarios."""
    defs = _texto_js().split(MARCA_JS)[0]
    for padrao in (r"\bfetch\s*\(", r"\brequire\s*\(", r"\bprocess\.", r"\bsetTimeout\s*\(",
                   r"\bDate\b", r"Math\.random", r"\bimport\s*\(", r"module\.exports",
                   r"'use strict'", r"\bcurl\s+-", r"https?://"):
        assert not re.search(padrao, defs), padrao


@precisa_node
def test_js_alvo_exemplo_passa_na_validacao():
    """N3: o ALVO de exemplo do proprio template tem de ser aceite (anoEvento null)."""
    r = node("const api = definicoes(['ALVO_EXEMPLO', 'validarAlvo']);"
             "sair([api.ALVO_EXEMPLO, api.validarAlvo(api.ALVO_EXEMPLO)]);", {})
    assert r[0] == r[1] == ALVO_EXEMPLO
