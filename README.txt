GESTÃO DESCENTRALIZADA DE TRÁFEGO URBANO
ISIA 2026/27, Assignment 1, Tema A

Sistema multiagente em SPADE em que controladores de cruzamento, sensores,
veículos ligados, reboques e ambulâncias se coordenam sem despachante
central, numa grelha de 5x5 cruzamentos e na rede real da zona entre a
Rotunda da Boavista e a FCUP, com peões. O objetivo é reduzir o
congestionamento, responder melhor a incidentes e dar prioridade às
ambulâncias.

Autores:
  Duarte Meneses dos Santos Sousa Gomes (up202409386)
  José Paulo Pacheco de Sousa (up202405046)
  Tiago Braga da Cruz Frada de Sousa (up202405406)

Onde está cada coisa:
  docs/desenho.md            o desenho (agentes, protocolos, decisões) e os
                             resultados das experiências
  docs/slides_PL2_WG05.pdf   os slides da apresentação
  docs/api/index.html        a documentação do código (abrir no browser)
  demo/                      os cenários já corridos, uma página por cenário,
                             com o plano fixo e o sistema lado a lado (abrir
                             no browser, sem instalar nada)


COMEÇO RÁPIDO (cerca de 5 minutos)
----------------------------------

Para ver o sistema a funcionar sem instalar nada, abra demo/incident.html no
browser. Para o correr, na pasta do projeto, em Linux ou macOS (Windows:
secção 2):

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    python -m traffic.mas.smoke
    python -m traffic.experiments.demo scenarios/incident.json

Abra demo/incident.html no browser: mostra o cenário do incidente com o
plano fixo de semáforos e com o sistema multiagente, lado a lado, numa
visita guiada. O resto deste ficheiro explica cada passo e como correr os
outros cenários. Se algum comando falhar com erros de TLS ou
DisconnectedException, veja a secção 7.


1. REQUISITOS
-------------

- Python 3.11 a 3.13. O SPADE 4.1.4 não instala em Python 3.14.
- Linux ou macOS. No Windows deve funcionar, mas não foi testado.
- Não é preciso instalar nem arrancar um servidor XMPP: o sistema arranca o
  seu (ver a secção 7 se a porta 5222 estiver ocupada).


2. INSTALAÇÃO
-------------

Todos os comandos correm na pasta do projeto, a que contém "traffic" e
"requirements.txt".

Linux / macOS:

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt

Windows:

    python -m venv .venv
    .venv\Scripts\activate
    python -m pip install -r requirements.txt
    python -m pip uninstall winloop

O último comando, só no Windows, segue o guia do SPADE-BDI, que pede para
tirar o winloop. A instalação no Windows não foi testada.

Instale sempre a partir de requirements.txt. Um simples "pip install spade"
deixa de fora o greenlet, e "import spade" falha com ImportError.


3. VERIFICAR A INSTALAÇÃO (alguns segundos)
-------------------------------------------

    python -m traffic.mas.smoke

Dois agentes SPADE trocam uma mensagem FIPA-ACL. Termina com
"Smoke test passed: the message arrived intact." se o Python, o SPADE e o
servidor XMPP estiverem a funcionar.


4. CORRER UM CENÁRIO (cerca de 1 minuto)
---------------------------------------

Cada cenário corre-se de duas formas, com as mesmas viagens em cada semente,
para os resultados serem comparáveis.

a) Referências, sem agentes: dois planos fixos de semáforos e o max-pressure
   com informação perfeita, 5 sementes cada (5 a 10 segundos):

    python -m traffic.experiments.run_baseline scenarios/incident.json

b) O sistema multiagente completo, com uma semente (cerca de 40 segundos):

    python -m traffic.experiments.run_agents scenarios/incident.json --policy system --seeds 1

Cada comando escreve no fim um resumo das métricas principais (atraso médio,
filas, tempo de deteção do incidente, atraso das ambulâncias, mensagens).
Sem --seeds, run_agents corre 5 sementes, e demora cinco vezes mais.

Os mesmos dois comandos servem para qualquer cenário: basta trocar o
ficheiro por outro da secção 6, ou por um cenário novo (secção 11).


5. VER UMA CORRIDA NO BROWSER
-----------------------------

Depois dos dois comandos da secção 4:

    python -m traffic.replay results/incident/fixed_plan_tuned/seed_1 results/incident/agents_system/seed_1 -o demo/incident.html

Abra demo/incident.html no browser (não precisa de servidor nem de internet).
Mostra as duas corridas lado a lado, no mesmo relógio: os veículos, os sinais,
as mensagens entre agentes, o incidente e o reboque, as ambulâncias com os
seus corredores verdes. Abre numa visita guiada que conta a corrida passo a
passo.

Para ver todos os cenários de uma vez (6 a 17 minutos, conforme a máquina):

    python -m traffic.experiments.demo

Em cada cenário corre a semente 1 do plano fixo afinado e do sistema
multiagente (resultados em results/demo/, cerca de 1 GB) e escreve
demo/<cenário>.html com as duas lado a lado. No incident_stress, o sistema
leva o gestor de incidentes BDI. Pode também dar só alguns cenários
(python -m traffic.experiments.demo scenarios/event.json) e, se o comando
for interrompido, retoma onde parou.

A semente 1 destas páginas não é exatamente a corrida descrita em
docs/desenho.md e nos slides (o ruído dos sensores muda um pouco). Para ver
essa corrida do cenário incident, depois de refazer as tabelas (secção 8):

    python -m traffic.replay results/experiments/incident/fixed_tuned/seed_1 results/experiments/incident/agents_system/seed_1 -o demo/incident.html


6. CENÁRIOS E POLÍTICAS
-----------------------

Cenários (pasta scenarios/):

  rush_hour.json         hora de ponta de oeste para este, sem incidentes
  incident.json          bloqueio de uma via central, sensores com ruído e
                         um avariado, seis ambulâncias
  incident_stress.json   o mesmo, com um só reboque e quatro sensores avariados
  incident_loss.json     o mesmo incidente, com 5% de mensagens perdidas
  emergencies.json       cinco pares de ambulâncias que chegam juntas ao mesmo
                         cruzamento, com urgências diferentes
  event.json             pico de chegadas a um evento, sobre tráfego de fundo
  event_stress.json      o mesmo, com 5% de mensagens perdidas e um
                         controlador avariado durante 10 minutos
  boavista_rush.json     hora de ponta na rede real da Boavista (do
                         OpenStreetMap), sem peões
  boavista_incidente.json  a Avenida da Boavista bloqueada à entrada da
                         Rotunda, sensores com ruído, seis ambulâncias
  boavista_peoes.json    a hora de ponta da Boavista com peões que carregam
                         no botão das passadeiras

Políticas de traffic.experiments.run_agents (--policy):

  system              o sistema completo: max-pressure nos sinais, verificação
                      de incidentes, Contract Net para os reboques, corredores
                      verdes com leilão de prioridade, sugestões de rota
  system:strict       só confirma incidentes com fontes independentes
  system:noverify     confirma um incidente logo no primeiro relato
  system:nocorridor   ambulâncias sem agente nem corredor
  system:fcfs         corredores sem leilão: o primeiro a pedir passa
  system:bdi          o sistema completo com o gestor de incidentes da
                      cidade, um agente BDI (AgentSpeak) que decide para
                      onde vão primeiro os reboques e fecha os falsos alarmes
  maxpressure         só sensores e controladores max-pressure
  fixed:tuned         o plano fixo dentro de agentes (verificação)

Opções úteis de traffic.experiments.run_agents:

  --seeds N           número de corridas (5 por omissão)
  --compliance X      fração dos condutores que seguem as sugestões de rota
  --share X           fração de veículos ligados

Duração simulada: 35 minutos nos cenários de hora de ponta e de evento,
50 no emergencies e 55 nos de incidente, sempre com 5 minutos iniciais de
aquecimento, que ficam fora das métricas.

Tempo de uma corrida do sistema completo, com uma semente, num portátil
recente (Apple M4): 10 a 25 s nos cenários da Boavista, 20 s na rush_hour e
cerca de 40 s nos outros. As referências, com 5 sementes, levam 3 a 8 s por
cenário.

Para correr todos os cenários seguidos, as referências e o sistema completo
com uma semente (6 a 17 minutos, conforme a máquina, e 1,4 GB em results/):

Linux / macOS:

    for s in scenarios/*.json; do
        python -m traffic.experiments.run_baseline "$s"
        python -m traffic.experiments.run_agents "$s" --policy system --seeds 1
    done

Windows (linha de comandos, não testado):

    for %s in (scenarios\*.json) do (python -m traffic.experiments.run_baseline %s && python -m traffic.experiments.run_agents %s --policy system --seeds 1)

Qualquer política da lista acima se corre em qualquer cenário. Por exemplo,
o max-pressure sem os outros mecanismos na rede da Boavista:

    python -m traffic.experiments.run_agents scenarios/boavista_incidente.json --policy maxpressure --seeds 1

Exemplo, o leilão de prioridade contra a regra de quem pede primeiro:

    python -m traffic.experiments.run_agents scenarios/emergencies.json --policy system --seeds 1
    python -m traffic.experiments.run_agents scenarios/emergencies.json --policy system:fcfs --seeds 1

Exemplo, o gestor de incidentes BDI no cenário com um só reboque e quatro
sensores avariados (cerca de 45 s cada):

    python -m traffic.experiments.run_agents scenarios/incident_stress.json --policy system --compliance 0 --seeds 1
    python -m traffic.experiments.run_agents scenarios/incident_stress.json --policy system:bdi --compliance 0 --seeds 1

O registo de eventos da segunda corrida tem o raciocínio do gestor
(eventos manager_reasoning e manager_request) e o que os controladores
fizeram com os pedidos (eventos intervention).


7. SE A PORTA 5222 ESTIVER OCUPADA
----------------------------------

O sistema usa um servidor XMPP na porta 5222. Se já houver um a escutar (por
exemplo, um "spade run" noutro terminal), usa esse; senão, arranca o seu.

Se a porta for de outro servidor XMPP instalado na máquina (por exemplo,
Prosody ou ejabberd), os agentes falham com erros de TLS ou
DisconnectedException. Nesse caso, escolha outra porta antes de correr:

Linux / macOS:

    export TRAFFIC_XMPP_PORT=5232

Windows:

    set TRAFFIC_XMPP_PORT=5232

Não corra duas experiências com agentes ao mesmo tempo na mesma porta: a
segunda usaria o servidor da primeira, que desaparece quando esta acaba. Para
as correr em paralelo, dê a cada uma a sua porta com TRAFFIC_XMPP_PORT.


8. RESULTADOS
-------------

Cada corrida escreve em results/<cenário>/<política>/:

  seed_<n>/events.jsonl   o registo de eventos (dezenas de MB por corrida)
  seed_<n>/metrics.json   as métricas dessa corrida
  summary.json            média e desvio padrão das métricas, entre sementes

As tabelas de resultados, com 5 sementes por configuração, estão em
docs/desenho.md, na secção "Avaliação". Para as refazer:

    python -m traffic.experiments list
    python -m traffic.experiments run all
    python -m traffic.experiments tables -o results/tabelas.md

O primeiro comando mostra as tabelas e as configurações de cada uma. O
segundo corre as que faltam (cerca de 2 h 30 min para todas; em vez de all,
aceita os nomes das tabelas) e retoma onde parou se for interrompido. O
terceiro escreve as tabelas em Markdown. As métricas ficam em
results/experiments/<cenário>/<configuração>/seed_<n>/.


9. ESTRUTURA
------------

  traffic/            código do sistema
    sim/              o ambiente: rede (grelha ou mapa real), procura, peões,
                      simulador, cenários, métricas, construtor do mapa a
                      partir do OpenStreetMap (osm.py)
    policies/         referências sem agentes: plano fixo, max-pressure,
                      resposta convencional aos incidentes
    mas/              a base dos agentes: relógio comum, rede simulada,
                      mensagens FIPA-ACL, vistas, arranque e verificação,
                      e o interpretador de AgentSpeak no relógio simulado
    agents/           agentes SPADE: controlador, sensor, veículo ligado,
                      reboque, ambulância e o gestor de incidentes (BDI,
                      planos em incident_manager.asl)
    experiments/      correr os cenários (run_baseline, run_agents, demo) e
                      refazer as tabelas do desenho (python -m traffic.experiments)
    replay/           página que reproduz uma corrida (python -m traffic.replay)
  scenarios/          definição dos cenários
  scenarios/maps/     a rede da Boavista e os dados do OpenStreetMap
                      (© OpenStreetMap contributors, ODbL)
  docs/desenho.md     documentação do desenho e resultados
  docs/slides_PL2_WG05.pdf   slides da apresentação
  docs/api/           documentação do código em HTML
  demo/               os cenários já corridos (páginas HTML, secção 5)
  requirements.txt    bibliotecas e versões


10. DOCUMENTAÇÃO DO CÓDIGO
--------------------------

O código tem docstrings no estilo Google. A documentação em HTML já vem em
docs/api: abra docs/api/index.html no browser. Para a gerar de novo depois de
mudar o código, instale o pdoc e corra-o:

    python -m pip install pdoc==16.0.0
    rm -rf docs/api && PYTHONHASHSEED=0 pdoc ./traffic -o docs/api


11. AVANÇADO
------------

a) Criar um cenário novo

Um cenário é um ficheiro JSON em scenarios/. A forma mais simples de criar
um é copiar o cenário mais parecido e mudar os valores:

    cp scenarios/incident.json scenarios/meu_cenario.json          (Linux / macOS)
    copy scenarios\incident.json scenarios\meu_cenario.json        (Windows)

Mude o "name", que dá o nome à pasta dos resultados, e o que quiser testar.
O ficheiro é validado quando é lido: um campo em falta, um nome que não
existe na rede ou um valor incoerente (por exemplo, um incidente depois do
fim da corrida) fazem o comando parar logo, com um erro que diz o que está
mal.

Campos obrigatórios:

  name, description   nome curto e descrição
  duration_s          segundos simulados
  warmup_s            segundos iniciais que ficam fora das métricas
  snapshot_every_s    intervalo entre registos das filas (10 nos cenários dados)
  grid ou road_map    a rede: uma grelha, com "rows", "cols", "free_flow_s"
                      (segundos para percorrer uma via), "capacity" (veículos
                      por via) e "saturation_veh_s" (veículos por segundo em
                      verde), ou um mapa ("road_map": "maps/boavista.json")
  signals             "min_green_s" (verde mínimo) e "clearance_s" (amarelo
                      e vermelho de segurança entre fases)
  fixed_plans         planos fixos, com "ns_green_s" e "ew_green_s"; tem de
                      haver um chamado "tuned", que os agentes seguem quando
                      não têm leituras e os semáforos avariados também
  demand              janelas de procura, com "start_s", "end_s" e "flows";
                      cada fluxo tem "origin", "destination" e "veh_per_hour"
                      (chegadas por hora em cada entrada da origem) e,
                      opcionalmente, "group", para as métricas o mostrarem à
                      parte

Campos opcionais (sem eles, aquilo de que tratam não acontece):

  incidents           bloqueios: "link", "start_s", "severity" (1 corta a via,
                      0.5 corta metade do caudal) e "work_s" (tempo de
                      trabalho do reboque no local); precisam de "units"
  units               reboques: "name" e "depot" (o cruzamento de onde saem)
  conventional_response  "report_after_s": nas referências, ao fim de quanto
                      tempo alguém telefona a avisar do incidente
  emergency_vehicles  "red_crossing_s" (quanto espera num vermelho quem não
                      tem corredor) e "vehicles", com "name", "origin" e
                      "destination" (terminais), "depart_s" e "urgency" (1 a 3)
  sensors             "noise_sd" (erro das medições, em veículos) e "faulty",
                      sensores avariados que dão falsos alarmes ("link",
                      "false_report_every_s")
  network             mensagens entre agentes: "latency_s", "jitter_s" e
                      "loss" (fração perdida)
  connected_vehicles  "share" (fração de veículos ligados), "compliance"
                      (fração dos condutores que seguem as sugestões),
                      "observe_s" e "max_detour_links"
  controller_failures controladores avariados: "node", "start_s" e "end_s"
  event_zone          cruzamentos cujo tráfego as métricas mostram à parte
  pedestrians         "per_hour": peões por hora em cada passadeira (só num
                      mapa)

Nomes na grelha de 5x5: os cruzamentos são I_<linha>_<coluna> (de I_0_0 a
I_4_4), os terminais das entradas e saídas são T_<lado>_<n> (por exemplo
T_west_1), as vias são "<de>><para>" (por exemplo "I_2_1>I_2_2") e as portas
da procura são north, south, east e west. Na Boavista, as portas são norte,
sul, nascente, poente e local. Para ver os nomes de um cenário:

    python -c "from pathlib import Path; from traffic.sim.scenario import load_scenario; from traffic.sim.network import RoadNetwork; n = RoadNetwork(load_scenario(Path('scenarios/incident.json')).grid); print('portas:', sorted(n.gates)); print('cruzamentos:', sorted(n.intersections)); print('vias:', sorted(n.links))"

Se mudar a procura, o plano "tuned" do cenário original deixa de ser o
melhor. Para o afinar de novo (cerca de 25 s):

    python -m traffic.experiments.tune_fixed_plan scenarios/meu_cenario.json

A primeira linha é a melhor divisão do verde: copie os seus valores de NS e
EW para "ns_green_s" e "ew_green_s" do plano "tuned". Depois, corra o
cenário com os comandos da secção 4.

b) Reconstruir a rede da Boavista

A rede da Boavista (scenarios/maps/boavista.json) foi construída a partir de
um download do OpenStreetMap e da lista dos semáforos verificados. Para a
construir outra vez:

    python -m traffic.sim.osm scenarios/maps/boavista_osm.json scenarios/maps/boavista_sites.json -o scenarios/maps/boavista.json

c) De onde vêm as referências

As referências das tabelas vêm de duas varreduras, com as sementes 101 a
110, que as experiências não usam:

    python -m traffic.experiments.tune_fixed_plan scenarios/rush_hour.json
    python -m traffic.experiments.tune_max_pressure scenarios/rush_hour.json

A primeira procura a melhor divisão do verde do plano fixo, com o mesmo
ciclo; o plano afinado de cada cenário saiu dela, com a procura desse
cenário. A segunda procura a margem e o vermelho máximo do max-pressure
(cerca de 3 minutos); os valores por omissão saíram dela.
