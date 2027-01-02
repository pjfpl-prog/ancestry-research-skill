# GEDCOM — auditar e usar a árvore extraída

Depois de exportar a sua árvore do FamilySearch por um programa certificado
(ver [`02-familysearch.md`](02-familysearch.md), §5), ou de a montar no seu programa de
genealogia, você fica com um ficheiro
**`.ged`** (GEDCOM). É o formato-padrão de troca de genealogia desde os anos 80 e
quase todo software lê e escreve (Gramps, Ancestry, Family Tree Maker, etc.).

Para a skill, o GEDCOM serve a dois propósitos:

1. **mapa de muros** — listar quem **não tem pais conhecidos** (são esses os
   alvos da pesquisa documental: para cada um, ir buscar o casamento/batismo que
   nomeia os pais — ver [`04-tipos-de-registo.md`](04-tipos-de-registo.md));
2. **fonte de erros silenciosos** — a extração automática frequentemente introduz
   lixo (datas trocadas, mojibake, nós que não são pessoas) que, se não for caçado,
   contamina toda a análise a jusante. **Audite antes de confiar.**

Trate o `.ged` como **dado pessoal**: não o versione em repositório público, não o
cole em logs. A autenticação deve seguir o fluxo seguro do ambiente, sem segredos
em argumentos, URLs, comandos ou variáveis/interpolação de shell.

---

## 1. Estrutura do GEDCOM — o mínimo para ler e auditar

GEDCOM é um ficheiro de texto em linhas, cada uma com um **nível** (inteiro), uma
**tag** e um valor. O nível indica aninhamento (o nível N+1 é detalhe do N).

Dois tipos de registo importam para genealogia:

- **`INDI`** = indivíduo (uma pessoa).
- **`FAM`** = família (uma unidade: tipicamente um casal e os filhos).

Cada registo tem um **identificador** entre arrobas, ex. `@I123@` (indivíduo) e
`@F45@` (família). As ligações entre registos são feitas por esses identificadores.

### Tags essenciais

| Tag | Onde | Significa |
|---|---|---|
| `NAME` | em `INDI` | nome (o apelido vai entre barras: `Maria /Silva/`). Havendo mais de um, o **primeiro** é o preferido; os outros são nome de casada, grafias, alcunhas |
| `SEX` | em `INDI` | `M` / `F` / `U` |
| `BIRT` | em `INDI` | evento de **nascimento** (tem `DATE`/`PLAC` aninhados) |
| `BAPM`/`CHR` | em `INDI` | **batismo** |
| `DEAT` | em `INDI` | evento de **óbito** |
| `MARR` | em `FAM` | evento de **casamento** |
| `DATE` | sob um evento | a data do evento |
| `PLAC` | sob um evento | o lugar do evento |
| `FAMC` | em `INDI` | aponta para a **família onde a pessoa é FILHO** (Child) |
| `FAMS` | em `INDI` | aponta para a **família onde a pessoa é CÔNJUGE** (Spouse) |
| `HUSB`/`WIFE` | em `FAM` | marido/mulher (apontam para `INDI`) |
| `CHIL` | em `FAM` | um filho (aponta para `INDI`) |
| `SOUR` | vários | fonte/citação |

**Mnemónica das duas tags que mais confundem:**
- **`FAMC` = família onde é Child** → é por aqui que se sobe (estão os PAIS dela).
- **`FAMS` = família onde é Spouse** → é por aqui que se desce (cônjuge e filhos).

Quem não chega a **nenhum genitor que exista como registo**, nem pelo seu `FAMC` nem
pelo `CHIL` da família (e sem contar vínculo com `STAT disproven`), é uma pessoa **sem
pais conhecidos** = um **muro**. Essa é a lista de trabalho.

### Esqueleto mínimo (placeholders, registo neutro)

```gedcom
0 @I1@ INDI
1 NAME Maria /Silva/
1 SEX F
1 BIRT
2 DATE 12 MAR 1820
2 PLAC Freguesia X, Concelho Y, Portugal
1 DEAT
2 DATE 4 JUL 1890
2 PLAC Freguesia X, Concelho Y, Portugal
1 FAMC @F2@        <- família onde Maria é FILHA (estão aqui os pais dela)
1 FAMS @F1@        <- família onde Maria é CÔNJUGE

0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I1@
1 MARR
2 DATE 1842
2 PLAC Freguesia X
1 CHIL @I3@

0 @F2@ FAM         <- a família dos pais de Maria
1 HUSB @I9@        <- pai
1 WIFE @I8@        <- mãe
1 CHIL @I1@        <- Maria
```

> Encoding: o cabeçalho (`0 HEAD` → `1 CHAR <encoding>`) **declara** o encoding. O
> GEDCOM 5.5.1 admite `ANSEL`, `UTF-8`, `UNICODE` e `ASCII`; ficheiros antigos trazem
> `ANSI` (cp1252), `IBMPC` ou `MACINTOSH`. O `ANSEL` é um encoding próprio (o acento vem
> **antes** da letra) e não se lê como latin-1. E o cabeçalho nem sempre diz a verdade:
> daí o mojibake (ver §2.2) e os avisos de encoding do auditor (§3).
> Falta de aviso não é prova: um `João` em cp1252 num ficheiro que se diz `ANSEL` é lido
> como `Joô` sem anomalia nenhuma. Se os nomes saírem trocados, force com `--encoding`.

---

## 2. Erros comuns de extração — o que caçar

Estes são os defeitos que mais aparecem em GEDCOM gerado por scraping/IA e que a
auditoria tem de apanhar antes de você usar a árvore.

### 2.1 Data de ÓBITO lançada como NASCIMENTO (e vice-versa)

O erro mais perigoso porque **parece um dado válido**. Acontece quando o extrator
confunde os campos, ou quando o registo de origem só tinha uma data e o parser a
colou no campo errado.

**Sintomas detetáveis por script:**
- `BIRT.DATE` **posterior** a `DEAT.DATE` (nasceu depois de morrer) — impossível;
- idade ao morrer **negativa** ou **absurda** (> ~115 anos);
- a `BIRT.DATE` coincide exatamente com a `DEAT.DATE` de um registo paroquial de
  óbito (sinal de que a data do óbito foi copiada para o nascimento);
- pessoa **mais velha que o próprio pai/mãe**, ou nascida **antes** do casamento
  dos pais por margem implausível.

**Conduta:** marque, **não corrija no escuro**. Volte ao assento original (a `SOUR`
ou a imagem) e confira que tipo de data era. Lembre que a **idade no óbito é
notoriamente imprecisa** ([`04-tipos-de-registo.md`](04-tipos-de-registo.md), §3) —
não a use para reconstituir a data de nascimento.

### 2.2 Mojibake / encoding partido

Texto com `Ã§`, `Ã£`, `Ã©`, `Ã¡`, `Â`, etc., no lugar de `ç`, `ã`, `é`, `á`. É o
clássico **UTF-8 lido como latin-1** (ou cp1252). Atrapalha a busca por nome e
corrompe lugares. Nas **maiúsculas** o estrago tem outra cara: `É` sai `Ã‰`, `Ç` sai
`Ã‡`, `Ã` sai `Ãƒ`.

**Fix canónico** (re-decodificar): voltar aos bytes e lê-los como UTF-8. A volta tem de
ser pelo **cp1252**, porque `encode("latin-1")` falha em `‰`, `‡` e `ƒ`. As funções
`is_mojibake` e `fix_mojibake` do `gedcom_audit.py` fazem isso, e só corrigem o campo que
se relê **inteiro**. Campo com uma parte certa e outra estragada é apontado, mas a
sugestão sai igual ao original: corrija à mão.

Melhor ainda: **abra o ficheiro no encoding certo de início**. O `gedcom_audit.py` lê pelo
`1 CHAR` e só recorre à tentativa (o encoding que produz menos sequências suspeitas)
quando o cabeçalho não diz ou não serve.

> Atenção: re-decodificar um texto que **já está correto** estraga-o. Aplique o fix
> só onde detetar o padrão mojibake, nunca em bloco e às cegas. Há casos que nenhuma
> regra separa: `Ã”` tanto é um `Ô` estragado como um `Ã` seguido de aspas de fecho.

### 2.3 Nós-lixo (lembretes digitados como pessoa)

Pessoas que não são pessoas: notas que alguém digitou no campo do nome, como
`"VER LIVRO 2"`, `"???"`, `"a confirmar"`, `"duplicado?"`, `"Living"` (placeholder
de pessoa viva), nomes só com pontuação, ou um `INDI` **sem nenhum** `NAME`,
`BIRT`, `DEAT` nem ligação a família. São ruído que infla a contagem e polui a
lista de muros.

**Sintomas:** `NAME` que casa com padrões de lembrete (interrogação, "ver",
"confirmar", "??", maiúsculas tipo grito); `INDI` órfão de tudo (sem `FAMC`,
sem `FAMS`, sem datas).

**Conduta:** sinalizar para revisão humana. Não apague automaticamente — pode ser
uma pessoa real mal preenchida.

### 2.4 Duplicados e loops

- **Duplicados:** a mesma pessoa entra duas vezes (mesmo nome + mesma data de
  nascimento + mesmo lugar) com identificadores diferentes — comum quando se
  importa de mais de uma fonte. Inflam a árvore e quebram a contagem de gerações.
- **Loops de ascendência:** alguém acaba por ser **seu próprio antepassado** —
  `FAMC`/`CHIL` formam um ciclo (A é filho de B que é filho de A). Em geral é fruto
  de ligação errada (apontou o identificador trocado). Um percurso ingénuo da
  árvore que não detete o ciclo entra em **recursão infinita**.

**Conduta:** o auditor agrupa duplicados candidatos (mesma assinatura nome+data; os nomes
alternativos, do segundo `NAME` em diante, também entram na comparação) e deteta ciclos percorrendo a ascendência com um conjunto de "visitados".

### 2.5 Nomes / lugares vazios

`INDI` sem `NAME`, ou com `NAME` vazio/`//`; eventos com `DATE` mas **sem `PLAC`**
(ou ao contrário). Lugar vazio é especialmente custoso porque a **naturalidade é o
que diz em que paróquia procurar** a geração seguinte
([`04-tipos-de-registo.md`](04-tipos-de-registo.md)). Cada lugar em falta num muro é
um item de pesquisa.

### 2.6 Datas mal formadas / impossíveis

`DATE` que não casa o padrão GEDCOM (`DD MMM YYYY`, com mês em inglês de 3 letras:
`JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC`), anos no futuro, dias `> 31`,
meses inválidos, ou qualificadores (`ABT`, `BEF`, `AFT`, `EST`, `CAL`, `BET ... AND
...`) que o seu parser não trate. Normalize antes de comparar datas, e preserve o
qualificador (uma data `ABT 1820` **não** é igual a `1820` exata).

O auditor só trata como **exatas** as formas `[dia] [mês] ano` (mês em inglês ou em
português, abreviado ou por extenso, com ou sem `@#DGREGORIAN@`/`@#DJULIAN@`),
`aaaa-mm[-dd]` e `dd/mm/aaaa`. Todo o resto (`ABT`, `cerca de`, `c.`, `1890?`, texto livre)
vai para as **datas suspeitas**, nunca para as impossíveis. Data sem ano legível, ou de
calendário que não se compara (hebraico, republicano francês), não entra nas contas. Data
com dia ou mês que não existe (`00/00/1900`, `31 FEB 1900`) conta como suspeita.

---

## 3. `scripts/gedcom_audit.py` — o auditor

O ficheiro [`scripts/gedcom_audit.py`](../scripts/gedcom_audit.py) acompanha esta
skill. É um parser/auditor **sem dependências externas** (só a biblioteca-padrão do
Python) que lê um `.ged` e reporta os defeitos do §2, **sem alterar o ficheiro**
(auditoria é só leitura; correção é decisão humana).

### Uso

```bash
# relatório legível no terminal
python scripts/gedcom_audit.py caminho/para/arvore.ged

# saída em JSON (para um agente consumir)
python scripts/gedcom_audit.py caminho/para/arvore.ged --json

# listar especificamente os muros (sem pais conhecidos), com lugar de nascimento
python scripts/gedcom_audit.py caminho/para/arvore.ged --walls

# o cabeçalho declara um encoding e os nomes saem trocados: forçar outro
python scripts/gedcom_audit.py caminho/para/arvore.ged --encoding cp1252
```

A saída destes programas é sempre **UTF-8**, mas o PowerShell pode trocá-la no caminho. Antes de
passar por `|` ou guardar, rode
`$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)` (o primeiro vale para
o texto que segue a outro programa, e no 5.1 vem em ASCII). No 5.1, o `>`
grava em UTF-16; use `| Out-File arvore.json -Encoding utf8`, que grava em UTF-8 com marca no início
(em Python, leia com `encoding="utf-8-sig"`).

### O que reporta

- **Resumo:** total de `INDI`, total de `FAM`, encoding usado e declarado, e avisos quando
  os dois não batem (`encoding`, `encoding_declared` e `encoding_warnings` no `--json`). Com
  `--encoding` a escolha é sua, e o desacordo não gera aviso.
- **Ligações assimétricas:** `FAMC`/`CHIL` e `HUSB`/`WIFE`/`FAMS` sem o recíproco, ponteiro
  para registo inexistente, `HUSB`, `WIFE` ou `FAMC` repetido, `_FREL`/`_MREL`
  contraditório, `STAT`, `PEDI` ou `ADOP` que se contradiz no mesmo vínculo.
- **Muros:** indivíduos sem pais conhecidos (§1) → **a lista de trabalho** da pesquisa
  documental. Para cada um, nome + data/lugar de nascimento (`n.`) e de batismo (`bat.`),
  cada um com a sua origem, e marca se falta o lugar dos dois. No `--json`, o batismo está
  em `baptism_date`/`baptism_place`; `birth_date`/`birth_place` trazem só o `BIRT`.
- **Datas impossíveis:** só com datas exatas. Nascimento ou batismo depois do óbito; idade
  ao morrer > 115; pai/mãe **biológico** com menos de 11 ou mais de 70 anos. Sem `BIRT`, o
  batismo serve de limite: ninguém é batizado antes de nascer. A conta é por aniversários, com a
  leitura das datas que mais favorece a árvore: `1830` e `1901` podem dar 70 anos, e não há achado.
- **Datas suspeitas:** o mesmo teste, quando a data é aproximada ou não reconhecida, quando
  o batismo não chega para concluir, quando não se sabe qual de dois `HUSB` é o pai,
  quando outra data do mesmo evento desfaz a conta ou quando o batismo é anterior ao próprio
  nascimento. O
  vínculo `challenged`, ou mais de um pai ou mãe para a mesma pessoa, ainda que em famílias
  diferentes, nunca passa de suspeita.
- **Filho depois da morte do pai ou da mãe** (`rule: parent_death`): nascido depois da morte da
  mãe, ou mais de 310 dias depois da do pai. A conta usa o menor intervalo que as datas
  permitem: `JAN 1900` pode ser dia 1 ou 31, e `BEF` não tem início. Se alguma leitura fecha,
  não há achado. Só é **impossível** a partir de 366 dias e com nascimento antes de 1950; o resto é
  suspeita. Só com batismo, avisa a partir de 366 dias da morte da mãe, ou de 676 da do pai, e só
  como suspeita: batizar depois da morte da mãe é normal. Duas datas sem calendário declarado
  contam como do mesmo; se uma vier de livro juliano, declare `@#DJULIAN@`, senão até 13 dias de
  diferença podem ser falsos. `parent_death` e `days_after` vêm no `--json`.
- **Mãe acima dos 55** (`mother_age`) e **irmãos da mesma mãe com 2 a 239 dias entre eles**
  (`sibling_gap`): sempre suspeita. O segundo pode ser gêmeos registados em dias diferentes, data
  trocada, a mesma pessoa em duas fichas ou duas famílias juntas.
- **Adoção** (não é uma secção; é o que sai das contas de idade): o genitor adotivo, e só
  ele, por `PEDI`, pelo evento `ADOP` com `FAMC` ou por `_FREL`/`_MREL`.
- **Mojibake:** registos cujo texto exibe o padrão `Ã`/`Â`, em minúsculas ou maiúsculas, +
  sugestão de leitura corrigida.
- **Nós-lixo candidatos:** nomes-lembrete e `INDI` órfãos de tudo.
- **Duplicados candidatos:** grupos com a mesma assinatura nome+ano de nascimento (ou de
  batismo, sem `BIRT`); contam também os nomes alternativos.
- **Loops:** ciclos de ascendência detetados.
- **Vazios:** indivíduos sem nome; eventos (`BIRT`, `CHR`/`BAPM`, `DEAT`) com data e sem lugar.

Cada achado vem com o **identificador** (`@I..@`/`@F..@`) e a **linha**, para você
voltar ao ficheiro e decidir. O script **nunca corrige sozinho** — apenas aponta.

### Disciplina

- A correção de uma data trocada ou de uma ligação errada exige **voltar ao assento
  original** (a `SOUR`/imagem), não adivinhar.
- Mojibake pode ser corrigido em lote **com cuidado** (só onde o padrão aparece);
  tudo o resto é revisão caso a caso.
- Os muros sem lugar de nascimento são prioridade dupla: primeiro descobrir a
  **naturalidade** (de um casamento/óbito), depois ir à paróquia certa.

---

## 4. Receita rápida

1. Use o GEDCOM disponibilizado ou uma exportação autorizada por fluxo seguro; ver §5 de `02-familysearch.md`.
2. **Audite**: `python scripts/gedcom_audit.py arvore.ged` — leia o relatório.
3. **Limpe o óbvio**: corrija mojibake (com cuidado), remova/sinalize nós-lixo,
   funda duplicados, desfaça loops. Sempre voltando à fonte para datas/ligações.
4. **Tire a lista de muros** (`--walls`): cada pessoa sem pais conhecidos é um alvo.
5. Para cada muro, planeie o assento que **nomeia os pais** dela (casamento de
   preferência — ver [`04-tipos-de-registo.md`](04-tipos-de-registo.md)) e vá aos
   arquivos (Torre do Tombo/DigitArq, FamilySearch, AHU, distritais).
6. À medida que documenta, **acrescente** as gerações novas com `SOUR` (cota +
   fólio). Marque `[?]` em leitura incerta; nunca apresente homónimo como prova.
7. O `.ged` é dado pessoal — **não** versione em repositório público.
