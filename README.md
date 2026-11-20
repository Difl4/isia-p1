# Gestão Descentralizada de Tráfego Urbano

Assignment 1 de ISIA 2026/27, Tema A. Sistema multiagente em SPADE em que controladores de cruzamento, sensores, veículos ligados e unidades de incidente se coordenam sem despachante central. O objetivo é reduzir o congestionamento, responder melhor a incidentes e manter a prioridade dos veículos de emergência.

- **Entrega:** 19 e 20 de novembro de 2026.
- **Apresentação:** 26 e 27 de novembro de 2026.
- **Autores:**
  - Duarte Meneses dos Santos Sousa Gomes (up202409386)
  - José Paulo Pacheco de Sousa (up202405046)
  - Tiago Braga da Cruz Frada de Sousa (up202405406)

## Instalação

É preciso Python 3.10–3.13. O ambiente foi testado com Python 3.13 no macOS. O SPADE 4.1.4 declara `Requires-Python: <=3.14`, que o `pip` só aceita no 3.14.0 e recusa do 3.14.1 em diante.

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
python -m pip install -r requirements-dev.txt
```

No Windows, ativa o ambiente com `.venv\Scripts\Activate` e, depois de instalar, corre `python -m pip uninstall winloop`, como pede o guia do SPADE-BDI. Esta variante não foi testada.

Instala sempre a partir de um destes ficheiros: o `requirements-dev.txt` inclui o `requirements.txt` e junta-lhe o `pytest` e o `pdoc`. Um simples `pip install spade` deixa de fora o `greenlet`, e `import spade` falha com `ImportError`.

## Verificar a instalação

```bash
python -m traffic.mas.smoke
```

```bash
pytest
```

O primeiro comando põe dois agentes a trocar uma mensagem FIPA-ACL e só termina com código 0 se ela chegar intacta. Nenhum dos dois precisa de `spade run`.

O segundo corre os testes automáticos (394 à data da entrega), em 2 a 3,5 minutos. Quase todo esse tempo vai para meia dúzia de testes que correm cenários inteiros com agentes; a lógica dos protocolos testa-se em milissegundos. Para correr só um ficheiro ou um teste: `pytest tests/test_messages.py` ou `pytest tests/test_agents.py::test_cancel_ends_the_readings`.

## Correr as referências

```bash
python -m traffic.experiments.run_baseline scenarios/rush_hour.json
```

Corre o cenário com cada política de referência, cinco vezes por política, e escreve os eventos e as métricas em `results/`. As referências são os planos fixos do cenário e o max-pressure com informação perfeita, que lê as filas exatas do simulador e serve de limite superior para os agentes. Nas referências, os incidentes são tratados pela resposta convencional: alguém telefona ao fim de `conventional_response.report_after_s` segundos e um despachante central envia a unidade livre mais próxima (`traffic/policies/incidents.py`). Os veículos de emergência não têm agente: passam à frente das filas, mas num vermelho esperam `emergency_vehicles.red_crossing_s` segundos antes de atravessar com cuidado. Não usa agentes nem precisa de servidor XMPP. A mesma semente dá sempre os mesmos veículos, seja qual for a política, para os resultados serem comparáveis.

```bash
python -m traffic.experiments.tune_fixed_plan scenarios/rush_hour.json
```

Experimenta as divisões do verde com o mesmo ciclo. O plano `tuned` do cenário saiu daqui.

```bash
python -m traffic.experiments.tune_max_pressure scenarios/rush_hour.json
```

Experimenta margens de mudança e vermelhos máximos para o max-pressure. Os valores por omissão de `MaxPressureConfig` saíram daqui. Demora cerca de 3 minutos.

## Correr agentes

```bash
python -m traffic.experiments.run_agents scenarios/rush_hour.json --policy maxpressure
```

Corre o cenário com agentes SPADE, cinco vezes, e escreve os resultados em `results/`, no mesmo formato de `run_baseline`. Cada corrida da hora de ponta demora cerca de 20 s e escreve um registo de eventos de cerca de 90 MB, quase todo com as mensagens. Não precisa de `spade run`: se não houver servidor XMPP na porta 5222, arranca o embebido. Por isso, não corras duas destas experiências ao mesmo tempo na mesma porta: a segunda usaria o servidor da primeira, que desaparece quando esta acaba. Para as correr em paralelo, dá a cada uma a sua porta com `TRAFFIC_XMPP_PORT` (ver abaixo), ou deixa um `spade run` aberto noutro terminal, que todas partilham.

Políticas:

- `system`: o sistema completo. Além dos sensores e controladores max-pressure, os sensores relatam paragens suspeitas, os veículos ligados relatam os obstáculos que veem, os controladores verificam os incidentes e contratam um reboque por Contract Net, e não há resposta convencional. Os veículos de emergência pedem um corredor verde ao controlador de cada cruzamento à frente. Se dois corredores se cruzam, o controlador decide quem passa primeiro com um leilão de prioridade (VCG): cada ambulância licita a urgência da chamada e paga, em créditos da viagem, o atraso que impõe às outras. Os veículos ligados avisam o controlador do cruzamento seguinte de que se aproximam, e ele sugere-lhes que evitem as saídas bloqueadas ou quase cheias; segue a sugestão a fração `connected_vehicles.compliance` dos condutores. `system:strict` só confirma com fontes independentes, sem a regra da paragem persistente, e `system:noverify` confirma um incidente logo no primeiro relato. `system:nocorridor` deixa os veículos de emergência sem agente, como nas referências, e `system:fcfs` mantém os corredores mas resolve os conflitos por quem pediu primeiro, recusando o outro pedido, sem leilão. `system:bdi` acrescenta o gestor de incidentes da cidade, um agente BDI com os planos em AgentSpeak que decide para onde vão primeiro as unidades, questiona os incidentes mal corroborados e pede aos controladores que fechem os falsos alarmes. As variantes medem o que vale cada parte do sistema.
- `maxpressure` ou `maxpressure:<período>`: só os sensores e os controladores max-pressure. Os sensores enviam uma leitura a cada `período` segundos (1, se omitido). Um controlador sem leituras frescas segue o plano `tuned` do cenário. Os incidentes ficam para a resposta convencional.
- `fixed:<plano>`: o plano fixo dentro de um agente por cruzamento. Tem de dar exatamente o mesmo que `run_baseline` e serve para verificar a execução em passos sincronizados.

`--share` e `--compliance` substituem a fração de veículos ligados e a dos seus condutores que seguem as sugestões, e acrescentam-nas ao nome da pasta dos resultados:

```bash
python -m traffic.experiments.run_agents scenarios/event.json --policy system --compliance 0.3
```

O gestor de incidentes BDI mede-se contra o sistema sem ele, no cenário com um só reboque e quatro sensores avariados. O registo de eventos da segunda corrida tem o raciocínio do gestor (`manager_reasoning`, `manager_request`) e o que os controladores fizeram com os pedidos (`intervention`):

```bash
python -m traffic.experiments.run_agents scenarios/incident_stress.json --policy system --compliance 0 --seeds 1
```

```bash
python -m traffic.experiments.run_agents scenarios/incident_stress.json --policy system:bdi --compliance 0 --seeds 1
```

Num cenário com `controller_failures`, o controlador de cada cruzamento avariado sai da corrida no início da avaria e as mensagens que lhe enviam perdem-se. O semáforo não se apaga: o equipamento local segue o plano `tuned` até ao fim da avaria, e aí arranca um controlador novo, sem nada do que o anterior sabia (`traffic/sim/failures.py`). Nas referências, o cruzamento avariado segue o mesmo plano durante o mesmo tempo, para todas as políticas enfrentarem a mesma avaria.

Os agentes correm em passos sincronizados com o simulador (`traffic/mas/lockstep.py`; ver "Execução em passos sincronizados" em `docs/desenho.md`). Um agente novo segue este molde:

```python
from traffic.mas.lockstep import SimAgent, SteppedBehaviour


class MyAgent(SimAgent):
    class Act(SteppedBehaviour):
        async def step(self, now):
            while (msg := await self.receive()) is not None:
                ...  # tratar as mensagens que chegaram até agora
            await self.send(...)  # chega, no mínimo, no segundo seguinte
            self.sleep_until(now + 5)  # opcional: dormir até lá, ou até chegar correio

    async def setup(self):
        self.add_behaviour(self.Act(), template)
```

Nos agentes do sistema, a lógica dos protocolos fica numa classe à parte, sem SPADE, que recebe as mensagens já descodificadas e devolve as que quer enviar (`Outgoing`, em `traffic/agents/base.py`). O agente só a liga ao relógio. Assim, a lógica testa-se diretamente e em milissegundos, como em `tests/test_agents.py`. Os identificadores de conversa vêm de `ConversationIds` e não de `new_conversation_id`, que é aleatório e faria o registo de eventos mudar entre corridas com a mesma semente. `traffic/agents/sensor.py` é o exemplo mais curto.

Um script com agentes arranca-os dentro de `run_checked`, em vez de `spade.run`:

```python
from traffic.mas.runtime import run_checked


async def main():
    ...  # criar a Simulation e os agentes, arrancá-los e chamar sim.run(duração)


if __name__ == "__main__":
    run_checked(main, timeout=300)
```

O `spade.run` termina com código 0 mesmo quando `main` lança uma exceção, o que esconderia falhas nos scripts de cenários. Sem servidor XMPP, os agentes ficam à espera sem qualquer mensagem. O `run_checked` propaga a exceção, aceita um limite de tempo e escolhe o servidor: usa o que estiver à escuta na porta 5222 (por exemplo, `spade run` noutro terminal) e, se não houver nenhum, arranca o embebido.

A porta vem da variável de ambiente `TRAFFIC_XMPP_PORT` (5222 por omissão), e a porta entre servidores é essa mais 47 (`TRAFFIC_XMPP_SERVER_PORT`, se for preciso outra). Serve para quando a 5222 já está ocupada, por exemplo por um Prosody instalado no sistema: os agentes ligam-se a `localhost:5222`, chegam ao servidor errado e falham com erros de TLS ou `DisconnectedException`. Nesse caso:

```bash
export TRAFFIC_XMPP_PORT=5232
python -m traffic.mas.smoke
```

O servidor embebido do próprio SPADE só usa a 5222, por isso o `run_checked` arranca o pyjabber diretamente, na porta escolhida, e todos os agentes recebem `port=XMPP_CLIENT_PORT`. Ao arrancá-lo, corrige duas coisas do pyjabber que deixavam processos pendurados: calcula as senhas em threads em vez de num conjunto de processos, que ficavam órfãos com a porta aberta quando uma corrida era interrompida, e dá ao servidor no máximo 5 s para parar no fim, porque sem isso esperava para sempre que todos os clientes se desligassem. Para usar `spade run` com outra porta, arranca-o com `spade run --client_port <porta>` e exporta a mesma porta.

## A rede real da Boavista

Além da grelha, o simulador corre numa rede de ruas reais: a zona entre a Rotunda da Boavista e a FCUP, com os semáforos que o OpenStreetMap tem. Os agentes são os mesmos e não sabem em que rede estão.

```bash
python -m traffic.experiments.run_baseline scenarios/boavista_rush.json
```

```bash
python -m traffic.experiments.run_agents scenarios/boavista_incidente.json --policy system --seeds 1
```

```bash
python -m traffic.experiments.run_baseline scenarios/boavista_peoes.json
```

Os cenários são `boavista_rush` (hora de ponta, sem peões), `boavista_incidente` (a Avenida da Boavista bloqueada à entrada da Rotunda, sensores com ruído, um avariado e seis ambulâncias, sem peões) e `boavista_peoes` (a hora de ponta com peões). Os dois primeiros não têm peões, para se poderem comparar com os cenários da grelha.

A rede está em `scenarios/maps/boavista.json` e foi construída a partir de um download do OpenStreetMap (`boavista_osm.json`, © OpenStreetMap contributors, ODbL) e da lista dos semáforos verificados (`boavista_sites.json`):

```bash
python -m traffic.sim.osm scenarios/maps/boavista_osm.json scenarios/maps/boavista_sites.json -o scenarios/maps/boavista.json
```

O construtor (`traffic/sim/osm.py`) funde os nós de cada cruzamento num só, segue cada braço pela rua até ao cruzamento com semáforos seguinte, cria entradas e saídas onde a rua sai da área e divide as aproximações de cada cruzamento em dois grupos de fase pela direção: a rua principal num, as que a cruzam no outro. As vias têm o comprimento, o número de vias por sentido e a velocidade do OpenStreetMap, e as rotas são as mais rápidas em tempo de percurso. Na grelha, isso dá exatamente as mesmas rotas de antes. As entradas agrupam-se em portas (`norte`, `sul`, `nascente`, `poente` e `local`, as ruas residenciais), que a procura usa como usa os lados da grelha.

**Peões.** Com `"pedestrians": {"per_hour": N}` no cenário, cada passadeira com semáforo passa a ser um nó: os carros dos dois sentidos estão na fase `NS`, e a fase `EW` é a dos peões. No cenário ideal, todas as passadeiras têm um botão que funciona (no Porto, quase todas têm botão, mas poucos funcionam; `boavista_sites.json` guarda o que o OpenStreetMap diz de cada uma em `osm_kind`). Os peões chegam ao acaso, com um gerador próprio, por isso os carros de uma corrida são os mesmos com e sem peões. Carregam no botão e atravessam todos ao mesmo tempo, em paralelo, quando a fase deles fica verde. O controlador da passadeira é o mesmo agente dos cruzamentos: o botão diz-lhe quantos peões esperam, e cada um soma 1 à pressão da fase dos peões (`MaxPressureConfig.pedestrian_weight`). O vermelho máximo de 60 s garante que ninguém espera muito mais do que isso, e um corredor verde de uma ambulância passa à frente dos peões. Nas referências, o plano fixo dá o verde aos peões em cada ciclo, haja ou não alguém (os botões avariados), e `fixed_plan_tuned_button` só lho dá quando alguém carrega, depois de 20 s de verde para os carros. As métricas dos peões são `pedestrians`, `mean_pedestrian_wait_s`, `p95_pedestrian_wait_s`, `max_pedestrian_wait_s` e `button_presses`.

## Correr todos os cenários e criar outros

Os cenários simulam 35 min (hora de ponta e evento), 50 min (`emergencies`) ou 55 min (incidentes), sempre com 5 min iniciais de aquecimento, que ficam fora das métricas. Num Apple M4, uma corrida do sistema completo com uma semente leva 10 a 25 s nos cenários da Boavista, cerca de 20 s na `rush_hour` e cerca de 40 s nos outros, e as referências, com cinco sementes, levam 3 a 8 s por cenário. Para correr todos os cenários seguidos (cerca de 6 min e 1,4 GB em `results/`):

```bash
for s in scenarios/*.json; do
    python -m traffic.experiments.run_baseline "$s"
    python -m traffic.experiments.run_agents "$s" --policy system --seeds 1
done
```

Qualquer política corre em qualquer cenário. Um cenário novo faz-se copiando o mais parecido (`cp scenarios/incident.json scenarios/meu_cenario.json`) e mudando o `name`, que dá o nome à pasta dos resultados, e o que se quiser testar. O ficheiro é validado por `traffic/sim/scenario.py` quando é lido, e um campo em falta, um nome que não existe na rede ou um valor incoerente fazem o comando parar logo.

Campos obrigatórios:

| Campo | O que define |
|---|---|
| `name`, `description` | nome curto e descrição |
| `duration_s`, `warmup_s` | segundos simulados e segundos iniciais fora das métricas |
| `snapshot_every_s` | intervalo entre registos das filas (10 nos cenários dados) |
| `grid` ou `road_map` | uma grelha (`rows`, `cols`, `free_flow_s`, `capacity`, `saturation_veh_s`) ou um mapa (`"road_map": "maps/boavista.json"`) |
| `signals` | `min_green_s` e `clearance_s` |
| `fixed_plans` | planos fixos (`ns_green_s`, `ew_green_s`); tem de haver um `tuned`, que os agentes seguem sem leituras e os semáforos avariados também |
| `demand` | janelas (`start_s`, `end_s`, `flows`); cada fluxo tem `origin`, `destination`, `veh_per_hour` e, opcional, `group` |

Campos opcionais (sem eles, aquilo de que tratam não acontece):

| Campo | O que define |
|---|---|
| `incidents` | `link`, `start_s`, `severity` (1 corta a via, 0.5 metade do caudal) e `work_s`; precisam de `units` |
| `units` | reboques: `name` e `depot` |
| `conventional_response` | `report_after_s`: ao fim de quanto tempo alguém telefona, nas referências |
| `emergency_vehicles` | `red_crossing_s` e `vehicles` (`name`, `origin`, `destination`, `depart_s`, `urgency` de 1 a 3) |
| `sensors` | `noise_sd` e `faulty` (`link`, `false_report_every_s`) |
| `network` | `latency_s`, `jitter_s` e `loss` das mensagens entre agentes |
| `connected_vehicles` | `share`, `compliance`, `observe_s` e `max_detour_links` |
| `controller_failures` | `node`, `start_s` e `end_s` |
| `event_zone` | cruzamentos cujo tráfego as métricas mostram à parte |
| `pedestrians` | `per_hour`, só num mapa |

Na grelha, os cruzamentos são `I_<linha>_<coluna>`, os terminais `T_<lado>_<n>`, as vias `<de>><para>` e as portas da procura `north`, `south`, `east` e `west`. Na Boavista, as portas são `norte`, `sul`, `nascente`, `poente` e `local`. Para ver os nomes de um cenário:

```bash
python -c "from pathlib import Path; from traffic.sim.scenario import load_scenario; from traffic.sim.network import RoadNetwork; n = RoadNetwork(load_scenario(Path('scenarios/incident.json')).grid); print('portas:', sorted(n.gates)); print('cruzamentos:', sorted(n.intersections)); print('vias:', sorted(n.links))"
```

Se a procura mudar, afina de novo o plano `tuned` (cerca de 25 s) e copia a primeira linha, a melhor divisão do verde, para o plano:

```bash
python -m traffic.experiments.tune_fixed_plan scenarios/meu_cenario.json
```

## Reproduzir as tabelas do documento de desenho

```bash
python -m traffic.experiments list
```

```bash
python -m traffic.experiments run all
```

```bash
python -m traffic.experiments tables -o results/tabelas.md
```

O primeiro comando mostra as tabelas de `docs/desenho.md` e as configurações de cada uma. O segundo corre as que faltam, com as sementes 1 a 5, e retoma onde parou se for interrompido; demora cerca de 2 horas e meia, quase todas nas corridas com agentes. Em vez de `all`, pode receber os nomes das tabelas. O terceiro escreve as tabelas em Markdown. Cada linha pode mostrar a diferença emparelhada para outra, semente a semente, com o intervalo de 95%: a mesma semente dá os mesmos veículos a todas as políticas, por isso a comparação por semente é mais justa do que a das médias.

As métricas ficam em `results/experiments/<cenário>/<configuração>/seed_N/metrics.json`. Para não encher o disco, só a semente 1 das configurações que a demonstração reproduz guarda o registo de eventos.

## Ver uma corrida

```bash
python -m traffic.replay results/experiments/incident/fixed_tuned/seed_1 results/experiments/incident/agents_system/seed_1 -o demo/incident.html
```

Escreve uma página que reproduz as corridas dadas, uma ou duas, lado a lado e no mesmo relógio. Para comparar, usa a mesma semente nas duas. A página não precisa de servidor nem de internet: abre-se diretamente no browser e os dados vão dentro dela (cerca de 0,5 MB por corrida).

Para ver todos os cenários de uma vez:

```bash
python -m traffic.experiments.demo                          # os dez cenários, cerca de 6 min
python -m traffic.experiments.demo scenarios/event.json     # só os cenários dados
```

Em cada cenário corre a semente 1 do plano fixo afinado (`run_baseline`) e do sistema multiagente (`run_agents --policy system`; no `incident_stress`, `system:bdi --compliance 0`, para mostrar o gestor BDI) e escreve `demo/<cenário>.html` com as duas lado a lado. Os resultados vão para `results/demo/` (cerca de 1 GB, quase tudo registos de eventos), à parte dos outros comandos. Não repete as corridas cujos resultados já lá estão, por isso retoma onde parou.

O `run_agents` dá aos agentes nomes diferentes dos do `tables.py`, e os nomes entram nas sementes do ruído. Por isso a semente 1 destas páginas não é a corrida descrita em `docs/desenho.md` e nos slides (por exemplo, a cronologia da semente 1 do `incident`). Essa corrida vê-se com o comando de "Ver uma corrida", que usa as pastas de `results/experiments/`.

No mapa aparecem:

- cada veículo, na sua via, a circular ou no seu lugar da fila (os ligados a azul, os que mudaram de rota a ciano);
- a cor do sinal na linha de paragem e os sensores ao lado de cada uma;
- as mensagens entre agentes, a viajar do emissor ao destinatário com a cor do protocolo, e as perdidas;
- o incidente, a piscar enquanto ninguém sabe dele, os falsos alarmes e o reboque a caminho;
- as ambulâncias, os cruzamentos com corredor concedido e os controladores avariados.

A página abre numa **visita guiada**, que conta a corrida em passos: o acidente, os relatos, a confirmação, o concurso do reboque, a ambulância com corredor, os desvios, as avarias e o resultado. Cada passo leva o mapa ao sítio certo, segue a ambulância ou o carro de que fala, e para quando chega ao passo seguinte. Os passos saem do registo, por isso mudam com o cenário. "Explorar sozinho" fecha a visita.

A roda do rato aproxima, arrastar move o mapa e clicar num agente seleciona-o. O painel ao lado tem quatro separadores:

- **Acontecimentos:** a lista do que aconteceu; clicar salta para esse instante.
- **Mensagens:** as mensagens dos protocolos no último minuto, com o conteúdo.
- **Agente:** o estado do agente selecionado e as mensagens que trocou.
- **Conversa:** uma conversa FIPA (Contract Net, pedido de corredor, subscrição) como diagrama de sequência.

Por baixo do mapa há um gráfico ao longo da corrida: fila total, veículos na rede, atraso médio e mensagens por segundo. Num mapa com passadeiras, a página mostra também os peões à espera em todas as passadeiras e os que já atravessaram, e o gráfico ganha os peões à espera. A barra de espaço pausa, as setas andam 30 s (1 s com Shift) e as velocidades de 0,25× e 0,5× deixam seguir as mensagens.

Tudo vem do registo de eventos, como as métricas:

- **Veículos:** a posição vem de `vehicle_entered`, que o simulador escreve quando um veículo entra numa via. Um veículo percorre a via no tempo de fluxo livre e depois espera na fila, pela ordem de chegada, até entrar na via seguinte.
- **Mensagens:** o registo guarda o conteúdo de todas, menos as leituras dos sensores e os estados dos vizinhos, que são quase todas as mensagens de uma corrida. Destas, a página só sabe quem envia, a quem e quando.
- **Reboque:** é a única coisa reconstruída. A chegada é a hora em que a via fica livre menos o tempo de trabalho, e o caminho é um dos mais curtos. Nas referências, o reboque é o que o despachante escolheria. O mapa só mostra a viagem do reboque aos incidentes verdadeiros; as idas aos falsos alarmes aparecem nas mensagens.

## Notas sobre o SPADE

- Agentes no mesmo processo trocam mensagens diretamente pelo `Container`, sem passar pelo servidor XMPP, e o `Agent.dispatch` põe-nas na caixa do comportamento através de duas tarefas encadeadas. Por isso, as nossas mensagens passam pela rede simulada (`traffic/mas/netsim.py`), que lhes aplica a latência, a variação e as perdas do cenário e as entrega no segundo certo.
- Cria as mensagens com `encode` de `traffic/mas/messages.py`, lê-as com `decode` e filtra-as com `template_for`. Dentro de um protocolo FIPA, quem inicia dá um identificador à conversa e todas as mensagens têm de o levar em `thread`; `encode` recusa-as sem ele. Nos agentes do sistema, o identificador vem de `ConversationIds`, como se diz acima; o `new_conversation_id` só serve para scripts avulsos como o `smoke`. O módulo `spade.fipa_message` não serve na versão 4.1.4: `FIPAMessageBuilder` perde os metadados ao construir a mensagem e `FIPAMessageParser` lança `AttributeError` com uma mensagem normal.
- Define os metadados de um template com `Template(metadata={...})` ou `set_metadata`. A atribuição `template.metadata = {...}`, que aparece na secção 3.1 de `Spade.pdf`, é ignorada sem erro e o template passa a aceitar qualquer mensagem.
- Os protocolos de interação FIPA não vêm feitos: escrevemo-los nós, como máquinas de estados por conversa dentro de um `SteppedBehaviour`. O `FSMBehaviour` não serve, porque cada estado é um comportamento que o SPADE corre fora do relógio simulado.
- O `spade.run`, e portanto o `run_checked`, só pode ser chamado uma vez por processo.
- O SPADE-BDI corre o interpretador de AgentSpeak num `CyclicBehaviour`, fora do relógio simulado, e a sua ação `.send` só envia mensagens com a performativa `BDI`. O gestor de incidentes usa o mesmo interpretador (python-agentspeak, que vem com o SPADE-BDI) através de `traffic/mas/bdi.py`, que o corre por passos dentro de um `SteppedBehaviour`, guarda as crenças por ordem fixa (num `set`, a ordem mudaria de processo para processo) e deixa os planos agir por ações em Python que enviam FIPA-ACL. Num `.asl`, `end`, `if`, `else`, `while`, `for`, `begin`, `include`, `div` e `mod` são palavras reservadas e não servem de átomo.
- Os scripts precisam de `if __name__ == "__main__":`. O servidor embebido arranca subprocessos e, sem esta guarda, o script volta a correr em cada um deles e a execução falha.

## Estrutura

```text
traffic/                 código do sistema
  sim/                   o ambiente: não é um agente e nenhum agente o recebe
    network.py           rede viária: grelha ou mapa de ruas reais, com passadeiras
    osm.py               constrói um mapa a partir do OpenStreetMap
    demand.py            procura: viagens reproduzíveis por semente e rotas das emergências
    world.py             simulador de tráfego
    failures.py          avarias dos controladores e o plano de recurso dos semáforos
    scenario.py          leitura e validação de cenários
    metrics.py           registo de eventos e métricas
  policies/              políticas de referência, que leem e mudam o simulador diretamente
    fixed_plan.py        plano fixo de semáforos
    max_pressure.py      regra de max-pressure e a sua versão com informação perfeita
    incidents.py         unidades e resposta convencional (telefone e despachante)
  mas/                   a base dos agentes
    lockstep.py          relógio comum aos agentes e ao simulador
    netsim.py            rede simulada: latência, variação e perdas das mensagens
    messages.py          esquemas das mensagens FIPA-ACL
    views.py             o que cada agente pode ver e mudar no mundo
    runtime.py           arranque com deteção de falhas
    smoke.py             verificação do ambiente
    bdi.py               interpretador de AgentSpeak (o do SPADE-BDI) no relógio simulado
  agents/                agentes SPADE
    base.py              mensagens a enviar e identificadores de conversa
    sensor.py            sensor de via: leituras (FIPA-Subscribe) e suspeitas
    controller.py        controlador de cruzamento: max-pressure, verificação, contratos, corredores e sugestões
    verification.py      verificação de incidentes com reputação das fontes
    contracts.py         Contract Net, lado de quem inicia
    unit.py              unidade de resposta (reboque), lado de quem licita
    vehicle.py           veículo ligado e a frota que os liga e desliga
    advice.py            sugestões de rota, lado do controlador
    emergency.py         veículo de emergência: pede o corredor (FIPA-Request) e licita a urgência
    corridors.py         corredores verdes e leilão de prioridade, lado do controlador
    fixed_controller.py  plano fixo dentro de um agente, para verificação
    hotline.py           chamadas telefónicas do público (ambiente, não sistema)
    incident_manager.py  gestor de incidentes da cidade, agente BDI: crenças a partir das mensagens, ações e protocolos
    incident_manager.asl os planos do gestor, em AgentSpeak: crenças, regras, desejos e intenções
  experiments/           correr os cenários e avaliar
    run_baseline.py      corre as políticas de referência num cenário
    run_agents.py        corre um cenário com agentes
    demo.py              corre cada cenário com uma semente e escreve a sua página do visualizador
    tune_fixed_plan.py   procura a melhor divisão do verde
    tune_max_pressure.py procura a melhor margem e o melhor vermelho máximo
    tables.py            corre as experiências do documento e escreve as tabelas (`python -m traffic.experiments`)
  replay/                página que reproduz uma ou duas corridas (`python -m traffic.replay`)
    page.py              extrai os dados do registo de eventos e escreve a página
    template.html        a página, sem os dados
tests/                   testes automáticos (`support.py`: caminhos e `run_python`, comuns aos testes)
scenarios/               definição dos cenários de teste
  rush_hour.json         hora de ponta direcional, sem incidentes
  incident.json          bloqueio de uma via central, sensores com ruído e um avariado, seis ambulâncias
  incident_stress.json   o mesmo, com um só reboque e quatro sensores avariados
  incident_loss.json     o mesmo incidente, com 5% de mensagens perdidas
  emergencies.json       cinco pares de ambulâncias que chegam juntas ao mesmo cruzamento, com urgências diferentes, para medir o leilão de prioridade
  event.json             pico de chegadas a um evento junto a T_east_2, sobre tráfego de fundo, e quatro ambulâncias
  event_stress.json      o mesmo, com 5% de mensagens perdidas e o controlador de I_2_3, à entrada do cruzamento do evento, avariado durante 10 min
  boavista_rush.json     hora de ponta na rede real da Boavista, sem peões
  boavista_incidente.json  a Avenida da Boavista bloqueada à entrada da Rotunda, sensores com ruído e um avariado, seis ambulâncias
  boavista_peoes.json    a hora de ponta da Boavista com peões nas passadeiras com botão
  maps/                  a rede da Boavista, o download do OpenStreetMap e a lista dos semáforos
docs/                    documentação de desenho (desenho.md) e apresentação em PDF (slides_PL2_WG05.pdf, exportada do Google Slides)
  api/                   documentação da API, gerada pelo pdoc a partir das docstrings
results/                 resultados das simulações (gerado, fora do git)
demo/                    páginas de reprodução (geradas, fora do git)
```

Nem `sim`, nem `policies`, nem `mas` importam os agentes. Os agentes chegam ao mundo só pelas vistas de `mas/views.py`, e `experiments` junta tudo.

## Convenções

- Código, nomes e docstrings em inglês, com docstrings no estilo Google.
- A documentação da API está em `docs/api` (abra `docs/api/index.html`). Para a gerar de novo depois de mudar o código: `rm -rf docs/api && PYTHONHASHSEED=0 pdoc ./traffic -o docs/api`.
