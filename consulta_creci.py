"""Consulta corretores de imóveis no cadastro do CRECISP pelo número do CRECI.

Abre a Busca por Corretores no Camoufox, preenche o CRECI e envia o
formulário pelo próprio botão da página, que gera o token do reCAPTCHA
Enterprise (v3, invisível, sem desafio de imagem). Com a sessão aberta pela
busca, baixa de dentro do navegador a página de detalhes do corretor e tira
dela nome, situação, datas de inscrição e de afastamento, foto e site.

Uso:
    uv run consulta_creci.py 055771-F
    uv run consulta_creci.py 229701-F 181622 055771   # vários de uma vez
    uv run consulta_creci.py                           # CRECI do .env
    uv run consulta_creci.py --headless
    uv run consulta_creci.py --tentativas 1 055771    # sem novas tentativas

A configuração fica no arquivo .env (veja .env.example).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from camoufox.async_api import AsyncCamoufox
from dotenv import load_dotenv
from playwright.async_api import Error as PlaywrightError
from rich.console import Console
from rich.table import Table
from rich.text import Text

import creci
from creci import ErroConsulta

# Perfil próprio: o do consulta_nacionalidade.py fica travado enquanto ele roda.
PERFIL_NAVEGADOR = Path("tmp/camoufox-creci")
PASTA_SAIDA = Path("saida/creci")
PAUSA_ENTRE_CONSULTAS = 5  # segundos entre um CRECI e outro

# Campos do retorno, na ordem da tabela, com o rótulo que aparece no terminal.
CAMPOS = {
    "nome": "Nome",
    "situacao": "Situação",
    "data_inscricao": "Data de inscrição",
    "data_afastamento": "Data de afastamento",
    "foto": "Foto",
    "site": "Site",
}


def numero_creci(valor: str) -> str:
    # O argparse troca a mensagem de um ValueError por uma genérica; a de
    # ArgumentTypeError ele mostra como está.
    try:
        return creci.numero_creci(valor)
    except ValueError as erro:
        raise argparse.ArgumentTypeError(str(erro)) from None


def tentativas_validas(valor: str) -> int:
    try:
        numero = int(valor)
    except ValueError:
        numero = 0
    if numero < 1:
        raise argparse.ArgumentTypeError(f"tentativas precisa ser um número inteiro de 1 para cima, não {valor!r}")
    return numero


def navegador_fechado(erro: BaseException) -> bool:
    # Ctrl+C ou janela fechada: o usuário quis parar, não adianta tentar de novo.
    return isinstance(erro, PlaywrightError) and "has been closed" in erro.message


def vale_tentar_de_novo(erro: BaseException) -> bool:
    return creci.erro_temporario(erro) and not navegador_fechado(erro)


async def executar(crecis: list[str], headless: bool, tentativas: int) -> dict[str, dict | ErroConsulta]:
    resultados: dict[str, dict | ErroConsulta] = {}
    async with AsyncCamoufox(
        headless=headless,
        persistent_context=True,
        user_data_dir=str(PERFIL_NAVEGADOR),
        **creci.OPCOES_NAVEGADOR,
    ) as context:
        pagina = context.pages[0] if context.pages else await context.new_page()

        async def tentar(numero: str) -> dict:
            nonlocal pagina
            if pagina.is_closed():  # a aba travou numa tentativa anterior
                pagina = await context.new_page()
            return await creci.consultar(pagina, numero)

        for i, numero in enumerate(crecis):
            if i:
                await asyncio.sleep(PAUSA_ENTRE_CONSULTAS)
            print(f"Consultando o CRECI {numero}...", file=sys.stderr)
            try:
                resultados[numero] = await creci.com_tentativas(
                    lambda: tentar(numero),
                    tentativas,
                    avisar=lambda mensagem: print(f"CRECI {numero}: {mensagem}", file=sys.stderr),
                    temporario=vale_tentar_de_novo,
                )
            except ErroConsulta as erro:
                resultados[numero] = erro
            except PlaywrightError as erro:
                if navegador_fechado(erro):
                    raise
                # Timeout ou falha de rede que sobrou depois das tentativas:
                # registra e segue para o próximo CRECI.
                resultados[numero] = ErroConsulta(f"erro no navegador: {creci.descrever_erro(erro)}")
    return resultados


def linhas_do_resumo(dados: dict) -> dict[str, str]:
    if not dados.get("encontrado"):
        return {"Resultado": "CRECI não encontrado no cadastro do CRECISP."}
    return {rotulo: dados.get(chave) or "—" for chave, rotulo in CAMPOS.items()}


def ultima_consulta(numero: str) -> tuple[dict, datetime] | None:
    """Resposta e data da consulta mais recente desse CRECI salva em PASTA_SAIDA."""
    arquivos = sorted(PASTA_SAIDA.glob(f"{numero}_*.json"))
    if not arquivos:
        return None
    quando = datetime.strptime(arquivos[-1].stem.split("_", 1)[1], "%Y%m%d-%H%M%S")
    return json.loads(arquivos[-1].read_text(encoding="utf-8")), quando


def imprimir_comparativo(
    console: Console, numero: str, atual: dict, quando: datetime, anterior: tuple[dict, datetime] | None
) -> None:
    tabela = Table(title=f"CRECI {numero}", title_justify="left", title_style="bold")
    tabela.add_column("")
    # fold quebra a URL da foto em vez de cortá-la com reticências.
    tabela.add_column(f"Atual ({quando:%d/%m/%Y %H:%M})", overflow="fold")
    if anterior is None:
        for rotulo, valor in linhas_do_resumo(atual).items():
            tabela.add_row(Text(rotulo, style="bold"), Text(valor))
        console.print(tabela)
        console.print("Primeira consulta deste CRECI. As próximas serão comparadas com esta.")
        return

    dados_anteriores, quando_anterior = anterior
    tabela.add_column(f"Anterior ({quando_anterior:%d/%m/%Y %H:%M})", overflow="fold")
    valores_anteriores = linhas_do_resumo(dados_anteriores)
    linhas_alteradas = []
    for rotulo, valor in linhas_do_resumo(atual).items():
        antes = valores_anteriores.pop(rotulo, "—")
        if antes == valor:
            tabela.add_row(Text(rotulo, style="bold"), Text(valor), Text("igual", style="dim"))
        else:
            linhas_alteradas.append(rotulo)
            tabela.add_row(Text(rotulo), Text(valor), Text(antes), style="bold yellow")
    for rotulo, antes in valores_anteriores.items():  # linhas que sumiram
        linhas_alteradas.append(rotulo)
        tabela.add_row(Text(rotulo), Text("—"), Text(antes), style="bold yellow")

    console.print(tabela)
    if dados_anteriores == atual:
        console.print(Text(f"✔ Sem mudanças desde a consulta de {quando_anterior:%d/%m/%Y %H:%M}.", style="bold green"))
    else:
        onde = ", ".join(linhas_alteradas) or "formato do arquivo salvo"
        console.print(Text(f"⚠ Mudou desde a consulta de {quando_anterior:%d/%m/%Y %H:%M}: {onde}.", style="bold yellow"))


def env_ativo(nome: str) -> bool:
    return os.environ.get(nome, "").strip().lower() in {"1", "true", "sim", "yes"}


def main() -> int:
    # Carrega o .env da pasta do script; variáveis já definidas no ambiente têm prioridade.
    load_dotenv()

    parser = argparse.ArgumentParser(description="Consulta corretores de imóveis no cadastro do CRECISP pelo CRECI.")
    parser.add_argument(
        "creci",
        nargs="*",
        type=numero_creci,
        help="um ou mais CRECIs, ex.: 055771-F (padrão: CRECI do .env, separados por vírgula)",
    )
    parser.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=env_ativo("HEADLESS"),
        help="roda sem abrir a janela do navegador (padrão: HEADLESS do .env)",
    )
    parser.add_argument(
        "--tentativas",
        type=tentativas_validas,
        # Padrão em texto de propósito: o argparse passa pelo type, que valida o do .env.
        default=os.environ.get("TENTATIVAS") or str(creci.TENTATIVAS_PADRAO),
        help=f"tentativas por CRECI nos erros passageiros (padrão: TENTATIVAS do .env ou {creci.TENTATIVAS_PADRAO})",
    )
    args = parser.parse_args()
    crecis = args.creci
    if not crecis:
        try:
            crecis = [numero_creci(c) for c in re.split(r"[,\s]+", os.environ.get("CRECI", "")) if c]
        except argparse.ArgumentTypeError as erro:
            parser.error(f"CRECI do .env: {erro}")
    if not crecis:
        parser.error("informe o CRECI na linha de comando ou em CRECI no .env")
    crecis = list(dict.fromkeys(crecis))  # sem repetir

    try:
        resultados = asyncio.run(executar(crecis, args.headless, args.tentativas))
    except KeyboardInterrupt:
        print("Consulta interrompida.", file=sys.stderr)
        return 130
    except PlaywrightError as erro:
        if "has been closed" in erro.message:
            print("Consulta interrompida: o navegador foi fechado.", file=sys.stderr)
            return 130
        # Timeout ao carregar a página, falha de rede etc.
        print(f"Erro no navegador: {creci.descrever_erro(erro)}", file=sys.stderr)
        return 1

    console = Console()
    agora = datetime.now()
    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)
    houve_erro = nao_encontrado = False
    for numero, dados in resultados.items():
        console.print()
        if isinstance(dados, ErroConsulta):
            houve_erro = True
            console.print(Text(f"CRECI {numero}: erro: {dados}", style="bold red"))
            continue
        nao_encontrado |= not dados["encontrado"]
        # A base do comparativo é a última consulta salva, lida antes de gravar a nova.
        anterior = ultima_consulta(numero)
        arquivo = PASTA_SAIDA / f"{numero}_{agora:%Y%m%d-%H%M%S}.json"
        arquivo.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
        imprimir_comparativo(console, numero, dados, agora, anterior)
        console.print(Text(f"Resposta completa em {arquivo}", style="dim"))

    if houve_erro:
        return 1
    return 3 if nao_encontrado else 0


if __name__ == "__main__":
    sys.exit(main())
