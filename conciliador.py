"""Conciliador de extrato bancário com planilha de controle, em CSV.

Compara dois arquivos CSV — o extrato (data, descrição, valor) e a planilha
de controle pessoal (data, descrição, valor) — e classifica cada lançamento:

- **conciliados**: mesmo valor, datas dentro da tolerância configurável e
  descrições semelhantes (sem acento/caixa);
- **divergências de valor**: descrições bem semelhantes e datas próximas,
  mas valores diferentes;
- **só no extrato** / **só no controle**: sem par do outro lado.

Usa apenas a biblioteca padrão. Valores são tratados com ``Decimal`` para
não perder centavos em ponto flutuante.

Exemplo de uso::

    python conciliador.py exemplos/extrato.csv exemplos/controle.csv \\
        --tolerancia-dias 3 --saida-csv resultado.csv
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path

__all__ = [
    "Lancamento",
    "Par",
    "Resultado",
    "parse_valor",
    "parse_data",
    "normalizar_descricao",
    "similaridade_descricoes",
    "ler_csv",
    "conciliar",
    "gerar_relatorio",
    "escrever_csv",
    "formatar_moeda",
    "main",
]

# Similaridade mínima para considerar divergência de valor: descrições
# precisam ser bem parecidas, senão o par provavelmente não é o mesmo fato.
SIMILARIDADE_MINIMA_DIVERGENCIA = 0.70

_ALIASES_COLUNAS = {
    "data": {"data", "date", "dia"},
    "descricao": {"descricao", "historico", "lancamento", "description", "memo"},
    "valor": {"valor", "amount", "quantia", "montante"},
    "tipo": {"tipo", "natureza", "credito_debito", "dc"},
}
_COLUNAS_OBRIGATORIAS = ("data", "descricao", "valor")


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Lancamento:
    """Um lançamento de um dos dois arquivos."""

    data: date
    descricao: str
    valor: Decimal  # positivo = crédito, negativo = débito
    origem: str = ""  # "extrato" ou "controle"
    linha: int | None = None  # linha no CSV de origem (para avisos)


@dataclass(frozen=True)
class Par:
    """Um lançamento do extrato pareado com um do controle."""

    extrato: Lancamento
    controle: Lancamento
    similaridade: float

    @property
    def diferenca_dias(self) -> int:
        return abs((self.extrato.data - self.controle.data).days)

    @property
    def diferenca_valor(self) -> Decimal:
        """Valor do extrato menos o valor do controle."""
        return self.extrato.valor - self.controle.valor


@dataclass
class Resultado:
    """Resultado completo de uma conciliação."""

    conciliados: list[Par] = field(default_factory=list)
    divergencias: list[Par] = field(default_factory=list)
    so_extrato: list[Lancamento] = field(default_factory=list)
    so_controle: list[Lancamento] = field(default_factory=list)
    todos_extrato: list[Lancamento] = field(default_factory=list)
    todos_controle: list[Lancamento] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    tolerancia_dias: int = 3
    similaridade_minima: float = 0.5


# ---------------------------------------------------------------------------
# Parsing de valores e datas
# ---------------------------------------------------------------------------


def parse_valor(texto: str) -> Decimal:
    """Converte um valor em texto para ``Decimal``.

    Aceita os formatos comuns no Brasil e o formato com ponto decimal::

        "R$ 1.234,56" -> Decimal("1234.56")
        "-45,90"      -> Decimal("-45.90")
        "(45,90)"     -> Decimal("-45.90")   (parênteses = negativo)
        "1.234"       -> Decimal("1234")     (ponto de milhar)
        "1234.56"     -> Decimal("1234.56")  (ponto decimal)

    Levanta ``ValueError`` com mensagem clara se não conseguir converter.
    """
    if texto is None:
        raise ValueError("valor vazio")
    original = texto
    s = str(texto).strip().replace("\u00a0", " ")
    s = s.replace("R$", "").strip()
    if not s:
        raise ValueError(f"valor vazio: {original!r}")

    negativo = False
    if s.startswith("(") and s.endswith(")"):
        negativo = True
        s = s[1:-1].strip()
    if s.startswith(("+", "-")):
        negativo = negativo or s[0] == "-"
        s = s[1:].strip()
    # Sinal no fim, como alguns extratos exportam: "45,90-"
    if s.endswith("-"):
        negativo = True
        s = s[:-1].strip()

    s = s.replace(" ", "")
    if not re.fullmatch(r"[0-9.,]+", s):
        raise ValueError(f"valor inválido: {original!r}")

    if "," in s:
        # Vírgula é o separador decimal; pontos são separadores de milhar.
        if s.count(",") > 1:
            raise ValueError(f"valor inválido: {original!r}")
        inteiro, _, fracao = s.partition(",")
        inteiro = inteiro.replace(".", "")
        if not inteiro.isdigit() or not fracao.isdigit():
            raise ValueError(f"valor inválido: {original!r}")
        numero = f"{inteiro}.{fracao}"
    elif "." in s:
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
            # Só grupos de três dígitos: ponto de milhar ("1.234.567").
            numero = s.replace(".", "")
        elif s.count(".") == 1:
            numero = s  # ponto decimal ("1234.56")
        else:
            raise ValueError(f"valor inválido: {original!r}")
    else:
        numero = s

    try:
        valor = Decimal(numero)
    except InvalidOperation:
        raise ValueError(f"valor inválido: {original!r}") from None
    return -valor if negativo else valor


_FORMATOS_DATA = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y")


def parse_data(texto: str) -> date:
    """Converte uma data ``dd/mm/aaaa`` (ou ISO ``aaaa-mm-dd``) em ``date``.

    Levanta ``ValueError`` com mensagem clara se não conseguir converter.
    """
    if texto is None:
        raise ValueError("data vazia")
    s = str(texto).strip()
    # Descarta um eventual horário ("02/01/2026 10:30" / "2026-01-02T10:30").
    s = re.split(r"[ T]", s, maxsplit=1)[0]
    for formato in _FORMATOS_DATA:
        try:
            return datetime.strptime(s, formato).date()
        except ValueError:
            continue
    raise ValueError(
        f"data inválida: {texto!r} (esperado dd/mm/aaaa ou aaaa-mm-dd)"
    )


# ---------------------------------------------------------------------------
# Normalização e similaridade de descrições
# ---------------------------------------------------------------------------


def normalizar_descricao(texto: str) -> str:
    """Normaliza uma descrição para comparação.

    Remove acentos, baixa a caixa, troca pontuação por espaço e colapsa
    espaços repetidos: ``"SALÁRIO  Mensal!"`` vira ``"salario mensal"``.
    """
    sem_acento = "".join(
        c
        for c in unicodedata.normalize("NFKD", str(texto))
        if not unicodedata.combining(c)
    )
    minusculo = sem_acento.lower()
    limpo = re.sub(r"[^a-z0-9]+", " ", minusculo)
    return " ".join(limpo.split())


def similaridade_descricoes(a: str, b: str) -> float:
    """Similaridade entre duas descrições, de 0.0 a 1.0.

    Compara as descrições normalizadas de duas formas e fica com a maior:
    a razão de sequência do ``difflib`` (boa para abreviações e cortes) e o
    índice de Jaccard dos conjuntos de palavras (bom para ordem trocada ou
    palavra a mais/menos, como "conta de energia" x "conta energia").
    """
    na, nb = normalizar_descricao(a), normalizar_descricao(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    razao = SequenceMatcher(None, na, nb).ratio()
    palavras_a, palavras_b = set(na.split()), set(nb.split())
    jaccard = len(palavras_a & palavras_b) / len(palavras_a | palavras_b)
    return max(razao, jaccard)


# ---------------------------------------------------------------------------
# Leitura dos CSVs
# ---------------------------------------------------------------------------


def _ler_texto(caminho: Path) -> str:
    """Lê o arquivo como UTF-8 (com ou sem BOM), com reserva para Latin-1."""
    dados = caminho.read_bytes()
    try:
        return dados.decode("utf-8-sig")
    except UnicodeDecodeError:
        return dados.decode("latin-1")


def _detectar_delimitador(texto: str) -> str:
    """Escolhe entre ``;``, ``,`` e tabulação pelo cabeçalho."""
    for linha in texto.splitlines():
        if linha.strip():
            contagens = {d: linha.count(d) for d in (";", ",", "\t")}
            melhor = max(contagens, key=contagens.get)
            return melhor if contagens[melhor] else ";"
    return ";"


def _mapear_colunas(cabecalho: list[str], origem: str) -> dict[str, str]:
    """Mapeia cada campo conhecido para o nome real da coluna no arquivo."""
    mapa: dict[str, str] = {}
    for nome_real in cabecalho:
        chave = normalizar_descricao(nome_real).replace(" ", "_")
        for campo, aliases in _ALIASES_COLUNAS.items():
            if chave in aliases and campo not in mapa:
                mapa[campo] = nome_real
    ausentes = [c for c in _COLUNAS_OBRIGATORIAS if c not in mapa]
    if ausentes:
        encontradas = ", ".join(c for c in cabecalho if c and c.strip()) or "(nenhuma)"
        raise ValueError(
            f"colunas ausentes no arquivo de {origem}: "
            f"{', '.join(ausentes)} (esperado: data, descrição, valor). "
            f"Colunas encontradas: {encontradas}"
        )
    return mapa


def _aplicar_tipo(valor: Decimal, tipo: str | None) -> Decimal:
    """Ajusta o sinal conforme a coluna opcional de crédito/débito.

    Aceita ``crédito``/``C`` e ``débito``/``D`` (com ou sem acento). Se a
    coluna não existir ou vier vazia, o sinal do próprio valor manda.
    """
    if not tipo or not str(tipo).strip():
        return valor
    normalizado = normalizar_descricao(tipo)
    if normalizado in {"c", "credito", "credit"}:
        return abs(valor)
    if normalizado in {"d", "debito", "debit"}:
        return -abs(valor)
    raise ValueError(f"tipo inválido: {tipo!r} (esperado crédito ou débito)")


def ler_csv(caminho: str | Path, origem: str) -> tuple[list[Lancamento], list[str]]:
    """Lê um CSV de lançamentos (extrato ou controle).

    Espera as colunas ``data``, ``descrição`` e ``valor`` (acentos e caixa
    do cabeçalho não importam; delimitador ``;``, ``,`` ou tabulação é
    detectado). Uma coluna opcional ``tipo`` (crédito/débito) ajusta o
    sinal do valor.

    Retorna ``(lançamentos, avisos)``: linhas inválidas são puladas e
    viram avisos com o número da linha, em vez de derrubar a leitura.
    Colunas obrigatórias ausentes levantam ``ValueError``.
    """
    caminho = Path(caminho)
    texto = _ler_texto(caminho)
    leitor = csv.DictReader(io.StringIO(texto), delimiter=_detectar_delimitador(texto))
    if not leitor.fieldnames:
        raise ValueError(f"arquivo de {origem} vazio ou sem cabeçalho: {caminho}")
    colunas = _mapear_colunas(leitor.fieldnames, origem)

    lancamentos: list[Lancamento] = []
    avisos: list[str] = []
    for linha in leitor:
        numero = leitor.line_num
        valores = [v for v in linha.values() if v and str(v).strip()]
        if not valores:
            continue  # linha em branco: ignora em silêncio
        try:
            descricao = str(linha.get(colunas["descricao"]) or "").strip()
            if not descricao:
                raise ValueError("descrição vazia")
            data = parse_data(linha.get(colunas["data"]) or "")
            valor = parse_valor(linha.get(colunas["valor"]) or "")
            if "tipo" in colunas:
                valor = _aplicar_tipo(valor, linha.get(colunas["tipo"]))
        except ValueError as erro:
            avisos.append(f"{origem}, linha {numero}: {erro} (linha ignorada)")
            continue
        lancamentos.append(
            Lancamento(
                data=data,
                descricao=descricao,
                valor=valor,
                origem=origem,
                linha=numero,
            )
        )
    return lancamentos, avisos


# ---------------------------------------------------------------------------
# Conciliação
# ---------------------------------------------------------------------------


def _parear(
    extrato: list[Lancamento],
    controle: list[Lancamento],
    *,
    tolerancia_dias: int,
    similaridade_minima: float,
    mesmo_valor: bool,
) -> tuple[list[Par], list[Lancamento], list[Lancamento]]:
    """Pareia lançamentos de forma gulosa, do melhor par para o pior.

    Um par é candidato quando as datas estão dentro da tolerância, a
    similaridade das descrições atinge o mínimo e os valores são iguais
    (``mesmo_valor=True``, conciliação) ou diferentes (``False``,
    divergência). Cada lançamento entra em no máximo um par; os candidatos
    são consumidos por maior similaridade, depois menor diferença de dias
    e menor diferença de valor.
    """
    candidatos: list[tuple[float, int, Decimal, int, int]] = []
    for i, item_extrato in enumerate(extrato):
        for j, item_controle in enumerate(controle):
            diferenca_dias = abs((item_extrato.data - item_controle.data).days)
            if diferenca_dias > tolerancia_dias:
                continue
            valores_iguais = item_extrato.valor == item_controle.valor
            if valores_iguais != mesmo_valor:
                continue
            similaridade = similaridade_descricoes(
                item_extrato.descricao, item_controle.descricao
            )
            if similaridade < similaridade_minima:
                continue
            candidatos.append(
                (
                    -similaridade,
                    diferenca_dias,
                    abs(item_extrato.valor - item_controle.valor),
                    i,
                    j,
                )
            )

    candidatos.sort()
    usados_extrato: set[int] = set()
    usados_controle: set[int] = set()
    pares: list[Par] = []
    for neg_similaridade, _, _, i, j in candidatos:
        if i in usados_extrato or j in usados_controle:
            continue
        usados_extrato.add(i)
        usados_controle.add(j)
        pares.append(
            Par(
                extrato=extrato[i],
                controle=controle[j],
                similaridade=-neg_similaridade,
            )
        )

    pares.sort(key=lambda par: (par.extrato.data, par.extrato.descricao))
    resto_extrato = [item for i, item in enumerate(extrato) if i not in usados_extrato]
    resto_controle = [
        item for j, item in enumerate(controle) if j not in usados_controle
    ]
    return pares, resto_extrato, resto_controle


def conciliar(
    extrato: list[Lancamento],
    controle: list[Lancamento],
    *,
    tolerancia_dias: int = 3,
    similaridade_minima: float = 0.5,
    avisos: list[str] | None = None,
) -> Resultado:
    """Concilia os lançamentos do extrato com os do controle.

    Primeiro pareia os conciliados (mesmo valor + data dentro da
    tolerância + descrição semelhante). Com o que sobra, procura
    divergências de valor (descrição bem semelhante, data dentro da
    tolerância, valor diferente). O restante é só de um dos lados.
    """
    if tolerancia_dias < 0:
        raise ValueError("a tolerância de dias não pode ser negativa")
    if not 0.0 <= similaridade_minima <= 1.0:
        raise ValueError("a similaridade mínima deve ficar entre 0 e 1")

    conciliados, resto_extrato, resto_controle = _parear(
        extrato,
        controle,
        tolerancia_dias=tolerancia_dias,
        similaridade_minima=similaridade_minima,
        mesmo_valor=True,
    )
    divergencias, so_extrato, so_controle = _parear(
        resto_extrato,
        resto_controle,
        tolerancia_dias=tolerancia_dias,
        similaridade_minima=max(similaridade_minima, SIMILARIDADE_MINIMA_DIVERGENCIA),
        mesmo_valor=False,
    )

    ordenar = lambda itens: sorted(itens, key=lambda item: (item.data, item.descricao))  # noqa: E731
    return Resultado(
        conciliados=conciliados,
        divergencias=divergencias,
        so_extrato=ordenar(so_extrato),
        so_controle=ordenar(so_controle),
        todos_extrato=list(extrato),
        todos_controle=list(controle),
        avisos=list(avisos or []),
        tolerancia_dias=tolerancia_dias,
        similaridade_minima=similaridade_minima,
    )


# ---------------------------------------------------------------------------
# Relatório em texto e CSV de saída
# ---------------------------------------------------------------------------


def formatar_moeda(valor: Decimal) -> str:
    """Formata como moeda brasileira: ``R$ 1.234,56`` / ``-R$ 45,90``."""
    sinal = "-" if valor < 0 else ""
    inteiro, _, fracao = f"{abs(valor):.2f}".partition(".")
    grupos = []
    while len(inteiro) > 3:
        grupos.append(inteiro[-3:])
        inteiro = inteiro[:-3]
    grupos.append(inteiro)
    return f"{sinal}R$ {'.'.join(reversed(grupos))},{fracao}"


def _totais(lancamentos: list[Lancamento]) -> tuple[Decimal, Decimal, Decimal]:
    """(créditos, débitos, saldo) de uma lista de lançamentos."""
    creditos = sum((i.valor for i in lancamentos if i.valor > 0), Decimal("0"))
    debitos = sum((i.valor for i in lancamentos if i.valor < 0), Decimal("0"))
    return creditos, debitos, creditos + debitos


def _linha_lancamento(item: Lancamento) -> str:
    return (
        f"  {item.data.strftime('%d/%m/%Y')} | {item.descricao} | "
        f"{formatar_moeda(item.valor)}"
    )


def _linha_par(par: Par, *, mostrar_diferenca: bool) -> str:
    linha = (
        f"  {par.extrato.data.strftime('%d/%m/%Y')} | {par.extrato.descricao} | "
        f"{formatar_moeda(par.extrato.valor)}"
        f"  <->  {par.controle.data.strftime('%d/%m/%Y')} | "
        f"{par.controle.descricao} | {formatar_moeda(par.controle.valor)}"
        f"  (similaridade {par.similaridade:.0%}, "
        f"diferença de {par.diferenca_dias} dia(s)"
    )
    if mostrar_diferenca:
        linha += f", diferença de valor {formatar_moeda(par.diferenca_valor)}"
    return linha + ")"


def gerar_relatorio(resultado: Resultado) -> str:
    """Monta o relatório em texto da conciliação."""
    cred_ext, deb_ext, saldo_ext = _totais(resultado.todos_extrato)
    cred_con, deb_con, saldo_con = _totais(resultado.todos_controle)
    total_conciliado = sum(
        (par.extrato.valor for par in resultado.conciliados), Decimal("0")
    )

    linhas = [
        "=== Conciliação de extrato ===",
        f"Parâmetros: tolerância de {resultado.tolerancia_dias} dia(s), "
        f"similaridade mínima de descrição {resultado.similaridade_minima:.0%}",
        "",
        "[Resumo]",
        f"  Extrato:  {len(resultado.todos_extrato)} lançamento(s) | "
        f"créditos {formatar_moeda(cred_ext)} | débitos {formatar_moeda(deb_ext)} | "
        f"saldo {formatar_moeda(saldo_ext)}",
        f"  Controle: {len(resultado.todos_controle)} lançamento(s) | "
        f"créditos {formatar_moeda(cred_con)} | débitos {formatar_moeda(deb_con)} | "
        f"saldo {formatar_moeda(saldo_con)}",
        f"  Diferença de saldo (extrato - controle): "
        f"{formatar_moeda(saldo_ext - saldo_con)}",
        f"  Conciliados: {len(resultado.conciliados)} "
        f"(total {formatar_moeda(total_conciliado)}) | "
        f"Divergências de valor: {len(resultado.divergencias)} | "
        f"Só no extrato: {len(resultado.so_extrato)} | "
        f"Só no controle: {len(resultado.so_controle)}",
        "",
        f"[Conciliados ({len(resultado.conciliados)})]",
    ]
    linhas += [_linha_par(par, mostrar_diferenca=False) for par in resultado.conciliados]
    if not resultado.conciliados:
        linhas.append("  (nenhum)")

    linhas += ["", f"[Divergências de valor ({len(resultado.divergencias)})]"]
    linhas += [_linha_par(par, mostrar_diferenca=True) for par in resultado.divergencias]
    if not resultado.divergencias:
        linhas.append("  (nenhuma)")

    linhas += ["", f"[Só no extrato ({len(resultado.so_extrato)})]"]
    linhas += [_linha_lancamento(item) for item in resultado.so_extrato]
    if not resultado.so_extrato:
        linhas.append("  (nenhum)")

    linhas += ["", f"[Só no controle ({len(resultado.so_controle)})]"]
    linhas += [_linha_lancamento(item) for item in resultado.so_controle]
    if not resultado.so_controle:
        linhas.append("  (nenhum)")

    if resultado.avisos:
        linhas += ["", f"[Avisos ({len(resultado.avisos)})]"]
        linhas += [f"  {aviso}" for aviso in resultado.avisos]

    return "\n".join(linhas)


def _valor_csv(valor: Decimal) -> str:
    """Valor para o CSV de saída: decimal com vírgula, sem símbolo."""
    return f"{valor:.2f}".replace(".", ",")


def escrever_csv(resultado: Resultado, caminho: str | Path) -> None:
    """Grava o resultado em CSV (delimitador ``;``, decimal com vírgula).

    Uma linha por lançamento/par, com a categoria na primeira coluna:
    ``conciliado``, ``divergencia_valor``, ``so_extrato`` ou
    ``so_controle``. Datas em ISO (``aaaa-mm-dd``) para facilitar ordenar
    e filtrar numa planilha.
    """
    cabecalho = [
        "categoria",
        "data_extrato",
        "descricao_extrato",
        "valor_extrato",
        "data_controle",
        "descricao_controle",
        "valor_controle",
        "diferenca_valor",
        "similaridade",
    ]
    linhas: list[list[str]] = []

    def linha_par(categoria: str, par: Par) -> list[str]:
        return [
            categoria,
            par.extrato.data.isoformat(),
            par.extrato.descricao,
            _valor_csv(par.extrato.valor),
            par.controle.data.isoformat(),
            par.controle.descricao,
            _valor_csv(par.controle.valor),
            _valor_csv(par.diferenca_valor),
            f"{par.similaridade:.2f}".replace(".", ","),
        ]

    linhas += [linha_par("conciliado", par) for par in resultado.conciliados]
    linhas += [linha_par("divergencia_valor", par) for par in resultado.divergencias]
    for item in resultado.so_extrato:
        linhas.append(
            [
                "so_extrato",
                item.data.isoformat(),
                item.descricao,
                _valor_csv(item.valor),
                "",
                "",
                "",
                "",
                "",
            ]
        )
    for item in resultado.so_controle:
        linhas.append(
            [
                "so_controle",
                "",
                "",
                "",
                item.data.isoformat(),
                item.descricao,
                _valor_csv(item.valor),
                "",
                "",
            ]
        )

    with open(caminho, "w", encoding="utf-8", newline="") as arquivo:
        escritor = csv.writer(arquivo, delimiter=";")
        escritor.writerow(cabecalho)
        escritor.writerows(linhas)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="conciliador",
        description=(
            "Concilia um extrato em CSV com uma planilha de controle em CSV "
            "(colunas: data, descrição, valor) e mostra o que bate, o que "
            "diverge e o que só existe de um lado."
        ),
    )
    parser.add_argument("extrato", help="CSV do extrato (data, descrição, valor)")
    parser.add_argument("controle", help="CSV do controle (data, descrição, valor)")
    parser.add_argument(
        "--tolerancia-dias",
        type=int,
        default=3,
        metavar="N",
        help="diferença máxima de dias entre os dois lados (padrão: 3)",
    )
    parser.add_argument(
        "--similaridade-minima",
        type=float,
        default=0.5,
        metavar="X",
        help="similaridade mínima das descrições, de 0 a 1 (padrão: 0.5)",
    )
    parser.add_argument(
        "--saida-csv",
        metavar="ARQUIVO",
        help="também grava o resultado neste CSV",
    )
    parser.add_argument(
        "--saida-txt",
        metavar="ARQUIVO",
        help="também grava o relatório em texto neste arquivo",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _criar_parser()
    args = parser.parse_args(argv)
    if args.tolerancia_dias < 0:
        parser.error("--tolerancia-dias não pode ser negativo")
    if not 0.0 <= args.similaridade_minima <= 1.0:
        parser.error("--similaridade-minima deve ficar entre 0 e 1")

    try:
        extrato, avisos_extrato = ler_csv(args.extrato, "extrato")
        controle, avisos_controle = ler_csv(args.controle, "controle")
    except FileNotFoundError as erro:
        print(f"Erro: arquivo não encontrado: {erro.filename}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1

    resultado = conciliar(
        extrato,
        controle,
        tolerancia_dias=args.tolerancia_dias,
        similaridade_minima=args.similaridade_minima,
        avisos=avisos_extrato + avisos_controle,
    )
    relatorio = gerar_relatorio(resultado)
    print(relatorio)

    try:
        if args.saida_csv:
            escrever_csv(resultado, args.saida_csv)
            print(f"CSV gravado em: {args.saida_csv}", file=sys.stderr)
        if args.saida_txt:
            Path(args.saida_txt).write_text(relatorio + "\n", encoding="utf-8")
            print(f"Relatório gravado em: {args.saida_txt}", file=sys.stderr)
    except OSError as erro:
        print(f"Erro ao gravar a saída: {erro}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
