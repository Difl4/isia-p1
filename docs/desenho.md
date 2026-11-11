# Desenho do sistema

Documento de trabalho do grupo, organizado pelas fases da metodologia Gaia (Zambonelli, Jennings e Wooldridge, 2003). O enunciado pede que estas escolhas sejam justificadas e entrem na apresentação final.

**Estado:** a análise, os esquemas de mensagens e as decisões abaixo são uma proposta por validar pelo grupo. Do que aqui se descreve, só existem em código o simulador, os planos fixos, as métricas e os esquemas de mensagens. Os agentes ficam para a fase seguinte.

## Decisões

As sete primeiras linhas são as que o enunciado deixa ao grupo. As restantes resultam do tema.

| Decisão | Proposta | Justificação e alternativas |
|---|---|---|
| Normas do sistema | As regras R1 a R7 da secção "Regras organizacionais" | Sem despachante central e com prioridade às emergências, como pede o tema. O verde mínimo e a limpeza entre fases valem para qualquer política. |
| Granularidade dos agentes | Grelha 5×5 com um controlador por cruzamento, sensores por entrada, 20 a 50 veículos ligados como agentes e o resto da procura como fluxos no simulador. Durante o desenvolvimento usamos uma grelha de 2×2 ou 3×3. | Um agente por veículo dá milhares de agentes sem ganho para a coordenação. Medimos 300 agentes sem lógica a trocar 1500 mensagens/s com latência p95 de 0,6 ms e arranque de 14,7 s; com 100, o arranque foi de 1,8 s. A 5×5 dá cerca de 150 a 180 agentes, abaixo do que medimos, e tem 9 cruzamentos interiores, com quatro vizinhos, contra 4 na 4×4. A 6×6 teria 16, mas cerca de 230 agentes, já perto do limite medido e com agentes mais pesados do que os do teste. Se o número de agentes apertar, um sensor por cruzamento a cobrir as quatro entradas reduz os sensores de 100 para 25. |
| Esquemas de mensagens | JSON no corpo; `performative`, `protocol`, `ontology`, `schema` e `reply-by` nos metadados; `thread` como `conversation-id` do FIPA, obrigatório dentro de um protocolo | Os metadados permitem filtrar com templates sem abrir o corpo. Só as mensagens que transportam observações têm `confidence`: num pedido de propostas não teria significado. |
| Mecanismos de negociação ou de mercado | Contract Net para atribuir reboques e equipas, com o tempo estimado de chegada como lance | É um leilão reverso de primeiro preço. As unidades são da cidade e não ganham nada em mentir, por isso não precisamos de um mecanismo à prova de manipulação como o VCG. Se aparecer um cenário com unidades concorrentes, esta hipótese cai. |
| Verificação e confiança | Incidente confirmado com pelo menos 2 fontes independentes numa janela temporal; voto pesado pela reputação de cada fonte, atualizada quando a confirmação se revela certa ou errada | Exigir mais fontes reduz falsos alarmes e atrasa a resposta. É um compromisso que os cenários devem medir, variando o limiar. |
| Protocolos de interação | FIPA-Subscribe (leituras), FIPA-Request (corredor de emergência), FIPA-Contract-Net (unidades), `inform` simples (estado dos vizinhos, avisos), como máquinas de estados por conversa dentro de comportamentos por passos | São os protocolos dados nas aulas. O SPADE não os traz feitos. Seguimos as especificações em `FIPA.pdf`, incluindo o cancelamento e o `not-understood`. O `FSMBehaviour` não serve: cada estado é um comportamento que o SPADE corre por conta própria, fora do relógio simulado. |
| Tratamento de falhas | Ver "Modos de falha" | |
| Controlo dos sinais | Max-pressure com informação dos vizinhos: verde para a fase com maior diferença entre filas de entrada e de saída (Varaiya, 2013) | Só precisa de dados locais e dos vizinhos diretos, o que encaixa na regra R1. A alternativa, negociar o verde entre cruzamentos, gasta mais mensagens; não a experimentámos. |
| Modelo de tráfego e rede viária | Modelo de filas próprio, numa grelha, sem SUMO | Em 13 dias, integrar o SUMO custaria mais do que o que traria. O modelo reproduz o que o tema pede: filas, bloqueio dos cruzamentos a montante e propagação pelos corredores vizinhos. |
| Tempo simulado | Passos sincronizados: em cada segundo simulado, entregar as mensagens, deixar decidir cada agente e só depois avançar o simulador. Ver "Execução em passos sincronizados". | A alternativa era um relógio acelerado, com os agentes a reagir quando pudessem. Seria mais natural no SPADE, mas os resultados mudariam com a carga do computador, e precisamos de os comparar com o plano fixo, que é exatamente reprodutível. Cada corrida também levaria minutos reais, e os atrasos e as perdas de mensagens só se simulariam por aproximação. |
| Veículos de emergência | Agentes próprios | Negoceiam o corredor cruzamento a cruzamento, o que um fluxo do simulador não consegue fazer. |

## Análise

Propomos uma só organização com duas suborganizações pouco acopladas: o controlo de sinais, que corre sempre, e a resposta a incidentes, que só atua quando há um incidente confirmado. Ligam-se pelo anúncio de incidente.

### Modelo do ambiente

```text
reads   queue[l]       // fila na linha de paragem da via l
        occupancy[l]   // veículos na via l
        position[v]    // via onde está o veículo v
        blockage[l]    // incidente na via l, observável só no local e com ruído
        crossing[n]    // veículo de emergência a atravessar o cruzamento n
changes signal[n]      // fase do cruzamento n
        route[v]       // resto da rota do veículo v
        blockage[l]    // só uma unidade no local o remove
```

Nem todos os recursos estão acessíveis a todos os papéis. `queue[l]` e `occupancy[l]` só se leem por um sensor dessa via, com ruído, e `crossing[n]` só pelo controlador de `n`. `signal[n]` só o muda o controlador de `n`, e `route[v]` só o próprio veículo. Quem precisa de um valor a que não tem acesso pede-o a quem o tem, e é daí que nascem as interações.

O ambiente tem dinâmica própria. A procura chega de forma aleatória (processo de Poisson em cada terminal). Cada via é percorrida em 25 s, leva até 40 veículos e escoa 0,5 veículos/s com verde, em fila única. Um veículo só avança se houver espaço na via seguinte, portanto as filas propagam-se para trás. Cada mudança de fase obriga a 3 s de vermelho em todas as direções, e cada fase dura pelo menos 10 s.

O artigo do Gaia recomenda tratar um simples fornecedor de dados como recurso. Os sensores seriam, por esse critério, parte do ambiente. Fazemos deles agentes porque decidem localmente quando suspeitam de um incidente e gerem as suas subscrições, e porque o tema os trata assim.

A classe `World` tem o estado global porque representa a cidade física. Não toma decisões de tráfego, e os agentes só a podem consultar pela vista local do seu papel. As métricas saem do registo de eventos, fora do alcance dos agentes.

### Papéis preliminares

Notação do Gaia: `.` sequência, `|` alternativa, `[x]` opcional, `ω` repetição sem fim.

```text
MEDIÇÃO
  Descrição:      mede as vias que cobre e informa quem subscreveu.
  Protocolos:     SubscreverLeituras, RelatarIncidente
  Atividades:     Medir, Suspeitar
  Permissões:     reads queue[l], occupancy[l], só das vias cobertas
  Vivacidade:     MEDIÇÃO = AceitarSubscrição . (Medir . EnviarLeitura . [RelatarIncidente])ω
  Segurança:      cada leitura indica a confiança; só relata vias cobertas

CONTROLO_SINAIS
  Descrição:      escolhe a fase do seu cruzamento.
  Protocolos:     SubscreverLeituras, TrocarEstado, PedirCorredor (parceiro)
  Atividades:     CalcularPressão, AplicarFase, RecuarParaPlanoFixo
  Permissões:     reads crossing[n]; changes signal[n], só do próprio cruzamento
  Vivacidade:     CONTROLO_SINAIS = (TrocarEstado . CalcularPressão . AplicarFase)ω
  Segurança:      verde mínimo e limpeza entre fases respeitados sempre;
                  todo o corredor aceite termina em conclusão ou falha comunicada

VERIFICAÇÃO_INCIDENTES
  Descrição:      junta relatos de uma zona e decide se há incidente.
  Protocolos:     RelatarIncidente (parceiro), AnunciarIncidente
  Atividades:     Corroborar, AtualizarReputação
  Vivacidade:     VERIFICAÇÃO_INCIDENTES = (ReceberRelato . Corroborar . [AnunciarIncidente])ω
  Segurança:      nunca confirma com menos de 2 fontes independentes

GESTÃO_CONTRATOS
  Descrição:      contrata a unidade para um incidente confirmado.
  Protocolos:     ContratarUnidade
  Atividades:     EscolherProposta
  Vivacidade:     GESTÃO_CONTRATOS = Anunciar . ReceberPropostas . Adjudicar . AguardarConclusão
  Segurança:      no máximo uma unidade adjudicada por incidente

RESPOSTA_INCIDENTE
  Descrição:      desloca-se ao local e resolve o incidente.
  Protocolos:     ContratarUnidade (parceiro)
  Atividades:     EstimarChegada, Deslocar, Resolver
  Permissões:     reads position[self]; changes blockage[l], só no local
  Vivacidade:     RESPOSTA_INCIDENTE = (ResponderAnúncio . [Deslocar . Resolver . Concluir])ω
  Segurança:      uma tarefa de cada vez; só licita o que consegue fazer

VIAGEM_LIGADA
  Descrição:      faz a viagem, relata o que observa e avalia sugestões de rota.
  Protocolos:     AconselharRota (parceiro), RelatarIncidente
  Atividades:     AvaliarSugestão, MudarRota
  Permissões:     reads position[self]; changes route[self]
  Vivacidade:     VIAGEM_LIGADA = (Avançar . [AvaliarSugestão . MudarRota] . [RelatarIncidente])ω
  Segurança:      só relata a via onde está

ACONSELHAMENTO_ROTAS
  Descrição:      sugere aos veículos próximos que evitem vias afetadas.
  Protocolos:     AconselharRota
  Vivacidade:     ACONSELHAMENTO_ROTAS = (DetetarCongestionamento . AconselharRota)ω
  Segurança:      só informa os veículos da sua zona; a sugestão não obriga

TRÂNSITO_EMERGÊNCIA
  Descrição:      pede passagem cruzamento a cruzamento.
  Protocolos:     PedirCorredor
  Permissões:     reads position[self]; changes route[self]
  Vivacidade:     TRÂNSITO_EMERGÊNCIA = (PedirCorredor . Atravessar)ω
  Segurança:      cancela o pedido se deixar de passar por esse cruzamento
```

### Interações preliminares

| Protocolo | Iniciador | Parceiro | Entradas | Saídas | Descrição |
|---|---|---|---|---|---|
| SubscreverLeituras | CONTROLO_SINAIS | MEDIÇÃO | vias, período | aceitação ou recusa; leituras periódicas ou falha | FIPA-Subscribe |
| TrocarEstado | CONTROLO_SINAIS | CONTROLO_SINAIS vizinho | fase, modo, filas de entrada | o mesmo do vizinho | `inform` periódico; serve também de sinal de vida |
| RelatarIncidente | MEDIÇÃO, VIAGEM_LIGADA | VERIFICAÇÃO_INCIDENTES | via, tipo, confiança | nenhuma | `inform`, por confirmar |
| AnunciarIncidente | VERIFICAÇÃO_INCIDENTES | CONTROLO_SINAIS e ACONSELHAMENTO_ROTAS próximos, GESTÃO_CONTRATOS | incidente, via, fontes | nenhuma | `inform` depois da corroboração |
| ContratarUnidade | GESTÃO_CONTRATOS | RESPOSTA_INCIDENTE | incidente, via, capacidade, prazo | lances ou recusas; conclusão ou falha | FIPA-Contract-Net |
| PedirCorredor | TRÂNSITO_EMERGÊNCIA | CONTROLO_SINAIS seguinte | veículo, via de entrada, chegada prevista | concessão ou recusa; conclusão ou falha | FIPA-Request |
| AconselharRota | ACONSELHAMENTO_ROTAS | VIAGEM_LIGADA | vias a evitar, motivo | nenhuma | `inform`, sem obrigação |

Nos três protocolos FIPA, quem inicia pode cancelar a qualquer momento, e qualquer parte pode responder `not-understood`.

### Regras organizacionais

- **R1, sem despachante.** Nenhum agente recebe o estado de toda a rede nem dá ordens a quem não é seu vizinho ou parceiro de protocolo. A regra aplica-se também à descoberta: não há diretório central, e cada agente conhece os vizinhos pela topologia e as unidades pela configuração.
- **R2, prioridade de emergência.** Enquanto um corredor estiver ativo, o pedido prevalece sobre a decisão de max-pressure desse cruzamento.
- **R3, segurança dos sinais.** Nem a R2 dispensa o verde mínimo e a limpeza entre fases. O simulador impõe esta regra a qualquer política.
- **R4, autonomia local.** Só o controlador de `n` muda `signal[n]`.
- **R5, verificar antes de gastar.** `ContratarUnidade` só começa depois de `AnunciarIncidente` para esse incidente.
- **R6, sugestões não obrigam.** Um veículo pode ignorar `AconselharRota`.
- **R7, sem duplicação.** Cada incidente tem no máximo uma unidade adjudicada em cada momento, e só se reabre o contrato se ela falhar.

## Desenho arquitetural

### Execução em passos sincronizados

Os agentes são agentes SPADE, mas vivem no relógio do simulador (`traffic/lockstep.py`). Cada segundo simulado tem três fases:

1. **Entregar.** A rede simulada põe nas caixas de correio as mensagens cuja hora de entrega chegou.
2. **Decidir.** Cada comportamento que está acordado, ou que recebeu correio, corre uma vez, sempre pela mesma ordem.
3. **Avançar.** As mensagens enviadas nesse segundo recebem a hora de entrega, ou perdem-se, e o simulador avança um segundo.

Uma mensagem enviada no segundo `t` só chega em `t + 1` ou depois. Por isso nenhum agente reage, no mesmo segundo, ao que outro fez nele, e a ordem das decisões não muda nenhum resultado. A ordem fixa só serve para o registo de eventos sair igual de corrida para corrida. Com a mesma semente, uma corrida é exatamente reprodutível.

O relógio faz parte do ambiente, como o simulador: não decide nada e não passa informação entre agentes, por isso não é um despachante e não fere a regra R1. Os agentes continuam a decidir sozinhos e só falam com quem escolhem.

As peças são estas:

- **`SimAgent` e `SteppedBehaviour`.** Um agente do sistema herda de `SimAgent` e só pode ter comportamentos `SteppedBehaviour`, que implementam `step(now)`. Um comportamento normal do SPADE correria e enviaria mensagens fora do relógio, por isso é recusado. Quem não tem nada para fazer durante uns segundos chama `sleep_until`, e o relógio só o acorda mais cedo se lhe chegar uma mensagem.
- **Rede simulada** (`traffic/netsim.py`). Substitui a entrega do SPADE, que entre agentes do mesmo processo é imediata. Aplica a latência mínima de 1 s, uma variação aleatória (`jitter_s`) e perdas (`loss`), configuradas em cada cenário e tiradas de um gerador com a semente da corrida. Uma mensagem para um agente avariado ou inexistente perde-se. Cada envio fica no registo de eventos, o que dá a métrica de mensagens por veículo e alimenta a visualização.
- **Vistas locais** (`traffic/views.py`). Um agente nunca recebe o `World`, só a parte a que o seu papel dá acesso. Por agora existe a do controlador, que só lê e muda o sinal do seu cruzamento (regra R4).
- **Avarias.** `Simulation.disable` tira um agente da simulação: os seus comportamentos deixam de correr e as mensagens para ele perdem-se.
- **Falhas do código.** Uma exceção dentro de um agente pára a corrida com o erro original, e um agente que não termine o seu passo em 30 s reais pára-a com o nome do agente.

Para verificar o mecanismo, `traffic/agents/fixed_controller.py` põe o plano fixo dentro de agentes, um por cruzamento. Na hora de ponta, com as 5 sementes, o registo de eventos é igual, evento a evento, ao do plano fixo sem agentes, e um teste automático confirma-o numa grelha 2×2.

Medimos o custo com 175 agentes na grelha 5×5: 25 controladores, 100 sensores com uma leitura a cada 5 s e 50 veículos que acordam todos os segundos. A hora de ponta (2100 s simulados e 42 000 mensagens) correu em 8,3 s, mais 4,4 s de arranque, ou seja, cerca de 4 ms por segundo simulado. Estes agentes quase não tinham lógica, mas sobra margem para a dos reais.

### Estrutura organizacional

Por fazer na fase seguinte.

## Desenho detalhado

### Agentes

| Agente | Papéis | Perceção | Ações |
|---|---|---|---|
| Controlador de cruzamento | CONTROLO_SINAIS, VERIFICAÇÃO_INCIDENTES, GESTÃO_CONTRATOS, ACONSELHAMENTO_ROTAS | Leituras, estado dos vizinhos, relatos, pedidos de corredor, passagem de veículos de emergência | Mudar a fase, anunciar incidentes, contratar unidades, sugerir rotas |
| Sensor de via | MEDIÇÃO | Fila e ocupação das vias cobertas, com ruído | Enviar leituras, relatar suspeitas |
| Veículo ligado | VIAGEM_LIGADA | A própria via, sugestões recebidas | Mudar a rota, relatar incidentes |
| Veículo de emergência | TRÂNSITO_EMERGÊNCIA | A própria via, respostas ao pedido | Pedir e libertar corredores |
| Unidade especializada (reboque, equipa de incidente) | RESPOSTA_INCIDENTE | A própria posição, anúncios, o local do incidente | Licitar, deslocar-se, resolver |

Juntar quatro papéis no controlador evita mais agentes e mensagens internas, e o Gaia aceita-o. O custo é que uma avaria do controlador leva os quatro consigo, e por isso os vizinhos têm de poder assumir a verificação na zona. Falta decidir como.

### Serviços

Por fazer na fase seguinte.

### Esquemas de mensagens

Implementados em `traffic/messages.py`, seguindo as especificações em `FIPA.pdf`. Todos os corpos levam `sim_time`, `ttl_s`, `msg_id` e `reply_by`. O `ttl_s` deixa descartar conteúdo velho e o `msg_id` deixa descartar duplicados depois de uma repetição.

| Mensagem | Performativa | Protocolo | Emissor → recetor | Conteúdo |
|---|---|---|---|---|
| `ReadingSubscription` | subscribe | fipa-subscribe | controlador → sensor | `links`, `period_s` |
| `SubscriptionAgreed` | agree | fipa-subscribe | sensor → controlador | |
| `SubscriptionRefused` | refuse | fipa-subscribe | sensor → controlador | `reason` |
| `SensorReading` | inform (result) | fipa-subscribe | sensor → controlador | `link`, `queue`, `occupancy`, `confidence` |
| `SubscriptionFailed` | failure | fipa-subscribe | sensor → controlador | `reason` |
| `SubscriptionCancel` | cancel | fipa-subscribe | controlador → sensor | |
| `SubscriptionCancelled` | inform (done) | fipa-subscribe | sensor → controlador | |
| `CallForProposals` | cfp | fipa-contract-net | controlador → unidades | `incident_id`, `link`, `capability`; `reply_by` obrigatório |
| `Proposal` | propose | fipa-contract-net | unidade → controlador | `incident_id`, `eta_s` |
| `ProposalDeclined` | refuse | fipa-contract-net | unidade → controlador | `incident_id`, `reason` |
| `ProposalAccepted` | accept-proposal | fipa-contract-net | controlador → unidade | `incident_id` |
| `ProposalRejected` | reject-proposal | fipa-contract-net | controlador → unidade | `incident_id`, `reason` |
| `TaskDone` | inform (done) | fipa-contract-net | unidade → controlador | `incident_id` |
| `TaskFailed` | failure | fipa-contract-net | unidade → controlador | `incident_id`, `reason` |
| `TaskCancel` | cancel | fipa-contract-net | controlador → unidade | `incident_id` |
| `TaskCancelled` | inform (done) | fipa-contract-net | unidade → controlador | `incident_id` |
| `CorridorRequest` | request | fipa-request | emergência → controlador | `vehicle`, `from_link`, `eta_s` |
| `CorridorGranted` | agree | fipa-request | controlador → emergência | `vehicle`, `green_at` |
| `CorridorRefused` | refuse | fipa-request | controlador → emergência | `vehicle`, `reason` |
| `CorridorDone` | inform (done) | fipa-request | controlador → emergência | `vehicle` |
| `CorridorFailed` | failure | fipa-request | controlador → emergência | `vehicle`, `reason` |
| `CorridorCancel` | cancel | fipa-request | emergência → controlador | `vehicle` |
| `CorridorCancelled` | inform (done) | fipa-request | controlador → emergência | `vehicle` |
| `NeighbourState` | inform | | controlador → vizinhos | `node`, `phase`, `mode`, `queues` |
| `IncidentReport` | inform | | sensor ou veículo → controlador | `link`, `kind`, `confidence` |
| `IncidentConfirmed` | inform | | controlador → vizinhos | `incident_id`, `link`, `kind`, `sources` |
| `IncidentCleared` | inform | | controlador → vizinhos | `incident_id`, `link` |
| `RouteAdvice` | inform | | controlador → veículos | `avoid_links`, `reason` |
| `NotUnderstood` | not-understood | o da mensagem recebida | qualquer → remetente | `reason` |

"Inform (done)" e "inform (result)" são as variantes `inform-done` e `inform-result` dos diagramas FIPA. Em ACL, ambas têm a performativa `inform`.

Como isto cumpre as especificações:

- **Identificação da conversa.** O FIPA exige um `conversation-id` único, atribuído por quem inicia e presente em todas as mensagens. No SPADE, esse parâmetro é o `thread`, e `encode` recusa uma mensagem de protocolo sem ele. Num Contract Net, todas as unidades usam o mesmo identificador e distinguem-se pelo remetente.
- **Fim do corredor.** Num FIPA-Request, só quem aceitou pode concluir o pedido, por isso é o controlador que envia `CorridorDone` quando vê o veículo atravessar. Se o veículo não chegar a tempo, envia `CorridorFailed`, e o corredor não fica preso. O `CorridorCancel` serve só para o veículo que muda de rota: usá-lo também na passagem normal transformaria uma exceção do protocolo no caso habitual.
- **Prazos.** O prazo dos lances vai no parâmetro `reply-by`, como pede a especificação do Contract Net. É a nossa única diferença em relação ao FIPA: o valor está em segundos simulados, não numa data, porque os agentes correm em tempo simulado.
- **Lances.** Um lance aceite compromete a unidade. Um lance que chegue depois do prazo é rejeitado com o motivo no `reason`.
- **Ordem das leituras.** O FIPA-Subscribe pressupõe que as leituras chegam por ordem. Com variação no atraso (`jitter_s`), isso pode falhar, e o controlador tem de usar o `sim_time` para ignorar uma leitura mais antiga do que a última.
- **Mensagens fora de protocolo.** São `inform` isolados, sem parâmetro `protocol` e sem conversa. O FIPA-ACL permite-o, por isso não inventamos um nome de protocolo para estes casos.

Não há mensagem de sinal de vida: o `NeighbourState` periódico já cumpre essa função, e assim poupam-se mensagens.

### Protocolos de interação

Por fazer na fase seguinte.

## Modos de falha

Proposta, ainda por implementar.

| Falha | Como é detetada | Reação do sistema |
|---|---|---|
| Controlador avariado | Os vizinhos deixam de receber `NeighbourState` durante 3 períodos | O cruzamento fica no plano fixo e os vizinhos deixam de contar com ele no cálculo da pressão |
| Sensor silencioso | O controlador deixa de receber leituras | O controlador usa a última leitura enquanto o `ttl_s` for válido e depois a estimativa pelos vizinhos |
| Sensor com leituras erradas | As suas suspeitas não são corroboradas | A reputação desce e o voto dele pesa menos |
| Mensagem perdida | Falta de resposta no prazo | Repetir com o mesmo `msg_id`, um número limitado de vezes |
| Nenhuma unidade licita | O prazo de `CallForProposals` passa sem propostas | Repetir o anúncio mais tarde, com área maior |
| Unidade falha a meio | `TaskFailed` ou tempo excedido | Reabrir o Contract Net (regra R7) |
| Corredor sem resposta | `CorridorRequest` sem resposta no prazo | O veículo repete e segue pelas regras normais, se for preciso |
| Corredor não usado | O veículo aceite não atravessa no tempo previsto | O controlador envia `CorridorFailed` e retoma a decisão normal |
| Mensagem incompreensível | `decode` rejeita o esquema ou o conteúdo | Responder `not-understood` na mesma conversa, que pode terminar a interação |

## Avaliação

### Métricas

Calculadas em `traffic/metrics.py` a partir do registo de eventos, sem contar os veículos que partem no aquecimento de 300 s.

| Métrica | Em que nos ajuda | Estado |
|---|---|---|
| Tempo de viagem (média e p95) e atraso médio | Efeito global | Implementada |
| Atraso por lado de origem | Quem ganha e quem perde com cada política | Implementada |
| Débito, filas e fila máxima por via | Congestionamento | Implementada |
| Veículos por terminar | Evita médias enganadoras, por excluírem os mais lentos | Implementada |
| Maior paragem sem chegadas | Deteta bloqueio permanente | Implementada |
| Tempo do veículo de emergência | Prioridade | Por implementar |
| Tempo de deteção, falsos alarmes, tempo até resolver | Incidentes | Por implementar |
| Atraso nos corredores vizinhos | Efeito do desvio de rotas | Por implementar |
| Mensagens por veículo | Custo da coordenação | Por implementar |

### Cenários

O enunciado exige pelo menos três cenários contrastantes.

| Cenário | O que testa | Parâmetros | Compara com | Estado |
|---|---|---|---|---|
| Hora de ponta direcional (`rush_hour`) | Adaptação dos sinais | 700 veículos/h por terminal de oeste para este durante 15 min, 150 nos outros sentidos | Plano fixo igual e afinado | Procura e referências prontas |
| Incidente com sensores ruidosos e ambulância | Verificação, Contract Net, prioridade | Via bloqueada, ruído e sensor avariado, ambulância a atravessar | Sem verificação; sem corredor | Por implementar |
| Evento com picos, perdas e controlador avariado | Efeito do desvio nos corredores vizinhos e robustez | Pico num só destino, mensagens perdidas, um controlador desligado | Adesão de 0%, 30% e 100% às sugestões | Por implementar |

### Resultados de referência

Hora de ponta na grelha 5×5, 5 corridas por plano, com a mesma procura em cada semente. Um ciclo de 60 s em ambos os planos.

| Métrica | Plano igual (27 s + 27 s) | Plano afinado (NS 18 s, EW 36 s) |
|---|---:|---:|
| Atraso médio (s) | 167,4 ± 13,7 | 100,1 ± 4,2 |
| Atraso de quem vem de oeste (s) | 212,7 ± 20,3 | 88,8 ± 6,1 |
| Atraso de quem vem de norte (s) | 113,9 ± 7,8 | 142,2 ± 3,1 |
| Tempo de viagem médio (s) | 357,0 ± 13,6 | 289,7 ± 4,3 |
| Tempo de viagem p95 (s) | 546,0 ± 43,2 | 393,8 ± 7,7 |
| Fila total média (veículos) | 183,3 ± 16,8 | 112,2 ± 7,2 |
| Fila máxima numa via (veículos) | 38,8 ± 2,7 | 16,0 ± 2,8 |
| Veículos por terminar | 0 | 0 |

Daqui tiramos a principal consequência para a avaliação. Só com a divisão do verde afinada, o atraso desce 40%, à custa de quem atravessa a norte-sul, cujo atraso sobe 25%. Um sistema adaptativo tem de ser comparado também com o plano afinado: ganhar só ao plano igual provaria pouco, porque um técnico que conhecesse a procura conseguia esse ganho sem agentes. O argumento a favor dos agentes é adaptar-se ao que o plano afinado não previu, como incidentes e picos, e é isso que os outros dois cenários têm de mostrar.

O plano afinado saiu de uma varredura com as sementes 101 a 110, diferentes das usadas nas corridas acima (`python -m traffic.tune_fixed_plan`). Quando passámos da grelha 4×4 para a 5×5, repetimos a varredura e a melhor divisão manteve-se. Mantivemos o ciclo fixo, por isso ainda pode não ser o melhor plano fixo possível: não experimentámos outros ciclos nem desfasamentos entre cruzamentos, a chamada onda verde.

O débito não aparece na tabela porque não distingue os planos neste cenário: todos os veículos chegam ao fim, e a diferença está no tempo que demoram.

### Limitações conhecidas do modelo

- **Fila única por via.** Um veículo que quer virar para uma via cheia bloqueia os que seguem em frente. As filas podem ser, por isso, piores do que numa via com mais faixas.
- **Bloqueio permanente.** Com o triplo da procura e 2 horas simuladas, as 3 sementes testadas pararam de vez com os dois planos fixos, com 2337 a 3773 veículos presos. Com o dobro da procura, todas esvaziaram. Na grelha 4×4, o triplo da procura bloqueava só 2 das 3 sementes. O modelo não desfaz estes bloqueios, ao contrário do que os condutores acabariam por fazer. A métrica `longest_stall_s` assinala estes casos, e uma corrida bloqueada deve ser relatada como tal e não pela média.
- **Velocidade fixa.** O tempo numa via não depende da sua ocupação; o efeito do congestionamento aparece só nas filas.
