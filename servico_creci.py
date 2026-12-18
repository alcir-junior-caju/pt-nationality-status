"""Serviço HTTP de consulta de CRECI no CRECISP.

    GET /creci/{numero}   dados do corretor em JSON
    GET /saude            verificação de vida, sem consultar o site

Mantém um Camoufox aberto durante toda a vida do serviço e faz uma consulta
por vez, com uma pausa mínima entre elas para não martelar o site. Cada
consulta usa um contexto novo do navegador, que é fechado no fim.

Uso local:
    uv run servico_creci.py
    curl localhost:8080/creci/055771-F

Configuração por variáveis de ambiente (veja o README):
    PORT, TOKEN_API, HEADLESS, PAUSA_ENTRE_CONSULTAS, TEMPO_MAXIMO_CONSULTA,
    TEMPO_MAXIMO_TENTATIVA, FILA_MAXIMA, TENTATIVAS
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import time
from contextlib import asynccontextmanager, suppress

import uvicorn
from camoufox.async_api import AsyncCamoufox
from playwright.async_api import Browser, Error as PlaywrightError, TimeoutError as PlaywrightTimeout
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

import creci
from creci import ErroConsulta

PORTA = int(os.environ.get("PORT") or 8080)
# Com TOKEN_API definido, /creci exige o cabeçalho "Authorization: Bearer <TOKEN_API>".
TOKEN_API = os.environ.get("TOKEN_API", "")
# Num servidor não há tela; HEADLESS=false só serve para acompanhar localmente.
HEADLESS = os.environ.get("HEADLESS", "true").strip().lower() not in {"0", "false", "nao", "não", "no"}
PAUSA_ENTRE_CONSULTAS = float(os.environ.get("PAUSA_ENTRE_CONSULTAS") or 5)  # segundos
TEMPO_MAXIMO_CONSULTA = float(os.environ.get("TEMPO_MAXIMO_CONSULTA") or 120)  # segundos, contando a fila
# Uma tentativa normal leva uns 4 s. Se o driver do Playwright morre, a chamada
# pendente não dá erro: fica parada para sempre. Este limite pega esse caso.
TEMPO_MAXIMO_TENTATIVA = float(os.environ.get("TEMPO_MAXIMO_TENTATIVA") or 45)  # segundos
FILA_MAXIMA = int(os.environ.get("FILA_MAXIMA") or 10)  # consultas em andamento ou esperando a vez
# Tentativas por consulta nos erros passageiros (veja creci.erro_temporario).
TENTATIVAS = max(1, int(os.environ.get("TENTATIVAS") or creci.TENTATIVAS_PADRAO))

log = logging.getLogger("servico_creci")


async def calado(limpeza, tempo: float = 10) -> None:
    """Espera uma limpeza (fechar página ou navegador) sem deixar escapar erro
    nem travamento: com o navegador ou o driver do Playwright mortos, ela pode
    falhar ou ficar esperando para sempre."""
    with suppress(Exception):
        await asyncio.wait_for(limpeza, tempo)


class Navegador:
    """Camoufox compartilhado pelo serviço, uma consulta por vez."""

    def __init__(self) -> None:
        self._camoufox: AsyncCamoufox | None = None
        self._browser: Browser | None = None
        self._vez = asyncio.Lock()
        self._fim_da_ultima = 0.0
        self._reabrir = False  # uma tentativa foi interrompida no meio
        self.pendentes = 0  # consultas em andamento ou na fila

    @property
    def aberto(self) -> bool:
        return self._browser is not None and self._browser.is_connected()

    async def abrir(self) -> None:
        self._camoufox = AsyncCamoufox(headless=HEADLESS, **creci.OPCOES_NAVEGADOR)
        self._browser = await self._camoufox.__aenter__()
        log.info("Navegador aberto.")

    async def fechar(self) -> None:
        camoufox, self._camoufox, self._browser = self._camoufox, None, None
        if camoufox is not None:
            await calado(camoufox.__aexit__(None, None, None))

    async def consultar(self, numero: str) -> dict:
        # As novas tentativas acontecem dentro da vez desta consulta: a fila
        # espera, e o site não recebe outra busca no meio.
        async with self._vez:
            return await creci.com_tentativas(
                lambda: self._tentar_com_limite(numero),
                TENTATIVAS,
                avisar=lambda mensagem: log.warning("CRECI %s: %s", numero, mensagem),
                # Além dos erros passageiros do site, repete qualquer falha do
                # navegador ou do driver: a tentativa seguinte abre tudo de novo.
                temporario=lambda e: e.temporario if isinstance(e, ErroConsulta) else True,
            )

    async def _tentar_com_limite(self, numero: str) -> dict:
        espera = self._fim_da_ultima + PAUSA_ENTRE_CONSULTAS - time.monotonic()
        if espera > 0:
            await asyncio.sleep(espera)
        try:
            return await asyncio.wait_for(self._tentar(numero), TEMPO_MAXIMO_TENTATIVA)
        except TimeoutError:
            log.warning("A tentativa travou por %.0fs; fechando o navegador.", TEMPO_MAXIMO_TENTATIVA)
            await self.fechar()
            raise ErroConsulta(
                f"a consulta travou por mais de {TEMPO_MAXIMO_TENTATIVA:.0f}s", temporario=True
            ) from None
        except asyncio.CancelledError:
            # Cortada de fora (limite total da consulta ou desligamento): não dá
            # para saber em que estado o navegador ficou.
            self._reabrir = True
            raise

    async def _tentar(self, numero: str) -> dict:
        if self._reabrir or not self.aberto:
            # O navegador caiu ou ficou em estado incerto: abre outro.
            self._reabrir = False
            await self.fechar()
            await self.abrir()
        pagina = None
        try:
            # Contexto novo a cada tentativa: outra identidade do Camoufox, sem
            # os cookies da tentativa que falhou.
            pagina = await self._browser.new_page()
            return await creci.consultar(pagina, numero)
        except (ErroConsulta, PlaywrightTimeout):
            raise  # problema do lado do site: o navegador continua bom
        except Exception:
            # Navegador, driver do Playwright ou a conexão com eles. A queda do
            # driver nem chega como erro do Playwright, e sim como Exception.
            log.warning("Fechando o navegador depois de uma falha; ele reabre na próxima tentativa.")
            await self.fechar()
            raise
        finally:
            self._fim_da_ultima = time.monotonic()
            if pagina is not None:
                await calado(pagina.close())


navegador = Navegador()


def erro(status: int, mensagem: str, **cabecalhos: str) -> JSONResponse:
    return JSONResponse({"erro": mensagem}, status_code=status, headers=cabecalhos or None)


def autorizado(request: Request) -> bool:
    if not TOKEN_API:
        return True
    recebido = request.headers.get("authorization", "").encode()
    return hmac.compare_digest(recebido, f"Bearer {TOKEN_API}".encode())


async def consultar_creci(request: Request) -> JSONResponse:
    if not autorizado(request):
        return erro(401, "não autorizado", **{"WWW-Authenticate": "Bearer"})
    try:
        numero = creci.numero_creci(request.path_params["numero"])
    except ValueError as e:
        return erro(400, str(e))
    if navegador.pendentes >= FILA_MAXIMA:
        return erro(503, "muitas consultas na fila; tente de novo em instantes", **{"Retry-After": "30"})

    navegador.pendentes += 1
    inicio = time.monotonic()
    resultado = "erro"
    try:
        dados = await asyncio.wait_for(navegador.consultar(numero), TEMPO_MAXIMO_CONSULTA)
        resultado = "encontrado" if dados["encontrado"] else "não encontrado"
        return JSONResponse(dados, status_code=200 if dados["encontrado"] else 404)
    except TimeoutError:
        return erro(504, f"a consulta passou de {TEMPO_MAXIMO_CONSULTA:.0f}s, contando a fila")
    except PlaywrightTimeout as e:
        return erro(504, f"o site do CRECISP não respondeu a tempo: {creci.descrever_erro(e)}")
    except ErroConsulta as e:
        return erro(502, str(e))
    except PlaywrightError as e:
        # Falha de rede ou do navegador que sobrou depois das tentativas.
        return erro(502, f"erro no navegador: {creci.descrever_erro(e)}")
    except Exception as e:
        # Por exemplo, a queda do driver do Playwright. Responde em JSON, como
        # os outros erros, e deixa o rastro completo no log.
        log.exception("CRECI %s: falha inesperada", numero)
        return erro(502, f"falha inesperada no navegador: {creci.descrever_erro(e)}")
    finally:
        navegador.pendentes -= 1
        log.info("CRECI %s: %s em %.1fs", numero, resultado, time.monotonic() - inicio)


async def saude(request: Request) -> JSONResponse:
    # Não consulta o site: serve de liveness/readiness para o Kubernetes.
    return JSONResponse({"status": "ok", "navegador_aberto": navegador.aberto, "pendentes": navegador.pendentes})


@asynccontextmanager
async def ciclo_de_vida(app: Starlette):
    # Abre o navegador antes de aceitar conexões: a primeira consulta não paga
    # a inicialização e, se ele não abrir, o container falha logo.
    await navegador.abrir()
    try:
        yield
    finally:
        await navegador.fechar()


app = Starlette(
    routes=[Route("/creci/{numero}", consultar_creci), Route("/saude", saude)],
    lifespan=ciclo_de_vida,
)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not TOKEN_API:
        log.warning("TOKEN_API vazio: /creci aceita consultas sem autenticação.")
    # Um processo só: o navegador e a fila vivem nele.
    uvicorn.run(app, host="0.0.0.0", port=PORTA, timeout_graceful_shutdown=30)
