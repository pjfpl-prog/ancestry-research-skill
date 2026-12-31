# 08 — Outros arquivos e fontes

Referência das fontes complementares ao DigitArq e ao FamilySearch: arquivos
ultramarinos, distritais, registo civil/paroquial brasileiro, hemerotecas
digitais e bases secundárias (árvores colaborativas). O objetivo é saber **o
que cada fonte cobre, como cruzar entre elas e quando deixar a internet e ir ao
arquivo físico ou diocesano**.

> Princípio único deste arquivo: **fonte secundária é PISTA, não prova.** Toda
> filiação, data ou cota encontrada em base colaborativa ou genealogia impressa
> tem de ser reconfirmada num assento primário (paroquial, civil, notarial,
> inquisitorial). Marcar sempre DOCUMENTADO vs. TRADIÇÃO.

---

## 1. Mapa rápido: qual fonte para qual problema

| Preciso de... | Fonte primeira | Fonte de apoio |
|---|---|---|
| Subir uma geração (pais do casal) | casamento paroquial | habilitações, óbito |
| Naturalidade de um migrante | casamento (naturalidade dos noivos) | passaporte, registo de entrada |
| Colono/funcionário no Brasil colonial | AHU / Projeto Resgate | sesmarias, notariais |
| Ascendência cristã-nova / Inquisição | processo inquisitorial (DigitArq) | habilitações do Santo Ofício |
| Morte / herdeiros / bens | óbito + inventário/testamento (notariais) | hemeroteca (necrológio) |
| Confirmar data já "sabida" pela família | assento paroquial ou civil | hemeroteca, base colaborativa (só pista) |
| Livro existe mas não está indexado | imagens no FamilySearch (varredura) | catálogo do arquivo distrital |

---

## 2. AHU — Arquivo Histórico Ultramarino / Projeto Resgate

Para qualquer antepassado ligado à administração, milícia, comércio,
sesmarias ou cargos no **Brasil colonial** (e demais domínios ultramarinos), o
acervo central é o **AHU** (Lisboa). O **Projeto Resgate Barão do Rio Branco**
catalogou e digitalizou grande parte desse acervo por capitania, gerando
catálogos de **avulsos** (documentos soltos) com resumo de conteúdo.

**O que costuma nomear**
- requerimentos, cartas, provisões, patentes militares;
- pedidos de mercê, hábitos de ordens militares, confirmações de sesmaria;
- folhas com **filiação, naturalidade e cargo** do requerente.

**Como usar**
1. Identifique a **capitania/estado** e a época do antepassado.
2. Procure o catálogo Resgate dessa capitania (descrições por documento avulso).
3. Cada verbete traz **caixa / documento / data / resumo**; anote a cota completa.
4. Cruze a filiação do avulso com o assento paroquial da mesma terra.

> Pista forte: patente militar ou pedido de hábito quase sempre obriga a
> **habilitação** (limpeza de sangue) — que carrega 3-4 gerações. Se achou a
> patente, procure a habilitação correspondente (ver `06`/`07` sobre
> habilitações e Inquisição).

---

## 3. Arquivos Distritais portugueses (AD..)

Portugal tem um **Arquivo Distrital por distrito** (ex.: AD de cada capital de
distrito). Guardam **registo paroquial e civil** da sua área, mais notariais,
passaportes e fundos locais. A cobertura digital é **desigual**:

- **Online no próprio site/DigitArq** — parte dos distritos publica imagens.
- **Só no FamilySearch** — muitas paróquias foram microfilmadas pela FS e só lá
  estão digitalizadas (o site do AD pode ter apenas o catálogo, sem imagem).
- **Só presencial / sob consulta** — fundos ainda não digitalizados, ou com
  restrição de reprodução.

**Regra de procura por uma paróquia**
0. Para saber que livros existem, abra a freguesia em **[tombo.pt](https://tombo.pt/)** (distrito,
   concelho, freguesia): lista batismos, casamentos e óbitos com as datas e o link da ficha no
   arquivo. Testado em 31/12/2026: um livro de Albufeira abriu pelo GUID do link em
   `digitarq.py details`. O portal é particular; a cobertura que vale é a do arquivo.
1. Tente o **DigitArq** (reference code `PT/TT/PRQ/...` quando o fundo está na
   Torre do Tombo) — ver `01-portugal-torre-do-tombo-digitarq.md`.
2. Se não houver imagem, procure a **mesma paróquia no catálogo do FamilySearch**
   (`/search/catalog/results?q.placeName=`), que frequentemente tem o microfilme.
3. Se ambos só tiverem catálogo (sem imagem online), é caso de **arquivo físico**
   (seção 8).

**Séries** seguem a mesma lógica em quase todo o lado: 001 baptismos,
002 casamentos, 003 óbitos, 004 mistos — útil para adivinhar o livro certo antes
de abrir.

**Aveiro, passaportes de 1882 a 1965.** Índice no FamilySearch, coleção 1923672:
`/search/record/results?q.surname=APELIDO&f.collectionId=1923672`. Testado em 31/12/2026: 1.774 fichas
para um apelido comum; algumas trazem os pais e a freguesia de nascimento, outras só o ano. Não abrimos
as imagens.

**[Record Atlas](https://recordatlas.org/)** diz que livros há para um lugar, em muitos países. Abrimos só
a página inicial; confirme sempre no arquivo.

**Viana do Castelo, inventários de órfãos.** Relato: as fichas trazem herdeiros com idade e tutor, a
maioria sem imagem; a busca ignora aspas e mistura concelhos. Leia o processo antes de ligar pessoas.

---

## 4. Registo civil e paroquial brasileiro (FamilySearch)

No Brasil o FamilySearch concentra a maior massa digitalizada, **organizada por
estado** em coleções como:

- **Registos paroquiais** (batismos, casamentos, óbitos da Igreja) — cobrem o
  período colonial e imperial.
- **Registo civil** (a partir de 1889/1890, com variação por município) —
  nascimento, casamento, óbito civis.
- **Cartórios / notas** — escrituras, inventários, testamentos (quando
  microfilmados).

**Particularidades a vigiar**
- Coleções por estado têm **lacunas de comarca e de ano**; "não achei" pode
  significar "esse livro não foi filmado", não "não existe".
- Muitas coleções estão **digitalizadas mas não indexadas por nome** → é preciso
  **varrer imagem a imagem** o livro certo (ver seção 7 e o padrão multi-agente).
- Grafia instável: o mesmo apelido aparece com variantes; busque por **fonética**
  e por nome do cônjuge/pai, não só pela escrita exata.

**Quando o registo civil falha**, recue para o **paroquial** da mesma localidade
(a Igreja registava antes do Estado) — e vice-versa.

**Cartório: busca antes da certidão.** Relato: cinco cartórios de São Paulo deram livro, folha e número
antes de cobrar; um de Mato Grosso do Sul cobrava a busca. Com a autorização do usuário, pergunte primeiro.

---

## 5. Hemerotecas digitais (jornais, gazetas, necrológios)

Jornais antigos dão **datas, parentescos e contexto** que o assento não dá:
necrológios, notas de missa de 7º dia, casamentos sociais, posses de cargo,
chegadas de vapor, listas de passageiros, anúncios.

**Brasil — Hemeroteca Digital da Biblioteca Nacional**
- `memoria.bn.gov.br` (Hemeroteca Digital Brasileira): periódicos por título e por
  período; busca por palavra com OCR. Guia operacional, armadilhas e a ferramenta
  `scripts/hemeroteca_bn.py` em [`18-hemeroteca-bn.md`](18-hemeroteca-bn.md).

**Portugal — Biblioteca Nacional de Portugal**
- `hemerotecadigital.bnportugal.gov.pt`: gazetas e jornais portugueses
  digitalizados, com busca textual.

**Como usar bem**
- Busque o **nome + termo de contexto** (ex.: TERMO + "faleceu", "consorciou-se",
  "tomou posse", "matrimônio").
- O OCR erra muito em tipografia antiga: tente **variantes de grafia** e nomes
  abreviados; folheie as páginas vizinhas da data provável.
- O necrológio costuma listar **viúva, filhos e genros** → mapa instantâneo de
  uma geração, a confirmar depois no óbito civil/paroquial.

> Hemeroteca é excelente para **datar e localizar** (de modo a saber em que livro
> procurar), mas a filiação que ela sugere ainda é secundária.

---

## 6. Bases secundárias (árvores colaborativas e genealogias impressas)

São **pistas valiosas e atalhos perigosos**. Servem para gerar hipóteses
rapidamente; **nunca** para fechar uma linhagem sozinhas.

| Base | Natureza | Risco principal |
|---|---|---|
| FamilySearch **Family Tree** | árvore única colaborativa, editável por todos | qualquer um pode ter ligado pessoas erradas |
| Geni | árvore colaborativa, com "world tree" | merges indevidos, homónimos fundidos |
| Geneall | genealogias de famílias (forte em Portugal) | foco em nobreza; saltos não documentados |
| Genealogias **impressas** / nobiliários | livros e estudos antigos | erros antigos copiados por gerações; "lendas" |
| WikiTree / outras | colaborativas com fontes variáveis | qualidade desigual entre ramos |

**Disciplina ao usar uma base secundária**
1. Trate cada nó como **hipótese**: "fulano *pode* ser filho de...".
2. **Vá à fonte que a própria base cita** — se não cita fonte, vale menos ainda.
3. Reconfirme **sempre** no assento primário (casamento/batismo/óbito) ou na
   habilitação. Só então a ligação passa de TRADIÇÃO para DOCUMENTADO.
4. Cuidado com **homónimos fundidos**: bases colaborativas adoram unir duas
   pessoas com o mesmo nome em terras/épocas próximas. Marque `[?]` e separe.
5. Genealogias antigas que ligam a **realeza/nobreza** ou a personagens lendários
   são o caso clássico de erro herdado: trate como camada lendária até existir
   cadeia documental completa, sem saltos.

---

## 7. Cruzar fontes (a parte que de facto prova)

Uma afirmação fica sólida quando **fontes independentes** convergem. Estratégia:

**Triangulação de uma geração**
- **Casamento** dá os pais e naturalidades dos dois noivos.
- **Batismo** de um filho confirma o casal e dá uma data/lugar.
- **Óbito** confirma estado civil, cônjuge e idade (→ ano de nascimento aprox.).
- **Habilitação / notarial** confirma filiação e, por vezes, avós.
Se três delas apontam para os mesmos pais, a ligação está documentada.

**Ponte entre arquivos**
- Hemeroteca dá a **data** → leva ao **livro** certo (paroquial/civil).
- AHU/Resgate dá **cargo + naturalidade** → leva à **paróquia de origem**.
- Base colaborativa dá **hipótese de pais** → vai-se confirmar no **casamento**.
- Catálogo do AD/FamilySearch diz **que livro existe** → abre-se a **imagem**.

**Cuidados de cruzamento**
- Confira **lugar e data** batem entre as fontes; nome igual em lugar/época
  diferente costuma ser **homónimo**, não a mesma pessoa.
- Registe a **cota/ARK** de cada fonte que sustenta a ligação — sem cota não há
  prova reproduzível.
- Distinga o que é **leitura sua da imagem** do que é **transcrição de outrem**;
  marque `[?]` em leituras paleográficas incertas.

---

## 8. Quando ir ao arquivo físico ou diocesano

Esgotado o digital, alguns documentos só existem **no papel**. Vá (ou peça
certidão/consulta) ao arquivo físico quando:

- O **catálogo** lista o livro/maço mas **não há imagem** online (nem AD, nem
  FamilySearch).
- A paróquia mandou os livros para o **Arquivo Diocesano** (a Igreja, não o
  Estado): muitos registos católicos antigos estão na **Cúria/Diocese**, não no
  arquivo distrital — e frequentemente **não estão digitalizados**.
- Precisa de **certidão oficial** (ex.: para cidadania) e não basta a imagem.
- A imagem online está **ilegível/incompleta** e existe o original.
- O fundo é **notarial/judicial local** que nunca foi microfilmado.

**Antes de ir / escrever**
1. Tenha a **cota provável** (fundo, livro, série, ano) — economiza horas e é o
   que o arquivo pede.
2. Verifique **horário, marcação prévia e regras de reprodução** (alguns não
   deixam fotografar; outros cobram).
3. Para o **Diocesano**, identifique a **diocese** a que a paróquia pertence (nem
   sempre é a do distrito atual; fronteiras mudaram).
4. Considere pedir **certidão à distância** por e-mail/correio quando deslocar-se
   não compensa.

> Sinal de que chegou a hora do físico: você sabe **exatamente** que assento quer
> (paróquia, série, ano), o catálogo confirma que existe, e nenhuma fonte digital
> mostra a imagem. Aí o original é a única saída.

---

## 9. Checklist de uso de fontes complementares

- [ ] Antepassado ligado ao Brasil colonial? → procurar **AHU / Resgate** por
      capitania antes de desistir.
- [ ] Paróquia portuguesa sem imagem no DigitArq? → tentar **FamilySearch
      (catálogo)** e depois o **AD** correspondente.
- [ ] Registo civil brasileiro com lacuna? → recuar ao **paroquial** da mesma
      terra (ou avançar do paroquial ao civil).
- [ ] Precisa de data para achar o livro? → **hemeroteca** (BN Brasil / BNP).
- [ ] Achou em Geni/Geneall/FamilySearch Tree/livro impresso? → tratar como
      **PISTA**; reconfirmar no **assento primário** e marcar homónimos.
- [ ] Catálogo confirma o livro mas não há imagem? → **arquivo físico /
      diocesano**, com a **cota** na mão.
- [ ] Toda ligação registada com **cota/ARK** e rotulada **DOCUMENTADO** vs.
      **TRADIÇÃO**.
