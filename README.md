# Conciliador de extrato em Python

![Conciliador de Extrato](docs/capa.svg)

[![testes](https://github.com/ARGENTUM21/conciliador-extrato-python/actions/workflows/testes.yml/badge.svg)](https://github.com/ARGENTUM21/conciliador-extrato-python/actions/workflows/testes.yml) ![licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green) ![testes](https://img.shields.io/badge/testes-32%20testes-brightgreen)

Compara o **extrato** (CSV) com a sua **planilha de controle** (CSV) e mostra,
lançamento a lançamento, o que bate e o que não bate:

- ✅ **Conciliados** — mesmo valor, datas próximas e descrições semelhantes;
- ⚠️ **Divergências de valor** — descrições bem semelhantes e datas próximas,
  mas valores diferentes (ex.: você anotou a conta de energia com o valor
  errado);
- 🧾 **Só no extrato** — caiu na conta e você não anotou (tarifa esquecida,
  débito automático…);
- 📒 **Só no controle** — você anotou, mas não caiu (reembolso que não veio,
  lançamento duplicado…).

Só biblioteca padrão do Python (3.10+), sem nenhuma dependência. Valores são
tratados com `Decimal`, então não há erro de centavo por ponto flutuante.

## Uso

```bash
python conciliador.py exemplos/extrato.csv exemplos/controle.csv
```

Opções:

| Opção | Padrão | O que faz |
| --- | --- | --- |
| `--tolerancia-dias N` | `3` | Diferença máxima de dias entre extrato e controle para ainda considerar o mesmo lançamento |
| `--similaridade-minima X` | `0.5` | Similaridade mínima das descrições (0 a 1) para parear |
| `--saida-csv ARQUIVO` | — | Também grava o resultado em CSV (para abrir na planilha e filtrar por categoria) |
| `--saida-txt ARQUIVO` | — | Também grava o relatório em texto num arquivo |

```bash
python conciliador.py extrato.csv controle.csv \
    --tolerancia-dias 5 --saida-csv resultado.csv
```

## Formato dos arquivos de entrada

Os dois CSVs precisam das colunas **`data`**, **`descricao`** e **`valor`**
(acentos e caixa do cabeçalho não importam: `Descrição`, `DESCRICAO` e
`descricao` são a mesma coisa; `historico` também é aceito no lugar de
`descricao`). O delimitador pode ser `;`, `,` ou tabulação — ele é detectado
pelo cabeçalho. A codificação pode ser UTF-8 (com ou sem BOM) ou Latin-1.

- **Datas**: `dd/mm/aaaa` ou ISO `aaaa-mm-dd` (um horário no fim é ignorado).
- **Valores**: formato brasileiro (`R$ 1.234,56`, `-45,90`, `1.234`) ou com
  ponto decimal (`1234.56`). Positivo é crédito, negativo é débito;
  parênteses também indicam negativo: `(45,90)`.
- **Coluna opcional `tipo`**: se o extrato exporta o valor sempre positivo,
  uma coluna `tipo` com `crédito`/`débito` (ou `C`/`D`) ajusta o sinal.

Exemplo de extrato (`exemplos/extrato.csv`):

```csv
data;descricao;valor;tipo
02/01/2026;Salário mensal;5.000,00;crédito
05/01/2026;PIX Mercado Livre;189,90;débito
10/01/2026;Conta de energia elétrica;245,30;débito
12/01/2026;Tarifa manutenção de conta;29,90;débito
15/01/2026;Assinatura streaming;-39,90;
32/01/2026;Exemplo de linha inválida;-10,00;
```

Exemplo de controle (`exemplos/controle.csv`):

```csv
data;descricao;valor
02/01/2026;SALARIO MENSAL;R$ 5.000,00
06/01/2026;Pix mercado livre;-189,90
10/01/2026;Conta energia eletrica;-254,30
15/01/2026;Assinatura streaming;-39,90
20/01/2026;Reembolso de transporte;150,00
```

Repare que os exemplos foram montados para mostrar cada categoria: o salário
bate apesar de acento/caixa diferentes, o PIX bate com 1 dia de diferença, a
conta de energia diverge no valor, a tarifa só existe no extrato, o reembolso
só existe no controle — e a última linha do extrato tem uma data inválida de
propósito, para mostrar o aviso.

## Saída de exemplo

Rodando com os arquivos de `exemplos/`:

```text
=== Conciliação de extrato ===
Parâmetros: tolerância de 3 dia(s), similaridade mínima de descrição 50%

[Resumo]
  Extrato:  5 lançamento(s) | créditos R$ 5.000,00 | débitos -R$ 505,00 | saldo R$ 4.495,00
  Controle: 5 lançamento(s) | créditos R$ 5.150,00 | débitos -R$ 484,10 | saldo R$ 4.665,90
  Diferença de saldo (extrato - controle): -R$ 170,90
  Conciliados: 3 (total R$ 4.770,20) | Divergências de valor: 1 | Só no extrato: 1 | Só no controle: 1

[Conciliados (3)]
  02/01/2026 | Salário mensal | R$ 5.000,00  <->  02/01/2026 | SALARIO MENSAL | R$ 5.000,00  (similaridade 100%, diferença de 0 dia(s))
  05/01/2026 | PIX Mercado Livre | -R$ 189,90  <->  06/01/2026 | Pix mercado livre | -R$ 189,90  (similaridade 100%, diferença de 1 dia(s))
  15/01/2026 | Assinatura streaming | -R$ 39,90  <->  15/01/2026 | Assinatura streaming | -R$ 39,90  (similaridade 100%, diferença de 0 dia(s))

[Divergências de valor (1)]
  10/01/2026 | Conta de energia elétrica | -R$ 245,30  <->  10/01/2026 | Conta energia eletrica | -R$ 254,30  (similaridade 94%, diferença de 0 dia(s), diferença de valor R$ 9,00)

[Só no extrato (1)]
  12/01/2026 | Tarifa manutenção de conta | -R$ 29,90

[Só no controle (1)]
  20/01/2026 | Reembolso de transporte | R$ 150,00

[Avisos (1)]
  extrato, linha 7: data inválida: '32/01/2026' (esperado dd/mm/aaaa ou aaaa-mm-dd) (linha ignorada)
```

Com `--saida-csv resultado.csv`, o mesmo resultado vai para um CSV com uma
linha por lançamento/par e a categoria na primeira coluna (`conciliado`,
`divergencia_valor`, `so_extrato`, `so_controle`), delimitador `;`, decimal
com vírgula e datas em ISO — pronto para filtrar numa planilha:

```csv
categoria;data_extrato;descricao_extrato;valor_extrato;data_controle;descricao_controle;valor_controle;diferenca_valor;similaridade
conciliado;2026-01-02;Salário mensal;5000,00;2026-01-02;SALARIO MENSAL;5000,00;0,00;1,00
divergencia_valor;2026-01-10;Conta de energia elétrica;-245,30;2026-01-10;Conta energia eletrica;-254,30;9,00;0,94
so_extrato;2026-01-12;Tarifa manutenção de conta;-29,90;;;;;
so_controle;;;;2026-01-20;Reembolso de transporte;150,00;;
```

## Como funciona o match

1. **Normalização da descrição**: acentos são removidos, tudo vai para caixa
   baixa e a pontuação vira espaço. `"SALÁRIO  Mensal!"` e `"salario mensal"`
   passam a ser o mesmo texto.
2. **Similaridade** entre duas descrições (0 a 1): o maior valor entre a
   razão de sequência do `difflib` (boa para abreviações e cortes) e o índice
   de Jaccard das palavras (bom para palavra a mais/menos ou ordem trocada,
   como "conta de energia" × "conta energia").
3. **Conciliados**: pares candidatos precisam ter **valor exatamente igual**
   (ao centavo), **datas dentro da tolerância** e **similaridade ≥ mínimo**.
   Os pares são fechados do melhor para o pior (maior similaridade, depois
   menor diferença de dias) e cada lançamento entra em no máximo um par —
   assim, valores repetidos (duas assinaturas de R$ 39,90) pareiam com a
   descrição mais parecida, não com a primeira que aparece.
4. **Divergências de valor**: com o que sobrou, procura pares com descrição
   bem semelhante (similaridade ≥ 70%, ou o mínimo configurado se ele for
   maior), datas dentro da tolerância e **valores diferentes**.
5. O que não pareou em nenhuma etapa é **só no extrato** ou **só no
   controle**.

Linhas inválidas (data ou valor que não dá para converter, descrição vazia)
não derrubam a leitura: são puladas e aparecem na seção **Avisos** do
relatório, com o número da linha. Já coluna obrigatória ausente é erro fatal,
com mensagem dizendo o que falta e o que foi encontrado.

## Limitações

- O pareamento é **um para um**: um lançamento do extrato que corresponde à
  soma de dois do controle (ou o contrário) não é detectado.
- A divergência de valor exige datas dentro da tolerância; se você anotou com
  muitos dias de diferença, ela cai em "só no extrato"/"só no controle".
  Aumente `--tolerancia-dias` se o seu controle costuma atrasar.
- Descrições muito genéricas ("PIX", "pagamento") têm similaridade alta entre
  si e podem parear errado quando os valores também coincidem. Descrições um
  pouco mais específicas no controle ajudam bastante.
- O algoritmo compara todos os pares (extrato × controle); para arquivos de
  dezenas de milhares de linhas ele fica lento. Para o extrato mensal de uma
  pessoa, é instantâneo.
- Só lê CSV. Se o seu banco exporta OFX, exporte/converta para CSV antes.

## Testes

```bash
python -m unittest -v
```

São 32 testes cobrindo parsing de valores e datas, normalização e
similaridade, leitura de CSV (delimitadores, coluna `tipo`, colunas ausentes,
linhas inválidas), match exato e com tolerância, divergência de valor,
valores repetidos, relatório, CSV de saída e a CLI com os arquivos de
`exemplos/`.

## Estrutura

```text
conciliador.py          # biblioteca + CLI (argparse)
test_conciliador.py     # testes (unittest)
exemplos/
  extrato.csv           # extrato de exemplo (com 1 linha inválida de propósito)
  controle.csv          # controle de exemplo
pyproject.toml
LICENSE                 # MIT
```

## Autor

Gianlucas Santos ([@ARGENTUM21](https://github.com/ARGENTUM21)) — dev Python,
ADS, IA aplicada a finanças.

## Licença

MIT — veja [LICENSE](LICENSE).
