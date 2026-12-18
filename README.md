# consulta-processo

Consulta o estado de um processo de nacionalidade portuguesa no portal
[Meu Registo](https://meu.registo.justica.gov.pt/Pedidos/Consultar-estado-do-processo-de-nacionalidade), do IRN.

O script abre a página no [Camoufox](https://github.com/daijro/camoufox), resolve o hCaptcha com o
[hcaptcha-challenger](https://github.com/QIN2DIM/hcaptcha-challenger), que usa o Gemini, e faz a consulta
de dentro do navegador.

O projeto também consulta corretores de imóveis no CRECISP pelo número do CRECI; veja
[Consulta de CRECI](#consulta-de-creci-crecisp).

## Requisitos

- [uv](https://docs.astral.sh/uv/), que instala o Python e as dependências.
- Uma chave da API do Gemini, criada no [Google AI Studio](https://aistudio.google.com/app/apikey).

## Instalação

1. Instale o uv, se ainda não tiver:

   ```bash
   brew install uv
   # ou: curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. Crie o arquivo de configuração:

   ```bash
   cp .env.example .env
   ```

   Abra o `.env` e preencha `GEMINI_API_KEY` e `SENHA_ACESSO` (veja [Configuração](#configuração)).

3. Opcional: instale as dependências e baixe o navegador do Camoufox antes da primeira consulta.
   Sem este passo, a primeira execução faz as duas coisas sozinha e demora mais.

   ```bash
   uv sync
   uv run camoufox fetch
   ```

O projeto usa Python 3.13, definido em `.python-version`. Se ele não estiver instalado, o uv baixa
automaticamente. O Python 3.15 ainda não serve, porque faltam pacotes prontos para ele.

## Uso

Rode de dentro da pasta do projeto:

```bash
uv run consulta_nacionalidade.py                  # usa a SENHA_ACESSO do .env
uv run consulta_nacionalidade.py 1234-5678-9012   # consulta outra senha
```

- A senha de acesso pode ir com ou sem traços (`123456789012`).
- `--headless` roda sem abrir a janela do navegador; `--no-headless` abre a janela mesmo com `HEADLESS=true`
  no `.env`.

O terminal mostra uma tabela com os dados do pedido (requerente, processo, local, mandatários e
notificações) e o andamento, com a situação de cada etapa: ativa, pendente ou concluída.

Cada consulta fica salva em `saida/<senha>_<data-hora>.json`, e a seguinte é comparada com a última salva da
mesma senha. A coluna "Anterior" mostra "igual" ou o valor antigo, com a linha destacada, e a linha final
diz se houve mudança. A comparação cobre a resposta inteira do site, inclusive campos que não aparecem na
tabela.

Códigos de saída: `0` consulta feita, `1` erro na consulta ou no navegador, `2` configuração ou argumento
inválido (por exemplo, senha de acesso ausente ou modelo do Gemini recusado), `130` consulta interrompida.

## Configuração

A configuração fica no `.env`, que está fora do Git. Variáveis já definidas no ambiente têm prioridade sobre
ele.

| Variável | Obrigatória | Para que serve |
|---|---|---|
| `GEMINI_API_KEY` | Sim | Chave da API do Gemini. Para ficar no plano gratuito, crie num projeto sem cobrança ativada. |
| `SENHA_ACESSO` | Quando a senha não vai no comando | Código do processo, que o site chama de "senha de acesso". A senha passada no comando tem prioridade. |
| `HEADLESS` | Não | `true` roda sem abrir a janela do navegador. O padrão é `false`. |
| `CRECI` | Não | CRECIs que o `consulta_creci.py` consulta quando nenhum vai no comando, separados por vírgula. |
| `TENTATIVAS` | Não | Tentativas por CRECI nos erros passageiros, no `consulta_creci.py`. O padrão é `3`. |
| `GEMINI_MODELOS` | Não | Modelos do Gemini em ordem de preferência, separados por vírgula. O padrão é `gemini-3.8-flash,gemini-3.1-flash-lite`: o primeiro resolve os desafios e o seguinte entra quando o anterior falha (por exemplo, erro 503 de alta demanda) ou não responde em 60 s. Os `gemini-2.5-*`, padrão do hcaptcha-challenger, não aceitam mais chaves novas, e um modelo Pro, como o `gemini-3.1-pro-preview`, exige cobrança ativada no projeto. |

O hcaptcha-challenger aceita outras opções no `.env`, como tempos de espera e o modelo de cada tarefa
(`CHALLENGE_CLASSIFIER_MODEL`, `IMAGE_CLASSIFIER_MODEL`, `SPATIAL_POINT_REASONER_MODEL` e
`SPATIAL_PATH_REASONER_MODEL`; sem elas, todas começam no primeiro de `GEMINI_MODELOS`). A lista completa está no
[`.env.example` do hcaptcha-challenger](https://github.com/QIN2DIM/hcaptcha-challenger/blob/main/examples/.env.example).

## Como funciona

Antes de abrir o navegador, o script faz uma chamada curta a cada modelo configurado para conferir a chave e
os modelos do Gemini. Assim um modelo indisponível aparece logo, e não no meio do desafio.

1. Abre a página de consulta no Camoufox, com um perfil salvo em `tmp/camoufox` para manter os cookies
   entre execuções.
2. Lê do site a URL da ação e as versões que o OutSystems exige no corpo da requisição. Elas mudam a cada
   atualização do site, por isso não ficam fixas no código.
3. Clica no checkbox do hCaptcha. Se o hCaptcha aprovar direto, o token aparece na página sem nenhuma
   chamada ao Gemini. Se abrir um desafio de imagem, o hcaptcha-challenger resolve com o Gemini, que é quem
   interpreta as imagens. Se o modelo falhar ou não responder, a chamada passa para o próximo de
   `GEMINI_MODELOS`. Com a janela aberta, você também pode resolver o desafio na mão: o script percebe o
   token e segue.
4. Faz o POST para `ActionGetPedidoData_New` com `fetch`, de dentro da página. A requisição leva os cookies
   do navegador e o cabeçalho `X-CSRFToken` tirado do cookie `nr2Users`, como faz o próprio site:

   ```json
   {
     "versionInfo": { "moduleVersion": "...", "apiVersion": "..." },
     "viewName": "Consulta.ConsultarEstadoDoProcessoDeNacionalidade",
     "inputParameters": { "UserGuid": "1234-5678-9012", "Token": "<token do hCaptcha>" }
   }
   ```

   O servidor confere o token do hCaptcha. Sem um token válido, a consulta é recusada.

## Consulta de CRECI (CRECISP)

O `consulta_creci.py` consulta corretores de imóveis na
[Busca por Corretores](https://www.crecisp.gov.br/cidadao/buscaporcorretores) do CRECISP pelo número do CRECI.
Não usa o Gemini: o site tem um reCAPTCHA Enterprise invisível, sem desafio de imagem, que o Camoufox passa
sozinho.

```bash
uv run consulta_creci.py 055771-F                   # um CRECI
uv run consulta_creci.py 229701-F 181622 055771     # vários na mesma execução
uv run consulta_creci.py                            # usa o CRECI do .env
```

- O CRECI vai com ou sem o `-F` e sem os zeros à esquerda (`55771` vira `055771-F`). A busca só tem corretores
  pessoa física, então um CRECI `-J` é recusado.
- `--headless` e `--no-headless` funcionam como no outro script e também seguem o `HEADLESS` do `.env`.
- `--tentativas N` define quantas vezes cada CRECI é tentado nos erros passageiros (padrão: `TENTATIVAS` do
  `.env`, ou 3). Veja [Novas tentativas](#novas-tentativas).

O retorno tem nome, situação (ativo ou inativo), data de inscrição, data de afastamento, foto e site. Cada
consulta fica em `saida/creci/<creci>_<data-hora>.json`, sempre com as mesmas chaves:

```json
{
  "creci": "181622-F",
  "encontrado": true,
  "nome": "JOÃO BATISTA PALHARINI",
  "situacao": "Inativo",
  "data_inscricao": "16/10/2017",
  "data_afastamento": "17/10/2023",
  "foto": null,
  "site": null
}
```

- Um campo que o corretor não tem vem como `null`: a data de afastamento só existe para inativo, a foto e o
  site só para quem cadastrou. As datas ficam no formato do site, `dd/mm/aaaa`.
- `foto` é a URL da imagem no servidor do CRECISP.
- Um CRECI não encontrado gera só `{"creci": "...", "encontrado": false}`.
- E-mails, telefones e endereços ficam de fora. O CRECISP só os mostra depois de um reCAPTCHA de imagem.

O terminal mostra os mesmos campos numa tabela, comparada com a consulta anterior do mesmo CRECI, como no
outro script. Com vários CRECIs, o script espera 5 s entre um e outro.

Códigos de saída: `0` todos encontrados, `1` erro em algum CRECI ou no navegador, `2` argumento inválido,
`3` algum CRECI não encontrado, `130` consulta interrompida. Um erro num CRECI, que sobra depois das novas
tentativas, não impede os seguintes.

### Novas tentativas

A CLI e o serviço tentam de novo, sozinhos, quando a falha é passageira:
- o site recusou a busca e voltou ao formulário (nota baixa no reCAPTCHA);
- a página de detalhes veio sem os dados (sessão da busca perdida);
- o site demorou a responder ou houve falha de rede;
- o navegador caiu.

São 3 tentativas no total, com 5 s de espera antes da segunda e 15 s antes da terceira. Cada nova tentativa
faz a busca do zero; no serviço, ela usa também um contexto novo do navegador, com outra identidade. Cada
falha aparece como aviso (no terminal ou no log do serviço), com o motivo.

Não são repetidos: CRECI inválido, CRECI não encontrado (que não é erro) e página sem nome ou situação, sinal
de que o site mudou. Também não há nova tentativa quando você fecha a janela ou aperta Ctrl+C na CLI.

No serviço, uma tentativa que passa de `TEMPO_MAXIMO_TENTATIVA` (45 s) é cortada, e o navegador é aberto de
novo. Isso cobre a queda do driver do Playwright, que deixa a chamada parada sem dar erro. Todas as tentativas
cabem dentro do `TEMPO_MAXIMO_CONSULTA`; passou dele, a resposta é `504`.

Como funciona: o script abre a página de busca, espera o script do reCAPTCHA carregar, digita o número e
clica no botão da própria página, que gera o token e envia o formulário. O site redireciona para a lista de
resultados. Com a sessão aberta pela busca, o script baixa com `fetch`, de dentro da página, os detalhes do
corretor (`/cidadao/corretordetalhes`). Sem essa sessão, o site manda os detalhes de volta para a busca.

## Serviço HTTP e Docker (CRECI)

O `servico_creci.py` oferece a mesma consulta como serviço HTTP: recebe o CRECI e devolve o JSON acima. Ele
mantém um navegador aberto e faz uma consulta por vez, com pelo menos 5 s entre elas; quem chega enquanto
outra consulta roda espera na fila. Cada consulta leva uns 4 s.

| Rota | Resposta |
|---|---|
| `GET /creci/{numero}` | `200` com os dados; `404` com `{"creci": ..., "encontrado": false}` |
| `GET /saude` | `200` com `{"status": "ok", ...}`, sem consultar o site (para health check) |

Erros vêm como `{"erro": "mensagem"}`, com estes códigos:
- `400`: CRECI inválido.
- `401`: token ausente ou errado.
- `502`: o site recusou a busca ou mudou.
- `503`: fila cheia.
- `504`: passou do tempo máximo.

```bash
uv run servico_creci.py                                    # local, porta 8080
curl -H "Authorization: Bearer $TOKEN_API" localhost:8080/creci/055771-F
```

Configuração por variáveis de ambiente (o serviço não lê o `.env`; localmente, use
`uv run --env-file .env servico_creci.py`):

| Variável | Padrão | Para que serve |
|---|---|---|
| `TOKEN_API` | vazio | Com valor, `/creci` exige `Authorization: Bearer <TOKEN_API>`. Vazio, aceita qualquer um: defina sempre que o serviço estiver exposto. |
| `PORT` | `8080` | Porta HTTP. |
| `PAUSA_ENTRE_CONSULTAS` | `5` | Segundos mínimos entre uma consulta e a seguinte. |
| `TEMPO_MAXIMO_CONSULTA` | `120` | Segundos até responder `504`, contando a espera na fila e as novas tentativas. |
| `TENTATIVAS` | `3` | Tentativas por consulta nos erros passageiros; `1` desliga as novas tentativas. |
| `TEMPO_MAXIMO_TENTATIVA` | `45` | Segundos até cortar uma tentativa travada e reabrir o navegador. |
| `FILA_MAXIMA` | `10` | Consultas em andamento ou na fila; acima disso, `503`. |
| `HEADLESS` | `true` | `false` abre a janela do navegador (só para acompanhar localmente). |

### Imagem Docker

A imagem leva só o serviço de CRECI: `creci.py`, `servico_creci.py`, as dependências deles
(`requirements-creci.txt`) e o navegador do Camoufox. Ela tem cerca de 710 MB compactada no registry e
2,5 GB descompactada. O navegador vem com as fontes de Windows, macOS e Linux, que somam uns 2 GB, e a imagem
só guarda as do Linux (880 MB). Cortar mais fontes faria o navegador declarar fontes que não tem, o que pode
baixar a nota no reCAPTCHA.

```bash
docker build -t consulta-creci .                                        # arquitetura da máquina
docker buildx build --platform linux/amd64 -t consulta-creci .          # para servidores x86_64, a partir de um Mac M
docker run --rm -p 8080:8080 --shm-size=1g -e TOKEN_API=troque-isto consulta-creci
```

- `--shm-size=1g`: o Firefox usa memória compartilhada, e os 64 MB padrão do Docker podem derrubar o navegador.
- Com o navegador aberto, o container usa cerca de 480 MB de RAM. Reserve 768 MB a 1,5 GB.
- A imagem roda como usuário sem privilégios (uid 10001) e tem `HEALTHCHECK` em `/saude`.
- Depois de mudar dependências no `pyproject.toml`, regenere o `requirements-creci.txt` com os comandos do
  topo do `requirements-creci.in`.

### Magalu Cloud

Pela documentação da Magalu Cloud, os containers rodam no Kubernetes gerenciado ou em máquinas virtuais.
Ainda não há serviço de container sem servidor, e o registry fica em
`container-registry.br-se1.magalu.cloud` (ou `br-ne1`). Os comandos abaixo seguem essa documentação, mas não
foram testados numa conta real.

1. Crie o registry e pegue as credenciais com a [CLI `mgc`](https://docs.magalu.cloud/docs/devops-tools/cli-mgc/commands-reference/container-registry/help):

   ```bash
   mgc container-registry registries create --name <registro>
   mgc container-registry credentials get          # devolve usuário e senha
   docker login container-registry.br-se1.magalu.cloud -u <usuário>
   ```

2. Gere a imagem para x86_64 e envie:

   ```bash
   docker buildx build --platform linux/amd64 \
     -t container-registry.br-se1.magalu.cloud/<registro>/consulta-creci:1.0.0 --push .
   ```

3. Rode de um destes jeitos:
   - **Kubernetes:** o `deploy/kubernetes.yaml` traz o Deployment e o Service, com health check, memória e
     `/dev/shm` já configurados. Os comandos para criar os segredos estão no topo do arquivo.
   - **Máquina virtual com Docker:**

     ```bash
     docker run -d --name consulta-creci --restart unless-stopped -p 8080:8080 --shm-size=1g \
       -e TOKEN_API=<token> container-registry.br-se1.magalu.cloud/<registro>/consulta-creci:1.0.0
     ```

Cada réplica tem o próprio navegador e a própria fila. Mais réplicas atendem mais consultas, mas multiplicam
o ritmo de acessos ao CRECISP. Vindo de um IP de datacenter, o reCAPTCHA pode dar nota mais baixa que numa
conexão residencial. Se aparecerem muitos `502` com "o site recusou a busca", aumente
`PAUSA_ENTRE_CONSULTAS`.

## Arquivos

| Caminho | Conteúdo |
|---|---|
| `consulta_nacionalidade.py` | Consulta do processo de nacionalidade (IRN) |
| `consulta_creci.py` | Consulta de CRECI (CRECISP) |
| `creci.py` | Núcleo da consulta de CRECI, usado pela CLI e pelo serviço |
| `servico_creci.py` | Serviço HTTP de consulta de CRECI |
| `Dockerfile`, `.dockerignore`, `requirements-creci.in`, `requirements-creci.txt` | Imagem Docker do serviço de CRECI |
| `deploy/kubernetes.yaml` | Deployment e Service para o Kubernetes da Magalu Cloud |
| `.env` | Configuração: chave do Gemini, senha de acesso e opções (fora do Git) |
| `saida/` | Histórico das consultas em JSON; a mais recente de cada senha (ou de cada CRECI, em `saida/creci/`) é a base do comparativo (fora do Git) |
| `tmp/` | Perfil do navegador e registros do hcaptcha-challenger (fora do Git) |

## Problemas comuns

| Mensagem | O que fazer |
|---|---|
| `Defina GEMINI_API_KEY no arquivo .env` | Preencha `GEMINI_API_KEY` no `.env`. Se o arquivo não existir, crie a partir do `.env.example`. |
| `informe a senha de acesso ...` | Preencha `SENHA_ACESSO` no `.env` ou passe a senha no comando. |
| `o Gemini recusou o modelo ...` | O modelo não está disponível para a sua chave. Ajuste `GEMINI_MODELOS` no `.env` ou ative a cobrança no projeto. |
| `Aviso: cota do Gemini no limite ...` | A cota gratuita do modelo acabou. Os limites diários renovam à meia-noite do horário do Pacífico. Enquanto isso, o script usa o próximo modelo de `GEMINI_MODELOS`. |
| `Gemini: ... falhou (HTTP 503); trocando para ...` | É só um aviso: o modelo estava sobrecarregado e o script passou para o próximo da lista. |
| `Ainda resolvendo o hCaptcha ...` | O agente continua trabalhando. Com a janela aberta, você pode resolver o desafio na mão. |
| `Pedidos.NotAllowed` | O site recusou o token do hCaptcha, inválido ou expirado. Rode de novo. |
| `o hCaptcha não foi resolvido` | Rode de novo. Se continuar, rode sem `--headless` para acompanhar o desafio e confira a cota da API do Gemini. |
| `Erro no navegador: ... Timeout ...` | A página ou o hCaptcha não carregou a tempo. Confira se o site está no ar e rode de novo. |
| `... o site mudou` | O IRN alterou a página, e o script precisa de ajuste. |
| `o site recusou a busca e voltou ao formulário` | No CRECI: o reCAPTCHA deu nota baixa ao navegador. Espere alguns minutos e rode de novo, de preferência sem `--headless`. |
| `a página de detalhes veio sem os dados` | No CRECI: o CRECISP alterou a página, e o script precisa de ajuste. |
| Resumo incompleto no terminal | Veja o JSON em `saida/`, que traz a resposta completa do site. |

## Uso responsável

- A senha de acesso dá acesso a dados pessoais do requerente. Consulte apenas pedidos que você está
  autorizado a acompanhar.
- Não faça consultas em sequência rápida: o site tem um firewall de aplicação e pode bloquear o IP. Cada
  consulta também consome chamadas à API do Gemini.
