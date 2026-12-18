# syntax=docker/dockerfile:1
#
# Imagem do serviço de consulta de CRECI (servico_creci.py). Leva só o núcleo
# (creci.py), o serviço, as dependências deles, o navegador do Camoufox e as
# fontes que ele usa para fingir Linux. O consulta_nacionalidade.py fica de fora.
#
#   docker build -t consulta-creci .
#   docker run --rm -p 8080:8080 --shm-size=1g -e TOKEN_API=troque-isto consulta-creci
#
# Para a Magalu Cloud (servidores x86_64), num Mac com Apple Silicon:
#   docker buildx build --platform linux/amd64 -t consulta-creci .

ARG PYTHON=3.13
ARG DEBIAN=trixie

# ---------------------------------------------------------------------------
# Construção: instala os pacotes num venv e baixa o navegador.
FROM python:${PYTHON}-slim-${DEBIAN} AS construcao

COPY --from=ghcr.io/astral-sh/uv:0.9.18 /uv /usr/local/bin/uv
# O Camoufox guarda o navegador em $XDG_CACHE_HOME/camoufox.
ENV XDG_CACHE_HOME=/opt/cache \
    UV_LINK_MODE=copy

COPY requirements-creci.txt /tmp/
RUN uv venv /opt/venv \
 && uv pip install --python /opt/venv/bin/python --no-cache -r /tmp/requirements-creci.txt

# O pacote do Camoufox traz as fontes de Windows, macOS e Linux (cerca de 2 GB),
# guardadas em pastas por grupo de sistemas, listadas em fonts/groups.json. No
# container a impressão digital é sempre Linux, e o Camoufox só lê os grupos
# do Linux: os outros são apagados.
RUN /opt/venv/bin/camoufox fetch \
 && /opt/venv/bin/python - <<'EOF'
import json, pathlib, shutil

pastas = list(pathlib.Path("/opt/cache/camoufox").glob("browsers/*/*/fonts"))
assert pastas, "o camoufox fetch não deixou a pasta de fontes onde se esperava"
for fontes in pastas:
    grupos = json.loads((fontes / "groups.json").read_text())
    do_linux = set(grupos["readBy"]["lin"])
    for pasta in fontes.iterdir():
        if pasta.is_dir() and pasta.name not in do_linux:
            shutil.rmtree(pasta)
            print("fontes removidas:", pasta.name)
EOF

# ---------------------------------------------------------------------------
# Imagem final.
FROM python:${PYTHON}-slim-${DEBIAN}

# Bibliotecas do sistema que o Firefox (base do Camoufox) carrega, mesmo sem tela.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgtk-3-0t64 libasound2t64 libx11-xcb1 libdbus-glib-1-2 \
 && rm -rf /var/lib/apt/lists/*

RUN useradd --system --uid 10001 --create-home app

COPY --from=construcao /opt/venv /opt/venv
# A cache do Camoufox precisa ser gravável: ele escreve nela, a cada início,
# a configuração de fontes do navegador.
COPY --from=construcao --chown=app:app /opt/cache /opt/cache

WORKDIR /app
COPY creci.py servico_creci.py ./

ENV PATH=/opt/venv/bin:$PATH \
    XDG_CACHE_HOME=/opt/cache \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080

USER app
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ['PORT']}/saude\", timeout=4)"]

CMD ["python", "servico_creci.py"]
