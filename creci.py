"""Núcleo da consulta de CRECI no CRECISP, usado pela CLI e pelo serviço HTTP.

Só depende do Camoufox (e do Playwright, que vem com ele), para a imagem
Docker do serviço levar o mínimo.

Fluxo: abre a Busca por Corretores, digita o número e clica no botão da
própria página, que gera o token do reCAPTCHA Enterprise (v3, invisível, sem
desafio de imagem) e envia o formulário. Com a sessão aberta pela busca, baixa
de dentro do navegador a página de detalhes do corretor e tira dela nome,
situação, datas de inscrição e de afastamento, foto e site.
"""

from __future__ import annotations

import asyncio
import platform
import re
from collections.abc import Awaitable, Callable

from camoufox import DefaultAddons
from camoufox.fingerprints import Screen
from playwright.async_api import Error as PlaywrightError, Page

ORIGEM = "https://www.crecisp.gov.br"
URL_BUSCA = f"{ORIGEM}/cidadao/buscaporcorretores"
URL_LISTA = f"{ORIGEM}/cidadao/listadecorretores"

# Impressão digital do mesmo sistema da máquina: por padrão o Camoufox sorteia
# Windows, macOS ou Linux, e aí as fontes e a escala de tela fingidas não batem
# com as reais. No container é sempre Linux, e a imagem só leva as fontes dele.
SISTEMA = {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), "linux")

# Opções do AsyncCamoufox comuns à CLI e ao serviço. O uBlock Origin, que o
# Camoufox baixa no primeiro uso, fica de fora: não ajuda na consulta e, no
# container, seria um download a cada inicialização.
OPCOES_NAVEGADOR = {
    "os": SISTEMA,
    "screen": Screen(max_width=1920, max_height=1080),
    "humanize": 0.2,
    "exclude_addons": [DefaultAddons.UBO],
}

TEMPO_MAXIMO_PAGINA = 60_000  # ms, para carregar a busca e para a resposta dela

TENTATIVAS_PADRAO = 3  # a primeira e mais duas
# Espera antes da 2ª tentativa, da 3ª e assim por diante (a última se repete).
ESPERAS_ENTRE_TENTATIVAS = (5, 15)  # segundos

# Roda dentro da página: o fetch leva os cookies da sessão aberta pela busca,
# sem a qual o site manda os detalhes de volta para a tela de busca. O
# DOMParser lê o HTML sem navegar.
LER_DETALHES = """
async ({ creci }) => {
  const texto = (el) => (el?.textContent || "").replace(/\\s+/g, " ").trim();
  const resposta = await fetch(`/cidadao/corretordetalhes?registerNumber=${encodeURIComponent(creci)}`, {
    method: "POST",
    credentials: "same-origin",
  });
  const doc = new DOMParser().parseFromString(await resposta.text(), "text/html");
  const dados = doc.querySelector(".corretordetalhes .content-section-wrapper .col-sm-9");
  if (!dados) return { erro: `a página de detalhes veio sem os dados (HTTP ${resposta.status}, ${resposta.url})` };

  // Cada campo é um <label for> seguido do valor, num span ou solto no texto
  // (a data de afastamento vem assim). Os botões que revelam contatos
  // protegidos por captcha ficam de fora. A escolha dos campos é feita no Python.
  const campos = {};
  for (const label of dados.querySelectorAll("label[for]")) {
    const bloco = label.closest("div").cloneNode(true);
    bloco.querySelectorAll("button, script").forEach((el) => el.remove());
    campos[texto(label)] = texto(bloco).slice(texto(label).length).replace(/^\\s*:\\s*/, "");
  }
  const foto = doc.querySelector(".corretordetalhes .content-section-wrapper img")?.getAttribute("src");
  return {
    nome: texto(dados.querySelector("h3")),
    campos,
    // Sem foto cadastrada, o site mostra uma silhueta cinza.
    foto: foto && !foto.includes("cinza-corretor") ? new URL(foto, location.href).href : null,
  };
}
"""


class ErroConsulta(Exception):
    """Falha da consulta. temporario diz se vale tentar de novo."""

    def __init__(self, mensagem: str, temporario: bool = False) -> None:
        super().__init__(mensagem)
        self.temporario = temporario


def erro_temporario(erro: BaseException) -> bool:
    """Diz se uma nova tentativa pode dar certo.

    Passageiros: nota baixa no reCAPTCHA, sessão perdida, timeout, falha de
    rede ou queda do navegador (os três últimos chegam como erro do
    Playwright). CRECI não encontrado nem é erro, e página sem os campos
    esperados (o site mudou) não muda com outra tentativa.
    """
    if isinstance(erro, ErroConsulta):
        return erro.temporario
    return isinstance(erro, PlaywrightError)


def descrever_erro(erro: BaseException) -> str:
    # A mensagem do Playwright traz o log da chamada depois da primeira linha.
    if isinstance(erro, PlaywrightError):
        return erro.message.splitlines()[0]
    return str(erro)


async def com_tentativas(
    tentar: Callable[[], Awaitable[dict]],
    tentativas: int,
    avisar: Callable[[str], None],
    temporario: Callable[[BaseException], bool] = erro_temporario,
) -> dict:
    """Chama tentar() até dar certo, repetindo só os erros temporários.

    Entre uma tentativa e outra espera o tempo de ESPERAS_ENTRE_TENTATIVAS e
    chama avisar() com o motivo. Esgotadas as tentativas, ou num erro que não
    é temporário, o último erro sobe como veio.
    """
    for tentativa in range(1, tentativas + 1):
        try:
            return await tentar()
        except Exception as erro:
            if tentativa >= tentativas or not temporario(erro):
                raise
            espera = ESPERAS_ENTRE_TENTATIVAS[min(tentativa, len(ESPERAS_ENTRE_TENTATIVAS)) - 1]
            avisar(f"tentativa {tentativa} de {tentativas} falhou ({descrever_erro(erro)}); nova tentativa em {espera}s")
            await asyncio.sleep(espera)
    raise AssertionError("tentativas precisa ser pelo menos 1")


def numero_creci(valor: str) -> str:
    """Aceita 55771, 055771 ou 055771-F e devolve no formato da tela, 055771-F.

    Levanta ValueError com a explicação quando o valor não serve.
    """
    achado = re.fullmatch(r"(\d{1,6})(?:-?([A-Za-z]))?", valor.strip())
    if achado is None:
        raise ValueError(f"CRECI inválido: {valor!r}; use até 6 dígitos, com ou sem -F, ex.: 055771-F")
    numero, tipo = achado.groups()
    if tipo and tipo.upper() != "F":
        raise ValueError(f"{valor}: a Busca por Corretores só tem corretor pessoa física (CRECI terminado em -F)")
    return f"{int(numero):06d}-F"


async def buscar(page: Page, creci: str) -> bool:
    """Faz a busca pelo formulário da página. Devolve se o CRECI apareceu na lista."""
    await page.goto(URL_BUSCA, wait_until="domcontentloaded", timeout=TEMPO_MAXIMO_PAGINA)
    # O selo do reCAPTCHA aparece quando o script dele termina de carregar.
    # Antes disso o botão envia o formulário sem token e o site só recarrega a busca.
    await page.wait_for_selector(".grecaptcha-badge", state="attached", timeout=TEMPO_MAXIMO_PAGINA)
    await page.locator("#RegisterNumber").press_sequentially(creci.split("-")[0], delay=80)
    async with page.expect_navigation(timeout=TEMPO_MAXIMO_PAGINA):
        await page.click("button.g-recaptcha")

    if not page.url.startswith(URL_LISTA):
        # Token recusado (nota baixa no reCAPTCHA) ou busca vazia: o site volta à busca.
        alertas = [t.strip() for t in await page.locator(".alert").all_inner_texts() if t.strip()]
        detalhe = f": {' '.join(alertas)}" if alertas else ""
        raise ErroConsulta(f"o site recusou a busca e voltou ao formulário{detalhe}", temporario=True)
    return await page.locator(f'input[name="registerNumber"][value="{creci}"]').count() > 0


async def consultar(page: Page, creci: str) -> dict:
    """Consulta um CRECI já normalizado por numero_creci e devolve o retorno.

    CRECI fora do cadastro devolve {"creci": ..., "encontrado": False}.
    """
    if not await buscar(page, creci):
        return {"creci": creci, "encontrado": False}

    detalhes = await page.evaluate(LER_DETALHES, {"creci": creci})
    if "erro" in detalhes:
        # Em geral é a sessão da busca que se perdeu; uma busca nova resolve.
        raise ErroConsulta(detalhes["erro"], temporario=True)
    return montar_retorno(creci, detalhes)


def montar_retorno(creci: str, detalhes: dict) -> dict:
    """Escolhe os campos do retorno. Campo ausente na página vira None.

    Os campos são achados pelo rótulo da tela, sem diferenciar maiúsculas. A
    data de afastamento só existe para inativo, e o site só para quem cadastrou.
    """
    campos = {rotulo.casefold(): valor.strip() for rotulo, valor in detalhes["campos"].items()}

    def campo(rotulo: str) -> str | None:
        valor = campos.get(rotulo.casefold())
        # Campo mascarado com asteriscos: o site só mostra o valor depois de um
        # reCAPTCHA de imagem, que o script não resolve.
        return valor if valor and not re.fullmatch(r"\*+", valor) else None

    retorno = {
        "creci": creci,
        "encontrado": True,
        "nome": detalhes["nome"] or None,
        "situacao": campo("Situação"),
        "data_inscricao": campo("Data de Inscrição"),
        "data_afastamento": campo("Data de afastamento"),
        "foto": detalhes["foto"],
        "site": campo("Site"),
    }
    if not (retorno["nome"] and retorno["situacao"]):
        raise ErroConsulta("a página de detalhes veio sem nome ou situação; o site mudou")
    return retorno
