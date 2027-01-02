# Portugal — DigitArq, Torre do Tombo e Arquivos Distritais

Identifique a instituição detentora na ficha e na cota do sistema **DigitArq**
(`digitarq.arquivos.pt`). A plataforma reúne fundos de várias instituições;
nem todo resultado pertence à Torre do Tombo.

> **Sem login.** Todos os endpoints abaixo são públicos e respondem JSON ou imagem
> diretamente. Não há API key, cookie ou token necessário para consulta e download.

> **Comandos.** `python scripts/digitarq.py ...` abrevia `<python-do-venv> <pasta-da-skill>/scripts/digitarq.py ...`,
> rodado **a partir da pasta do acervo do projeto**: saídas relativas caem na pasta de onde se roda,
> e nunca devem cair dentro da skill. Onde `python` não existe, use `python3`.

O DigitArq é o catálogo arquivístico do ANTT. Cobre, entre muito mais:
- **Registos paroquiais** (baptismos, casamentos, óbitos, mistos) digitalizados.
- **Inquisição** (Lisboa, Évora, Coimbra) — processos e habilitações.
- **Habilitações** de Ordens Militares e do Santo Ofício (genealogias de limpeza de sangue).
- Fundos notariais, da Chancelaria, etc.

---

## 1. Endpoints da API

Todos partem do host `https://digitarq.arquivos.pt`.

| Função | Método / URL | Resposta |
|---|---|---|
| Busca | `GET /api/docs/search?query=TERMO&objType=DOCUMENT` | JSON: `total` + `results[]` |
| Detalhe de um documento | `GET /api/docs/details/{GUID}` | JSON: descrição arquivística completa |
| Lista de imagens de um doc | `GET /rdigital/{GUID}?fromIndex=I&max=K` | JSON: **uma página** de `results[]`, com `fromIndex` e `total` (paginar até ao total, §5.1) |
| Imagem em alta resolução | `GET /rdigital/dissemination?fileId=N` | JPEG (binário) |
| Miniatura (thumbnail) | `GET /rdigital/thumb?fileId=N` | JPEG pequeno (binário) |

Notação usada neste documento:
- `{GUID}` = identificador do documento (string longa estilo UUID, ex. `aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee`).
- `N` / `{fileId}` = identificador numérico de uma imagem individual.
- `TERMO` = texto de busca (URL-encoded).

---

## 2. Busca — `/api/docs/search`

```
GET https://digitarq.arquivos.pt/api/docs/search?query=TERMO&objType=DOCUMENT
```

Parâmetros úteis:
- `query` — texto livre. Pode ser um nome, um lugar, ou (melhor — ver §6) um **reference code**.
- `objType=DOCUMENT` — restringe a documentos (em vez de fundos/séries de nível superior).

Formato da resposta (campos principais):

```json
{
  "total": 123,
  "results": [
    {
      "id": "{GUID}",
      "titles": ["<título do documento>"],
      "referenceCode": "PT/TT/PRQ/<cod-paroquia>/<serie>/<livro>",
      "dateInitial": "1700-01-01",
      "dateFinal": "1750-12-31",
      "filesCount": 284
    }
  ]
}
```

Notas:
- `total` é o número total de resultados (pode exceder os devolvidos numa página).
- ⚠️ **O resultado da BUSCA não traz `hasImages`.** Essa chave só existe no `details`. Na busca o que existe é **`filesCount`**, o número de ficheiros digitais associados à ficha: `filesCount > 0` é o sinal de que há digitalização e de que o documento vale para varredura página-a-página. Verificado em 07/09/2026. Para filtrar já no servidor, envie `hasImages=true` como parâmetro da busca (é filtro, não campo de saída): numa query de 43 resultados, o filtro devolveu 36.
- `referenceCode` é a cota arquivística; é a chave para localizar o livro físico/digital (§4).
- `titles` é um array (pode ter mais de um título/forma).

Exemplo curl (URL-encode o termo; espaço = `%20`):

```bash
curl -s 'https://digitarq.arquivos.pt/api/docs/search?query=TERMO&objType=DOCUMENT'
```

Buscar por cota (recomendado — ver §6):

```bash
curl -s 'https://digitarq.arquivos.pt/api/docs/search?query=PT%2FTT%2FPRQ%2F<cod-paroquia>&objType=DOCUMENT'
```

> Dica de extração com `jq`:
> ```bash
> curl -s 'https://digitarq.arquivos.pt/api/docs/search?query=TERMO&objType=DOCUMENT' \
>   | jq '.total, (.results[] | {id, referenceCode, dateInitial, dateFinal, filesCount})'
> ```

---

### 2.1 Paginação da busca (verificada em 07/09/2026)

`search --max` limita os resultados reunidos tanto em texto como em JSON; não é apenas
um corte da impressão. O script usa `fromIndex`, páginas de 10 e teto de 500, com pausas
e retentativas limitadas. Guarde `total`, `returned` e `notes` da resposta.
Relevância favorece nomes, mas empates podem repetir ou saltar IDs. Para cotas, use
`--sort reference_code`; o total pode mudar durante a consulta, mesmo com ordenação.
Parâmetro na URL não prova cobertura: confira os resultados recebidos. Aspas sozinhas
não demonstram identidade. Catálogo de livros não é índice completo de pessoas.
Após o fim paroquial, confirme a custódia do registro civil; não conclua inexistência.

## 3. Detalhe do documento — `/api/docs/details/{GUID}`

```
GET https://digitarq.arquivos.pt/api/docs/details/{GUID}
```

Devolve a descrição arquivística completa do documento identificado por `{GUID}`:
datas, dimensão, âmbito/conteúdo, cota (`referenceCode`), e — para muitos fundos —
campos de **filiação** e contexto que ajudam a confirmar identidade antes de baixar imagens.

Para a **Inquisição**, a ficha costuma trazer o campo **"Estatuto social"**
(ex.: cristão-novo / parte de... / meio... / da nação), que é exatamente onde se
sinaliza a ascendência relevante para genealogia de limpeza de sangue.
A ascendência detalhada (pais, avós, bisavós, com indicação de quem foi penitenciado)
aparece na própria sessão de genealogia (in genere) do processo, não na ficha de catálogo.

```bash
curl -s 'https://digitarq.arquivos.pt/api/docs/details/{GUID}' | jq .
```

---

## 4. Reference codes de paróquias — anatomia da cota

Um padrão da Torre do Tombo é (copie o prefixo real de outros arquivos):

```
PT / TT / PRQ / <cod-paroquia> / <serie> / <livro>
```

- `PT` — país (Portugal).
- `TT` — arquivo (Torre do Tombo).
- `PRQ` — fundo de registos **paroquiais**.
- `<cod-paroquia>` — código da paróquia (ex. concelho + freguesia codificados).
- `<serie>` — tipo de assento (ver tabela abaixo).
- `<livro>` — número sequencial do livro dentro da série.

### Códigos de série (o que cada série contém)

| Série | Tipo de assento | O que nomeia (lógica genealógica) |
|---|---|---|
| `001` | **Baptismos** | pais (às vezes avós/padrinhos), data; por vezes naturalidade do pai |
| `002` | **Casamentos** | **pais do noivo E da noiva** + naturalidades — o melhor para subir uma geração |
| `003` | **Óbitos** | filiação, estado civil, cônjuge, idade |
| `004` | **Mistos** | os três tipos acima num só livro (paróquias pequenas) |

> Estratégia: para **subir uma geração**, priorize a série `002` (casamento), porque
> nomeia os pais de ambos os cônjuges e as naturalidades. O baptismo (`001`) confirma a
> geração seguinte; o óbito (`003`) fecha idade/cônjuge. Em paróquias pequenas, tudo cai
> no livro misto (`004`).

Exemplo de cota completa (placeholder):

```
PT/TT/PRQ/<cod-paroquia>/002/<livro>
```

---

## 5. Lista de imagens e mapeamento fólio → imagem

### 5.1. Listar as imagens de um documento

```
GET https://digitarq.arquivos.pt/rdigital/{GUID}?fromIndex=0&max=500
```

- `fromIndex` — posição inicial de base zero. O parâmetro legado `from` foi ignorado
  pelo servidor na verificação de 07/09/2026, repetindo o início do livro.
- `max` — tamanho pedido de uma página, não garantia de devolução integral.
- A resposta contém `fromIndex`, `total` e `results[]`; cada item traz `id` e `name`.
  Compare o índice recebido, total e IDs antes de aceitar a página.
- No CLI, `images --start 500 --max 12 --json` começa na posição 500 e devolve até 12
  imagens, paginando se necessário. Sem `--max`, enumera até ao total.
- O script recusa índice ausente/divergente, total inconsistente, IDs repetidos e página
  vazia antes do fim. Falha de contrato não equivale a ausência documental.
- Avance pela quantidade realmente recebida. Um lote vazio num início além do total não
  prova que o livro inteiro não tem imagens. O JSON preserva a posição inicial.
- Enumeração completa não significa leitura completa: registe separadamente IDs
  atribuídos, lidos, ilegíveis e restantes.

```bash
python scripts/digitarq.py images {GUID} --start 0 --max 12 --json
```

### 5.2. Baixar a imagem

Use o CLI, não `curl -o`: o programa só grava resposta HTTP 200 que seja imagem inteira e,
sem `--force`, não substitui ficheiro existente. O `curl -o` gravava uma página de erro como
`.jpg` e sobrescrevia o original.

Alta resolução (para leitura paleográfica):

```bash
python scripts/digitarq.py download N pagina-N.jpg
```

Miniatura (para varrer rápido qual imagem abrir):

```bash
python scripts/digitarq.py download N thumb-N.jpg --thumb
```

Para mais de uma imagem, `download-lote` (uma por vez, com pausa, orçamento e registo da
pasta) ou o maestro do [guia 06](06-varredura-multiagente.md). Os endpoints por baixo são
`rdigital/dissemination?fileId=N` e `rdigital/thumb?fileId=N` (§10).

### 5.3. Mapear o número de fólio para a imagem

Os assentos não têm número de página da web — têm o **fólio** escrito no canto do
documento original. Para chegar à imagem certa:

1. Liste as imagens com `python scripts/digitarq.py images "{GUID}" --json` (sem `--max`, o
   CLI enumera até ao total e confere índice, total e IDs) e guarde a **ordem** dos `id`
   (fileId). Um só pedido com `max=500` perde o fim dos livros maiores em silêncio.
2. O índice na lista ≈ ordem de captura. Em geral, **imagem(n) ≈ fólio inicial + n**, mas
   isso é só orientação; o offset varia: as primeiras capturas costumam ser **capa, guardas e termo de abertura**
   (não numerados), por isso o fólio 1 não é a 1ª imagem.
3. Confirme abrindo uma imagem e lendo o número de fólio manuscrito no **canto superior**
   (frente = recto; verso não numerado). Calcule o offset e salte direto.
4. Muitos livros têm **índice onomástico** no fim (ou início) — abra primeiro as últimas
   imagens; se houver índice, ele dá o fólio do nome e você converte fólio → imagem.

> Quando o livro **não é indexado por nome**, a varredura é página a página: use o maestro
> do [guia 06](06-varredura-multiagente.md). Um agente baixa por vez, pelo `download-lote`, e
> os leitores trabalham em paralelo sobre os ficheiros já baixados, devolvendo achados
> (nome, data, filiação, fólio, fileId) com homónimos e nível de confiança marcados. Não
> mande cada subagente baixar o seu lote: vários baixando ao mesmo tempo multiplicam a
> carga sobre o serviço.

---

## 6. Dica-chave: buscar por reference code acha livros melhor que por nome

A busca textual por **nome de pessoa** raramente funciona bem no DigitArq, porque os
assentos paroquiais **não estão indexados ao nível do indivíduo** — o catálogo descreve o
*livro*, não cada batizado. Procurar "TERMO" (um nome) tende a devolver pouco ou ruído.

O caminho fiável:

1. Descubra/confirme o **código da paróquia** e busque pela **cota** (reference code), não pelo nome:
   ```bash
   curl -s 'https://digitarq.arquivos.pt/api/docs/search?query=PT%2FTT%2FPRQ%2F<cod-paroquia>&objType=DOCUMENT'
   ```
2. Escolha a **série** (`002` casamento, `001` baptismo, `003` óbito, `004` mistos) e leia as
   datas de cada livro (`dateInitial`/`dateFinal`) para achar o que cobre o ano-alvo. Compare as
   datas na lista; não use `--de`/`--ate` para isto (ver abaixo).
3. Confirme `filesCount > 0` na busca (ou `hasImages: true` no `details`), pegue o `{GUID}`, liste as imagens e leia.

Ou seja: **encontre o LIVRO pela cota e pela data**, depois leia as imagens — em vez de
esperar que o motor encontre a PESSOA. É mais rápido, mais completo e evita falsos negativos.

**Busca por período (`--de`/`--ate`).** Serve para o que tem data própria: processo, passaporte,
habilitação, escritura.

```bash
python scripts/digitarq.py search "TERMO" --de 1850 --ate 1859
```

O servidor só devolve o documento que cabe **inteiro** no período. Testado em 31/12/2026: um livro
de batismos de Tavira, de 1814 a 1831, veio com o período exato e sumiu quando o período começava
em 1815 ou acabava em 1830. A ficha sem data também some: numa busca larga, eram 17.689 em 465.180.
A data é a da ficha no catálogo: um processo de 1850 pode trazer um batismo de 1780.
Por isso, um zero com período não é prova. Alargue as datas ou repita sem elas; para livros, use
`--sort dateInitial` sem período.

---

## 7. Fluxo completo de exemplo (com placeholders)

```bash
# 1) Achar o livro da série de casamentos de uma paróquia
curl -s 'https://digitarq.arquivos.pt/api/docs/search?query=PT%2FTT%2FPRQ%2F<cod-paroquia>%2F002&objType=DOCUMENT' \
  | jq '.total, (.results[] | {id, referenceCode, dateInitial, dateFinal, filesCount})'

# 2) Ver a ficha do livro escolhido (confirmar datas/âmbito)
curl -s 'https://digitarq.arquivos.pt/api/docs/details/{GUID}' | jq .

# 3) Listar as imagens; o CLI pagina até ao total e confere índice, total e IDs.
#    Grave o JSON e só leia depois de o comando terminar bem: fromIndex, total,
#    returned e os IDs são a prova da enumeração (não da leitura).
python scripts/digitarq.py images "{GUID}" --json > imagens.json \
  && jq '{fromIndex, total, returned}, (.results[] | {id, name})' imagens.json

# 4) Uma miniatura pontual para decidir, depois a página-alvo em alta-res.
#    Para varrer muitas miniaturas: download-lote --thumb (pausa e orçamento), não um laço.
python scripts/digitarq.py download N thumb-N.jpg --thumb
python scripts/digitarq.py download N pagina-N.jpg
```

---

## 8. Leitura das imagens (paleografia séc. XVI-XVIII)

Depois de baixar em alta resolução:
- **Recorte e amplie** só o trecho do assento (PIL: `autocontrast`, `threshold`/binarização)
  para realçar a tinta desbotada.
- Abreviaturas comuns: `P.e` (Padre), `B.el` (Bacharel), `m.er` (mulher), `f.o`/`f.a`
  (filho/filha), `R.do` (Reverendo), `N.S.a` (Nossa Senhora).
- Nomes devocionais (da Conceição, de Jesus, dos Santos) variam de assento para assento.
- Cuidado com correções e riscos do escrivão; confira o número do fólio no canto.

---

## 9. Disciplina de qualidade

- Distinga **DOCUMENTADO** (com cota/fonte) de **TRADIÇÃO/LENDA**.
- Marque `[?]` em leituras paleográficas incertas.
- **Nunca** invente nome, data ou cota; **nunca** apresente homónimo como prova.
- Registe sempre a fonte completa: `referenceCode` (cota) + `{GUID}` + `fileId` + fólio.
- A verificação final é sempre do utilizador.

---

## 10. Referência rápida

| Quero... | Faço... |
|---|---|
| Encontrar livros de uma paróquia | `search?query=PT%2FTT%2FPRQ%2F<cod>` + filtrar série/data |
| Subir uma geração | série `002` (casamento) — nomeia pais de ambos os cônjuges |
| Confirmar a geração seguinte | série `001` (baptismo) |
| Fechar idade/cônjuge | série `003` (óbito) |
| Ver detalhes/filiação no catálogo | `details/{GUID}` (Inquisição: campo "Estatuto social") |
| Listar imagens de um livro | `scripts/digitarq.py images "{GUID}" --json` (API: `rdigital/{GUID}?fromIndex=I&max=K`, paginando até ao `total`) → `results[].id` = fileId |
| Baixar página em alta-res | `scripts/digitarq.py download N` (API: `rdigital/dissemination?fileId=N`) |
| Ver miniatura | `scripts/digitarq.py download N --thumb` (API: `rdigital/thumb?fileId=N`) |
