# Varredura multi-agente de livros NÃO indexados por nome

Referência operacional. Quando um livro (paroquial, notarial, processo) **não está
indexado ao nível do indivíduo** — o catálogo descreve o *livro*, não cada assento — a
busca por nome falha. A solução é **varrer página-a-página**, mas um livro tem dezenas
ou centenas de imagens; ler tudo numa só sessão é lento e a atenção degrada.

O padrão tem duas metades com regras diferentes:

- **o download é em série**: um agente baixa por vez, sempre pelo `scripts/digitarq.py`,
  com a pausa e o orçamento dentro do programa;
- **a leitura é que se distribui**: vários leitores trabalham em paralelo, cada um só sobre
  os ficheiros do seu lote que já estão no disco.

> Modelo mental: você é o **coordenador** (operador). Localiza o livro, mostra ao
> utilizador a cota, as datas e o total, e chama o **maestro** (o workflow). O maestro
> despacha um **baixador** de cada vez e até `leitores` **leitores** ao mesmo tempo, e
> reconcilia o que volta. Cada agente é efémero e devolve JSON, não prosa.

Endpoints do DigitArq em `01-portugal-torre-do-tombo-digitarq.md`; leitura paleográfica
em `03-paleografia.md`; disciplina de homónimo/confiança em `00-metodologia.md`. Os
maestros estão em `templates/varredura.workflow.js` (Claude Code) e
`templates/varredura_workflow.py` (Antigravity).

---

## 1. Quando (e quando NÃO) varrer página-a-página

Varra só depois de ter esgotado o atalho. A varredura é cara — use-a quando há sinal e
não há índice.

**Use varredura quando:**
- O livro certo já está **localizado** (cota + `{GUID}` + datas que cobrem o ano-alvo) e
  `filesCount > 0` na busca (ou `hasImages: true` no `details`), mas a busca por nome não devolve o assento.
- **Não há índice onomástico** legível, ou o índice salta o nome procurado.
- O ano-alvo é conhecido com margem (ex.: "casou ~ANO ± 5"), de modo a que a varredura
  fique limitada a um intervalo de fólios, não ao livro inteiro.

**Não varra (ainda) quando:**
- Há **índice onomástico** — abra primeiro as últimas (ou primeiras) imagens; o índice dá
  o fólio e você salta direto (ver `01-...digitarq.md` §5.3).
- O registo pode estar **indexado por nome** noutra base (FamilySearch full-text/records);
  tente o atalho antes (ver `02-familysearch.md`).
- Você **não sabe se é o livro certo**: confirme cota, série e datas primeiro. Varrer o
  livro errado é puro desperdício.

---

## 2. Visão geral do padrão

```
OPERADOR (você): preparar
   1. localizar o livro: {GUID} + cota + datas (search/details)
   2. mostrar ao utilizador cota, datas e total de imagens; combinar a janela e o orçamento
   3. chamar o maestro com os args (§8)

MAESTRO (workflow, sem rede, sem disco, sem relógio)
   Listar      1 agente roda  python scripts/digitarq.py images "{GUID}" --start I --max K --json
               (ou a lista vem pronta em args.lista); o maestro CONFERE a lista de novo
   Baixar      1 agente por vez roda UM comando:
               python scripts/digitarq.py download-lote --pasta "<pasta>" --orcamento N <ids...>
   Ler         até `leitores` agentes; cada um abre só os ficheiros locais do seu lote
   Consolidar  valida retornos, marca homónimos, ranqueia candidatos, mede cobertura

OPERADOR: registar
   gravar o resultado devolvido; registar com fonte + confiança
   (`templates/research_log.template.md`); negativos contam
```

O maestro só chama o próximo baixador depois de o anterior **devolver**: não há trava nem
`sleep` no prompt, é a forma do código. Por blocos de `leitores` lotes:

```
cadeia(k):  baixa o lote k                       # nada mais baixa enquanto isto não volta
            em paralelo: lê o lote k  +  cadeia(k+1)
o bloco termina quando todas as suas leituras terminam; aí começa o bloco seguinte
```

Pico: `leitores` agentes vivos, dos quais no máximo 1 baixando. Com `leitores: 1` é um
agente por vez em tudo (baixa, lê, e só então o próximo baixa).

O workflow **nunca** para porque "o alvo apareceu": termina a rodada e devolve candidatos
ranqueados como **triagem**. Continuar ou parar é decisão do operador com o utilizador.

---

## 3. Antes do maestro: localizar, listar e recortar

### 3.1 Localizar e listar

```bash
# Confirmar o livro (cota + datas cobrindo o ano-alvo) e que tem imagens
python scripts/digitarq.py details "{GUID}"

# Listar uma janela de imagens; results[].id é o fileId que se baixa
python scripts/digitarq.py images "{GUID}" --start 0 --max 120 --json
```

O `images --json` traz `guid`, `fromIndex`, `total`, `returned`, `results` (com `id` e
`name`) e, quando todos os ids são numéricos, `ids` (texto) e `conferencia` (`fnv1a32:` + 8
hexadecimais, calculada sobre `GUID|fromIndex|total|ids`). O maestro recalcula a
conferência e recusa a lista **antes de qualquer download** se um dígito tiver sido trocado
na cópia, se o `total` mudou, ou se a lista é de **outro livro** (outro GUID): sem isso, as
imagens de um livro ficariam citadas como prova de outro. O `name` costuma conter número de
fólio ou ordem de captura — guarde-o, ajuda no §7.

### 3.2 Recortar o intervalo antes de varrer

Se há **âncora de ano** (ex.: casamento ~ANO), não varra o livro inteiro. Os livros
costumam ser cronológicos: use as miniaturas ou uma amostra de fólios para localizar onde
começa o ano-alvo e restrinja a janela (`inicio`, `quantos`) a esse bloco (± folga).

```bash
# miniatura para sondar onde está o ano, sem baixar tudo em alta resolução
python scripts/digitarq.py download N --thumb
```

### 3.3 Lotes (~10-13 imagens)

Por que ~10-13: é o que um leitor lê com atenção numa passagem sem degradar a qualidade
nem estourar contexto. Lotes maiores → leituras apressadas e mais erros; lotes minúsculos
→ overhead de coordenação. Ajuste para baixo (8-10) se as imagens forem densas (duas
colunas, letra apertada). No maestro é `tamanhoLote` (padrão 12, máximo 13).

O maestro despacha o download de um lote só quando o anterior devolveu, e a leitura do
lote em paralelo com o download do lote seguinte, até `leitores` agentes por bloco.

### 3.4 Carga sobre o arquivo

O DigitArq é serviço público. As regras abaixo existem para **não sobrecarregar o
serviço**, e moram no programa, não na boa vontade do agente:

- **Um baixando por vez.** Na varredura só o `download-lote` baixa; nunca outro programa nem
  cliente. Os leitores não recebem comando nem endereço; com o agente `leitor-folios`
  (Claude Code), também não têm ferramenta de rede (§4B).
- **Pausa sorteada de 1 a 6 s** antes de cada pedido de imagem, inclusive o primeiro,
  dentro do programa. Depois de o servidor pedir calma (429, ou 503 com `Retry-After`) a
  faixa passa a 2 a 12 s até ao fim do processo.
- **Orçamento de 120 pedidos por rodada**, contando retentativas. O maestro concede a cada
  lote `min(saldo, 3 × tamanho do lote)` na linha de comando e debita o que voltou; retorno
  inválido debita a concessão inteira e suspende os downloads da rodada. Ao chegar no
  teto, o programa para (saída 11) e o maestro não despacha mais lotes.
- **Antes de subir o orçamento**, mostre ao utilizador quantas imagens faltam e o tempo
  estimado (§8), e pergunte. Subir é sempre explícito (`orcamento: 300`).
- **Parar em 403, 429 repetido e espera longa.** `Retry-After` até 120 s é respeitado;
  acima disso, ou 403, o programa para na hora (saída 12). Qualquer 429 já marca
  `sinalServidor`, e o maestro não despacha o lote seguinte. Três pedidos seguidos sem
  imagem válida também param: um servidor em pane recebe no máximo 3 pedidos seguidos.
- **Interrupção e erro também param.** Se o programa sai com `parada` `interrompido`
  (saída 130) ou `erro` (saída 1, por exemplo disco cheio no meio do lote), o maestro não
  despacha mais downloads; a parada fica no resultado com esse motivo.
- **Redirecionamento não é seguido.** Um 3xx seria um segundo pedido sem pausa e fora do
  orçamento: o programa trata-o como falha daquela imagem.
- **Não rode duas varreduras ao mesmo tempo.** Não há trava entre processos: duas
  execuções dobram a carga e podem perder atualizações do registo da pasta.
- **Pasta fora do OneDrive** e de qualquer pasta sincronizada (Dropbox, Google Drive,
  iCloud): o sincronizador mexe no ficheiro no meio da escrita.

Os pedidos de metadados ficam fora do orçamento e acontecem antes do primeiro download. Uma
invocação de `images` pede a janela inteira (até 500) num pedido HTTP; se o servidor a
devolver em páginas menores, são mais pedidos, com a pausa do `--delay` (0,5 s por omissão)
entre eles. Cada pedido de metadados pode ainda ter até 3 tentativas em 429 ou 5xx, com espera de pelo menos 1 s antes da segunda e 2 s antes da terceira, mesmo com `--delay 0`. `search`
faz um pedido por página de 10 resultados; `details`, um pedido, sem `--delay`. Entre duas
invocações separadas do programa não há pausa nenhuma: quem as encadeia é que espaça.

---

## 4. Os agentes

### 4A. Baixador (um comando)

Recebe uma linha de comando pronta, montada pelo maestro só com valores validados:

```bash
python "<raizSkill>/scripts/digitarq.py" download-lote --pasta "<pasta>" --orcamento N 101 102 103
```

Regras: roda **uma única vez**, com tempo limite de 10 minutos; devolve o JSON impresso
mesmo com saída diferente de zero (10, 11 e 12 são desfechos previstos); não acrescenta
pausas, não repete o comando e não baixa nada por outro meio. O programa:

- só aceita JPEG e só grava resposta HTTP 200, sem seguir redirecionamento, com teto de
  64 MiB e 120 s por imagem. Antes de publicar, confere a assinatura, o `Content-Length`
  (quando vem com valor numérico e sem `Content-Encoding`), o fim em `FF D9` e, com o
  Pillow instalado, decodifica a imagem (todos os quadros, se for MPO). A decodificação
  recusa corpo que não é imagem e dados que o decodificador rejeita; um corte no meio dos
  dados que ainda termine em `FF D9` pode passar por ela, e a defesa contra corte é o
  `Content-Length`. Imagem grande demais para a proteção do Pillow, ou falta de memória,
  falha como `limite`, não como imagem ruim. O resultado diz em `validacaoJpeg` se o JPEG
  foi decodificado ou conferido só pelos marcadores (sem o Pillow, o `--force` do download
  avulso recusa substituir um ficheiro existente);
- os 120 s são conferidos a cada bloco recebido (cada leitura espera até 30 s), não são um
  prazo global, e 13 imagens lentas podem passar dos 10 minutos do comando. Os 10 minutos
  são uma instrução ao agente; se o executor matar o comando, não sai JSON, o maestro debita
  a concessão inteira e suspende a rodada. O temporário (`.part`) de uma imagem cortada fica
  na pasta e pode ser apagado;
- nunca substitui ficheiro: no Windows publica com `os.rename`, que é atômico e recusa
  destino existente; nos outros sistemas, com hard link, ou, onde não há hard link,
  reservando o nome com criação exclusiva antes da troca (aí sobra um caso só: outro
  processo que apague a reserva e ponha lá o seu ficheiro no instante entre as duas
  operações). Se o destino aparecer durante o download, a imagem fica `falhou` e o ficheiro
  alheio fica intacto. Com `--force`, o download avulso só substitui um ficheiro existente
  por imagem decodificada pelo Pillow, em qualquer formato;
- regista cada imagem **antes** de a publicar (um ficheiro publicado tem sempre registo que
  o confira); se a publicação falhar, a entrada é desfeita;
- disco cheio, sem permissão ou sem memória para decodificar: para tudo na hora, com parada
  `erro`, sem novos pedidos (não conta como falha do servidor). Erro antes do primeiro
  pedido (pasta, registo) devolve o lote inteiro como `pendente`, com 0 pedidos;
- o registo fica em `<pasta>/.digitarq-lote.json` (bytes, sha256, tipo, validação,
  tentativas, início e fim, e os eventos do servidor com o `Retry-After` cru);
- só reaproveita (`cache`) o que o registo confere por tamanho e sha256; ficheiro sem
  registo ou alterado fica `falhou` e não é adotado nem sobrescrito. Ficheiro registado
  sem decodificação (por versão antiga ou sem o Pillow) é decodificado no disco antes de
  ser reaproveitado; se não decodificar (ou não for possível decodificá-lo agora), fica
  `falhou`, intacto.

Saídas: 0 tudo ok/cache; 1 erro; 2 argumentos; 10 houve falhas; 11 parou no orçamento;
12 parou por sinal do servidor; 130 interrompido.

### 4B. Leitor (só ficheiros locais)

Recebe só os caminhos locais do seu lote e o ALVO como **dado** num bloco marcado. Sem
GUID, sem cota, sem URL, sem comando. Para cada ficheiro:

```
# 1) LER com a ferramenta de leitura de imagem aplicada a N.jpg
# 2) EXTRAIR cada assento legível para o registo da página (§5)
```

Regras do leitor (inegociáveis):
- **Lê a imagem, não adivinha.** Marca `[?]` em qualquer palavra/nome/data incerta;
  incerteza lida ≠ facto.
- **Não abre outros ficheiros, não roda comandos, não acede à rede.** Com
  `agenteLeitor: "leitor-folios"` (Claude Code) isto é também configuração: o agente de
  `templates/leitor_folios.agent.md` só tem a ferramenta `Read`. Isso restringe
  ferramentas, não caminhos; a restrição aos ficheiros do lote continua sendo instrução,
  mais a validação do retorno.
- **Precisa de realce?** Marca a página `precisa_realce` e não tenta corrigir. O
  coordenador realça com `scripts/image_tools.py` (autocontrast, threshold, recorte; uma saída
  por fileId, que o nome padrão já dá, e nunca por cima do original) e lê
  ele mesmo; a página não conta como coberta até lá.
- **Não decide** se o achado é "a pessoa certa" — reporta os campos e o juízo (`isAlvo`,
  `isHomonimo`, `confianca`). A decisão final é do coordenador (§6).
- **Devolve JSON, não prosa**, um registo por página, inclusive as sem assento.

---

## 5. Contrato (os quatro objetos)

Os dois maestros repetem este contrato como `ESQUEMAS`; um teste exige que sejam iguais.

**Lista** (de `images --json`):
`{guid, fromIndex, total, returned, ids: ["117", ...], conferencia}`. O `guid` da lista
tem de ser o dos `args`, e a lista vazia é sempre recusada: ou a listagem falhou, ou a
janela está fora do livro, ou o livro não tem imagens. Lista gerada por versão anterior
(sem `guid`) é recusada; gere-a de novo.

**Retorno do baixador** (o JSON do `download-lote`):

```json
{ "versao": 1, "tipo": "alta", "pedidos": 1, "orcamento": 36, "parada": null,
  "sinalServidor": null, "erro": null, "codigo": 0, "validacaoJpeg": "decodificacao",
  "itens": [ { "id": "117", "estado": "ok", "tentativas": 1 },
             { "id": "118", "estado": "cache", "tentativas": 0 } ] }
```

`estado` é `ok`, `cache`, `falhou` ou `pendente`. `parada` é `null`, `orcamento`,
`servidor`, `erro` ou `interrompido`. O maestro confere o contrato inteiro que o programa
produz: `versao` 1, `tipo` `alta`, `orcamento` igual à concessão; `pedidos` igual à soma das
`tentativas`; item `ok` com pelo menos 1 tentativa e `cache` com 0; `codigo` coerente com a
`parada` (0 ou 10 sem parada, 11 `orcamento`, 12 `servidor`, 1 `erro`, 130 `interrompido`);
0 sem falha nem pendente; 10 com falha e sem pendente; pendente só com parada. Um retorno
fora disso (por exemplo "0 pedidos" com tudo baixado) é inválido: debita a concessão
inteira e suspende os downloads. Isto apanha um JSON incoerente; não prova que um JSON
coerente foi copiado fielmente pelo agente.

**Retorno do leitor**: um registo por **página**, com os assentos dentro; `fileId` é texto.

```json
{ "paginas": [
  { "fileId": "117",
    "estado": "lida",
    "folio": "23v [?]",
    "anoCabecalho": 1718,
    "notas": "tinta passada da página de trás",
    "assentos": [
      { "tipoAssento": "casamento",
        "transcricao": "Aos ... dias ... se receberam TERMO, f.o de ..., e TERMO, f.a de ... [?]",
        "pessoas": [
          { "nome": "TERMO", "papel": "noivo", "pais": ["TERMO (pai)", "TERMO (mae) [?]"],
            "avos": [], "naturalidade": "Lugar-X [?]", "data": "1718-05-?? [?]" } ],
        "isAlvo": "candidato", "isHomonimo": "possivel", "confianca": "media",
        "notas": "sobrenome da mãe ilegível" } ] },
  { "fileId": "118", "estado": "sem_assento", "folio": "?", "anoCabecalho": null,
    "notas": "página em branco / guarda", "assentos": [] } ] }
```

`estado` da página: `lida` (há assentos), `sem_assento` (branco, capa, guarda, índice),
`ilegivel`, `precisa_realce`, `falha_arquivo` (o ficheiro não abriu). Só página `lida` tem
assentos. Todo assento tem `tipoAssento` não vazio, `transcricao` com alguma letra ou
número (só espaço ou só `[?]` não conta) e pelo menos uma pessoa com nome. Juízo fora dos
valores previstos (`isAlvo` sim/candidato/nao, `isHomonimo` sim/possivel/nao, `confianca`
alta/media/baixa; acento e maiúscula não contam) fica vazio, sem recusar a página.

Página malformada ou repetida não derruba o lote: o id fica em `semRetorno`, o problema é
anotado e a página aparece em `pendencias` para o coordenador mandar reler (o maestro não
relê sozinho). Na página repetida nenhuma das versões vale, porque a segunda podia trazer
o achado que a primeira não tinha. Id que não é do lote vai para `foraDoLote`.

**Resultado final** do maestro:

```
{ versao, guid, janela: {inicio, quantos, total, cobreLivro},
  orcamento: {teto, pedidos}, parada: null | {motivo, sinal, lote},
  lotes: [{indice, inicio, quantos, download, leitura}],
  cobertura, candidatos, paginas, problemas, proximoInicio,
  pendencias: [{fileId, indice, tipo, erro}] }
```

`cobreLivro` diz só que a janela vai do 0 ao total. `coberturaCompleta` diz que toda
imagem da janela foi baixada e teve retorno válido do leitor, sem pedir realce nem falhar
ao abrir. Página `ilegivel` conta como coberta e fica em `ilegiveis`: quem fecha um negativo
tem de declará-las, porque cobertura não é legibilidade. `pendencias` lista, com o índice absoluto no livro, o que ficou para
trás dentro da janela: `falhaDownload` (com o erro do programa: 403, 404, ficheiro alheio),
`semRetorno`, `precisaRealce` e `falhaArquivo`.

Campos e o seu porquê:
- `folio` / `anoCabecalho` — o fólio manuscrito (canto) e o ano lido no **cabeçalho** do
  assento. Servem para detetar fólios fora de ordem e confirmar o ano certo (§7).
- `tipoAssento` — casamento nomeia pais de ambos (sobe geração nos dois lados); batismo
  dá pais + data; óbito dá idade/cônjuge (ver `04-tipos-de-registo.md`).
- `transcricao` — o trecho que **prova** a ligação, literal, com `[?]` no incerto.
  Sem transcrição não há achado.
- `isAlvo` / `isHomonimo` / `confianca` — juízos do leitor, não veredictos. O coordenador
  reconcilia. A nota automática de homónimo (§6) vem do maestro e não muda o
  `isHomonimo` do leitor.
- `cobertura` — contada **por página**: `semRetorno`, `falhaDownload`, `naoDespachadas`,
  `precisaRealce` e `falhaArquivo` têm de estar vazios para `coberturaCompleta`.

---

## 6. Consolidar e marcar homónimos

O maestro já junta as páginas, marca homónimos e ranqueia. O coordenador revê:

1. **Agrupar por pessoa-candidata.** Mesmo nome aparecendo em vários assentos pode ser:
   a mesma pessoa (batismo + casamento + óbito), parentes homónimos, ou ruído. Não
   funda registos só porque o nome bate.

   O contrário também acontece: **o mesmo assento lido por dois agentes vira duas pessoas**. Antes de
   criar pessoa nova, compare o livro, a imagem, o número do termo e a data com o que já existe. A mesma
   imagem não basta, porque pode ter vários termos.

2. **Marcar homónimos.** Aplique a disciplina de `00-metodologia.md` §6: dois assentos
   só são da **mesma** pessoa se coincidirem em **vários eixos independentes** — não basta
   o nome. Eixos: naturalidade (freguesia, não só país), filiação, datas compatíveis,
   cônjuge (âncora fortíssima), padrinhos/testemunhas recorrentes.

3. **Ranquear candidatos ao ALVO** por número de eixos que batem com o muro definido
   (§2 da metodologia). Cada eixo pontua uma vez por assento. Em empate real, mantenha
   **hipóteses concorrentes** — não escolha o conveniente.

4. **Atribuir confiança final** e **registar** cada achado aceite com fonte completa
   (`templates/research_log.template.md`): cota + `{GUID}` + `fileId` + fólio + transcrição.
   A confiança da cadeia herda o **elo mais fraco**.

5. **Registar o negativo.** Se o alvo não apareceu: anote o intervalo de fólios varrido,
   os anos cobertos pelos cabeçalhos, quantas imagens ficaram ilegíveis, e a próxima fonte
   a tentar. Negativo documentado é progresso (evita revarrer o mesmo).

---

## 7. Dicas que evitam erros caros

- **Fólios fora de ordem.** Livros foram encadernados/digitalizados com folhas trocadas,
  intercaladas ou repetidas. **Não** confie no índice da lista de imagens como ordem
  cronológica garantida. Confirme sempre pelo **fólio manuscrito** no canto e pelo
  **ano no cabeçalho** do assento (`folio` + `anoCabecalho`).
- **Confirme os anos pelos cabeçalhos, não pela posição.** Cada novo ano costuma abrir
  com um cabeçalho ("Ano de 17..."). Se os cabeçalhos saltam o ano, alargue a janela.
- **Conte as páginas, não os achados.** Total atribuído ≠ total lido. Páginas em branco,
  guardas, capas e fólios apagados contam para a cobertura mas não têm assento.
- **Capa, guardas e termo de abertura no início** (não numerados) deslocam o offset
  fólio↔imagem; o índice onomástico costuma estar **no fim**.
- **Nunca tratar leitura incerta como certa.** Um `[?]` tem de sobreviver até ao relatório.
- **Marque homónimos cedo.** É mais barato anotar "possível homónimo" no lote do que
  descobrir mais tarde que se subiu uma geração na pessoa errada.
- **Lotes densos → encolher.** Páginas a duas colunas ou com letra muito apertada
  merecem lotes de 8-10, não 13.
- **Reuso só do que o programa registou.** O `download-lote` só reaproveita ficheiro que o
  registo da pasta confere por tamanho e sha256. Ficheiro posto à mão na pasta, ou
  alterado depois, não é adotado: mova-o ou use outra pasta.
- **Retomar.** A rodada seguinte usa `inicio: proximoInicio`, que continua a janela: a
  primeira imagem não despachada, ou o fim da janela. O que ficou para trás dentro dela
  está em `pendencias`, com o índice: uma falha de download se refaz com uma janela curta
  nesse índice, **depois** de entender o erro (um 404 ou um ficheiro alheio na pasta não
  se resolvem repetindo o pedido); página sem retorno ou a pedir realce, o coordenador
  manda reler ou realça. Refazer um lote é rodar a subjanela dele: o que já
  está no disco sai do cache com zero pedidos. As leituras não
  ficam em disco (o maestro não tem disco); quem grava o resultado é o operador.

---

## 8. Os maestros e como chamá-los

| Ambiente | Ficheiro | Como chamar |
|---|---|---|
| Claude Code | `templates/varredura.workflow.js` | ferramenta Workflow com o conteúdo do ficheiro e os `args` abaixo |
| Antigravity | `templates/varredura_workflow.py` | `run_workflow` com o ficheiro e os `args` abaixo |

Antes de chamar, **aprove a permissão de shell** para `python .../scripts/digitarq.py`:
agente de workflow não consegue pedir permissão a meio (no Antigravity a chamada é
negada). Para o leitor restrito no Claude Code, copie `templates/leitor_folios.agent.md`
para `.claude/agents/` e passe `agenteLeitor: "leitor-folios"`. No Antigravity esse campo é
ignorado e o leitor fica restrito só pela instrução.

| `args` | Padrão | Faixa | O quê |
|---|---|---|---|
| `guid` | — | — | GUID do livro que se quer varrer (sempre obrigatório) |
| `lista` | — | — | opcional: o JSON de `images --json` já obtido (então não há agente de listagem, a janela é a da lista e o `guid` dela tem de ser o de cima) |
| `pasta` | — | caminho absoluto | onde ficam as imagens; fora de pasta sincronizada |
| `raizSkill` | — | caminho absoluto | raiz desta skill (onde está `scripts/digitarq.py`) |
| `alvo` | — | — | `{nome, naturalidade, anoEvento, margemAnos, conjuge}` |
| `inicio` | 0 | ≥ 0 | primeira imagem da janela (base zero) |
| `quantos` | 120 | 1 a 500 | tamanho da janela |
| `orcamento` | 120 | 1 a 2000 | pedidos de imagem na rodada, com retentativas |
| `leitores` | 4 | 1 a 8 | agentes vivos ao mesmo tempo (1 = um por vez em tudo) |
| `tamanhoLote` | 12 | 1 a 13 | imagens por lote |
| `python` | `python` | `python`, `python3`, `py` | como chamar o Python |
| `agenteLeitor` | — | nome simples | agente restrito do leitor (só Claude Code) |

Caminhos aceitam letras, dígitos, espaço e `_ . - / \` (mais o `:` da unidade no Windows);
sem `..`, sem barra dupla nem final. Qualquer `args` fora disto faz o maestro parar
**antes do primeiro agente**.

**Estimativas (não medidas; o teste ao vivo mede).** Com pausa média de 3,5 s, download de
uns 3 s por imagem e leitura de uns 40 s por imagem, uma rodada de 120 imagens com 4
leitores leva perto de 37 min; com `leitores: 1`, perto de 93 min. Só o download de 600
imagens somaria uns 65 min.

---

## 9. Referência rápida

| Quero... | Faço... |
|---|---|
| Confirmar o livro | `python scripts/digitarq.py details "{GUID}"` |
| Listar uma janela | `python scripts/digitarq.py images "{GUID}" --start I --max K --json` |
| Sondar o ano por miniatura | `python scripts/digitarq.py download N --thumb` |
| Baixar um lote (baixador) | `python scripts/digitarq.py download-lote --pasta "<pasta>" --orcamento N <ids>` |
| Varrer a janela | maestro do §8 com `guid` (e, se já houver, `lista`) |
| Receber do leitor | registo por página (§5), assentos dentro, `[?]` no incerto |
| Detetar fólio fora de ordem | comparar `folio` manuscrito + `anoCabecalho` com a posição |
| Aceitar mesma pessoa | vários eixos batem (naturalidade+filiação+datas+cônjuge), não só nome |
| Continuar | nova rodada com `inicio: proximoInicio`, depois de mostrar o custo ao utilizador; `pendencias` à parte |
| Fechar um negativo | registar fólios varridos + anos cobertos + ilegíveis + próxima fonte |

## Continuidade e cobertura

Use delegação apenas quando disponível e permitida; sem ela, leia os mesmos lotes
localmente, baixando-os com o mesmo `download-lote`. Confira índice retornado e IDs conforme
[DigitArq §5.1](01-portugal-torre-do-tombo-digitarq.md#51-listar-as-imagens-de-um-documento).
Guarde recebidos, atribuídos, examinados e ilegíveis separadamente. Pontuação de candidato
é triagem, não prova de identidade. Uma página pode conter vários atos.
