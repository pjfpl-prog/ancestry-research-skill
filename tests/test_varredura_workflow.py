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
    # So a quebra de linha separa: splitlines() tambem parte em U+2028, que o JSON leva cru.
    linhas = r.stdout.rstrip("\r\n").split("\n")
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


LINGUAGENS = ["js", "py"]


# --------------------------------------------------------------------------- #
# Ponte para o Python (definicoes sem a linha de execucao)
# --------------------------------------------------------------------------- #
def definicoes_py():
    src = PY.read_text(encoding="utf-8")
    partes = src.split(MARCA_PY)
    assert len(partes) == 2, "marcador de execucao ausente ou repetido"
    g = {"__name__": "varredura_workflow_definicoes"}
    exec(compile(partes[0], str(PY), "exec"), g)
    return g


def snake(nome):
    """Regra unica de nomes: camelCase do JS -> snake_case do Python."""
    return re.sub(r"(?<!^)([A-Z])", lambda m: "_" + m.group(1).lower(), nome)


def _dec_py(v):
    if isinstance(v, list):
        return [_dec_py(x) for x in v]
    if isinstance(v, dict):
        if "$nan" in v:
            return float("nan")
        if "$inf" in v:
            return float("inf")
        if "$ninf" in v:
            return float("-inf")
        return {k: _dec_py(x) for k, x in v.items()
                if not (isinstance(x, dict) and x.get("$undef"))}
    return v


def chamar_py(chamadas):
    g = definicoes_py()
    out = []
    for fn, args in chamadas:
        try:
            v = g[snake(fn)](*_dec_py(args))
            out.append({"ok": json.loads(json.dumps(v))})
        except ValueError as exc:  # so a recusa do proprio maestro (falha) conta
            out.append({"erro": str(exc)})
        except Exception as exc:  # noqa: BLE001 - qualquer outra e defeito
            out.append({"estranho": repr(exc)})
    return out


def chamar(ling, chamadas):
    return chamar_js(chamadas) if ling == "js" else chamar_py(chamadas)


def fnv_texto(s):
    h = 0x811C9DC5
    for c in s.encode("ascii"):
        h = ((h ^ c) * 16777619) & 0xFFFFFFFF
    return "fnv1a32:%08x" % h


def conf(guid, inicio, total, ids):
    """Conferencia da lista: FNV-1a de "GUID|inicio|total|ids" (igual ao digitarq.py)."""
    return fnv_texto("%s|%d|%d|%s" % (guid, inicio, total, ",".join(ids)))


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
LISTA_BOA = {"guid": "abc-123", "fromIndex": 0, "total": 3, "returned": 3,
             "ids": ["101", "102", "103"], "conferencia": "fnv1a32:8891673c"}
CFG_LISTA = {"guid": "abc-123", "inicio": 0, "quantos": 120}
INVALIDO_12 = {"ok": [], "falhou": ["1", "2"], "pendente": [], "pedidos": 6, "sinal": None,
               "fatal": None, "orcamentoEsgotado": False, "erro": None,
               "erros": {"1": "retorno do baixador invalido", "2": "retorno do baixador invalido"},
               "valido": False}


def _it(ident, estado, tentativas):
    return {"id": ident, "estado": estado, "tentativas": tentativas}


def _valido(ok=(), falhou=(), pendente=(), pedidos=0, sinal=None, fatal=None,
            orcamento_esgotado=False, erro=None, erros=None):
    return {"ok": list(ok), "falhou": list(falhou), "pendente": list(pendente),
            "pedidos": pedidos, "sinal": sinal, "fatal": fatal,
            "orcamentoEsgotado": orcamento_esgotado, "erro": erro,
            "erros": erros if erros is not None else {i: "falhou" for i in falhou},
            "valido": True}


def _ret(pedidos, itens, parada=None, codigo=0, sinal=None, **extra):
    """Retorno do download-lote para um lote de concessao 6, coerente por omissao."""
    r = {"versao": 1, "tipo": "alta", "orcamento": 6, "pedidos": pedidos, "parada": parada,
         "sinalServidor": sinal, "erro": None, "codigo": codigo, "itens": itens}
    r.update(extra)
    return r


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
    # A17: comprimento em code points nos dois (61 caracteres fora do plano basico
    # passavam no Python e eram recusados no JS, que contava 122 unidades UTF-16)
    ("validarAlvo", [_com(ALVO_EXEMPLO, nome="\U0001d538" * 61)],
     _com(ALVO_EXEMPLO, nome="\U0001d538" * 61)),
    ("validarAlvo", [_com(ALVO_EXEMPLO, nome="\U0001d538" * 121)], ERRO),
    ("validarAlvo", [_com(ALVO_EXEMPLO, nome="   ")], ERRO),
    # so um acento combinante: norm() deixa vazio e casaria com qualquer nome vazio
    ("validarAlvo", [_com(ALVO_EXEMPLO, nome="\u0301")], ERRO),
    # N4 fnv1a32, conferenciaLista e validarLista
    ("fnv1a32", ["a"], "fnv1a32:e40c292c"),
    ("fnv1a32", ["foobar"], "fnv1a32:bf9cf968"),
    ("fnv1a32", ["101,102,103"], "fnv1a32:1ac63334"),
    ("conferenciaLista", ["abc-123", 0, 3, ["101", "102", "103"]], "fnv1a32:8891673c"),
    ("conferenciaLista", ["guid", 5, 10, ["6"]], "fnv1a32:b34cbb0e"),
    ("validarLista", [LISTA_BOA, CFG_LISTA],
     {"inicio": 0, "total": 3, "ids": ["101", "102", "103"], "conferencia": "fnv1a32:8891673c"}),
    ("validarLista", [{"guid": "abc-123", "fromIndex": 10, "total": 50, "returned": 2,
                       "ids": ["7", 8], "conferencia": conf("abc-123", 10, 50, ["7", "8"])},
                      {"guid": "abc-123", "inicio": 10, "quantos": 2}],
     {"inicio": 10, "total": 50, "ids": ["7", "8"],
      "conferencia": conf("abc-123", 10, 50, ["7", "8"])}),
    # um digito trocado: contagem, formato e unicidade passam, so a conferencia apanha
    ("validarLista", [_com(LISTA_BOA, ids=["101", "102", "113"]), CFG_LISTA], ERRO),
    ("validarLista", [_com(LISTA_BOA, ids=["101", "101", "103"],
                           conferencia=conf("abc-123", 0, 3, ["101", "101", "103"])),
                      CFG_LISTA], ERRO),
    # A4: a lista de OUTRO livro, com conferencia certa para esse outro livro
    ("validarLista", [_com(LISTA_BOA, guid="xyz-9",
                           conferencia=conf("xyz-9", 0, 3, ["101", "102", "103"])),
                      CFG_LISTA], ERRO),
    ("validarLista", [_com(LISTA_BOA, guid=UNDEF), CFG_LISTA], ERRO),
    # A4: total trocado com a contagem ainda a bater (janela de 3): so a conferencia apanha
    ("validarLista", [_com(LISTA_BOA, total=30), _com(CFG_LISTA, quantos=3)], ERRO),
    # lista vazia nunca e varredura: no meio do livro, depois do fim, livro sem imagens e
    # o que o agente devolve quando a listagem nao deu JSON. O primeiro vetor e o defeito
    # original: com a lista pronta, quantos sai 0 da propria lista e a contagem passava.
    ("validarLista", [{"guid": "abc-123", "fromIndex": 40, "total": 600, "returned": 0,
                       "ids": [], "conferencia": conf("abc-123", 40, 600, [])},
                      {"guid": "abc-123", "inicio": 40, "quantos": 0}], ERRO),
    ("validarLista", [{"guid": "abc-123", "fromIndex": 40, "total": 600, "returned": 0,
                       "ids": [], "conferencia": conf("abc-123", 40, 600, [])},
                      {"guid": "abc-123", "inicio": 40, "quantos": 120}],
     ERRO),
    ("validarLista", [{"guid": "abc-123", "fromIndex": 200, "total": 100, "returned": 0,
                       "ids": [], "conferencia": conf("abc-123", 200, 100, [])},
                      {"guid": "abc-123", "inicio": 200, "quantos": 120}], ERRO),
    ("validarLista", [{"guid": "abc-123", "fromIndex": 0, "total": 0, "returned": 0,
                       "ids": [], "conferencia": conf("abc-123", 0, 0, [])}, CFG_LISTA], ERRO),
    ("validarLista", [{"guid": "abc-123", "fromIndex": 0, "total": 0, "returned": 0,
                       "ids": [], "conferencia": ""}, CFG_LISTA],
     ERRO),
    # R12: a conferencia so aceita texto ASCII nos tres (digitarq.py, JS e Python)
    ("fnv1a32", ["\u00e1"], ERRO),
    ("fnv1a32", ["\U0001f600"], ERRO),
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
    # N7 validarRetornoDownload: nunca lanca; invalido debita a concessao inteira.
    # Cada vetor invalido tem UMA violacao; o resto do retorno e coerente.
    ("validarRetornoDownload", [None, ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", ["texto", ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [[], ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, "x"), ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("3", "ok", 1)]), ["1", "2"], 6],
     INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("2", "feito", 1)]),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1)]), ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("1", "ok", 1)]), ["1", "2"], 6],
     INVALIDO_12),
    ("validarRetornoDownload", [_ret(-1, []), ["1", "2"], 6], INVALIDO_12),
    # pedidos acima da concessao, com a soma das tentativas a bater (so o teto apanha)
    ("validarRetornoDownload", [_ret(7, [_it("1", "ok", 3), _it("2", "ok", 3),
                                         _it("3", "ok", 1)]), ["1", "2", "3"], 6],
     _com(INVALIDO_12, falhou=["1", "2", "3"],
          erros={x: "retorno do baixador invalido" for x in ("1", "2", "3")})),
    ("validarRetornoDownload", [_ret("2", [_it("1", "ok", 1), _it("2", "ok", 1)]), ["1", "2"], 6],
     INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("2", "ok", 1)], sinal=429),
                                ["1", "2"], 6], INVALIDO_12),
    # A2: numeros que o programa nao produz. "0 pedidos" com tudo baixado nao debitava.
    ("validarRetornoDownload", [_ret(0, [_it("1", "ok", 1), _it("2", "ok", 1)]), ["1", "2"], 6],
     INVALIDO_12),
    ("validarRetornoDownload", [_ret(0, [_it("1", "ok", 0), _it("2", "ok", 0)]), ["1", "2"], 6],
     INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("2", "cache", 1)]),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [{"id": "1", "estado": "ok"}, _it("2", "ok", 1)]),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(5, [_it("1", "ok", 4), _it("2", "ok", 1)]), ["1", "2"], 6],
     INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", "1"), _it("2", "ok", 1)]),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", True), _it("2", "ok", 1)]),
                                ["1", "2"], 6], INVALIDO_12),
    # A2: contrato inteiro (versao, tipo, concessao, codigo x parada x estados)
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("2", "ok", 1)], versao=2),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("2", "ok", 1)],
                                     tipo="miniatura"), ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("2", "ok", 1)], orcamento=120),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, [_it("1", "falhou", 1), _it("2", "cache", 0)]),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)]),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("2", "ok", 1)], codigo=10),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)],
                                     codigo=10), ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 1), _it("2", "ok", 1)], codigo=99),
                                ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)],
                                     parada="inventada", codigo=11), ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)],
                                     parada="orcamento", codigo=12), ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)],
                                     parada=None, codigo=130), ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [{k: v for k, v in _ret(2, [_it("1", "ok", 1),
                                                           _it("2", "ok", 1)]).items()
                                 if k != "parada"}, ["1", "2"], 6], INVALIDO_12),
    # parada que nao e texto (o JS convertia ["erro"] em "erro" e perdia a parada fatal)
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)],
                                     parada=["erro"], codigo=1), ["1", "2"], 6], INVALIDO_12),
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)],
                                     parada={"toString": None}, codigo=1), ["1", "2"], 6],
     INVALIDO_12),
    # parada no orcamento sem ter gasto a concessao
    ("validarRetornoDownload", [_ret(0, [_it("1", "pendente", 0), _it("2", "pendente", 0)],
                                     parada="orcamento", codigo=11), ["1", "2"], 6], INVALIDO_12),
    # sinalServidor e obrigatorio (um 429 recuperado nao pode sumir na copia)
    ("validarRetornoDownload", [{k: v for k, v in _ret(2, [_it("1", "ok", 1),
                                                           _it("2", "ok", 1)]).items()
                                 if k != "sinalServidor"}, ["1", "2"], 6], INVALIDO_12),
    # erro vazio do item vira "falhou" nos dois
    ("validarRetornoDownload", [_ret(3, [dict(_it(2, "falhou", 3), erro=""),
                                         _it("1", "cache", 0)], codigo=10), ["1", "2"], 6],
     _valido(ok=["1"], falhou=["2"], pedidos=3)),
    # invalido com mensagem do programa: a mensagem segue para os problemas
    ("validarRetornoDownload", [_ret(0, [], parada="erro", codigo=1,
                                     erro="erro de disco em 'X': sem espaco"), ["1", "2"], 6],
     _com(INVALIDO_12, erro="erro de disco em 'X': sem espaco")),
    # validos
    ("validarRetornoDownload", [_ret(3, [_it(2, "falhou", 3), _it("1", "cache", 0)], codigo=10),
                                ["1", "2"], 6],
     _valido(ok=["1"], falhou=["2"], pedidos=3)),
    ("validarRetornoDownload", [_ret(3, [dict(_it(2, "falhou", 3), erro="HTTP 404 x"),
                                         _it("1", "cache", 0)], codigo=10), ["1", "2"], 6],
     _valido(ok=["1"], falhou=["2"], pedidos=3, erros={"2": "HTTP 404 x"})),
    ("validarRetornoDownload", [_ret(3, [_it("1", "ok", 2), _it("2", "ok", 1)], sinal="429"),
                                ["1", "2"], 6],
     _valido(ok=["1", "2"], pedidos=3, sinal="429")),
    ("validarRetornoDownload", [_ret(1, [_it("1", "falhou", 1), _it("2", "pendente", 0)],
                                     parada="servidor", codigo=12), ["1", "2"], 6],
     _valido(falhou=["1"], pendente=["2"], pedidos=1, sinal="servidor")),
    ("validarRetornoDownload", [_ret(6, [_it("1", "ok", 3), _it("2", "pendente", 3)],
                                     parada="orcamento", codigo=11), ["1", "2"], 6],
     _valido(ok=["1"], pendente=["2"], pedidos=6, orcamento_esgotado=True)),
    # A1: interrupcao e erro no meio do lote param a rodada (fatal), nao so o sinal
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)],
                                     parada="interrompido", codigo=130), ["1", "2"], 6],
     _valido(ok=["1"], pendente=["2"], pedidos=1, fatal="interrompido")),
    ("validarRetornoDownload", [_ret(1, [_it("1", "ok", 1), _it("2", "pendente", 0)],
                                     parada="erro", codigo=1, erro="registo preso"),
                                ["1", "2"], 6],
     _valido(ok=["1"], pendente=["2"], pedidos=1, fatal="erro", erro="registo preso")),
    # um 429 e depois a interrupcao: as duas coisas chegam
    ("validarRetornoDownload", [_ret(2, [_it("1", "ok", 2), _it("2", "pendente", 0)],
                                     parada="interrompido", codigo=130, sinal="429"),
                                ["1", "2"], 6],
     _valido(ok=["1"], pendente=["2"], pedidos=2, sinal="429", fatal="interrompido")),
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
        {"fileId": "118", "estado": "ilegivel"},
        {"fileId": "118", "estado": "sem_assento"}]}, ["117", "118"]],
     # A10: pagina repetida nao fica com a primeira versao (a segunda podia trazer o
     # achado); vai para semRetorno, como o guia 06 diz, e o problema sai uma vez so.
     {"paginas": [{"fileId": "117", "estado": "sem_assento", "folio": "", "anoCabecalho": None,
                   "notas": "", "assentos": []}],
      "semRetorno": ["118"], "foraDoLote": ["999"],
      "problemas": ["pagina 118 repetida; vai para semRetorno"]}),
    # A9: sem transcricao nao ha achado; assento so em pagina lida
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": "",
                                                            "pessoas": [{"nome": "X"}]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": " \u00a0\t",
                                                            "pessoas": [{"nome": "X"}]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "pessoas": [{"nome": "X"}]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": "\u0085",
                                                            "pessoas": [{"nome": "X"}]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": "[?] [?]",
                                                            "pessoas": [{"nome": "X"}]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": " ",
                                                            "transcricao": "t",
                                                            "pessoas": [{"nome": "X"}]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": "t",
                                                            "pessoas": []}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": "t",
                                                            "pessoas": [{"nome": "  "}]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[{"tipoAssento": "b",
                                                            "transcricao": "t",
                                                            "pessoas": [{"nome": "\u0301"}]}])]},
                              ["117", "118"]],
     _leitor_vazio("pagina 117: assento malformado")),
    # repetida depois de uma copia malformada: os dois problemas ficam registados
    ("validarRetornoLeitor", [{"paginas": [_pag(estado="inventado"), _pag()]}, ["117", "118"]],
     _leitor_vazio("pagina 117: estado invalido", "pagina 117 repetida; vai para semRetorno")),
    # juizos fora do conjunto viram vazio; acento e maiuscula nao contam
    ("validarRetornoLeitor", [{"paginas": [_pag(assentos=[
        {"tipoAssento": "batismo", "transcricao": "t", "pessoas": [{"nome": "X"}],
         "isAlvo": "N\u00e3o", "isHomonimo": "qualquer", "confianca": " ALTA "}])]},
        ["117"]],
     lambda r: [(a["isAlvo"], a["isHomonimo"], a["confianca"])
                for a in r["paginas"][0]["assentos"]] == [("nao", "", "alta")]),
    ("validarRetornoLeitor", [{"paginas": [_pag(estado="sem_assento")]}, ["117", "118"]],
     _leitor_vazio("pagina 117: estado sem_assento com assentos")),
    ("validarRetornoLeitor", [{"paginas": [_pag(estado="ilegivel")]}, ["117", "118"]],
     _leitor_vazio("pagina 117: estado ilegivel com assentos")),
    # N9 markHomonyms e rankCandidates (acentos, ponto por assento, ordem estavel)
    ("markHomonyms", [[_assento("1", [{"nome": "Jos\u00e9 da Silva", "naturalidade": "Lugar-A"}]),
                       _assento("2", [{"nome": "JOSE DA SILVA", "naturalidade": "lugar-b"}],
                                notas="tinta fraca"),
                       _assento("3", [{"nome": "Maria", "naturalidade": "Lugar-A"}]),
                       _assento("4", [{"nome": "Maria", "naturalidade": "Lug\u00e1r-a"}])]],
     lambda r: [a["notas"] for a in r] == [NOTA, "tinta fraca; " + NOTA, "", ""]),
    # A7: nomes iguais a propriedades herdadas de Object nao derrubam o JS
    ("markHomonyms", [[_assento("1", [{"nome": "Constructor", "naturalidade": "Lugar-A"}]),
                       _assento("2", [{"nome": "constructor", "naturalidade": "Lugar-B"}]),
                       _assento("3", [{"nome": "toString"}, {"nome": "__proto__"}]),
                       _assento("4", [{"nome": "__proto__", "naturalidade": "Lugar-C"}])]],
     lambda r: [a["notas"] for a in r] == [NOTA, NOTA, "", ""]),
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
    ("validarArgs", [_com(_ARGS_BASE, lista=LISTA_BOA, agenteLeitor="leitor-folios",
                          python="py", leitores=1, tamanhoLote=13, orcamento=2000)],
     lambda c: (c["inicio"], c["quantos"], c["guid"], c["agenteLeitor"], c["python"],
                c["leitores"], c["tamanhoLote"], c["orcamento"])
     == (0, 3, "abc-123", "leitor-folios", "py", 1, 13, 2000)),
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
    # A4: o guid dos args e obrigatorio (a intencao do operador) e a lista traz o seu
    ("validarArgs", [_com(_ARGS_BASE, guid=UNDEF, lista=LISTA_BOA)], ERRO),
    ("validarArgs", [_com(_ARGS_BASE, lista=_com(LISTA_BOA, guid=UNDEF))], ERRO),
    ("validarArgs", [_com(_ARGS_BASE, guid="xyz-9", lista=LISTA_BOA)], ERRO),
    ("validarArgs", [_com(_ARGS_BASE, lista=_com(LISTA_BOA, guid="-x"))], ERRO),
    # A17: em Python False == 0 e True == 1; o JS compara com ===
    ("validarArgs", [_com(_ARGS_BASE, lista=LISTA_BOA, inicio=False)], ERRO),
    ("validarArgs", [_com(_ARGS_BASE, lista=_com(LISTA_BOA, ids=["101"], returned=1,
                                                 total=1), quantos=True)], ERRO),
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
    assert usadas and usadas <= set(titulos), usadas - set(titulos)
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


# --------------------------------------------------------------------------- #
# CENARIOS: o workflow inteiro com agentes falsos, sem relogio
# --------------------------------------------------------------------------- #
# Um cenario e so dados (o mesmo JSON vai para o Node e para o Python):
#   args       os args do workflow
#   politica   qual agente pendente o teste solta primeiro:
#              "baixar_primeiro" (pior caso para acumular leitores) ou "ler_primeiro"
#   listar     resposta do agente de listagem
#   baixar     {lote: acao}; ler: {lote: acao}. Acao "ok" (padrao) responde bem;
#              {"$mesclar": {...}} responde bem com estes campos trocados;
#              {"$literal": v} responde v; {"$lancar": 1} faz o agente falhar.
# O baixador falso le a concessao e os ids da LINHA DE COMANDO do prompt, e o
# leitor falso le os caminhos e o ALVO do prompt: o que se testa e o texto real.

CENARIO_JS = r"""
const e = lerEntrada();
const spec = e.spec;
const fn = (() => {
  const ctx = contexto();
  return vm.runInContext('(async function (agent, parallel, pipeline, phase, log, args, ' +
    'budget) {\n' + corpo() + '\n})', ctx);
})();
const TIPOS = { listar: 0, baixar: 1, ler: 2 };
const chave = (r) => { const [t, i] = r.split(':'); return [TIPOS[t], Number(i || 0)]; };
const ordenar = (ks) => ks.slice().sort((a, b) => {
  const x = chave(a), y = chave(b); return x[0] - y[0] || x[1] - y[1]; });
function escolher(ks) {
  const ler = ks.filter((k) => k.startsWith('ler:'));
  const outros = ks.filter((k) => !k.startsWith('ler:'));
  if (spec.politica === 'ler_primeiro') return (ler[0] || outros[0]);
  return (outros[0] || ler[0]);
}
function respostaOk(rot, prompt) {
  if (rot.startsWith('baixar:')) {
    const linha = prompt.split('\n').find((l) => l.indexOf(' download-lote ') >= 0);
    const t = linha.split(' ');
    const n = t.indexOf('--orcamento');
    const concedido = Number(t[n + 1]);
    const ids = t.slice(n + 2);
    st.concessoes[rot.split(':')[1]] = concedido;
    // Como o programa: um pedido por imagem ate a concessao; o resto fica pendente.
    const feitos = Math.min(ids.length, concedido);
    return { versao: 1, tipo: 'alta', pedidos: feitos, orcamento: concedido,
      parada: feitos < ids.length ? 'orcamento' : null, sinalServidor: null, erro: null,
      codigo: feitos < ids.length ? 11 : 0,
      itens: ids.map((id, n) => (n < feitos ? { id, estado: 'ok', tentativas: 1 }
        : { id, estado: 'pendente', tentativas: 0 })) };
  }
  if (rot.startsWith('ler:')) {
    const linhas = prompt.split('\n');
    const alvo = JSON.parse(linhas[linhas.indexOf('<<<ALVO') + 1]);
    const ids = linhas.filter((l) => l.startsWith('- ')).map((l) =>
      l.split(/[\\/]/).pop().replace(/\.jpg$/, ''));
    return { paginas: ids.map((id) => ({ fileId: id, estado: 'lida', folio: 'f' + id,
      anoCabecalho: 1700 + (Number(id) % 30), notas: '',
      assentos: [{ tipoAssento: 'batismo', transcricao: 'assento ' + id,
        pessoas: [{ nome: Number(id) % 7 === 0 ? alvo.nome : 'Pessoa ' + id,
          naturalidade: 'Lugar-X' }],
        isAlvo: 'nao', isHomonimo: 'nao', confianca: 'media', notas: '' }] })) };
  }
  return spec.listar;
}
const pend = new Map();
const st = { fotos: [], eventos: [], picoB: 0, picoL: 0, picoT: 0, agentes: 0, concessoes: {},
  fases: [], logs: [], opcoes: {}, prompts: {} };
function agent(prompt, opts) {
  return new Promise((res, rej) => {
    const rot = opts.label;
    if (pend.has(rot) || st.opcoes[rot]) throw new Error('rotulo repetido ' + rot);
    st.agentes++;
    st.eventos.push('ini ' + rot);
    st.opcoes[rot] = { phase: opts.phase || null, agentType: opts.agentType || null,
      schema: !!opts.schema };
    st.prompts[rot] = prompt;
    pend.set(rot, { prompt, res, rej });
    const ks = [...pend.keys()];
    st.picoB = Math.max(st.picoB, ks.filter((k) => k.startsWith('baixar:')).length);
    st.picoL = Math.max(st.picoL, ks.filter((k) => k.startsWith('ler:')).length);
    st.picoT = Math.max(st.picoT, ks.length);
  });
}
function soltar(rot) {
  const p = pend.get(rot);
  pend.delete(rot);
  st.eventos.push('fim ' + rot);
  const [tipo, lote] = rot.split(':');
  const bruta = (spec[tipo] || {})[lote || ''];
  const acao = bruta && typeof bruta === 'object' ? bruta : {};
  if (acao.$lancar) return p.rej(new Error('agente falhou'));
  if ('$literal' in acao) return p.res(acao.$literal);
  const ok = respostaOk(rot, p.prompt);
  if (acao.$mesclar) return p.res(Object.assign(ok, acao.$mesclar));
  return p.res(ok);
}
// Claude Code: thunk que lanca vira null; o parallel nunca rejeita.
const parallel = (thunks) =>
  Promise.all(thunks.map((t) => Promise.resolve().then(t).catch(() => null)));
const folga = () => new Promise((r) => setImmediate(r));
(async () => {
  let fim = false, resultado = null, erro = null;
  fn(agent, parallel, null, (t) => st.fases.push(t), (m) => st.logs.push(String(m)),
    dec(spec.args), { total: null })
    .then((r) => { resultado = r; fim = true; }, (x) => { erro = String(x.message); fim = true; });
  for (let n = 0; n < 20000 && !fim; n++) {
    await folga();
    if (fim) break;
    const ks = ordenar([...pend.keys()]);
    if (!ks.length) throw new Error('workflow parado sem agente pendente');
    st.fotos.push(ks);
    soltar(escolher(ks));
  }
  if (!fim) throw new Error('o workflow nao terminou');
  sair({ resultado, erro, st });
})().catch((x) => { console.error(x); process.exitCode = 1; });
"""


def cenario_js(spec):
    return node(CENARIO_JS, {"spec": spec})


CENARIO_POR_LINGUA = {"js": cenario_js}


def cenario(ling, spec):
    if ling == "js" and NODE is None:
        pytest.skip("Node opcional fora do CI")
    return CENARIO_POR_LINGUA[ling](spec)


def ids_seq(n, primeiro=1001):
    return [str(primeiro + i) for i in range(n)]


def lista_de(ids, inicio=0, total=None, guid="abc-123"):
    total = len(ids) + inicio if total is None else total
    return {"guid": guid, "fromIndex": inicio, "total": total, "returned": len(ids),
            "ids": ids, "conferencia": conf(guid, inicio, total, ids)}


# Lote 0 com 3 tentativas por imagem: 36 pedidos que batem com a soma das tentativas.
LOTE0_COM_36_PEDIDOS = {"pedidos": 36, "itens": [{"id": x, "estado": "ok", "tentativas": 3}
                                                 for x in ids_seq(12)]}

ALVO_CEN = {"nome": "Alvo Exemplo", "naturalidade": "Lugar-X", "anoEvento": None,
            "margemAnos": 5, "conjuge": None}


def args_de(ids=None, **kw):
    a = {"guid": "abc-123", "lista": lista_de(ids if ids is not None else ids_seq(30)),
         "pasta": "C:\\dados\\livro 1", "raizSkill": "C:\\skill", "alvo": ALVO_CEN}
    a.update(kw)
    return a


def indice(st, evento):
    assert evento in st["eventos"], evento
    return st["eventos"].index(evento)


def rotulos(st, prefixo):
    return [e[4:] for e in st["eventos"] if e.startswith("ini " + prefixo)]


LEITOR_MALFORMADO = [None, [], {"paginas": "nenhuma"}, {"paginas": [None]},
                     {"paginas": [{"fileId": "1013", "estado": "lida", "assentos": "nenhum"}]},
                     {"paginas": [{"fileId": "1013", "estado": "inventado", "assentos": []}]},
                     {"paginas": [{"fileId": "1013", "estado": "lida", "assentos": [
                         {"tipoAssento": "b", "transcricao": "t", "pessoas": [None]}]}]}]


@pytest.mark.parametrize("ling", LINGUAGENS)
@pytest.mark.parametrize("politica", ["baixar_primeiro", "ler_primeiro"])
def test_c1_um_baixador_por_vez_e_leitura_sobreposta(ling, politica):
    r = cenario(ling, {"args": args_de(tamanhoLote=12, leitores=2), "politica": politica})
    st, res = r["st"], r["resultado"]
    assert r["erro"] is None
    assert st["picoB"] == 1, "nunca ha 2 baixadores vivos"
    assert st["picoT"] <= 2, "no maximo `leitores` agentes vivos"
    # A leitura do lote 0 comeca antes de o download do lote 1 terminar...
    assert indice(st, "ini ler:0") < indice(st, "fim baixar:1")
    # ...e o download do lote 2 (bloco seguinte) so depois das leituras 0 e 1.
    assert indice(st, "ini baixar:2") > max(indice(st, "fim ler:0"), indice(st, "fim ler:1"))
    assert res["cobertura"]["paginasComRetorno"] == 30
    assert res["cobertura"]["coberturaCompleta"] is True
    assert res["parada"] is None and res["proximoInicio"] is None
    # ids 1001..1030: os multiplos de 7 tem o ALVO; sao triagem ranqueada.
    assert [c["assento"]["fileId"] for c in res["candidatos"]] == ["1001", "1008", "1015",
                                                                   "1022", "1029"]
    assert all(st["opcoes"][k]["schema"] for k in st["opcoes"])


@pytest.mark.parametrize("ling", LINGUAGENS)
@pytest.mark.parametrize("politica", ["baixar_primeiro", "ler_primeiro"])
def test_c2_um_leitor_da_um_agente_por_vez(ling, politica):
    r = cenario(ling, {"args": args_de(tamanhoLote=5, leitores=1), "politica": politica})
    assert r["erro"] is None and r["st"]["picoT"] == 1
    assert r["st"]["agentes"] == 12  # 6 lotes: 6 baixadores e 6 leitores, um de cada vez
    assert r["resultado"]["cobertura"]["coberturaCompleta"] is True


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c2b_pico_de_leitores_e_o_tamanho_do_bloco(ling):
    """480 ids, orcamento 120, 4 leitores (o prototipo usava 600; a janela maxima e 500).
    10 lotes lidos, 30 nao despachados, um baixador por vez e exatamente 4 leitores no pico."""
    r = cenario(ling, {"args": args_de(ids_seq(480), orcamento=120, leitores=4),
                       "politica": "baixar_primeiro"})
    st, res = r["st"], r["resultado"]
    assert r["erro"] is None
    assert (st["picoB"], st["picoL"], st["picoT"]) == (1, 4, 4)
    assert len(rotulos(st, "ler:")) == 10
    assert len(res["cobertura"]["naoDespachadas"]) == 30 * 12
    assert res["orcamento"] == {"teto": 120, "pedidos": 120}


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c3_concessao_nunca_passa_do_saldo(ling):
    r = cenario(ling, {"args": args_de(ids_seq(480), orcamento=120),
                       "baixar": {"0": {"$mesclar": LOTE0_COM_36_PEDIDOS}},
                       "politica": "baixar_primeiro"})
    st, res = r["st"], r["resultado"]
    concessoes = [st["concessoes"][str(i)] for i in range(len(st["concessoes"]))]
    saldo = 120
    for n, concedido in enumerate(concessoes):
        assert concedido <= saldo, "lote %d recebeu %d com saldo %d" % (n, concedido, saldo)
        saldo -= 36 if n == 0 else 12
    assert concessoes == [36, 36, 36, 36, 36, 36, 24, 12]
    assert res["orcamento"] == {"teto": 120, "pedidos": 120}
    assert rotulos(st, "baixar:") == ["baixar:%d" % i for i in range(8)]
    assert len(res["cobertura"]["naoDespachadas"]) == 32 * 12
    assert res["proximoInicio"] == 96
    assert res["parada"]["motivo"] == "orcamento"
    assert res["janela"] == {"inicio": 0, "quantos": 480, "total": 480, "cobreLivro": True}


@pytest.mark.parametrize("ling", LINGUAGENS)
@pytest.mark.parametrize("acao", [{"$literal": "lixo"}, {"$literal": None}, {"$lancar": 1},
                                  {"$mesclar": {"pedidos": 99}}])
def test_c4_baixador_invalido_suspende_os_downloads(ling, acao):
    r = cenario(ling, {"args": args_de(), "baixar": {"1": acao}, "politica": "ler_primeiro"})
    st, res = r["st"], r["resultado"]
    assert r["erro"] is None, "o workflow termina"
    assert rotulos(st, "baixar:") == ["baixar:0", "baixar:1"], "nenhum outro download"
    assert rotulos(st, "ler:") == ["ler:0"]
    assert res["orcamento"]["pedidos"] == 12 + 36, "debito igual a concessao inteira"
    assert res["cobertura"]["falhaDownload"] == ids_seq(12, 1013)
    assert res["cobertura"]["naoDespachadas"] == ids_seq(6, 1025)
    assert res["parada"] == {"motivo": "retorno_invalido", "sinal": None, "lote": 1}


@pytest.mark.parametrize("ling", LINGUAGENS)
@pytest.mark.parametrize("n", range(len(LEITOR_MALFORMADO)))
def test_c5_leitor_malformado_so_afeta_o_seu_lote(ling, n):
    base = cenario(ling, {"args": args_de(), "politica": "baixar_primeiro"})["resultado"]
    r = cenario(ling, {"args": args_de(), "politica": "baixar_primeiro",
                       "ler": {"1": {"$literal": LEITOR_MALFORMADO[n]}}})
    res = r["resultado"]
    assert r["erro"] is None
    assert res["cobertura"]["semRetorno"] == ids_seq(12, 1013)
    assert res["cobertura"]["coberturaCompleta"] is False
    assert res["problemas"], "o problema fica registado"
    fora = set(ids_seq(12, 1013))
    assert res["candidatos"] == [c for c in base["candidatos"]
                                 if c["assento"]["fileId"] not in fora]


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c6_sinal_do_servidor_para_a_fila(ling):
    r = cenario(ling, {"args": args_de(ids_seq(60), leitores=4),
                       "baixar": {"1": {"$mesclar": {"sinalServidor": "429"}}},
                       "politica": "ler_primeiro"})
    st, res = r["st"], r["resultado"]
    assert rotulos(st, "baixar:") == ["baixar:0", "baixar:1"]
    assert rotulos(st, "ler:") == ["ler:0", "ler:1"], "leituras 0 e 1 rodam"
    assert res["parada"] == {"motivo": "servidor", "sinal": "429", "lote": 1}
    assert res["cobertura"]["naoDespachadas"] == ids_seq(36, 1025)
    assert res["proximoInicio"] == 24


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c7_lista_pronta_nao_chama_listagem(ling):
    r = cenario(ling, {"args": args_de(), "politica": "baixar_primeiro"})
    assert "listar" not in r["st"]["opcoes"]


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c7_listagem_pelo_agente(ling):
    ids = ids_seq(12)
    args = args_de(guid="abc-123", inicio=24, quantos=12)
    del args["lista"]
    r = cenario(ling, {"args": args, "politica": "baixar_primeiro",
                       "listar": lista_de(ids, inicio=24, total=100)})
    st, res = r["st"], r["resultado"]
    assert r["erro"] is None
    assert st["eventos"][0] == "ini listar"
    assert ('python "C:\\skill\\scripts\\digitarq.py" images "abc-123" --start 24 --max 12 '
            '--json') in st["prompts"]["listar"]
    assert res["janela"] == {"inicio": 24, "quantos": 12, "total": 100, "cobreLivro": False}
    assert res["proximoInicio"] == 36 and res["guid"] == "abc-123"


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c7_lista_com_conferencia_errada_lanca_sem_baixar(ling):
    ids = ids_seq(30)
    ruim = dict(lista_de(ids), ids=ids[:5] + ["1999"] + ids[6:])
    r = cenario(ling, {"args": args_de(lista=ruim), "politica": "baixar_primeiro"})
    assert r["erro"] and "conferencia" in r["erro"]
    assert r["st"]["agentes"] == 0
    # pelo agente de listagem: so ele corre, nenhum baixador
    args = args_de(guid="abc-123", quantos=30)
    del args["lista"]
    r = cenario(ling, {"args": args, "politica": "baixar_primeiro", "listar": ruim})
    assert r["erro"] and r["st"]["agentes"] == 1 and rotulos(r["st"], "baixar:") == []


@pytest.mark.parametrize("ling", LINGUAGENS)
@pytest.mark.parametrize("mudanca", [{"leitores": 0}, {"leitores": NAN}, {"leitores": "2"},
                                     {"leitores": 2.5}, {"leitores": INF},
                                     {"pasta": "dados\\livro"}, {"guid": None},
                                     {"orcamento": 0}, {"alvo": {"nome": ""}}])
def test_c7_args_invalidos_lancam_sem_agente(ling, mudanca):
    r = cenario(ling, {"args": args_de(**mudanca), "politica": "baixar_primeiro"})
    assert r["erro"] and r["st"]["agentes"] == 0


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c9_lista_vazia_e_recusada_sem_agentes(ling):
    # Antes devolvia coberturaCompleta sem nada lido (livro sem imagens, janela fora do
    # livro ou listagem que falhou).
    r = cenario(ling, {"args": args_de([]), "politica": "baixar_primeiro"})
    assert r["erro"] and "lista vazia" in r["erro"]
    assert r["st"]["agentes"] == 0


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_leitor_restrito_e_prompt_do_leitor(ling):
    r = cenario(ling, {"args": args_de(agenteLeitor="leitor-folios", guid="abc-123"),
                       "politica": "baixar_primeiro"})
    st = r["st"]
    assert rotulos(st, "ler:") and rotulos(st, "baixar:"), "sem agentes o laco nao prova nada"
    for rot, prompt in st["prompts"].items():
        if rot.startswith("ler:"):
            assert "curl" not in prompt and "http" not in prompt.lower()
            assert "python" not in prompt.lower() and "abc-123" not in prompt
        if rot.startswith("baixar:"):
            assert "download-lote" in prompt and "curl" not in prompt
    if ling == "js":
        assert all(st["opcoes"][k]["agentType"] == ("leitor-folios" if k.startswith("ler:")
                                                     else None) for k in st["opcoes"])


# --------------------------------------------------------------------------- #
# Reparos de 18/12/2026 (revisao adversarial): A1, A2, A4, A11, A13
# --------------------------------------------------------------------------- #
def _lote_parcial(ids, feitos, parada, codigo, falhou=None, sinal=None, erro=None):
    """Retorno do download-lote com `feitos` ok, `falhou` (um id) e o resto pendente."""
    itens = []
    for n, x in enumerate(ids):
        if x == falhou:
            itens.append({"id": x, "estado": "falhou", "tentativas": 1,
                          "erro": "HTTP %s ao baixar fileId=%s" % (
                              "403" if codigo == 12 else "404", x)})
        elif n < feitos or (parada is None and n >= feitos):
            itens.append({"id": x, "estado": "ok", "tentativas": 1})
        else:
            itens.append({"id": x, "estado": "pendente", "tentativas": 0})
    pedidos = sum(i["tentativas"] for i in itens)
    return {"versao": 1, "tipo": "alta", "pedidos": pedidos, "orcamento": 36,
            "parada": parada, "sinalServidor": sinal, "erro": erro, "codigo": codigo,
            "itens": itens}


CEN_INTERROMPIDO = {"args": args_de(), "politica": "baixar_primeiro",
                    "baixar": {"1": {"$literal": _lote_parcial(ids_seq(12, 1013), 5,
                                                               "interrompido", 130)}}}
CEN_ERRO_DISCO = {"args": args_de(), "politica": "baixar_primeiro",
                  "baixar": {"1": {"$literal": _lote_parcial(ids_seq(12, 1013), 5, "erro", 1)}}}
CEN_403_NO_MEIO = {"args": args_de(), "politica": "baixar_primeiro",
                   "baixar": {"1": {"$literal": _lote_parcial(ids_seq(12, 1013), 3, "servidor",
                                                              12, falhou="1016",
                                                              sinal="403")}}}
CEN_403_NA_ULTIMA = {"args": args_de(ids_seq(24)), "politica": "baixar_primeiro",
                     "baixar": {"1": {"$literal": _lote_parcial(ids_seq(12, 1013), 11,
                                                                "servidor", 12, falhou="1024",
                                                                sinal="403")}}}
CEN_ZERO_PEDIDOS = {"args": args_de(), "politica": "baixar_primeiro",
                    "baixar": {"0": {"$mesclar": {"pedidos": 0}}}}
CEN_404_PERMANENTE = {"args": args_de(lista=lista_de(ids_seq(24), total=100)),
                      "politica": "baixar_primeiro",
                      "baixar": {"0": {"$literal": _lote_parcial(ids_seq(12), 12, None, 10,
                                                                 falhou="1005")}}}
CEN_ERRO_NO_INICIO = {"args": args_de(), "politica": "baixar_primeiro",
                      "baixar": {"1": {"$literal": _lote_parcial(
                          ids_seq(12, 1013), 0, "erro", 1,
                          erro="erro de disco em 'C:\\dados\\livro 1': sem espaco")}}}


def _pagina_com(ident, nome, naturalidade):
    return {"fileId": ident, "estado": "lida", "folio": "", "anoCabecalho": None, "notas": "",
            "assentos": [{"tipoAssento": "batismo", "transcricao": "assento " + ident,
                          "pessoas": [{"nome": nome, "naturalidade": naturalidade}],
                          "isAlvo": "nao", "isHomonimo": "nao", "confianca": "media",
                          "notas": ""}]}


CEN_HOMONIMO_FORA_DOS_CANDIDATOS = {
    "args": args_de(ids_seq(12)), "politica": "baixar_primeiro",
    "ler": {"0": {"$literal": {"paginas": [_pagina_com("1001", "Joao Teste", "Lugar-A"),
                                           _pagina_com("1002", "Joao Teste", "Lugar-B")]}}}}


@pytest.mark.parametrize("ling", LINGUAGENS)
@pytest.mark.parametrize("spec, motivo", [(CEN_INTERROMPIDO, "interrompido"),
                                          (CEN_ERRO_DISCO, "erro")],
                         ids=["interrompido", "erro"])
def test_c10_interrupcao_ou_erro_do_programa_suspende_os_downloads(ling, spec, motivo):
    # A1: antes o maestro so parava por sinal do servidor e seguia para o lote 2.
    r = cenario(ling, spec)
    st, res = r["st"], r["resultado"]
    assert r["erro"] is None
    assert rotulos(st, "baixar:") == ["baixar:0", "baixar:1"], "nenhum download depois"
    assert res["parada"] == {"motivo": motivo, "sinal": None, "lote": 1}
    assert res["cobertura"]["naoDespachadas"] == ids_seq(7, 1018) + ids_seq(6, 1025)
    assert res["orcamento"]["pedidos"] == 12 + 5
    assert any("downloads suspensos" in m for m in res["problemas"])
    assert res["proximoInicio"] == 17


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c11_relato_de_zero_pedidos_com_tudo_baixado_e_invalido(ling):
    # A2: "pedidos: 0" com os itens ok passava e o orcamento nao era debitado.
    r = cenario(ling, CEN_ZERO_PEDIDOS)
    res = r["resultado"]
    assert r["erro"] is None
    assert res["parada"] == {"motivo": "retorno_invalido", "sinal": None, "lote": 0}
    assert res["orcamento"]["pedidos"] == 36, "debita a concessao inteira"
    assert rotulos(r["st"], "baixar:") == ["baixar:0"]


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c12_imagem_que_falhou_vai_para_pendencias_com_indice(ling):
    # A11: o 403 deixa 1016 em falhaDownload. A janela continua em 1017 (proximoInicio)
    # e 1016 sai em `pendencias`, com o indice absoluto e o erro do programa.
    res = cenario(ling, CEN_403_NO_MEIO)["resultado"]
    assert res["parada"] == {"motivo": "servidor", "sinal": "403", "lote": 1}
    assert res["cobertura"]["falhaDownload"] == ["1016"]
    assert res["proximoInicio"] == 16
    assert res["pendencias"] == [{"fileId": "1016", "indice": 15, "tipo": "falhaDownload",
                                  "erro": "HTTP 403 ao baixar fileId=1016"}]
    # 403 na ultima imagem do livro: a janela acabou, mas a pendencia nao some.
    res = cenario(ling, CEN_403_NA_ULTIMA)["resultado"]
    assert res["janela"]["cobreLivro"] is True
    assert res["cobertura"]["coberturaCompleta"] is False
    assert res["proximoInicio"] is None
    assert [q["indice"] for q in res["pendencias"]] == [23]


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c15_404_permanente_nao_prende_a_janela(ling):
    # Com proximoInicio na imagem que falhou, um 404 permanente fazia toda rodada
    # recomecar nele. Agora a janela avanca e o 404 fica em pendencias.
    r = cenario(ling, CEN_404_PERMANENTE)
    res = r["resultado"]
    assert res["parada"] is None, "codigo 10 (falha isolada) nao para a rodada"
    assert rotulos(r["st"], "baixar:") == ["baixar:0", "baixar:1"]
    assert res["proximoInicio"] == 24
    assert res["pendencias"] == [{"fileId": "1005", "indice": 4, "tipo": "falhaDownload",
                                  "erro": "HTTP 404 ao baixar fileId=1005"}]


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c16_erro_no_inicio_do_lote_nao_debita_nem_vira_falha(ling):
    # O programa agora devolve o lote inteiro como pendente quando falha antes do
    # primeiro pedido (pasta, registo): 0 pedidos, parada "erro", mensagem preservada.
    r = cenario(ling, CEN_ERRO_NO_INICIO)
    res = r["resultado"]
    assert res["parada"] == {"motivo": "erro", "sinal": None, "lote": 1}
    assert res["orcamento"]["pedidos"] == 12
    assert res["cobertura"]["falhaDownload"] == []
    assert res["cobertura"]["naoDespachadas"] == ids_seq(18, 1013)
    assert any("sem espaco" in m for m in res["problemas"])


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c13_nota_de_homonimo_fica_nas_paginas(ling):
    # A13: a nota ia so para as copias achatadas e sumia quando o assento nao era candidato.
    res = cenario(ling, CEN_HOMONIMO_FORA_DOS_CANDIDATOS)["resultado"]
    assert res["candidatos"] == [], "nenhum dos dois e o ALVO"
    notas = {p["fileId"]: p["assentos"][0]["notas"] for p in res["paginas"]}
    assert notas == {"1001": NOTA, "1002": NOTA}


@pytest.mark.parametrize("ling", LINGUAGENS)
def test_c14_lista_de_outro_livro_lanca_sem_baixar(ling):
    # A4: o agente de listagem devolve a lista (com conferencia certa) de OUTRO livro.
    args = args_de(guid="abc-123", quantos=30)
    del args["lista"]
    outra = lista_de(ids_seq(30), guid="xyz-9")
    r = cenario(ling, {"args": args, "politica": "baixar_primeiro", "listar": outra})
    assert r["erro"] and "outro livro" in r["erro"]
    assert rotulos(r["st"], "baixar:") == []


# --------------------------------------------------------------------------- #
# Cenarios no Python, com as primitivas do Antigravity substituidas
# --------------------------------------------------------------------------- #
# Modelo das primitivas (arquivo local run-workflow/SKILL.md do Antigravity):
# `agent(prompt, schema, role=...)` e preguicoso (so corre quando aguardado) e
# exige schema; `parallel(itens, fn)` corre tudo junto e, se um falhar, cancela
# os outros e propaga a falha. O agente falso fica pendente ate o teste o soltar,
# pela mesma politica do Node: sem relogio, os dois lados veem a mesma agenda.
_TIPOS = {"listar": 0, "baixar": 1, "ler": 2}


def _chave(rot):
    tipo, _, n = rot.partition(":")
    return (_TIPOS[tipo], int(n or 0))


def _escolher(ks, politica):
    ler = [k for k in ks if k.startswith("ler:")]
    outros = [k for k in ks if not k.startswith("ler:")]
    if politica == "ler_primeiro":
        return (ler or outros)[0]
    return (outros or ler)[0]


def _resposta_ok(rot, prompt, spec, st):
    if rot.startswith("baixar:"):
        linha = next(x for x in prompt.split("\n") if " download-lote " in x)
        t = linha.split(" ")
        n = t.index("--orcamento")
        concedido = int(t[n + 1])
        ids = t[n + 2:]
        st["concessoes"][rot.split(":")[1]] = concedido
        feitos = min(len(ids), concedido)
        return {"versao": 1, "tipo": "alta", "pedidos": feitos, "orcamento": concedido,
                "parada": "orcamento" if feitos < len(ids) else None, "sinalServidor": None,
                "erro": None, "codigo": 11 if feitos < len(ids) else 0,
                "itens": [{"id": x, "estado": "ok", "tentativas": 1} if n < feitos
                          else {"id": x, "estado": "pendente", "tentativas": 0}
                          for n, x in enumerate(ids)]}
    if rot.startswith("ler:"):
        linhas = prompt.split("\n")
        alvo = json.loads(linhas[linhas.index("<<<ALVO") + 1])
        ids = [re.split(r"[\\/]", x)[-1][:-len(".jpg")] for x in linhas if x.startswith("- ")]
        return {"paginas": [{
            "fileId": i, "estado": "lida", "folio": "f" + i, "anoCabecalho": 1700 + int(i) % 30,
            "notas": "",
            "assentos": [{"tipoAssento": "batismo", "transcricao": "assento " + i,
                          "pessoas": [{"nome": alvo["nome"] if int(i) % 7 == 0
                                       else "Pessoa " + i, "naturalidade": "Lugar-X"}],
                          "isAlvo": "nao", "isHomonimo": "nao", "confianca": "media",
                          "notas": ""}]} for i in ids]}
    return spec.get("listar")


def cenario_py(spec):
    import ast
    import asyncio
    import contextlib
    import io

    codigo = compile(PY.read_text(encoding="utf-8"), str(PY), "exec",
                     flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    st = {"fotos": [], "eventos": [], "picoB": 0, "picoL": 0, "picoT": 0, "agentes": 0,
          "concessoes": {}, "fases": [], "logs": [], "opcoes": {}, "prompts": {}}

    async def principal():
        laco = asyncio.get_running_loop()
        pend = {}

        class Agente:
            def __init__(self, prompt=None, schema=None, role=None, type_name="self", **kw):
                assert schema is not None, "no Antigravity o schema e obrigatorio"
                assert role, "role identifica o agente no cartao"
                self.prompt, self.role, self.schema, self._fut = prompt, role, schema, None

            def __await__(self):
                if self._fut is None:  # preguicoso: so existe quando aguardado
                    rot = self.role
                    assert rot not in st["opcoes"], "rotulo repetido " + rot
                    self._fut = laco.create_future()
                    st["agentes"] += 1
                    st["eventos"].append("ini " + rot)
                    st["opcoes"][rot] = {"phase": None, "agentType": None, "schema": True}
                    st["prompts"][rot] = self.prompt
                    pend[rot] = self
                    ks = list(pend)
                    st["picoB"] = max(st["picoB"], len([k for k in ks if k.startswith("baixar:")]))
                    st["picoL"] = max(st["picoL"], len([k for k in ks if k.startswith("ler:")]))
                    st["picoT"] = max(st["picoT"], len(ks))
                return self._fut.__await__()

        def soltar(rot):
            ag = pend.pop(rot)
            st["eventos"].append("fim " + rot)
            tipo, _, lote = rot.partition(":")
            bruta = (spec.get(tipo) or {}).get(lote) if tipo != "listar" else None
            acao = bruta if isinstance(bruta, dict) else {}
            if acao.get("$lancar"):
                ag._fut.set_exception(RuntimeError("agente falhou"))
                return
            if "$literal" in acao:
                ag._fut.set_result(acao["$literal"])
                return
            ok = _resposta_ok(rot, ag.prompt, spec, st)
            if "$mesclar" in acao:
                ok.update(acao["$mesclar"])
            ag._fut.set_result(ok)

        async def parallel(itens, fn):
            tarefas = [asyncio.ensure_future(fn(x)) for x in itens]
            try:
                return list(await asyncio.gather(*tarefas))
            except BaseException:
                for t in tarefas:
                    t.cancel()
                raise

        g = {"__name__": "varredura_workflow", "args": _dec_py(spec["args"]),
             "agent": Agente, "parallel": parallel, "phase": st["fases"].append,
             "log": lambda *m: st["logs"].append(" ".join(str(x) for x in m))}
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            tarefa = asyncio.ensure_future(eval(codigo, g))

            async def assentar():
                # Corre o laco ate nada mudar: o equivalente do setImmediate do Node.
                parado, antes = 0, None
                for _ in range(5000):
                    await asyncio.sleep(0)
                    agora = (len(st["eventos"]), len(pend), tarefa.done())
                    parado = parado + 1 if agora == antes else 0
                    antes = agora
                    if parado >= 20:
                        return
            for _ in range(20000):
                await assentar()
                if tarefa.done():
                    break
                ks = sorted(pend, key=_chave)
                assert ks, "workflow parado sem agente pendente"
                st["fotos"].append(ks)
                soltar(_escolher(ks, spec["politica"]))
            assert tarefa.done(), "o workflow nao terminou"
        if tarefa.exception() is not None:
            exc = tarefa.exception()
            assert isinstance(exc, ValueError), "excecao que nao e recusa: %r" % exc
            return {"resultado": None, "erro": str(exc), "st": st}
        linhas = saida.getvalue().strip().splitlines()
        assert len(linhas) == 1, "o script imprime um unico JSON"
        return {"resultado": json.loads(linhas[0]), "erro": None, "st": st}

    return json.loads(json.dumps(asyncio.run(principal())))


CENARIO_POR_LINGUA["py"] = cenario_py


# --------------------------------------------------------------------------- #
# Os dois maestros nao divergem
# --------------------------------------------------------------------------- #
CENARIOS_ESPELHO = {
    "c1_baixar_primeiro": {"args": args_de(tamanhoLote=12, leitores=2),
                           "politica": "baixar_primeiro"},
    "c1_ler_primeiro": {"args": args_de(tamanhoLote=12, leitores=2), "politica": "ler_primeiro"},
    "c2_um_por_vez": {"args": args_de(tamanhoLote=5, leitores=1), "politica": "baixar_primeiro"},
    "prototipo_4_leitores": {"args": args_de(ids_seq(480), orcamento=120, leitores=4),
                             "politica": "baixar_primeiro"},
    "prototipo_4_leitores_ler": {"args": args_de(ids_seq(480), orcamento=120, leitores=4),
                                 "politica": "ler_primeiro"},
    "c3_concessao": {"args": args_de(ids_seq(480), orcamento=120),
                     "baixar": {"0": {"$mesclar": LOTE0_COM_36_PEDIDOS}},
                     "politica": "baixar_primeiro"},
    "c4_lixo": {"args": args_de(), "baixar": {"1": {"$literal": "lixo"}},
                "politica": "ler_primeiro"},
    "c4_lanca": {"args": args_de(), "baixar": {"1": {"$lancar": 1}}, "politica": "ler_primeiro"},
    "c5_leitor_lanca": {"args": args_de(), "ler": {"1": {"$lancar": 1}},
                        "politica": "baixar_primeiro"},
    "c5_leitor_malformado": {"args": args_de(), "ler": {"0": {"$literal": LEITOR_MALFORMADO[4]}},
                             "politica": "baixar_primeiro"},
    "c6_429": {"args": args_de(ids_seq(60), leitores=4),
               "baixar": {"1": {"$mesclar": {"sinalServidor": "429"}}},
               "politica": "ler_primeiro"},
    "c7_listagem": {"args": {k: v for k, v in args_de(guid="abc-123", inicio=24,
                                                       quantos=12).items() if k != "lista"},
                    "listar": lista_de(ids_seq(12), inicio=24, total=100),
                    "politica": "baixar_primeiro"},

    "c10_interrompido": CEN_INTERROMPIDO,
    "c10_erro": CEN_ERRO_DISCO,
    "c11_zero_pedidos": CEN_ZERO_PEDIDOS,
    "c12_403_no_meio": CEN_403_NO_MEIO,
    "c12_403_na_ultima": CEN_403_NA_ULTIMA,
    "c13_homonimo": CEN_HOMONIMO_FORA_DOS_CANDIDATOS,
    "c15_404_permanente": CEN_404_PERMANENTE,
    "c16_erro_no_inicio": CEN_ERRO_NO_INICIO,
}


@precisa_node
@pytest.mark.parametrize("nome", sorted(CENARIOS_ESPELHO))
def test_js_e_python_tem_o_mesmo_resultado_e_a_mesma_agenda(nome):
    """Mesmos args e mesma politica: o mesmo resultado, a mesma sequencia de agentes
    iniciados e terminados, os mesmos picos (baixadores, leitores, total) e as mesmas
    concessoes. A agenda (`fotos`) e o conjunto de agentes pendentes antes de cada
    soltura; igualdade dela prova que os dois maestros despacham na mesma ordem."""
    spec = CENARIOS_ESPELHO[nome]
    js, py = cenario_js(spec), cenario_py(spec)
    assert js["erro"] is None and py["erro"] is None
    assert py["resultado"] == js["resultado"]
    for campo in ("picoB", "picoL", "picoT", "agentes", "concessoes", "fotos", "eventos",
                  "fases", "logs", "prompts"):
        assert py["st"][campo] == js["st"][campo], campo
    print("%s: picoB %d picoL %d picoT %d agentes %d (JS = Python)"
          % (nome, js["st"]["picoB"], js["st"]["picoL"], js["st"]["picoT"], js["st"]["agentes"]))


@precisa_node
def test_n11_esquemas_fases_e_constantes_iguais():
    js = node("const api = definicoes(['ESQUEMAS', 'FASES', 'ALVO_EXEMPLO', 'ESTADOS_DOWNLOAD', "
              "'ESTADOS_PAGINA', 'PYTHONS', 'ESPACOS', 'NOTA_HOMONIMO', 'JUIZOS', "
              "'CODIGO_DA_PARADA', 'meta']);"
              "sair(api);", {})
    py = definicoes_py()
    assert js["ESQUEMAS"] == py["ESQUEMAS"]
    assert js["FASES"] == py["FASES"] == [f["title"] for f in js["meta"]["phases"]]
    for nome in ("ALVO_EXEMPLO", "ESTADOS_DOWNLOAD", "ESTADOS_PAGINA", "PYTHONS", "ESPACOS",
                 "NOTA_HOMONIMO", "JUIZOS", "CODIGO_DA_PARADA"):
        assert js[nome] == py[nome], nome
    # O espaco aparado tem de ser o do String.prototype.trim do JS.
    assert node("sair(' \\t\\n\\u000b\\f\\r\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004"
                "\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000"
                "\\ufeff'.trim());", {}) == ""


def test_funcoes_com_o_mesmo_nome_nas_duas_linguagens():
    js = _texto_js()
    nomes_js = set(re.findall(r"^(?:async )?function (\w+)\(", js, re.M))
    py = definicoes_py()
    # aparar: no Python e str.strip(ESPACOS), com os mesmos espacos (ver N11)
    publicas = {n for n in nomes_js if n != "aparar"}
    faltam = sorted(n for n in publicas
                    if snake(n) not in py and "_" + snake(n) not in py)
    assert not faltam, faltam


def _arvore_py():
    import ast
    src = PY.read_text(encoding="utf-8")
    defs, execucao = src.split(MARCA_PY)
    return ast, ast.parse(defs, feature_version=(3, 8)), execucao


def test_py_formato_e_linha_de_execucao():
    _, _, execucao = _arvore_py()
    linhas = [x for x in execucao.splitlines() if x.strip()]
    assert linhas == ["print(json.dumps(await maestro(args, agent, parallel, phase, log)))"
                      "  # noqa: F704, F821"]


def test_c8_python_sem_rede_disco_relogio_nem_sorteio():
    """C8 no Python, por AST: so importa json e unicodedata; nada de open, eval, exec,
    subprocess, socket, time, random. A sintaxe e de Python 3.8 (o do Antigravity)."""
    ast, arvore, _ = _arvore_py()
    importados = set()
    for no in ast.walk(arvore):
        assert not isinstance(no, ast.ImportFrom), "import from"
        if isinstance(no, ast.Import):
            importados |= {a.name for a in no.names}
    assert importados == {"json", "unicodedata"}
    nomes = {no.id for no in ast.walk(arvore) if isinstance(no, ast.Name)}
    proibidos = {"open", "eval", "exec", "compile", "__import__", "input", "globals",
                 "subprocess", "socket", "urllib", "requests", "time", "random", "datetime",
                 "os", "sys", "asyncio"}
    assert not nomes & proibidos, nomes & proibidos


# --------------------------------------------------------------------------- #
# Texto: guia 06, SKILL.md, agente leitor e justificativa da pausa
# --------------------------------------------------------------------------- #
GUIA = RAIZ / "references" / "06-varredura-multiagente.md"
AGENTE = RAIZ / "templates" / "leitor_folios.agent.md"
DIGITARQ = RAIZ / "scripts" / "digitarq.py"


def test_guia_06_sem_curl_nem_max_500():
    """O teste antigo olhava so uma linha; estes padroes nao podem estar em lado nenhum."""
    texto = GUIA.read_text(encoding="utf-8")
    assert "curl" not in texto.lower()
    assert "max=500" not in texto


@pytest.mark.parametrize("caminho", [GUIA, DIGITARQ, JS, PY, AGENTE],
                         ids=lambda p: p.name)
def test_justificativa_e_nao_sobrecarregar_o_servico(caminho):
    texto = caminho.read_text(encoding="utf-8").lower()
    for proibido in ("anti-rob", "evitar detec", "parecer humano", "sleep 1"):
        assert proibido not in texto, proibido


def test_pausa_justificada_por_nao_sobrecarregar():
    assert "nao sobrecarregar o servico" in DIGITARQ.read_text(encoding="utf-8")
    guia = " ".join(GUIA.read_text(encoding="utf-8").split())
    assert "não sobrecarregar o serviço" in guia


def test_guia_aponta_o_que_existe():
    texto = GUIA.read_text(encoding="utf-8")
    for rel in ("templates/varredura.workflow.js", "templates/varredura_workflow.py",
                "templates/leitor_folios.agent.md", "scripts/digitarq.py",
                "scripts/image_tools.py"):
        assert rel in texto and (RAIZ / rel).is_file(), rel
    assert "download-lote" in texto and "scan_workflow" not in texto
    skill = (RAIZ / "SKILL.md").read_text(encoding="utf-8")
    assert "download-lote" in skill and "120 pedidos" in skill


def test_agente_leitor_so_tem_read():
    texto = AGENTE.read_text(encoding="utf-8")
    assert texto.startswith("---\n")
    cabecalho = texto.split("---\n")[1]
    campos = dict(linha.split(": ", 1) for linha in cabecalho.strip().splitlines())
    assert campos["name"] == "leitor-folios"
    assert campos["tools"] == "Read", "sem Bash, sem WebFetch: o leitor nao tem shell nem rede"


def test_identidade_honesta_no_digitarq():
    import sys
    sys.path.insert(0, str(RAIZ / "scripts"))
    import digitarq
    assert digitarq.USER_AGENT == "digitarq-cli/2.0 (+ancestry-research-skill)"


@pytest.mark.parametrize("caminho", [JS, PY, DIGITARQ], ids=lambda p: p.name)
def test_fonte_em_ascii(caminho):
    """Convencao do repositorio (CONTRIBUTING): fonte em ASCII. Os espacos que o trim do
    JS remove ficam escritos como escapes, nao como caracteres invisiveis."""
    texto = caminho.read_text(encoding="utf-8")
    fora = sorted({hex(ord(c)) for c in texto if ord(c) > 127})
    assert not fora, fora
