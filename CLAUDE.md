# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Trabalho prático de ISIA (Introdução a Sistemas Inteligentes e Autónomos), 2026/27: Tema A, gestão descentralizada de tráfego urbano com SPADE. O remoto é `gitlab.up.pt/isia-p1/isia-p1`.

O `README.md` é a referência para instalar, correr e conhecer as armadilhas do SPADE, e o `README.txt` é a versão curta que vai na entrega (os dois têm de dizer o mesmo). O `docs/desenho.md` é a documentação de desenho (análise Gaia, protocolos, esquemas de mensagens, resultados). Lê os dois antes de mexer em comportamento. Os PDFs da cadeira (aulas, SPADE, FIPA, Gaia, o livro do Wooldridge e o enunciado em `List of themes.pdf`) estão na pasta acima do repositório. Têm direitos de autor e não entram no git.

## Comandos (na raiz do repositório, com `.venv` ativado)

```bash
python -m pip install -r requirements-dev.txt   # nunca só `pip install spade`: falta o greenlet e `import spade` falha
python -m traffic.mas.smoke                     # dois agentes trocam uma mensagem FIPA-ACL; código 0 se chegar
pytest                                          # testpaths=tests, pythonpath=. (pytest.ini)
pytest tests/test_agents.py::test_cancel_ends_the_readings
python -m traffic.experiments.run_baseline scenarios/rush_hour.json        # referências sem agentes nem XMPP
python -m traffic.experiments.tune_fixed_plan scenarios/rush_hour.json     # de onde saiu o plano `tuned` do cenário
python -m traffic.experiments.tune_max_pressure scenarios/rush_hour.json   # de onde saíram os valores por omissão de MaxPressureConfig (~3 min)
python -m traffic.experiments.run_agents scenarios/incident.json --policy system   # system[:strict|:noverify|:nocorridor|:fcfs|:bdi], maxpressure[:<s>], fixed:<plano>
python -m traffic.experiments.run_agents scenarios/incident.json --policy system --seeds 1   # só uma corrida, para verificar
python -m traffic.experiments.run_agents scenarios/incident_stress.json --policy system:bdi --compliance 0 --seeds 1   # o cenário onde o gestor BDI tem trabalho
python tests/lockstep_cases.py <caso>           # um caso de tests/test_lockstep.py com agentes reais; última linha: RESULT + JSON
python -m traffic.experiments list              # corre traffic/experiments/tables.py; tabelas de docs/desenho.md e as suas configurações
python -m traffic.experiments run <tabela>|all  # corre o que falta, retoma onde parou (tudo: ~2,5 h)
python -m traffic.experiments tables -o results/tabelas.md   # tabelas em Markdown, com diferenças emparelhadas
python -m traffic.experiments.demo [scenarios/<cenário>.json ...]   # semente 1 de cada cenário e demo/<cenário>.html (todos: ~17 min)
python -m traffic.sim.osm scenarios/maps/boavista_osm.json scenarios/maps/boavista_sites.json -o scenarios/maps/boavista.json   # reconstrói a rede da Boavista
rm -rf docs/api && PYTHONHASHSEED=0 pdoc ./traffic -o docs/api   # docs/api vai no git e no zip; ver a nota abaixo
```

- O `docs/api` é gerado mas vai no git, para quem faz o zip da entrega ter tudo. Depois de mudar docstrings ou assinaturas, gera-o de novo e junta-o ao mesmo commit. Apagá-lo antes evita páginas de módulos que já não existem. O `PYTHONHASHSEED=0` fixa a ordem dos `frozenset` nas páginas, que de outro modo mudam a cada geração. Mesmo assim, o `search.js` e o `traffic/mas/smoke.html` mudam sempre, porque o `smoke.py` cria identificadores aleatórios ao ser importado: se só esses dois mudarem, não os juntes ao commit (`git restore docs/api`).
- Não há linter configurado (nem `ruff`, nem outro): não acrescentes um passo de lint.
- Python 3.11–3.13 (testado com 3.13 no macOS). O SPADE 4.1.4 declara `Requires-Python: <=3.14`, que o `pip` recusa do 3.14.1 em diante.
- Os dois `tune_*` usam as sementes 101–110, que as experiências não usam, e o `tune_fixed_plan` deixa de fora os incidentes. Se a dinâmica do `World` mudar, o plano `tuned` e os valores do `MaxPressureConfig` deixam de ser os melhores e é preciso voltar a afiná-los.
- `run_baseline` e `run_agents` correm cinco sementes por omissão (`--seeds`). O `run_agents` aceita também `--output`, `--share` e `--compliance`, e usa `fixed:tuned` se faltar `--policy`.
- `run_agents` arranca um servidor XMPP embebido se não houver nenhum na porta 5222 (outra porta: variável `TRAFFIC_XMPP_PORT`). Não corras duas experiências com agentes ao mesmo tempo na mesma porta: a segunda usaria o servidor da primeira, que desaparece quando ela acaba. Para as correr em paralelo, dá a cada uma o seu `TRAFFIC_XMPP_PORT`. Se a 5222 for de outro servidor XMPP (por exemplo um Prosody do sistema), os agentes falham com erros de TLS ou `DisconnectedException`, e a solução é a mesma: outra porta. Cada corrida da hora de ponta escreve um registo de eventos de cerca de 90 MB em `results/`.
- A suite completa demora entre 2 e 3,5 min. Quase todo o tempo vai para meia dúzia de testes que correm cenários inteiros com agentes (em `test_agents.py`, `test_incident_agents.py`, `test_emergency.py` e `test_route_advice.py`, de 20 s a 1 min cada). Não há marcador do pytest para os separar: para correr só a lógica, escolhe os ficheiros ou os testes pelo nome. A lógica dos protocolos testa-se em milissegundos.
- Os testes com agentes reais correm em subprocessos (`run_python` em `tests/support.py`, que tem também `REPO_ROOT`, `SCENARIOS` e `RUSH_HOUR`; os testes importam-no com `from support import ...`), porque o `spade.run` só pode ser chamado uma vez por processo.
- Não há CI: o GitLab da UP não tem runners que funcionem. Não acrescentes `.gitlab-ci.yml`. Os testes correm só localmente, antes de cada push.
- O visualizador (`python -m traffic.replay <pasta seed_N> [<outra seed_N>] -o demo/<nome>.html`, com um `--label` por corrida para lhes dar nome) escreve uma página autónoma que reproduz uma ou duas corridas lado a lado, a partir do registo de eventos. O código está em `traffic/replay/page.py` e o modelo da página em `traffic/replay/template.html`. As páginas em `demo/` são geradas e ficam fora do git. O `experiments.demo` faz o mesmo para cada cenário: corre o plano fixo afinado e o `system` (no `incident_stress`, `system:bdi --compliance 0`, definido em `SPECIAL` no `demo.py`), guarda os resultados em `results/demo/` (cerca de 1 GB), à parte dos outros comandos, e não repete as corridas que já lá estão. Para as servir: `python -m http.server 8765 --directory demo`.

## Arquitetura

O pacote `traffic/` divide-se por camadas:

- `sim/`: o ambiente (rede, procura, `World`, avarias, cenários, métricas).
- `policies/`: as referências sem agentes (`fixed_plan.py`, `max_pressure.py`, `incidents.py` com a resposta convencional).
- `mas/`: a base dos agentes (`lockstep`, `netsim`, `messages`, `views`, `runtime`, `bdi`, `smoke`).
- `agents/`: os agentes SPADE.
- `experiments/`: os scripts que correm e avaliam (`run_baseline`, `run_agents`, `tune_*`, `tables`, `demo`).
- `replay/`: o visualizador.

`sim`, `policies` e `mas` não importam `agents` nem `experiments`. Um módulo novo vai para a camada do seu papel, não para a raiz de `traffic/`. `python -m traffic.experiments` e `python -m traffic.replay` funcionam através do `__main__.py` de cada pacote, e o `tables.py` chama-se a si próprio assim (`run-config`) para correr cada configuração com agentes num processo à parte.

O ambiente é um simulador de tráfego (`sim/network.py`, `sim/world.py`, `sim/demand.py`), com tempo discreto de 1 s, numa grelha ou num mapa de ruas reais (`MapConfig`, construído do OpenStreetMap por `sim/osm.py`; a Boavista está em `scenarios/maps/`). Num mapa, as rotas são as mais rápidas em tempo de percurso, as entradas agrupam-se em portas com nome, e com peões cada passadeira é um nó cuja fase `EW` só serve peões. Qualquer mudança ao simulador tem de deixar os registos de eventos da grelha iguais byte a byte: compara os `run_baseline` de todos os cenários antes e depois. O `World` não é um agente. As políticas de referência (`policies/`) leem e mudam o `World` diretamente. Os agentes SPADE só lhe chegam por vistas limitadas ao seu papel (`mas/views.py`): o controlador só muda o sinal do seu cruzamento, o sensor só mede a sua via. Esta separação corresponde às regras organizacionais R1–R7 de `docs/desenho.md` (R1: sem despachante central). Não dês o `World` a um agente.

**Passos sincronizados** (`mas/lockstep.py`). Os agentes vivem no relógio do simulador e não em tempo real. Em cada segundo simulado, a rede simulada entrega o correio, cada `SteppedBehaviour` acordado corre `step(now)` uma vez, por ordem fixa, e só então o mundo avança. Uma mensagem enviada em `t` chega no mínimo em `t + 1`. `SimAgent` recusa comportamentos SPADE normais, e o `FSMBehaviour` não serve. Os protocolos FIPA são máquinas de estados por conversa, escritas à mão dentro de um `SteppedBehaviour`.

**Rede simulada** (`mas/netsim.py`). A entrega do SPADE no mesmo processo é imediata, por isso todas as mensagens passam por aqui. A rede aplica a latência, a variação e as perdas do cenário e regista cada envio no registo de eventos.

**Lógica separada do agente.** Cada agente em `traffic/agents/` tem uma classe de lógica sem SPADE (por exemplo `SensorLogic`, `ControllerLogic`) que recebe mensagens já descodificadas e devolve `Outgoing` (`agents/base.py`). O agente SPADE só a liga ao relógio. Os testes exercitam a lógica diretamente, em milissegundos (`tests/test_agents.py`). `agents/sensor.py` é o exemplo mais curto. O controlador (`controller.py`) junta vários papéis e delega em `verification.py`, `contracts.py`, `corridors.py` e `advice.py`. Quando dois corredores verdes se cruzam, `corridors.py` decide a ordem com um leilão de prioridade (VCG, `_auction`), em que licita o veículo de emergência (`emergency.py`). A variante `system:fcfs` troca o leilão por quem pediu primeiro e recusa o segundo pedido. A variante `system:bdi` acrescenta o gestor de incidentes da cidade (`agents/incident_manager.py`, planos em `agents/incident_manager.asl`), o único agente BDI: corre o interpretador de AgentSpeak do SPADE-BDI (python-agentspeak) por passos no relógio, através de `mas/bdi.py`, que guarda as crenças por ordem fixa. Só pede aos controladores (FIPA-Query e FIPA-Request), e as mensagens de e para ele usam um gerador de perdas próprio (`SimulatedNetwork.isolate`), para não mudarem as perdas das outras mensagens. Num `.asl`, `end`, `if`, `else`, `while`, `for`, `begin`, `include`, `div` e `mod` são palavras reservadas. `agents/hotline.py` e `sim/failures.py` (o plano de recurso do semáforo avariado) fazem parte do ambiente, não do sistema. O `hotline.py` fica em `agents/` só por ser um agente SPADE.

**Mensagens** (`mas/messages.py`). Cria-as com `encode`, lê-as com `decode` e filtra-as com `template_for`. Dentro de um protocolo, todas levam `thread`, e o `encode` recusa as que não o têm. Os identificadores de conversa vêm de `ConversationIds` (`agents/base.py`) e nunca de `new_conversation_id`, que é aleatório e só serve para scripts avulsos como o `smoke`. Não uses `spade.fipa_message`, que está partido na 4.1.4. Define os metadados de um template com `Template(metadata=...)` ou `set_metadata`, porque `template.metadata = ...` é ignorado sem erro.

**Reprodutibilidade.** A mesma semente dá exatamente o mesmo registo de eventos, seja qual for a política. A política `fixed:<plano>` dentro de agentes tem de dar, evento a evento, o mesmo que `run_baseline`, e há testes que o verificam. Qualquer fonte de aleatoriedade nova tem de vir do gerador com a semente da corrida. Os nomes dos agentes entram nas sementes do ruído (`rng_for(jid)`), e o prefixo dos nomes no `tables.py` é `x{posição}s{semente}_`, com a posição contada dentro de cada configuração (cada uma corre num `run-config` à parte). Para reproduzir uma corrida das tabelas fora delas, usa o mesmo prefixo: o `run_agents` usa `s{semente}_` e dá outro ruído.

**Resultados.** Os números do documento de desenho saem todos de `traffic/experiments/tables.py`, que escreve em `results/experiments/<cenário>/<configuração>/seed_N/metrics.json` e só guarda o registo de eventos da semente 1 das configurações que a demonstração usa. Uma mudança de comportamento obriga a correr de novo as tabelas que ela afeta e a atualizá-las em `docs/desenho.md` e na apresentação (editada no Google Slides e exportada para `docs/slides_PL2_WG05.pdf`), cujos slides 7 a 9 e as reservas têm os números das experiências. Fora disso, `run_baseline` e `run_agents` escrevem `results/<cenário>/<política>/seed_N/` (registo de eventos e métricas) e um `summary.json` por política. A pasta da política é `fixed_plan_<plano>` ou `max_pressure_perfect` nas referências, e `agents_` mais a política com `:` trocado por `_` nos agentes, seguida do sufixo de `--share` ou `--compliance` (por exemplo `agents_system_noverify`, `agents_maxpressure_2`, `agents_system_compliance30`). `sim/metrics.py` calcula as métricas a partir do registo de eventos. Os cenários são JSON em `scenarios/`, validados por `sim/scenario.py`.

**Arranque.** Qualquer script com agentes arranca-os com `run_checked` (`mas/runtime.py`) e não com `spade.run`, que sai com código 0 mesmo quando há exceções. O ponto de entrada tem de estar dentro de `if __name__ == "__main__":`, porque o servidor embebido arranca subprocessos.

## Convenções

- Código, nomes e docstrings em inglês, com docstrings no estilo Google. README, `docs/desenho.md`, mensagens de commit e nomes de ramos em português europeu (commits como "Acrescenta o cenário do evento…").
- Trabalho novo vai num ramo próprio, que entra em `main` por merge request.
- A versão entregue é a tag `entrega`. Uma mudança depois dela obriga a mover a tag e a refazer o zip (ver "Zip da entrega").
- A apresentação segue as instruções da cadeira (`Presentation Instructions.pdf`, na pasta acima): no máximo 10 slides principais, por esta ordem (título, problema, 4 do trabalho: esboço do sistema, protocolos, arquiteturas e decisão, outros mecanismos; 3 de experiências; conclusões), no máximo 10 de reserva, e um guião de até 10 min nas notas do orador (`[1 min 10 s] …` em cada slide principal; o total vai na nota da conclusão). A entrega é um zip com o código, o `requirements.txt`, o `README.txt` e a apresentação em PDF: a apresentação é editada no Google Slides e, sempre que muda, exporta-se outra vez para `docs/slides_PL2_WG05.pdf`.

## Zip da entrega

Regras (de `Presentation Instructions.pdf`): um zip com o código documentado, o `requirements.txt`, o `README.txt` e a apresentação em PDF (`docs/slides_PL2_WG05.pdf`). O zip leva também o `docs/desenho.md`, o `docs/api` e as páginas de `demo/`, que não estão no git (o `README.txt` manda abri-las). Não leva o `CLAUDE.md`, o `README.md`, o `.gitignore`, os testes (`tests/`, `pytest.ini`) nem o `requirements-dev.txt`: o grupo decidiu não os entregar, e o `README.txt` não fala deles. As páginas de `demo/` têm de ter sido geradas (`python -m traffic.experiments.demo`) com o código da tag. Para o fazer a partir da tag `entrega`, na raiz do repositório:

```bash
Z="$PWD/../isia-p1.zip"; rm -f "$Z"   # o zip -r acrescenta a um zip que já exista
T=$(mktemp -d); git archive --prefix=isia-p1/ entrega | tar -x -C "$T"
(cd "$T/isia-p1" && rm -r CLAUDE.md README.md .gitignore tests pytest.ini requirements-dev.txt)
cp -r demo "$T/isia-p1/"
(cd "$T" && zip -qr -X "$Z" isia-p1)
```

Depois, descompacta-o noutra pasta, cria uma venv nova só com o `requirements.txt`, e corre o começo rápido do `README.txt` (o teste de fumo e o `traffic.experiments.demo` de um cenário) e um `run_baseline` e um `run_agents` de outro.
