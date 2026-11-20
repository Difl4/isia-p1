GESTÃO DESCENTRALIZADA DE TRÁFEGO URBANO
ISIA 2026/27, Assignment 1, Tema A

Sistema multiagente em SPADE em que controladores de cruzamento, sensores,
veículos ligados, unidades de resposta e ambulâncias se coordenam sem
despachante central, numa grelha de 5x5 cruzamentos e na rede real da zona
entre a Rotunda da Boavista e a FCUP, com peões. O objetivo é reduzir o
congestionamento, responder melhor a incidentes e dar prioridade aos veículos
de emergência.

Autores:
  Duarte Meneses dos Santos Sousa Gomes (up202409386)
  José Paulo Pacheco de Sousa (up202405046)
  Tiago Braga da Cruz Frada de Sousa (up202405406)

O desenho do sistema (agentes, protocolos, decisões e resultados) está em
docs/desenho.md.


1. REQUISITOS
-------------

- Python 3.10 a 3.13. O SPADE 4.1.4 não instala em Python 3.14.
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

Instale sempre a partir de requirements.txt. Um simples "pip install spade"
deixa de fora o greenlet, e "import spade" falha com ImportError.


3. VERIFICAR A INSTALAÇÃO (alguns segundos)
-------------------------------------------

    python -m traffic.mas.smoke

Dois agentes SPADE trocam uma mensagem FIPA-ACL. Termina com
"Smoke test passed: the message arrived intact." se o Python, o SPADE e o
servidor XMPP estiverem a funcionar.


4. CORRER UM CENÁRIO (cerca de 4 minutos)
-----------------------------------------

Cada cenário corre-se de duas formas, com as mesmas viagens em cada semente,
para os resultados serem comparáveis.

a) Referências, sem agentes: dois planos fixos de semáforos e o max-pressure
   com informação perfeita, 5 sementes cada (20 a 50 segundos):

    python -m traffic.experiments.run_baseline scenarios/incident.json

b) O sistema multiagente completo, com uma semente (cerca de 2,5 minutos):

    python -m traffic.experiments.run_agents scenarios/incident.json --policy system --seeds 1

Cada comando escreve no fim um resumo das métricas principais (atraso médio,
filas, tempo de deteção do incidente, atraso das ambulâncias, mensagens).
Sem --seeds, run_agents corre 5 sementes, e demora cinco vezes mais.


5. VER UMA CORRIDA NO BROWSER
-----------------------------

Depois dos dois comandos da secção 4:

    python -m traffic.replay results/incident/fixed_plan_tuned/seed_1 results/incident/agents_system/seed_1 -o demo/incident.html

Abra demo/incident.html no browser (não precisa de servidor nem de internet).
Mostra as duas corridas lado a lado, no mesmo relógio: os veículos, os sinais,
as mensagens entre agentes, o incidente e o reboque, as ambulâncias com os
seus corredores verdes. Abre numa visita guiada que conta a corrida passo a
passo.

Para ver todos os cenários de uma vez (cerca de 17 minutos):

    python -m traffic.experiments.demo

Em cada cenário corre a semente 1 do plano fixo afinado e do sistema
multiagente (resultados em results/demo/, cerca de 1 GB) e escreve
demo/<cenário>.html com as duas lado a lado. No incident_stress, o sistema
leva o gestor de incidentes BDI. Pode também dar só alguns cenários
(python -m traffic.experiments.demo scenarios/event.json) e, se o comando
for interrompido, retoma onde parou.

Estas corridas dão aos agentes nomes diferentes dos das tabelas, e os nomes
entram nas sementes do ruído. Por isso a semente 1 destas páginas não é a
corrida descrita em docs/desenho.md e nos slides. Depois de refazer as
tabelas (ver a secção 8), essa corrida do cenário incident vê-se com:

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

A rede da Boavista (scenarios/maps/boavista.json) foi construída a partir de
um download do OpenStreetMap e da lista dos semáforos verificados. Para a
construir outra vez:

    python -m traffic.sim.osm scenarios/maps/boavista_osm.json scenarios/maps/boavista_sites.json -o scenarios/maps/boavista.json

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

Tempo de uma corrida do sistema completo, num portátil recente: cerca de
70 s na rush_hour, 130 a 150 s nos cenários incident e event, 170 s no
emergencies.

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

As referências das tabelas vêm de duas varreduras, com as sementes 101 a
110, que as experiências não usam:

    python -m traffic.experiments.tune_fixed_plan scenarios/rush_hour.json
    python -m traffic.experiments.tune_max_pressure scenarios/rush_hour.json

A primeira procura a melhor divisão do verde do plano fixo, com o mesmo
ciclo; o plano afinado de cada cenário saiu dela, com a procura desse
cenário. A segunda procura a margem e o vermelho máximo do max-pressure
(cerca de 3 minutos); os valores por omissão saíram dela.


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
                      unidade de resposta, veículo de emergência e o gestor
                      de incidentes (BDI, planos em incident_manager.asl)
    experiments/      correr os cenários (run_baseline, run_agents, demo) e
                      refazer as tabelas do desenho (python -m traffic.experiments)
    replay/           página que reproduz uma corrida (python -m traffic.replay)
  scenarios/          definição dos cenários
  scenarios/maps/     a rede da Boavista e os dados do OpenStreetMap
                      (© OpenStreetMap contributors, ODbL)
  docs/desenho.md     documentação do desenho e resultados
  docs/apresentacao.pdf   slides da apresentação (apresentacao.pptx, o original)
  requirements.txt    bibliotecas e versões


10. DOCUMENTAÇÃO DO CÓDIGO
--------------------------

O código tem docstrings no estilo Google. A documentação em HTML já vem em
docs/api: abra docs/api/index.html no browser. Para a gerar de novo depois de
mudar o código, use o pdoc, que vem em requirements-dev.txt:

    python -m pip install -r requirements-dev.txt
    rm -rf docs/api && PYTHONHASHSEED=0 pdoc ./traffic -o docs/api


11. TESTES
----------

Os testes automáticos (394 à data da entrega) estão em tests/ e usam o
pytest, que vem em requirements-dev.txt:

    python -m pip install -r requirements-dev.txt
    pytest

Demoram 2 a 3,5 minutos. Quase todo esse tempo vai para meia dúzia de
testes que correm cenários inteiros com agentes SPADE, de 20 s a 1 min
cada; a lógica dos protocolos testa-se em milissegundos, sem servidor XMPP.
Para correr só um ficheiro ou um teste:

    pytest tests/test_messages.py
    pytest tests/test_agents.py::test_cancel_ends_the_readings

Entre outras coisas, os testes verificam os protocolos FIPA de cada agente,
os esquemas das mensagens, a rede simulada, o gestor de incidentes BDI e a
reprodutibilidade: com a mesma semente, o plano fixo dentro de agentes dá,
evento a evento, o mesmo registo que sem agentes. Os testes com agentes
usam o servidor XMPP da porta 5222, como as experiências (ver a secção 7).
