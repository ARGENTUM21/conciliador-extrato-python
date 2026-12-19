"""Testes do conciliador de extrato (unittest, só biblioteca padrão)."""

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path

from conciliador import (
    Lancamento,
    conciliar,
    escrever_csv,
    formatar_moeda,
    gerar_relatorio,
    ler_csv,
    main,
    normalizar_descricao,
    parse_data,
    parse_valor,
    similaridade_descricoes,
)


def lancamento(dia, descricao, valor, origem="extrato"):
    return Lancamento(
        data=date(2026, 1, dia),
        descricao=descricao,
        valor=Decimal(valor),
        origem=origem,
    )


class TestParseValor(unittest.TestCase):
    def test_formato_brasileiro_com_rs(self):
        self.assertEqual(parse_valor("R$ 1.234,56"), Decimal("1234.56"))

    def test_negativo_com_virgula(self):
        self.assertEqual(parse_valor("-45,90"), Decimal("-45.90"))

    def test_parenteses_negativo(self):
        self.assertEqual(parse_valor("(45,90)"), Decimal("-45.90"))

    def test_ponto_de_milhar_sem_centavos(self):
        self.assertEqual(parse_valor("1.234"), Decimal("1234"))
        self.assertEqual(parse_valor("1.234.567,89"), Decimal("1234567.89"))

    def test_ponto_decimal(self):
        self.assertEqual(parse_valor("1234.56"), Decimal("1234.56"))

    def test_sinal_no_fim(self):
        self.assertEqual(parse_valor("45,90-"), Decimal("-45.90"))

    def test_invalido_levanta_value_error(self):
        for texto in ("", "abc", "R$", "1,2,3"):
            with self.subTest(texto=texto):
                with self.assertRaises(ValueError):
                    parse_valor(texto)


class TestParseData(unittest.TestCase):
    def test_dd_mm_aaaa(self):
        self.assertEqual(parse_data("02/01/2026"), date(2026, 1, 2))

    def test_iso(self):
        self.assertEqual(parse_data("2026-01-02"), date(2026, 1, 2))

    def test_com_horario_descarta_hora(self):
        self.assertEqual(parse_data("2026-01-02T10:30:00"), date(2026, 1, 2))

    def test_invalida_levanta_value_error(self):
        for texto in ("", "32/01/2026", "ontem"):
            with self.subTest(texto=texto):
                with self.assertRaises(ValueError):
                    parse_data(texto)


class TestNormalizacaoESimilaridade(unittest.TestCase):
    def test_remove_acento_caixa_e_pontuacao(self):
        self.assertEqual(
            normalizar_descricao("SALÁRIO  Mensal!"), "salario mensal"
        )

    def test_descricoes_iguais_apos_normalizar(self):
        self.assertEqual(
            similaridade_descricoes("Salário mensal", "SALARIO MENSAL"), 1.0
        )

    def test_palavra_a_mais_continua_semelhante(self):
        self.assertGreaterEqual(
            similaridade_descricoes(
                "Conta de energia elétrica", "Conta energia eletrica"
            ),
            0.7,
        )

    def test_descricoes_diferentes_tem_similaridade_baixa(self):
        self.assertLess(
            similaridade_descricoes("Padaria do bairro", "Aluguel apartamento"),
            0.5,
        )


class TestLerCsv(unittest.TestCase):
    def escrever(self, conteudo, nome="arquivo.csv"):
        diretorio = tempfile.TemporaryDirectory()
        self.addCleanup(diretorio.cleanup)
        caminho = Path(diretorio.name) / nome
        caminho.write_text(conteudo, encoding="utf-8")
        return caminho

    def test_le_com_ponto_e_virgula_e_tipo(self):
        caminho = self.escrever(
            "data;descricao;valor;tipo\n"
            "02/01/2026;Salário;5.000,00;crédito\n"
            "05/01/2026;Mercado;189,90;débito\n"
        )
        lancamentos, avisos = ler_csv(caminho, "extrato")
        self.assertEqual(avisos, [])
        self.assertEqual(lancamentos[0].valor, Decimal("5000.00"))
        self.assertEqual(lancamentos[1].valor, Decimal("-189.90"))

    def test_le_com_virgula_e_cabecalho_acentuado(self):
        caminho = self.escrever(
            'data,descrição,valor\n2026-01-02,"Salário, mensal","5000,00"\n'
        )
        lancamentos, avisos = ler_csv(caminho, "controle")
        self.assertEqual(avisos, [])
        self.assertEqual(lancamentos[0].descricao, "Salário, mensal")
        self.assertEqual(lancamentos[0].data, date(2026, 1, 2))

    def test_colunas_ausentes_erro_claro(self):
        caminho = self.escrever("data;descricao\n02/01/2026;Salário\n")
        with self.assertRaisesRegex(ValueError, "colunas ausentes.*valor"):
            ler_csv(caminho, "extrato")

    def test_linhas_invalidas_viram_avisos_contados(self):
        caminho = self.escrever(
            "data;descricao;valor\n"
            "02/01/2026;Salário;5.000,00\n"
            "32/01/2026;Data ruim;-10,00\n"
            "03/01/2026;Valor ruim;abc\n"
            "\n"
        )
        lancamentos, avisos = ler_csv(caminho, "extrato")
        self.assertEqual(len(lancamentos), 1)
        self.assertEqual(len(avisos), 2)
        self.assertIn("linha 3", avisos[0])
        self.assertIn("linha 4", avisos[1])


class TestConciliar(unittest.TestCase):
    def test_match_exato(self):
        resultado = conciliar(
            [lancamento(2, "Salário mensal", "5000.00")],
            [lancamento(2, "SALARIO MENSAL", "5000.00", "controle")],
        )
        self.assertEqual(len(resultado.conciliados), 1)
        self.assertEqual(resultado.so_extrato, [])
        self.assertEqual(resultado.so_controle, [])

    def test_match_dentro_da_tolerancia_de_dias(self):
        resultado = conciliar(
            [lancamento(5, "PIX Mercado Livre", "-189.90")],
            [lancamento(7, "Pix mercado livre", "-189.90", "controle")],
            tolerancia_dias=3,
        )
        self.assertEqual(len(resultado.conciliados), 1)
        self.assertEqual(resultado.conciliados[0].diferenca_dias, 2)

    def test_fora_da_tolerancia_nao_concilia(self):
        resultado = conciliar(
            [lancamento(5, "PIX Mercado Livre", "-189.90")],
            [lancamento(12, "Pix mercado livre", "-189.90", "controle")],
            tolerancia_dias=3,
        )
        self.assertEqual(resultado.conciliados, [])
        self.assertEqual(len(resultado.so_extrato), 1)
        self.assertEqual(len(resultado.so_controle), 1)

    def test_descricao_dissimilar_nao_concilia_mesmo_com_valor_igual(self):
        resultado = conciliar(
            [lancamento(5, "Padaria do bairro", "-50.00")],
            [lancamento(5, "Aluguel apartamento", "-50.00", "controle")],
        )
        self.assertEqual(resultado.conciliados, [])
        self.assertEqual(len(resultado.so_extrato), 1)
        self.assertEqual(len(resultado.so_controle), 1)

    def test_divergencia_de_valor(self):
        resultado = conciliar(
            [lancamento(10, "Conta de energia elétrica", "-245.30")],
            [lancamento(10, "Conta energia eletrica", "-254.30", "controle")],
        )
        self.assertEqual(resultado.conciliados, [])
        self.assertEqual(len(resultado.divergencias), 1)
        self.assertEqual(
            resultado.divergencias[0].diferenca_valor, Decimal("9.00")
        )
        self.assertEqual(resultado.so_extrato, [])
        self.assertEqual(resultado.so_controle, [])

    def test_so_nos_dois_lados(self):
        resultado = conciliar(
            [lancamento(12, "Tarifa manutenção de conta", "-29.90")],
            [lancamento(20, "Reembolso de transporte", "150.00", "controle")],
        )
        self.assertEqual(len(resultado.so_extrato), 1)
        self.assertEqual(len(resultado.so_controle), 1)

    def test_valores_repetidos_pareiam_pela_melhor_descricao(self):
        extrato = [
            lancamento(5, "Assinatura streaming", "-39.90"),
            lancamento(5, "Assinatura música", "-39.90"),
        ]
        controle = [lancamento(5, "Assinatura musica", "-39.90", "controle")]
        resultado = conciliar(extrato, controle)
        self.assertEqual(len(resultado.conciliados), 1)
        self.assertEqual(
            resultado.conciliados[0].extrato.descricao, "Assinatura música"
        )
        self.assertEqual(len(resultado.so_extrato), 1)

    def test_parametros_invalidos(self):
        with self.assertRaises(ValueError):
            conciliar([], [], tolerancia_dias=-1)
        with self.assertRaises(ValueError):
            conciliar([], [], similaridade_minima=1.5)


class TestRelatorioECsv(unittest.TestCase):
    def resultado_exemplo(self):
        extrato = [
            lancamento(2, "Salário mensal", "5000.00"),
            lancamento(10, "Conta de energia elétrica", "-245.30"),
            lancamento(12, "Tarifa manutenção de conta", "-29.90"),
        ]
        controle = [
            lancamento(2, "SALARIO MENSAL", "5000.00", "controle"),
            lancamento(10, "Conta energia eletrica", "-254.30", "controle"),
            lancamento(20, "Reembolso de transporte", "150.00", "controle"),
        ]
        return conciliar(extrato, controle, avisos=["extrato, linha 9: exemplo"])

    def test_formatar_moeda(self):
        self.assertEqual(formatar_moeda(Decimal("1234.56")), "R$ 1.234,56")
        self.assertEqual(formatar_moeda(Decimal("-45.90")), "-R$ 45,90")
        self.assertEqual(formatar_moeda(Decimal("0")), "R$ 0,00")

    def test_relatorio_tem_secoes_e_totais(self):
        relatorio = gerar_relatorio(self.resultado_exemplo())
        for trecho in (
            "[Resumo]",
            "[Conciliados (1)]",
            "[Divergências de valor (1)]",
            "[Só no extrato (1)]",
            "[Só no controle (1)]",
            "[Avisos (1)]",
            "saldo R$ 4.724,80",  # extrato: 5000 - 245,30 - 29,90
            "saldo R$ 4.895,70",  # controle: 5000 - 254,30 + 150
            "Diferença de saldo (extrato - controle): -R$ 170,90",
        ):
            with self.subTest(trecho=trecho):
                self.assertIn(trecho, relatorio)

    def test_csv_de_saida(self):
        with tempfile.TemporaryDirectory() as diretorio:
            caminho = Path(diretorio) / "resultado.csv"
            escrever_csv(self.resultado_exemplo(), caminho)
            with open(caminho, encoding="utf-8", newline="") as arquivo:
                linhas = list(csv.DictReader(arquivo, delimiter=";"))
        categorias = [linha["categoria"] for linha in linhas]
        self.assertEqual(
            categorias,
            ["conciliado", "divergencia_valor", "so_extrato", "so_controle"],
        )
        divergencia = linhas[1]
        self.assertEqual(divergencia["valor_extrato"], "-245,30")
        self.assertEqual(divergencia["valor_controle"], "-254,30")
        self.assertEqual(divergencia["diferenca_valor"], "9,00")


class TestCli(unittest.TestCase):
    def test_main_com_exemplos_grava_csv(self):
        base = Path(__file__).parent / "exemplos"
        with tempfile.TemporaryDirectory() as diretorio:
            saida = Path(diretorio) / "resultado.csv"
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                codigo = main(
                    [
                        str(base / "extrato.csv"),
                        str(base / "controle.csv"),
                        "--saida-csv",
                        str(saida),
                    ]
                )
            self.assertEqual(codigo, 0)
            self.assertTrue(saida.exists())
        relatorio = stdout.getvalue()
        self.assertIn("[Conciliados (3)]", relatorio)
        self.assertIn("[Divergências de valor (1)]", relatorio)
        self.assertIn("[Só no extrato (1)]", relatorio)
        self.assertIn("[Só no controle (1)]", relatorio)
        self.assertIn("[Avisos (1)]", relatorio)

    def test_main_arquivo_inexistente_retorna_erro(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            codigo = main(["nao-existe.csv", "tambem-nao.csv"])
        self.assertEqual(codigo, 1)
        self.assertIn("arquivo não encontrado", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
