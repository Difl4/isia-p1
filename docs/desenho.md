# Desenho do sistema

Desenho do sistema, organizado pelas fases da metodologia Gaia (Zambonelli, Jennings e Wooldridge, 2003).

O documento cobre as três fases do Gaia (análise, desenho arquitetural e desenho detalhado) e descreve o sistema tal como está em código. O que ficou por fazer está assinalado, sobretudo em "Modos de falha" e em "Limitações conhecidas do modelo".

## Decisões

As sete primeiras linhas são as que o enunciado deixa ao grupo. As restantes resultam do tema.

| Decisão | Proposta | Justificação e alternativas |
|---|---|---|
| Normas do sistema | As regras R1 a R7 da secção "Regras organizacionais" | Sem despachante central e com prioridade às emergências, como pede o tema. O verde mínimo e a limpeza entre fases valem para qualquer política. |
| Granularidade dos agentes | Grelha 5×5 com um controlador por cruzamento, sensores por entrada, 20 a 50 veículos ligados como agentes e o resto da procura como fluxos no simulador. | Um agente por veículo dá milhares de agentes sem ganho para a coordenação. Medimos 300 agentes sem lógica a trocar 1500 mensagens/s com latência p95 de 0,6 ms e arranque de 14,7 s; com 100, o arranque foi de 1,8 s. A 5×5 dá cerca de 150 a 180 agentes, abaixo do que medimos, e tem 9 cruzamentos interiores, com quatro vizinhos, contra 4 na 4×4. A 6×6 teria 16, mas cerca de 230 agentes, já perto do limite medido e com agentes mais pesados do que os do teste. Se o número de agentes apertar, um sensor por cruzamento a cobrir as quatro entradas reduz os sensores de 100 para 25. |
| Esquemas de mensagens | JSON no corpo; `performative`, `protocol`, `ontology`, `schema` e `reply-by` nos metadados; `thread` como `conversation-id` do FIPA, obrigatório dentro de um protocolo | Os metadados permitem filtrar com templates sem abrir o corpo (`template_for`). Os agentes do sistema não precisam disso, porque cada um tem um só comportamento, que escolhe o tratamento pelo esquema (ver "Arquitetura interna dos agentes"). Só as mensagens que transportam observações têm `confidence`: num pedido de propostas não teria significado. |
| Mecanismos de negociação ou de mercado | Contract Net para atribuir reboques e equipas, com o tempo estimado de chegada como lance. Leilão VCG de lance fechado para decidir a ordem de passagem quando dois corredores de emergência se cruzam (ver "Leilão de prioridade"). | O Contract Net é um leilão reverso de primeiro preço. As unidades são da cidade e não ganham nada em mentir, por isso não precisamos de um mecanismo à prova de manipulação como o VCG. Se aparecer um cenário com unidades concorrentes, esta hipótese cai. Nas ambulâncias é ao contrário: cada tripulação acha que o seu doente é o mais urgente, e a urgência declarada decide quem passa. Aí o VCG faz falta, porque com ele declarar a urgência verdadeira é a melhor estratégia. |
| Verificação e confiança | Incidente confirmado com pelo menos 2 fontes independentes numa janela temporal, ou por uma só fonte com boa reputação cuja paragem persiste e não se explica pelo que está a jusante; voto pesado pela reputação de cada fonte, atualizada quando a confirmação se revela certa ou errada | Exigir mais fontes reduz falsos alarmes e atrasa a resposta. A persistência cobre o caso em que as fontes faltam, e foi acrescentada depois de uma corrida em que o incidente só foi confirmado pela chamada telefónica, aos 601 s (ver os resultados do cenário de incidente). |
| Protocolos de interação | FIPA-Subscribe (leituras), FIPA-Request (corredor de emergência), FIPA-Contract-Net (unidades), `inform` simples (estado dos vizinhos, avisos), como máquinas de estados por conversa dentro de comportamentos por passos | São os protocolos dados nas aulas. O SPADE não os traz feitos. Seguimos as especificações em `FIPA.pdf`, incluindo o cancelamento e o `not-understood`. O `FSMBehaviour` não serve: cada estado é um comportamento que o SPADE corre por conta própria, fora do relógio simulado. |
| Tratamento de falhas | Ver "Modos de falha" | |
| Controlo dos sinais | Max-pressure com informação dos vizinhos: verde para a fase com maior diferença entre filas de entrada e de saída (Varaiya, 2013), com margem de 2 veículos para mudar e vermelho máximo de 60 s. Ver "Regra de controlo dos sinais". | Só precisa de dados locais e dos vizinhos diretos, o que encaixa na regra R1. A alternativa, negociar o verde entre cruzamentos, gasta mais mensagens; não a experimentámos. |
| Modelo de tráfego e rede viária | Modelo de filas próprio, sem SUMO, numa grelha e, como caso de estudo, na rede real entre a Rotunda da Boavista e a FCUP, construída do OpenStreetMap | Em 13 dias, integrar o SUMO custaria mais do que o que traria. O modelo reproduz o que o tema pede: filas, bloqueio dos cruzamentos a montante e propagação pelos corredores vizinhos. Correr o mesmo modelo numa rede real, em vez de trocar de simulador, mantém os agentes e as métricas iguais e mostra que o sistema não depende da grelha (ver "Rede real da Boavista"). |
| Tempo simulado | Passos sincronizados: em cada segundo simulado, entregar as mensagens, deixar decidir cada agente e só depois avançar o simulador. Ver "Execução em passos sincronizados". | A alternativa era um relógio acelerado, com os agentes a reagir quando pudessem. Seria mais natural no SPADE, mas os resultados mudariam com a carga do computador, e precisamos de os comparar com o plano fixo, que é exatamente reprodutível. Cada corrida também levaria minutos reais, e os atrasos e as perdas de mensagens só se simulariam por aproximação. |
| Veículos de emergência | Um agente por veículo, que ao entrar em cada via pede o corredor só ao cruzamento do fim dela | Negoceiam o corredor cruzamento a cruzamento, o que um fluxo do simulador não consegue fazer. Pedir só o cruzamento seguinte dá cerca de 23 s de antecedência, mais do que os 20 s de que o controlador precisa, e não prende o verde de cruzamentos onde o veículo ainda vai demorar. |
| Movimento dos veículos de emergência | Passam à frente das filas, não ocupam lugar nas vias e não param nos bloqueios. Num vermelho esperam 15 s (`red_crossing_s`) e atravessam com cuidado. | Os condutores encostam para os deixar passar, por isso a fila não os atrasa, e a vantagem do corredor está só nos vermelhos. Sem o tempo de espera no vermelho, a referência esperaria o vermelho inteiro, o que nenhuma ambulância faz, e exageraria o ganho do corredor. Os 15 s são uma hipótese, como os 600 s da chamada. |
| Sugestões de rota | O veículo ligado avisa o controlador do cruzamento seguinte de que se aproxima (`VehicleApproaching`), sem lhe dizer a rota. O controlador sugere que evite as suas saídas bloqueadas por um incidente confirmado ou quase cheias (`RouteAdvice`), e o veículo decide. | Sem diretório, o controlador não sabe que veículos estão perto; o aviso de aproximação diz-lho, e só aos que vão passar por ele (regra R1). O controlador sabe o estado das suas saídas pelos vizinhos, e o veículo sabe o seu destino: cada um decide com o que sabe, e o destino não sai do veículo. A alternativa, um serviço central de navegação, seria o despachante que o tema exclui. |
| Quando o veículo segue a sugestão | Só se a rota que lhe falta usar uma via a evitar e houver alternativa com, no máximo, mais 2 vias (50 s). A fração `compliance` dos condutores segue-a; os outros não. | A sugestão não obriga (regra R6). Sem limite ao desvio, um veículo podia dar uma volta maior do que a espera que poupa. A adesão real é desconhecida, por isso é um parâmetro do cenário, que os resultados fazem variar. |
| Saída quase cheia | Fila a 80% da capacidade ou mais; deixa de contar abaixo de 60% | A histerese evita que a sugestão mude a cada segundo à volta de um só limiar. |
| Leituras com ruído | Quando o sensor declara confiança abaixo de 1, o controlador pesa a média das últimas 3 leituras válidas de cada via, e envia essas médias aos vizinhos | Com ruído de 2 veículos, a média das últimas leituras tira a maior parte do custo do ruído (ver "Custo da descentralização"). Sem ruído, o sensor declara confiança 1 e conta só a última leitura, porque a média só acrescentaria atraso. |
| Bloqueios conhecidos pelos vizinhos | O `IncidentConfirmed` e o `IncidentCleared` avisam logo, e as vias bloqueadas seguem também em todos os `NeighbourState` | Um aviso enviado uma só vez perde-se com a rede. Com o bloqueio no estado periódico, o vizinho corrige-se no segundo seguinte, e um incidente longo nunca é esquecido enquanto o seu controlador fala. |
| Pedidos de corredor em conflito | Conceder os dois e decidir a ordem de passagem com um leilão VCG, em que cada ambulância licita a urgência da chamada e paga o atraso que impõe às outras. A variante `system:fcfs` mantém a regra antiga: recusar o pedido cujas janelas se sobreponham às de um corredor já concedido no outro eixo. | Dois verdes em eixos cruzados não podem coexistir, por isso uma ambulância passa primeiro e a outra espera pela mudança. Recusar o segundo pedido deixava a ordem ao acaso de quem pediu primeiro, e o recusado ficava sem garantia de que o sinal mudaria a seu favor. Experimentámos primeiro dar o cruzamento inteiro ao lance mais alto e retirar o outro corredor. Custava 7 a 13 s ao perdedor sem poupar nada ao vencedor, porque o controlador conseguia servir os dois. |
| Gestor de incidentes da cidade | Um agente BDI, com os planos em AgentSpeak, acima dos controladores: decide para onde vão primeiro as unidades, questiona os incidentes mal corroborados e pede aos controladores que fechem os que as observações desmentem. Pede; não manda. Variante `system:bdi`. | O Contract Net de cada incidente é guloso: a unidade vai para o primeiro concurso que ouve, e no `incident_stress` o único reboque ia a falsos alarmes enquanto o incidente real esperava. Decidir isso pede uma visão da cidade, que nenhum controlador tem. A alternativa, um leilão combinatório entre os controladores, pedia várias rondas de mensagens e um problema de determinação do vencedor NP-difícil. O docente sugeriu um agente BDI deste tipo para mostrar o paradigma onde a deliberação faz sentido. |
| Veículos ligados | 10% das viagens no cenário de incidente, sorteadas com a semente da corrida, cada uma com um agente que vive o tempo da viagem | Um agente por viagem ligada mantém o número de agentes vivos baixo (cerca de 30 de cada vez) e dá a cada relato uma fonte distinta. |
| Referência para os incidentes | Resposta convencional: chamada telefónica ao fim de 600 s e despachante central que envia a unidade livre mais próxima | É o que uma cidade faz sem o sistema, e é exatamente o despachante central que o tema pede para dispensar. Os 600 s são uma hipótese; a secção dos resultados mostra o efeito de a variar. |
| Chamadas com o sistema | As mesmas chamadas, à mesma hora, chegam ao controlador local como mais uma fonte | As pessoas continuam a telefonar. Sem elas, um incidente sem veículos ligados por perto ficaria por confirmar para sempre: com uma só fonte, o sensor nunca chega. |
| Deslocação das unidades | À velocidade livre, pelo caminho mais curto, sem ficar nas filas | Uma unidade presa na fila que vai desfazer tornaria cada incidente num bloqueio sem saída, o que diria mais sobre o modelo do que sobre a resposta. |
| Lugar do evento | Um terminal da borda, `T_east_2`, a que chegam veículos de todos os lados | Um destino num terminal só pede que o fluxo aceite um terminal em vez de um lado. Um nó no interior da grelha precisaria de um sumidouro no meio da rede. O pico concentra-se na mesma nas últimas vias antes do destino, que é onde as sugestões e os corredores vizinhos se põem à prova. |
| Chegada ou saída do evento | Chegada: 90 veículos/h por terminal durante 15 min, cerca de 1700 veículos/h para o evento | É o pico num só destino. Com 90, o cruzamento do evento fica perto da sua capacidade sem bloquear a rede; com 120 já há veículos que não terminam. A saída em massa fica como variante possível. |
| Separar os efeitos no evento | Dois ficheiros: `event`, só com o pico, e `event_stress`, com o mesmo pico, 5% de mensagens perdidas e um controlador avariado | Com tudo junto, não se perceberia o que causa o quê. É a mesma separação de `incident` e `incident_stress`. |
| Controlador avariado | O agente sai da corrida; o equipamento local do semáforo segue o plano afinado e, no fim da avaria, arranca um controlador novo sem memória | É o que os semáforos reais fazem quando perdem a coordenação. Deixar o sinal parado na última fase mediria um modelo que nenhuma cidade usa. As referências seguem o mesmo plano no mesmo cruzamento durante o mesmo tempo, para todas as políticas enfrentarem a mesma avaria. |
| Cruzamento que avaria | `I_2_3`, à entrada oeste do cruzamento do evento, entre 700 e 1300 s | Avariar o próprio cruzamento do evento (`I_2_4`) baixava o atraso, mesmo com informação perfeita, porque aí o plano afinado escoa melhor do que o max-pressure (ver "Resultados do cenário do evento"). O teste deixaria de medir a robustez. |
| Veículos ligados no evento | 30% das viagens | Com 10%, as sugestões quase não se distinguiam da variação entre sementes no cenário de incidente (−2,5 ± 2,4 s), e comparar adesões mediria pouco. |
| Zona do evento | Os seis cruzamentos à volta de `T_east_2` (`I_1_3`, `I_1_4`, `I_2_3`, `I_2_4`, `I_3_3`, `I_3_4`) | Separa o trânsito de fundo que passa por onde o evento enche as vias do que passa longe. Cada veículo conta pela rota com que partiu, por isso um desvio não o muda de lado, e a comparação entre políticas é feita com os mesmos veículos. |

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

Notação do Gaia: `.` sequência, `|` alternativa, `||` intercalação, `[x]` opcional, `ω` repetição sem fim. Nas permissões, `reads` e `changes` referem-se aos recursos do ambiente e `generates` ao que o papel cria.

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
  Permissões:     reads relatos[l], só das vias da zona; queue[l] das saídas, pelos vizinhos
                  changes reputação[f] das fontes
                  generates incidente[l]
  Vivacidade:     VERIFICAÇÃO_INCIDENTES = (ReceberRelato . Corroborar . [AnunciarIncidente])ω
  Segurança:      nunca confirma com menos de 2 fontes independentes

GESTÃO_CONTRATOS
  Descrição:      contrata a unidade para um incidente confirmado.
  Protocolos:     ContratarUnidade
  Atividades:     EscolherProposta
  Permissões:     reads incidente[l], lances
                  generates contrato[i], um por incidente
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
  Permissões:     reads queue[l] e incidente[l] das saídas, pelos vizinhos
                  generates sugestão, sem acesso a route[v]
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
| AnunciarAproximação | VIAGEM_LIGADA | ACONSELHAMENTO_ROTAS do cruzamento seguinte | via onde está | nenhuma | `inform`, ao entrar em cada via |
| AconselharRota | ACONSELHAMENTO_ROTAS | VIAGEM_LIGADA | vias a evitar, motivo | nenhuma | `inform`, sem obrigação |

Nos três protocolos FIPA, quem inicia pode cancelar a qualquer momento, e qualquer parte pode responder `not-understood`.

### Regras organizacionais

- **R1, sem despachante.** Nenhum agente recebe o estado de toda a rede nem dá ordens a quem não é seu vizinho ou parceiro de protocolo. A regra aplica-se também à descoberta: não há diretório central, e cada agente conhece os vizinhos pela topologia e as unidades pela configuração. O gestor de incidentes da cidade, acrescentado no fim do desenho, vê mais do que qualquer controlador, mas cumpre a regra: não recebe leituras, filas nem sinais, só um resumo (os incidentes confirmados, as saídas quase cheias e as vias que as ambulâncias têm pela frente), e não dá ordens. Pede aos controladores, que fazem o que ele pede só se puderem e se as suas próprias leituras concordarem. Sem ele, o sistema funciona como antes (ver "Gestor de incidentes da cidade (BDI)").
- **R2, prioridade de emergência.** Enquanto um corredor estiver ativo, o pedido prevalece sobre a decisão de max-pressure desse cruzamento.
- **R3, segurança dos sinais.** Nem a R2 dispensa o verde mínimo e a limpeza entre fases. O simulador impõe esta regra a qualquer política.
- **R4, autonomia local.** Só o controlador de `n` muda `signal[n]`.
- **R5, verificar antes de gastar.** `ContratarUnidade` só começa depois de `AnunciarIncidente` para esse incidente.
- **R6, sugestões não obrigam.** Um veículo pode ignorar `AconselharRota`.
- **R7, sem duplicação.** Cada incidente tem no máximo uma unidade adjudicada em cada momento, e só se reabre o contrato se ela falhar.

## Desenho arquitetural

### Execução em passos sincronizados

Os agentes são agentes SPADE, mas vivem no relógio do simulador (`traffic/mas/lockstep.py`). Cada segundo simulado tem três fases:

1. **Entregar.** A rede simulada põe nas caixas de correio as mensagens cuja hora de entrega chegou.
2. **Decidir.** Cada comportamento que está acordado, ou que recebeu correio, corre uma vez, sempre pela mesma ordem.
3. **Avançar.** As mensagens enviadas nesse segundo recebem a hora de entrega, ou perdem-se, e o simulador avança um segundo.

Uma mensagem enviada no segundo `t` só chega em `t + 1` ou depois. Por isso nenhum agente reage, no mesmo segundo, ao que outro fez nele, e a ordem das decisões não muda nenhum resultado. A ordem fixa só serve para o registo de eventos sair igual de corrida para corrida. Com a mesma semente, uma corrida é exatamente reprodutível.

O relógio faz parte do ambiente, como o simulador: não decide nada e não passa informação entre agentes, por isso não é um despachante e não fere a regra R1. Os agentes continuam a decidir sozinhos e só falam com quem escolhem.

As peças são estas:

- **`SimAgent` e `SteppedBehaviour`.** Um agente do sistema herda de `SimAgent` e só pode ter comportamentos `SteppedBehaviour`, que implementam `step(now)`. Um comportamento normal do SPADE correria e enviaria mensagens fora do relógio, por isso é recusado. Quem não tem nada para fazer durante uns segundos chama `sleep_until`, e o relógio só o acorda mais cedo se lhe chegar uma mensagem.
- **Rede simulada** (`traffic/mas/netsim.py`). Substitui a entrega do SPADE, que entre agentes do mesmo processo é imediata. Aplica a latência mínima de 1 s, uma variação aleatória (`jitter_s`) e perdas (`loss`), configuradas em cada cenário e tiradas de um gerador com a semente da corrida. Uma mensagem para um agente avariado ou inexistente perde-se. Cada envio fica no registo de eventos, o que dá a métrica de mensagens por veículo e alimenta a visualização.
- **Vistas locais** (`traffic/mas/views.py`). Um agente nunca recebe o `World`, só a parte a que o seu papel dá acesso. O controlador só lê e muda o sinal do seu cruzamento (regra R4) e vê os veículos de emergência que o atravessam (`crossing[n]`). O sensor mede só a sua via, o veículo ligado e o de emergência veem só a sua posição, e a unidade só sabe o que há no local quando lá chega.
- **Avarias.** `Simulation.disable` tira um agente da simulação: os seus comportamentos deixam de correr e as mensagens para ele perdem-se. As avarias dos controladores marcadas no cenário (`controller_failures`) usam-no no segundo em que começam. Enquanto durarem, o equipamento local do semáforo segue o plano afinado (`traffic/sim/failures.py`); faz parte do ambiente, como o simulador, e não fala com ninguém. No fim da avaria arranca um controlador novo com o mesmo JID, que volta a subscrever os sensores em conversas novas. O sensor que recebe a subscrição de um subscritor que já conhecia, numa conversa diferente, substitui a antiga, para não enviar leituras em dobro.
- **Falhas do código.** Uma exceção dentro de um agente pára a corrida com o erro original, e um agente que não termine o seu passo em 30 s reais pára-a com o nome do agente.

Reprodutível quer dizer isto: a mesma configuração, com as mesmas condições iniciais e a mesma semente, decide sempre da mesma forma, e cada agente reage da mesma maneira nas mesmas condições. Os agentes mudam a evolução do trânsito, e é para isso que existem. O que a semente fixa é a procura: as mesmas viagens, às mesmas horas, em todas as políticas, para as comparações serem feitas semente a semente (ver "Resultados de referência").

Para verificar o mecanismo há um teste de controlo: `traffic/agents/fixed_controller.py` põe o plano fixo dentro de agentes, um por cruzamento. Como esses agentes decidem o mesmo que o plano fixo, qualquer diferença viria da infraestrutura (o relógio, a rede simulada, o arranque), e não das decisões. Na hora de ponta, com as 5 sementes, o registo de eventos é igual, evento a evento, ao do plano fixo sem agentes, e um teste automático confirma-o numa grelha 2×2, também com um controlador que avaria e volta a meio da corrida.

Medimos o custo com 175 agentes na grelha 5×5: 25 controladores, 100 sensores com uma leitura a cada 5 s e 50 veículos que acordam todos os segundos. A hora de ponta (2100 s simulados e 42 000 mensagens) correu em 8,3 s, mais 4,4 s de arranque, ou seja, cerca de 4 ms por segundo simulado. Estes agentes quase não tinham lógica, mas sobra margem para a dos reais.

### Estrutura organizacional

Mantivemos a divisão da análise. As suborganizações tocam-se todas no controlador de cruzamento, e nenhuma tem um agente acima dos outros. Onde há uma relação de controlo, como a de quem adjudica um contrato, ela é local e dura o tempo de uma conversa.

```mermaid
flowchart LR
  SN[Sensores das 4 entradas] -- leituras --> C((Controlador do cruzamento))
  C <-- estado --> VZ((Controladores vizinhos))
  VL[Veículo ligado] -- aproximação e relatos --> C
  C -- sugestões de rota --> VL
  EM[Veículo de emergência] -- pedido de corredor --> C
  C -- concurso --> UN[Unidades de resposta]
  LT[Linha telefónica, ambiente] -. chamadas .-> C
  C -- estado dos incidentes e saídas cheias --> GI{{Gestor de incidentes, BDI}}
  EM -- vias pela frente --> GI
  GI -- perguntas e pedidos --> C
```

| Relação | Entre | Tipo | Quem decide |
|---|---|---|---|
| Medição | controlador e os 4 sensores das suas entradas | cliente e fornecedor, por subscrição | o sensor aceita ou recusa; o controlador escolhe o período |
| Controlo de sinais | controlador e os vizinhos diretos | pares | cada controlador, só o seu sinal (R4) |
| Verificação | sensores, veículos ligados e linha telefónica, e o controlador no fim da via | fontes e juiz local | o controlador |
| Contratação | controlador do incidente e todas as unidades | mercado, um por incidente | o controlador adjudica; cada unidade decide se licita |
| Corredor | veículo de emergência e o controlador do cruzamento seguinte | cliente e servidor | o controlador concede ou recusa |
| Aconselhamento | controlador e os veículos que se aproximam | conselho sem obrigação (R6) | o veículo |
| Supervisão de incidentes | gestor de incidentes e os controladores com incidentes; as ambulâncias informam-no | supervisor que pede, sem autoridade | o controlador faz ou recusa |

**Controlo de sinais.** É uma rede de pares com a forma da grelha. Cada controlador fala com 4 sensores e com, no máximo, 4 vizinhos, seja qual for o tamanho da cidade. Na grelha 5×5, isto dá 100 subscrições e 80 pares orientados de vizinhos: cerca de 180 mensagens periódicas por segundo, que crescem em linha com o número de cruzamentos. A coordenação é implícita. Nenhum controlador pede a outro que mude de fase; cada um usa as filas dos vizinhos no seu cálculo da pressão, e é assim que um bloqueio a jusante chega a quem está a montante.

A alternativa óbvia era uma hierarquia, com um controlador de zona acima de vários cruzamentos. Ficou de fora pela regra R1 e porque a sua avaria parava a zona inteira, que é o problema que o tema pede para evitar.

**Resposta a incidentes.** Esta organização só existe enquanto há um incidente. O gestor é o controlador do cruzamento no fim da via bloqueada, porque é ele que já recebe os relatos do sensor dessa via e conhece o estado das saídas pelos vizinhos. Não há gestor fixo: dois incidentes em sítios diferentes têm dois gestores diferentes, que usam as mesmas unidades. Se os dois chamarem ao mesmo tempo, é a unidade que resolve o conflito, porque só licita num concurso de cada vez.

**Emergência e rotas.** São relações curtas entre um veículo e o controlador à sua frente. No corredor, o controlador manda no seu sinal e o veículo só pede. Nas rotas é ao contrário: o controlador só informa, e quem decide o caminho é o veículo, que nunca diz para onde vai.

**Supervisão de incidentes.** Acrescentada no fim, com o gestor de incidentes. Não é uma hierarquia: o gestor não tem autoridade sobre os controladores, e uma relação de supervisão só existe enquanto há um incidente. Liga-se às outras suborganizações pelo `IncidentStatus`, que é o anúncio de incidente visto pelo lado da cidade.

**Robustez.** Não há ponto único de falha. Se o gestor de incidentes falhar, os controladores continuam a confirmar e a contratar como na variante `system`, e as mensagens para ele perdem-se. Um controlador avariado afeta o seu cruzamento, que passa ao plano afinado, e os vizinhos, que perdem uma entrada no cálculo da pressão. As unidades e a topologia vêm da configuração, por isso nenhum agente precisa de um diretório para encontrar os outros.

#### Papéis e interações finais

O Gaia pede que os modelos preliminares sejam revistos no fim desta fase. Mudou isto:

- **VERIFICAÇÃO_INCIDENTES.** A regra de segurança "nunca confirma com menos de 2 fontes independentes" não sobreviveu à semente em que só havia o sensor (ver "Resultados do cenário de incidente"). Passou a ser esta: uma fonte só confirma sozinha se tiver reputação de pelo menos 0,5, repetir o relato da mesma paragem e a paragem não se explicar a jusante.
- **MEDIÇÃO.** Cada sensor cobre uma só via. `Suspeitar` é concreta: pelo menos 3 veículos na fila e nenhum a sair durante 90 s. A vivacidade preliminar só deixava aceitar uma subscrição, no início, mas o sensor aceita outra quando um controlador volta de uma avaria. Ficou `(AceitarSubscrição)ω || (Medir . EnviarLeitura . [RelatarIncidente])ω`.
- **CONTROLO_SINAIS.** `RecuarParaPlanoFixo` é o modo `fallback`, e o modo segue no `TrocarEstado`, com as vias de entrada bloqueadas por um incidente confirmado. O papel também é parceiro de `PedirCorredor`. A vivacidade ficou `(TratarCorreio . ManterSubscrições . CalcularPressão . [AplicarFase] . [TrocarEstado])ω`.
- **ACONSELHAMENTO_ROTAS.** Ganhou o protocolo `AnunciarAproximação`, de que é parceiro, porque sem ele o controlador não sabe a quem aconselhar. A vivacidade ficou `(ReceberAproximação | (AtualizarSaídasMás . [AconselharRota]))ω`.
- **TRÂNSITO_EMERGÊNCIA.** A regra "cancela o pedido se deixar de passar por esse cruzamento" nunca atua, porque os veículos de emergência não mudam de rota. A garantia de que nenhum corredor fica preso passou para o controlador, que o liberta 30 s depois da hora prevista.
- **RESPOSTA_INCIDENTE.** "Só licita o que consegue fazer" ficou "licita num concurso de cada vez e recusa enquanto está ocupada".
- **Linha telefónica.** Não é um papel do sistema: representa as pessoas no local e faz parte do ambiente (`traffic/agents/hotline.py`).
- **SUPERVISÃO_INCIDENTES**, papel novo, do gestor de incidentes da cidade. A análise não o tinha: só quando medimos o `incident_stress` percebemos que a atribuição gulosa das unidades precisava de quem visse a cidade inteira. Com ele vieram três interações: `InformarSituação` (os controladores e as ambulâncias informam-no), `PedirObservação` (FIPA-Query) e `PedirIntervenção` (FIPA-Request).

```text
SUPERVISÃO_INCIDENTES
  Descrição:      decide, para a cidade, que incidentes merecem primeiro as unidades,
                  e pede aos controladores que ajam sobre os seus contratos.
  Protocolos:     InformarSituação (parceiro), PedirObservação, PedirIntervenção
  Atividades:     AvaliarIncidente, Comparar, RevisarIntenção, AprenderFiabilidade
  Permissões:     reads estado dos incidentes, saídas quase cheias, rotas das ambulâncias
                  generates pedidos aos controladores; nenhum acesso a sinais nem a unidades
  Vivacidade:     SUPERVISÃO_INCIDENTES = (InformarSituação | (AvaliarIncidente .
                  [PedirObservação] . [Comparar . PedirIntervenção]) | AprenderFiabilidade)ω
  Segurança:      nunca muda um sinal nem dá ordens a uma unidade; um pedido recusado
                  ou sem resposta não se repete; não retira uma unidade a 10 s ou menos do local
```

| Protocolo | Iniciador | Parceiro | Entradas | Saídas | Descrição |
|---|---|---|---|---|---|
| InformarSituação | CONTROLO_SINAIS, TRÂNSITO_EMERGÊNCIA | SUPERVISÃO_INCIDENTES | estado de cada incidente, saídas quase cheias, vias pela frente | nenhuma | `inform`, a cada mudança |
| PedirObservação | SUPERVISÃO_INCIDENTES | VERIFICAÇÃO_INCIDENTES | incidente, via | fila e ocupação recentes, ou recusa | FIPA-Query |
| PedirIntervenção | SUPERVISÃO_INCIDENTES | GESTÃO_CONTRATOS | incidente, ação (libertar a unidade, chamar já, fechar como falso alarme) | feito ou recusa | FIPA-Request |

- **AnunciarIncidente** fecha com `IncidentCleared`, quando a unidade acaba, para os vizinhos deixarem de evitar a via. Os dois avisos são `inform` únicos, por isso o estado do incidente segue também no `TrocarEstado` de cada segundo: um aviso perdido corrige-se no estado seguinte.

## Desenho detalhado

### Agentes

| Agente | Instâncias | Papéis | Perceção | Ações |
|---|---|---|---|---|
| Controlador de cruzamento | 25 | CONTROLO_SINAIS, VERIFICAÇÃO_INCIDENTES, GESTÃO_CONTRATOS, ACONSELHAMENTO_ROTAS | Leituras, estado dos vizinhos, relatos, pedidos de corredor, passagem de veículos de emergência | Mudar a fase, anunciar incidentes, contratar unidades, sugerir rotas |
| Sensor de via | 100 | MEDIÇÃO | Fila e ocupação das vias cobertas, com ruído | Enviar leituras, relatar suspeitas |
| Veículo ligado | * | VIAGEM_LIGADA | A própria via, sugestões recebidas | Mudar a rota, relatar incidentes |
| Veículo de emergência | 0..10 | TRÂNSITO_EMERGÊNCIA | A própria via, respostas ao pedido | Pedir e libertar corredores |
| Unidade especializada (reboque, equipa de incidente) | 1..2 | RESPOSTA_INCIDENTE | A própria posição, anúncios, o local do incidente | Licitar, deslocar-se, resolver |
| Gestor de incidentes da cidade (BDI) | 0..1 | SUPERVISÃO_INCIDENTES | Estado dos incidentes, saídas quase cheias, rotas das ambulâncias, respostas às suas perguntas | Pedir observações, pedir intervenções nos contratos |

A coluna das instâncias usa os qualificadores do FUSION que o Gaia adota no modelo de agentes: `n` é exatamente n instâncias, `m..n` entre m e n, e `*` zero ou mais. Os números são os da grelha 5×5 e dos cenários: um controlador por cruzamento, um sensor por via de entrada de um cruzamento, um agente por viagem ligada (cerca de 30 ao mesmo tempo com 10% de veículos ligados, e mais de 200 com 100%), até dez ambulâncias (no cenário `emergencies`) e um ou dois reboques. O gestor de incidentes só existe na variante `system:bdi`. A linha telefónica (1 instância) e o equipamento local dos semáforos fazem parte do ambiente, não do sistema.

Juntar quatro papéis no controlador evita mais agentes e mensagens internas, e o Gaia aceita-o. O custo é que uma avaria do controlador leva os quatro consigo. O sinal fica coberto, porque o equipamento local segue o plano afinado. A verificação de incidentes e as sugestões de rota nas vias desse cruzamento param até ele voltar.

#### Arquitetura interna dos agentes

Pelas arquiteturas dadas nas aulas:

- **Sensores, veículos ligados e veículos de emergência são agentes reativos.** Cada um reage ao que percebe com uma regra fixa e sem representação do mundo: o sensor mede e relata uma paragem, o veículo relata o obstáculo e avalia a sugestão contra a rota que lhe falta, e o veículo de emergência pede o corredor ao entrar em cada via.
- **O controlador é híbrido, em camadas.** A camada reativa é a regra de max-pressure, que decide a fase a cada segundo só com as filas. Por cima dela, uma camada deliberativa guarda estado e compromissos: a reputação das fontes, os incidentes confirmados, os contratos e os corredores concedidos. Esta camada pode sobrepor-se à reativa, como na regra R2, mas nunca às regras de segurança do ambiente (R3).
- **A unidade de resposta é deliberativa no protocolo.** Compromete-se com um lance, só licita num concurso de cada vez, e mantém a tarefa até a acabar ou lha cancelarem.
- **O gestor de incidentes da cidade é um agente BDI**, com os planos escritos em AgentSpeak (`traffic/agents/incident_manager.asl`). Está descrito em "Gestor de incidentes da cidade (BDI)".

##### Raciocínio deliberativo

O que distingue um agente deliberativo de um reativo não é usar BDI. É guardar uma representação interna, raciocinar sobre ela, comparar alternativas e decidir com mais do que a regra imediata estímulo-resposta. A tabela diz, para os dois agentes deliberativos, o que cada um representa, como o atualiza, o que decide com isso e que alternativas compara.

| | Controlador de cruzamento (camada deliberativa) | Gestor de incidentes (BDI) |
|---|---|---|
| **O que representa** | A reputação de cada fonte; os relatos de cada via na janela de 300 s; os incidentes que confirmou e as vias bloqueadas pelos vizinhos; os contratos (quem ganhou, quando chega); os corredores concedidos (hora prevista, posição na ordem, preço). | Os incidentes da cidade e o seu estado (a concurso, adjudicado, à espera), as fontes de cada um, as observações que pediu, os pontos de congestionamento, as vias que cada ambulância tem pela frente, e a fiabilidade de cada fonte. |
| **Como se atualiza** | Cada relato entra na janela; o `NeighbourState` e o `IncidentConfirmed` atualizam as saídas bloqueadas; o resultado de cada contrato sobe ou corta a reputação das fontes; os lances fixam o contrato; a passagem da ambulância fecha o corredor. | Cada mensagem dos controladores e das ambulâncias vira uma alteração de crença (`incident`, `stage`, `assigned`, `hotspot`, `ahead`). As respostas às suas perguntas trazem `observed`. O resultado de cada incidente revê a fiabilidade das fontes, nos planos em AgentSpeak. |
| **Que decisões dependem disso** | Confirmar ou não um incidente; explicar uma paragem por uma saída cheia, em vez de a tomar por incidente; tirar a via bloqueada da pressão; a que unidade adjudicar; por que ordem servir dois corredores; que saídas desaconselhar. | Questionar um incidente; retirar a unidade de um incidente que as observações desmentem; mandar a unidade primeiro a outro incidente; retomar o que ficou suspenso quando um incidente acaba. |
| **Que alternativas compara** | Há ou não há incidente (voto pesado pela reputação, ver "Ligação aos conceitos das aulas"); os lances de cada unidade; as duas ordens possíveis de dois corredores, pelo atraso pesado pelos lances (VCG). | Deixar a unidade onde vai ou mandá-la primeiro a outro incidente, pelo valor de cada um: credibilidade vezes impacto, com uma margem para não mudar por pouco. |

**Porque é deliberativo, e não só reativo.** A mesma perceção dá decisões diferentes conforme o que o agente já sabe. Um relato do sensor confirma um incidente se a fonte tiver boa reputação e a paragem não se explicar a jusante, e não confirma nada se a fonte já errou ou se a saída estiver cheia. Um `IncidentStatus` "à espera" leva o gestor a mexer na unidade de outro incidente só se esse valer menos e a unidade ainda estiver longe. Nos dois casos o agente compara alternativas antes de agir e mantém compromissos ao longo do tempo: o contrato até a unidade acabar ou se calar, o corredor até a ambulância passar ou o prazo acabar, e, no gestor, cada intenção até ser cumprida ou deixar de servir.

##### O BDI no relógio simulado

O SPADE-BDI 0.3.3 não serve tal como vem, e vimo-lo no código dele:

- **Relógio.** O `BDIAgent` cria no construtor um `BDIBehaviour`, que é um `CyclicBehaviour` normal: faz um passo do interpretador de AgentSpeak de cada vez que o ciclo de eventos lhe dá a vez e dorme 0,1 s de tempo real quando não tem nada para fazer. As decisões do sistema têm prazos em segundos simulados (o verde mínimo, a limpeza, a janela dos corredores, o prazo dos lances). Com o raciocínio fora do relógio dos passos sincronizados, os resultados mudariam com a carga do computador. Foi a mesma razão que nos fez pôr de parte o `FSMBehaviour`, e o `SimAgent` recusa os dois.
- **Mensagens.** A ação `.send` do AgentSpeak só conhece as forças ilocutórias `tell`, `untell`, `achieve`, `unachieve`, `tellHow`, `untellHow` e `askHow`, e envia-as todas com a performativa `BDI`. Os protocolos do sistema precisam de `request`, `query-ref`, `inform`, `refuse`, com `protocol` e `conversation-id`.

O SPADE-BDI é, no entanto, só um invólucro: o raciocínio é do python-agentspeak, o interpretador de AgentSpeak(L) de que ele depende. `traffic/mas/bdi.py` corre esse mesmo interpretador de outra forma:

- **No relógio.** Em cada segundo simulado, o agente transforma o correio em alterações de crença (como o `set_belief` do SPADE-BDI) e o interpretador raciocina até todas as intenções terem acabado ou estarem à espera. O `.wait` conta tempo simulado.
- **Por ordem fixa.** O python-agentspeak guarda as crenças de cada functor num `set`. Os literais têm o hash das suas cadeias de caracteres, que o Python baralha em cada processo, por isso uma consulta que encaixe em várias crenças tentava-as por uma ordem diferente de corrida para corrida. As crenças ficam pela ordem em que chegaram, e a mesma semente dá o mesmo registo de eventos. Um teste confirma-o com três sementes de hash diferentes.
- **Com FIPA-ACL.** Os planos agem por ações escritas em Python (`.observe`, `.intervene`), que constroem as mensagens com os esquemas de `traffic/mas/messages.py`, e a rede simulada entrega-as.

Os planos, as regras, as crenças e os objetivos ficam em AgentSpeak, como num agente do SPADE-BDI.

No controlador, o que o modelo BDI descreve está no código Python, sem o interpretador. As crenças são as leituras, o estado dos vizinhos, a reputação das fontes e as saídas bloqueadas. Os desejos são escoar as filas, dar passagem às emergências e desfazer os incidentes. As intenções são os compromissos que assume e mantém: as subscrições, os corredores concedidos e os contratos adjudicados. Cada compromisso dura até ser cumprido ou até o controlador deixar de o achar possível: o corredor é libertado 30 s depois da hora prevista, e o contrato reabre quando a unidade falha ou se cala. É o compromisso *single-minded* do livro do Wooldridge. Estes compromissos vivem nas máquinas de estados de cada conversa. Não passámos o controlador para AgentSpeak porque as suas decisões são regras de controlo, segundo a segundo, e um ciclo de crenças e intenções pouco lhes acrescentaria. A deliberação a sério, sobre a cidade inteira, está no gestor.

Cada agente tem um só `SteppedBehaviour`, que trata todo o correio desse segundo e escolhe o tratamento pelo esquema da mensagem. O controlador podia ter um comportamento por papel, cada um com o seu template (`template_for`), mas os quatro papéis partilham o que o controlador sabe: o mesmo `NeighbourState` serve para decidir a fase, para explicar uma paragem e para saber que saídas desaconselhar. Um só comportamento também fixa a ordem em que os papéis agem dentro do segundo, o que mantém o registo de eventos igual entre corridas. Os templates funcionam e têm testes, mas não são o mecanismo de despacho.

#### Papéis do controlador avariado

Não pusemos os vizinhos a assumir esses papéis, e fica como limitação assumida. Para o fazer, um vizinho teria de subscrever os sensores do cruzamento avariado, e os sensores e os veículos teriam de lhe enviar os relatos enquanto a avaria durasse. Hoje esses relatos perdem-se, como qualquer mensagem para um agente ausente. O cenário `event_stress` mede o custo do lado das sugestões (ver "Resultados do evento com perdas e avaria"). Não tem incidentes, por isso não mede o custo do lado da verificação.

### Regra de controlo dos sinais

Implementada em `traffic/policies/max_pressure.py`, separada de quem lhe fornece os dados. A pressão de uma fase é a soma, nas vias de entrada que ela serve, da fila na linha de paragem menos a fila média nas vias para onde esses veículos podem seguir. O controlador não sabe o destino de cada veículo, por isso pesa por igual as três saídas possíveis e deixa de fora a inversão de marcha. Uma saída para um terminal conta como vazia, porque aí os veículos saem da rede. A fila de uma saída é a fila de entrada do cruzamento vizinho, que é exatamente o que o `NeighbourState` transporta.

A cada segundo, o controlador muda de fase se a pressão da outra fase for maior do que a da atual por mais de 2 veículos, ou se a outra fase tiver veículos à espera há 60 s ou mais. O verde mínimo e a limpeza ficam a cargo do simulador (regra R3): um pedido antes do tempo é recusado e repete-se no segundo seguinte.

Escolhemos estas variantes com `PerfectInformationMaxPressure`, que aplica a mesma regra em todos os cruzamentos mas lê as filas exatas do `World`, sem ruído nem atrasos. Não faz parte do sistema: serve de limite superior para os agentes. Usámos só sementes de afinação: 101 a 105 para comparar as variantes da regra e 101 a 110 para a varredura final da margem e do vermelho máximo (`python -m traffic.experiments.tune_max_pressure`). O que pesou nas escolhas foi isto:

- **Saídas pesadas por igual.** Considerar só a saída em frente deu 129 s de atraso, pior do que os 97 s do plano afinado nas mesmas sementes. Pesar as três saídas por igual deu 67 s. Medir a jusante a fila ou a ocupação total da via deu praticamente o mesmo, e ficámos com a fila, que os vizinhos já enviam.
- **Margem de 2 veículos.** Cada mudança custa 3 s de vermelho total. Na varredura final, com margem 0, o controlador muda por diferenças de um veículo: 68,5 s. Com margem 2 desce para 63,9 s. Acima de 3 volta a piorar, porque as filas da fase vermelha crescem demasiado antes de ganharem.
- **Vermelho máximo de 60 s.** Com margem acima de zero, um ou dois veículos numa aproximação calma podem nunca chegar a ter pressão suficiente para ganhar o verde. Sem esta proteção, a margem 2 deixou 19 veículos por terminar e paragens de 305 s nas sementes 101 a 105. Entre 30 e 120 s, o atraso quase não muda (63,7 a 65,3 s): a proteção raramente atua, só impede a espera sem fim. Ficámos com 60 s em vez dos 30 s, que davam mais 0,2 s de ganho, porque uma proteção mais curta passaria a forçar mudanças contra a pressão.

### Sensores e controladores de cruzamento

Implementados em `traffic/agents/sensor.py` e `traffic/agents/controller.py`. A lógica dos protocolos de cada agente fica numa classe sem SPADE (`SensorLogic`, `ControllerLogic`), que recebe as mensagens já descodificadas e devolve as que quer enviar. O agente só a liga ao relógio e à rede simulada. Assim, a lógica testa-se diretamente, sem servidor XMPP, e os agentes ficam com poucas linhas.

**Sensor de via** (papel MEDIÇÃO). Há um por via de entrada de cada cruzamento, 100 na grelha 5×5. É o participante do FIPA-Subscribe:

- Aceita uma subscrição da sua via com período de pelo menos 1 s e recusa qualquer outra.
- A partir daí envia uma `SensorReading` por período, com `ttl_s` de 3 períodos, até o subscritor cancelar.
- Uma subscrição repetida na mesma conversa é aceite outra vez, sem abrir uma segunda série de leituras.
- Nunca responde `not-understood` a um `not-understood`, para dois agentes não ficarem a trocar recusas sem fim.

O ruído é configurado em cada cenário (`sensors.noise_sd`, em veículos). É gaussiano, arredondado e limitado ao que a via pode ter, com a ocupação nunca abaixo da fila. A confiança declarada é 1/(1 + `noise_sd`), e é ela que diz ao controlador se deve combinar as leituras no tempo (ver abaixo).

**Controlador de cruzamento** (papel CONTROLO_SINAIS). No primeiro segundo subscreve os quatro sensores das suas entradas, cada um na sua conversa. Depois, a cada segundo:

1. Trata o correio. Uma leitura ou um `NeighbourState` mais antigo do que o último recebido é ignorado, porque com variação no atraso as mensagens podem chegar fora de ordem.
2. Repete as subscrições que ficaram sem resposta ou cujas leituras pararam.
3. Decide com a regra de max-pressure. As filas das entradas vêm das leituras, e as das saídas vêm do `NeighbourState` de cada vizinho. Um vizinho calado há 3 períodos fica fora da média.
4. Muda o seu sinal, se for caso disso (regra R4), e, a cada período de estado, envia aos vizinhos as filas frescas das suas entradas.

Conhece os sensores e os vizinhos pela configuração, sem diretório central (regra R1).

- **Modo `fallback`.** Se faltar uma leitura fresca de alguma entrada, a regra não tem o que pesar nessa aproximação, e o controlador segue o plano afinado até as leituras voltarem. Isto acontece nos 2 primeiros segundos de cada corrida, porque a subscrição leva 1 s a chegar e a primeira leitura outro, e sempre que um sensor falha. O modo vai no `NeighbourState`.
- **Leituras com ruído.** Uma leitura com confiança abaixo de 1 tem ruído, e a regra de max-pressure compara pressões que diferem por poucos veículos. Por isso o controlador pesa, em cada via de entrada, a média das últimas 3 leituras ainda válidas, e é essa média que envia aos vizinhos no `NeighbourState`. Saber se uma fase tem alguém à espera, para o vermelho máximo, continua a vir da última leitura. Com confiança 1 conta só a última, porque a média só acrescentaria atraso.
- **Repetições.** Uma subscrição sem resposta em 3 s, ou cujas leituras param durante 3 períodos, é enviada outra vez na mesma conversa e com o mesmo `msg_id`, até 3 vezes. O sensor reconhece a repetição pela conversa: se já a conhece, volta a aceitar sem abrir outra série de leituras. Depois disso o controlador desiste e cancela-a, para o caso de o sensor a ter aceitado numa resposta que se perdeu. Uma leitura também conta como aceitação, pela mesma razão.
- **Identificadores reprodutíveis.** As conversas são identificadas pelo JID do controlador e por um contador (`ConversationIds`), e não pelo `new_conversation_id`, que é aleatório. Com a mesma semente, o registo de eventos sai igual de corrida para corrida, mensagens incluídas, e um teste automático confirma-o.

Por omissão, os sensores leem de 1 em 1 s e os controladores enviam o estado de 1 em 1 s. A secção "Custo da descentralização" mostra o efeito do período.

### Deteção, verificação e resposta a incidentes

Um incidente bloqueia o fim de uma via, total ou parcialmente (`traffic/sim/world.py`, classe `Incident`). Os veículos continuam a entrar e a fazer fila, e a fila propaga-se para trás à medida que a via enche. Só uma unidade no local o desfaz, depois de lá trabalhar o tempo que ele pede. Nenhum agente lê o incidente diretamente: cada fonte vê só o seu efeito.

**Fontes.**

- *Sensor da via* (`traffic/agents/sensor.py`). Conta os veículos que saem à linha de paragem, como uma espira. Se houver pelo menos 3 veículos na fila e nenhum sair durante 90 s, suspeita de um bloqueio e relata-o ao controlador do cruzamento no fim da via, com confiança 0,6. Repete o relato de 240 em 240 s enquanto a paragem durar. Os 90 s ficam acima do vermelho mais longo possível, que é o vermelho máximo do max-pressure mais a limpeza, cerca de 66 s. A confiança é modesta porque uma via cheia a jusante pára o trânsito como um bloqueio, e o sensor não distingue as duas coisas.
- *Sensor avariado.* Lança falsos alarmes em instantes aleatórios, com a média configurada no cenário.
- *Veículo ligado* (`traffic/agents/vehicle.py`). Se está na fila de uma via bloqueada há 10 s, vê o obstáculo e relata-o uma vez, com confiança 0,9. Numa via que só está congestionada não vê obstáculo nenhum, por isso nunca relata o congestionamento que o incidente provoca a montante.
- *Chamadas telefónicas* (`traffic/agents/hotline.py`). Chegam à mesma hora que na resposta convencional, mas ao controlador local, com confiança 0,95.

**Verificação** (`traffic/agents/verification.py`, no controlador). Os relatos sobre uma via juntam-se numa janela de 300 s. O incidente fica confirmado quando há pelo menos 2 fontes diferentes e a soma dos pesos chega a 0,8. O peso de um relato é a reputação da fonte vezes a confiança declarada. Uma fonte nova começa com reputação 0,7, por isso:

- um veículo e o sensor da via chegam (0,63 + 0,42);
- dois veículos chegam;
- um relato isolado, de qualquer fonte, não chega.

**Paragem persistente.** Uma via que enche atrás de um bloqueio deixa de receber veículos ligados, e pode ficar só o sensor. Por isso, uma única fonte também confirma se:

- repetir o relato da mesma paragem, com cada relato a 120–300 s do anterior. O sensor repete-o de 240 em 240 s, por isso a paragem tem de durar cerca de 330 s;
- tiver reputação de pelo menos 0,5;
- e o controlador não conseguir explicar a paragem de outra forma.

A paragem fica explicada quando alguma das saídas da via está anunciada como bloqueada por um vizinho, ou tem a fila a 90% da capacidade ou mais. Nesse caso é congestionamento propagado, não um incidente na via. A explicação usa só o que o controlador já sabe pelos `NeighbourState` e `IncidentConfirmed` dos vizinhos. Um relato que chega menos de 120 s depois do anterior da mesma fonte é tratado como duplicado, para uma fonte não se confirmar a si própria repetindo-se.

Quando a unidade encontra o bloqueio, todas as fontes desse incidente ganham reputação. Quando não encontra nada, perdem metade. Um relato que caduca sem ninguém o corroborar custa 10% à fonte, a não ser que o controlador tenha explicado a paragem por uma saída bloqueada ou cheia quando o relato chegou. Nesse caso o sensor disse a verdade sobre o que mede, e só a leitura de que havia um incidente estava errada, por isso não perde nada. Assim, um sensor avariado consegue, no máximo, um ou dois falsos alarmes pela regra da persistência: cada falso alarme desfeito leva a reputação dele abaixo de 0,5, e daí em diante ele já não confirma nada sozinho.

**Ao confirmar**, o controlador:

1. regista a confirmação;
2. avisa os vizinhos (`IncidentConfirmed`) e passa a pôr a via em `blocked` em todos os `NeighbourState`, até o incidente fechar. O vizinho a montante trata a via bloqueada como cheia, para não lhe mandar mais veículos. Enquanto o controlador do incidente fala, o último estado que dele chegou manda: um aviso perdido corrige-se no segundo seguinte. Se ele se calar, o vizinho acredita no último bloqueio conhecido durante 600 s;
3. deixa de contar a via na pressão, porque não vale a pena dar verde a quem não pode sair;
4. abre um Contract Net com todas as unidades que conhece (regra R5).

**Contract Net** (`traffic/agents/contracts.py` e `traffic/agents/unit.py`).

- Cada unidade livre licita com o tempo que leva a chegar, e uma unidade ocupada recusa. O prazo dos lances é de 3 s.
- Ganha o lance mais curto. As outras unidades recebem a rejeição com o motivo, e um lance atrasado é rejeitado como tal.
- Sem lances, o controlador volta a chamar 30 s depois, numa conversa nova.
- A unidade só sabe se há bloqueio e quanto trabalho ele pede quando chega ao local. Responde `TaskDone` quando a via fica livre, ou `TaskFailed` com o motivo `nothing found` se o alarme era falso.
- Outra falha, ou o silêncio da unidade para lá do prazo, reabre o contrato numa conversa nova, depois de a unidade ser mandada cancelar (regra R7).
- Uma unidade licita para um só anúncio de cada vez, porque um lance aceite a compromete. Se a adjudicação se perder, o lance caduca 10 s depois do prazo.

No fim, o controlador atualiza a reputação das fontes e avisa os vizinhos de que a via está livre (`IncidentCleared`).

### Corredores verdes para veículos de emergência

Implementados em `traffic/agents/emergency.py` (o veículo, que inicia o FIPA-Request) e `traffic/agents/corridors.py` (o controlador, que participa).

**O veículo** (papel TRÂNSITO_EMERGÊNCIA). Ao entrar numa via que acaba num cruzamento, pede ao controlador desse cruzamento um corredor (`CorridorRequest`), com o segundo a que chega à linha de paragem. Como passa à frente da fila, sabe esse segundo desde que entra na via. Cada pedido é uma conversa própria. Se não tiver resposta em 3 s, repete o pedido na mesma conversa e com o mesmo `msg_id`, até 2 vezes, e depois desiste. Uma recusa, ou o silêncio, deixa-o atravessar como sem o sistema. Se o controlador libertar o corredor com `CorridorFailed` e o veículo ainda estiver na via, pede outra vez, uma só vez, numa conversa nova.

**O controlador.** Concede o corredor (`CorridorGranted`) se o pedido vier de uma das suas entradas; senão recusa (`CorridorRefused`), com o motivo. Se o pedido colidir com um corredor já concedido no outro eixo, concede os dois e decide a ordem de passagem com o leilão de prioridade descrito abaixo. Só a variante `system:fcfs` recusa o segundo. A um pedido repetido responde com a mesma resposta. Depois de conceder, deve ao veículo o fim do protocolo: `CorridorDone` quando o vê atravessar, ou `CorridorFailed` se ele não atravessar até 30 s depois da hora prevista, para o verde nunca ficar preso.

Enquanto o corredor está aberto, o pedido prevalece sobre o max-pressure e sobre o plano de recurso (regra R2), mas nunca sobre o verde mínimo e a limpeza (regra R3). O controlador age em duas janelas antes da chegada prevista:

- nos últimos 5 s (a limpeza mais 2 s), muda para a fase do veículo;
- nos 15 s antes disso (um verde mínimo, mais a limpeza, mais 2 s), só se recusa a sair dessa fase.

A segunda janela evita que o max-pressure mude de fase pouco antes da primeira e que o verde mínimo da fase nova impeça a mudança a tempo. Os dois valores saem dos limites dos sinais do cenário (`corridor_config` em `traffic/experiments/run_agents.py`).

#### Leilão de prioridade

Dois corredores em eixos cruzados entram em conflito quando as suas janelas se sobrepõem, isto é, quando as ambulâncias chegam a menos de 20 s uma da outra. Não podem ter verde as duas ao mesmo tempo: uma passa primeiro e a outra espera pela mudança de fase. Quem passa primeiro decide-se com um **leilão VCG** (Vickrey-Clarke-Groves) de lance fechado, que o controlador do cruzamento conduz sozinho (`CorridorManager._auction` em `traffic/agents/corridors.py`).

- **Lance.** Cada `CorridorRequest` leva um lance fechado (`bid`): a urgência da chamada, de 1 a 3, que diz quanto vale cada segundo de atraso dessa ambulância. A urgência vem da triagem da chamada (campo `urgency` de cada ambulância no cenário), não da tripulação. O controlador só abre os lances se houver conflito, e nenhuma ambulância vê o lance das outras.
- **Ordem.** O controlador compara as duas ordens possíveis: a ambulância nova antes dos corredores já concedidos com que colide, ou depois deles. Para cada ordem estima os atrasos: quem passa primeiro passa à hora prevista, e os outros esperam até 5 s (`lead_s`) depois da última ambulância do primeiro grupo, o tempo de limpar o cruzamento e mudar de fase. Escolhe a ordem com menor soma de lance × atraso. Em caso de empate passam primeiro os corredores já concedidos, que é a regra antiga de quem pede primeiro.
- **Ninguém é recusado.** As duas ambulâncias ficam com corredor, e o controlador serve-as pela ordem decidida: cada corredor tem uma posição (`rank`), que por omissão é a hora prevista e que o leilão muda quando inverte a ordem. Se a ambulância nova vai em segundo, o `green_at` da concessão diz-lhe quando conta ter verde. A que já tinha corredor e passa para segundo não é avisada: o FIPA-Request não tem mensagem para mudar um acordo, e o corredor continua garantido, só mais tarde.
- **Preço.** Cada ambulância paga o atraso que impõe às outras, pesado pelos lances delas: é a regra do pivô de Clarke. Quem passa primeiro paga o atraso pesado de quem espera, e quem espera não paga nada. Com estes preços, declarar a urgência verdadeira é estratégia dominante em cada leilão. O preço vai no `CorridorDone` e só se paga se o corredor for usado.
- **Créditos.** Cada ambulância tem um orçamento de créditos de prioridade para a viagem (`priority_credits`, 60 por omissão; um crédito é um segundo de atraso de uma chamada de urgência 1). Paga os preços com eles. Sem créditos, licita 0: o seu atraso deixa de contar e passa depois de quem ainda licita. Sem o orçamento, o preço não custava nada, e todas as tripulações teriam razão para declarar urgência 3.

Exemplo, com a ambulância A (urgência 1) a chegar ao segundo 100 e B (urgência 3) ao 101, em eixos cruzados:

| Ordem | Atraso de A | Atraso de B | Custo pesado |
|---|---:|---:|---:|
| A primeiro | 0 | 100 + 5 − 101 = 4 s | 3 × 4 = 12 |
| B primeiro | 101 + 5 − 100 = 6 s | 0 | 1 × 6 = 6 |

Passa B primeiro e paga 6 créditos, o atraso que impõe a A. Se B chegasse 5 s depois de A, a ordem de chegada não atrasava ninguém (100 + 5 − 105 = 0), e o leilão mantinha-a fossem quais fossem os lances. O leilão só inverte a ordem quando as chegadas estão muito próximas, que é quando a ordem importa.

Porque é este leilão e não outro:

- **Uma só ronda, sem mensagens a mais.** A ambulância pede cerca de 23 s antes de chegar, e o controlador precisa de 20 s para preparar o verde. Não há tempo para um leilão inglês ou holandês, com várias rondas. Os lances vão nos próprios pedidos, e o controlador decide logo que recebe o segundo.
- **VCG em vez de "ganha o lance mais alto".** O objetivo é o menor atraso pesado pela urgência, e o VCG escolhe exatamente a ordem que o minimiza, dados os lances. Com um só corredor de cada lado, o preço é o de Vickrey: o perdedor tinha o lance que decide quanto custa ganhar.
- **Contra o Contract Net.** O Contract Net é um leilão reverso (ganha o menor tempo de chegada) de primeiro preço, para atribuir uma tarefa a uma unidade. Este é um leilão direto (conta a maior urgência) de preços VCG, para ordenar o acesso a um recurso partilhado, o verde do cruzamento.

Limites conhecidos:

- **O modelo de atraso é simples.** Supõe que a segunda ambulância espera 5 s depois da primeira. Se a fase da primeira acabou de abrir, o verde mínimo pode fazê-la esperar mais. Nas corridas do cenário `emergencies`, 46 das 50 estimativas acertaram com 1 s de diferença, e nas outras 4 a espera real foi 3 a 6 s maior, por causa do verde mínimo.
- **A verdade só é dominante em cada leilão isolado.** Com o orçamento da viagem, uma ambulância podia guardar créditos para um cruzamento mais à frente. Como as ambulâncias são da cidade, a urgência vem da triagem e os conflitos são raros, não nos parece um risco prático.
- **O controlador confia no preço que a própria ambulância desconta.** Uma ambulância que não descontasse ficaria com créditos para sempre. Numa cidade a sério, a contabilidade dos créditos teria de ser auditada, por exemplo pela central que faz a triagem.

### Sugestões de rota

Implementadas em `traffic/agents/advice.py` (o controlador, papel ACONSELHAMENTO_ROTAS) e `traffic/agents/vehicle.py` (o veículo ligado, papel VIAGEM_LIGADA).

**O veículo ligado** avisa, ao entrar numa via que acaba num cruzamento, o controlador desse cruzamento de que se aproxima (`VehicleApproaching`). Quando recebe uma sugestão desse controlador, e só dele, olha para a rota que lhe falta:

- se não usa nenhuma das vias a evitar, ignora a sugestão;
- se usa, e o condutor segue sugestões, toma a rota mais curta que as evita, sem voltar para trás, desde que tenha no máximo mais 2 vias;
- senão, mantém a rota.

Se o condutor segue sugestões é sorteado uma vez por viagem, com a probabilidade `connected_vehicles.compliance` do cenário. A sugestão só vale para o cruzamento seguinte: um veículo a dois cruzamentos de um bloqueio só fica a saber dele quando lá chegar perto, e só se o bloqueio estiver numa das saídas desse cruzamento.

**O controlador** guarda os veículos que se aproximam durante 180 s. Em cada segundo vê quais das suas saídas deve desaconselhar:

- as bloqueadas por um incidente que o vizinho confirmou (o `IncidentConfirmed` que já recebia);
- as que estão quase cheias, pela fila que o vizinho indica no `NeighbourState`: entram com 80% da capacidade e saem abaixo de 60%.

Quando o conjunto muda, envia-o a cada veículo da lista que ainda não o recebeu. Um veículo que chega enquanto há saídas a evitar recebe-o logo. O controlador nunca sabe para onde vai o veículo: diz só quais das suas saídas estão más.

O atraso de um veículo que muda de rota conta sempre em relação à rota com que partiu, para um desvio não parecer mais rápido do que foi.

### Gestor de incidentes da cidade (BDI)

Implementado em `traffic/agents/incident_manager.asl` (os planos, em AgentSpeak), `traffic/agents/incident_manager.py` (as mensagens que viram crenças, as ações e os protocolos) e `traffic/mas/bdi.py` (o interpretador no relógio simulado). Corre na variante `system:bdi`, que é o sistema completo com o gestor por cima.

**Porque existe.** Cada controlador contrata a unidade do seu incidente por Contract Net, e uma unidade licita no primeiro concurso que ouve. É uma atribuição gulosa (ver "Ligação aos conceitos das aulas"): no `incident_stress`, com um só reboque e quatro sensores avariados, o reboque ia a falsos alarmes enquanto o incidente real esperava. E um falso alarme confirmado não custa só a viagem: enquanto não fecha, o controlador dá a via por bloqueada e os vizinhos mandam o trânsito à volta. Nenhum controlador vê os outros incidentes, por isso nenhum pode decidir isto. O gestor vê a cidade inteira, mas só pede: quem decide continua a ser o controlador de cada incidente.

**Crenças.** Vêm das mensagens que recebe, e cada uma vira uma crença em AgentSpeak:

- dos controladores, pelo `IncidentStatus` de cada incidente que confirmaram: `incident(I, Via, Cruzamento)`, `stage(I, Estado)` (a concurso, adjudicado, à espera), `assigned(I, Unidade, Chegada)`, `sources(I, N)`, `source_of(I, Fonte)` e `persistent(I)`;
- dos controladores, pelo `CongestionAlert`: `hotspot(Cruzamento, Via)`, as saídas quase cheias;
- das ambulâncias, pelo `EmergencyRoute` que enviam ao entrar em cada via: `ahead(Veículo, Via)`, as vias que ainda têm pela frente;
- das suas perguntas: `observed(I, T, Fila, FilaMínima, Ocupação, Capacidade)`, o que o sensor da via mede agora;
- dele próprio: `reliability(Fonte, R)`, a fiabilidade que atribui a cada fonte, revista quando um incidente acaba, e `flowing(I, K)`, quantas observações viram a fila esvaziar.

**Desejos.** São os três objetivos permanentes que os planos servem:

- **D1, minimizar a perturbação.** As unidades vão primeiro aonde o bloqueio é mais provavelmente real, e não se gastam em falsos alarmes.
- **D2, manter o acesso de emergência.** Um incidente no caminho de uma ambulância passa à frente dos outros.
- **D3, restabelecer o fluxo normal.** Um incidente fecha logo que a via volta a andar, para os vizinhos deixarem de a evitar: um falso alarme, ou um incidente já desfeito cujo `TaskDone` se perdeu. Quando um incidente acaba, retoma-se o que ficou suspenso por causa dele.

**Intenções.** Cada linha é um plano, ou um grupo de planos, do ficheiro `.asl`:

| Intenção | Quando a adota | O que faz | Quando a revê ou larga |
|---|---|---|---|
| Questionar um incidente (`!observe`) | Um incidente novo é duvidoso: credibilidade abaixo de 0,5 | Pergunta ao controlador, de 30 em 30 s, o que o sensor mede (FIPA-Query), até 10 vezes | Larga-a quando a fila mínima chega a 3 veículos (há bloqueio) ou o incidente acaba |
| Vigiar a via depois da chegada (`!watch`, `!check`) | Uma unidade é adjudicada | Um minuto depois da hora de chegada, pergunta de 30 em 30 s o que o sensor mede, até 12 vezes | Acaba quando o incidente fecha |
| Fechar o incidente | Duas observações seguidas viram a fila esvaziar | Pede ao controlador que o feche (`dismiss`) | Larga-a se o controlador recusar, porque as suas leituras não concordam |
| Mandar a unidade primeiro a outro incidente (`!reallocate`) | Um incidente fica à espera de unidade, e a única que serve vai a caminho de outro que vale menos, a mais de 10 s de lá chegar | Pede ao controlador do primeiro que a liberte e só volte a chamar 120 s depois; quando ele confirma, pede ao do segundo que chame já | Se o segundo arranjar unidade antes da confirmação, a intenção perdeu o sentido: desfaz a libertação, pedindo ao primeiro que chame já. Se o primeiro recusar ou não responder em 5 s, larga-a |
| Retomar o que esperou (`!resume_held`) | Um incidente acaba | Pede que chame já um incidente libertado antes, se ainda for credível e estiver à espera | — |

**Deliberação.** Quando um incidente B fica à espera, o gestor compara as duas linhas de ação que tem: deixar a unidade ir para o incidente A, onde já vai, ou mandá-la primeiro a B. Para isso dá um valor a cada incidente, credibilidade vezes impacto, com regras em AgentSpeak:

```prolog
credibility(I, 1.0) :- blocking(I).                          // a fila nunca esvazia
credibility(I, 0.1) :- not blocking(I) & refuted(I).          // esvaziou duas vezes
credibility(I, 0.9) :- not blocking(I) & not refuted(I) & independent(I).
credibility(I, C) :- not blocking(I) & not refuted(I) & not independent(I)
                     & source_of(I, S) & reliability_of(S, R) & C = R * 0.5.
impact(I, 3) :- urgent(I).                                    // no caminho de uma ambulância
impact(I, 2) :- not urgent(I) & disruptive(I).                // a via está cheia
impact(I, 1) :- not urgent(I) & not disruptive(I).
value(I, V) :- credibility(I, C) & impact(I, M) & V = C * M.
worth_more(B, A) :- value(B, VB) & value(A, VA) & margin(D) & VB > VA + D.
```

Só muda de linha de ação se B valer mais do que A por pelo menos 0,3, para não trocar de ideias por pouco, e se a unidade ainda estiver a mais de 10 s de A. Um alarme do sensor sozinho, com a reputação inicial de 0,7, vale 0,35; um incidente com dois veículos ligados vale 0,9; o mesmo no caminho de uma ambulância vale 2,7. Estes números foram escolhidos à mão, pelo raciocínio acima, e não afinados em sementes à parte, como o plano fixo e o max-pressure.

**Questionar antes de gastar, e verificar depois.** Uma via bloqueada no fim mantém veículos na linha de paragem: a fila nunca chega a zero. Numa via que só pareceu parada, a fila esvazia em cada verde. Por isso o controlador guarda os últimos 30 s de filas de cada entrada e, quando o gestor pergunta, diz a fila atual e a mais pequena desse intervalo (`ObservationReport`). É uma segunda observação, diferente da que confirmou o incidente: o sensor avariado dá falsas suspeitas de paragem, mas as leituras da fila continuam certas.

**Compromisso.** No livro do Wooldridge, um agente *single-minded* mantém uma intenção até a julgar cumprida ou impossível, e um *open-minded* mantém-na enquanto ela servir os seus desejos. O gestor é *open-minded*. Cada intenção larga-se quando é cumprida (a observação mostra um bloqueio, e deixa de perguntar), quando se torna impossível (o controlador recusa ou não responde) e também quando deixa de servir: a libertação pedida para B desfaz-se se B arranjar unidade entretanto. Em AgentSpeak isto é natural: cada plano tem um contexto, que se volta a avaliar a cada passo, e os eventos de crença (`+stage(B, awarded)`) disparam a revisão.

```prolog
+stage(B, waiting) : not held(B) & not releasing(_, _) & not releasing(B, _)
                     & assigned(A, U, ArriveAt) & far(ArriveAt) & worth_more(B, A)
    <- !reallocate(U, A, B).

+stage(B, awarded) : releasing(A, B)
    <- .note(revise, reallocate, A, B); -releasing(A, B); +obsolete(A).
```

**Aprender com os resultados.** Quando um incidente acaba, o controlador diz se era real. O gestor revê a fiabilidade de cada fonte desse incidente: sobe 30% do que falta até 1, se era real, e cai para metade, se não era. É a mesma regra da reputação do controlador, mas o gestor junta o que se passou em todos os cruzamentos.

**O que o controlador faz com cada pedido.** Decide sempre ele:

- `release`: liberta a unidade e espera o tempo pedido antes de voltar a chamar, se a unidade ainda estiver a mais de 5 s do local. Senão recusa: pode já estar a trabalhar.
- `call_now`: chama as unidades já, se o contrato estiver à espera.
- `dismiss`: fecha o incidente, se a fila da via tiver chegado a zero nos últimos 30 s das suas próprias leituras, e avisa os vizinhos de que a via está livre (`IncidentCleared`). Senão recusa. Se nenhuma unidade chegou ainda ao local, ninguém tirou nada dali: era um falso alarme, a unidade é mandada cancelar e as fontes perdem metade da reputação, como quando a unidade não encontra nada. Se a unidade já lá chegou, desfez o bloqueio e o relato perdeu-se, ou não encontrou nada e esse relato perdeu-se; o controlador fecha o incidente sem julgar as fontes.

Uma unidade mandada cancelar a meio da viagem fica no último cruzamento por onde passou, e a viagem seguinte parte daí.

### Serviços

O modelo de serviços do Gaia descreve, para cada agente, as funções que cumpre, com as entradas, as saídas e as condições antes e depois. Os serviços saem das atividades e dos protocolos dos papéis. Os números são os valores por omissão do código.

| Serviço | Agente (papel) | Entradas | Saídas | Pré-condição | Pós-condição |
|---|---|---|---|---|---|
| Aceitar subscrição | Sensor (MEDIÇÃO) | `ReadingSubscription` | `SubscriptionAgreed` ou `SubscriptionRefused` | — | aceita só a sua via e um período de pelo menos 1 s; uma conversa nova do mesmo subscritor substitui a antiga |
| Enviar leituras | Sensor (MEDIÇÃO) | fila e ocupação da via, com ruído | `SensorReading` por período | subscrição ativa | cada leitura vale 3 períodos (`ttl_s`) |
| Suspeitar de bloqueio | Sensor (MEDIÇÃO) | veículos que saem na linha de paragem | `IncidentReport` com confiança 0,6 | pelo menos 3 na fila e nenhum a sair há 90 s | repete de 240 em 240 s enquanto a paragem durar |
| Manter subscrições | Controlador (CONTROLO_SINAIS) | respostas e leituras dos 4 sensores | `ReadingSubscription` repetida ou `SubscriptionCancel` | sem resposta em 3 s ou sem leituras há 3 períodos | no máximo 3 repetições; depois cancela |
| Decidir a fase | Controlador (CONTROLO_SINAIS) | leituras frescas, `NeighbourState` dos vizinhos | mudança de `signal[n]` | leituras frescas de todas as entradas; senão, modo `fallback` com o plano afinado | muda só se a outra fase tiver mais 2 veículos de pressão ou esperar há 60 s; verde mínimo e limpeza respeitados (R3) |
| Partilhar estado | Controlador (CONTROLO_SINAIS) | filas das entradas, fase, modo | `NeighbourState` aos vizinhos, de 1 em 1 s | — | um vizinho calado há 3 períodos sai da média |
| Verificar incidente | Controlador (VERIFICAÇÃO_INCIDENTES) | `IncidentReport` dos sensores, veículos e linha telefónica | `IncidentConfirmed` aos vizinhos | 2 fontes com peso de 0,8, ou uma fonte persistente, numa janela de 300 s | a via sai da pressão e abre-se um concurso (R5) |
| Contratar unidade | Controlador (GESTÃO_CONTRATOS) | incidente confirmado, `Proposal` e `ProposalDeclined` | `CallForProposals`, `ProposalAccepted`, `ProposalRejected` | incidente confirmado | uma unidade adjudicada de cada vez (R7); sem lances, nova chamada 30 s depois |
| Fechar incidente | Controlador (VERIFICAÇÃO_INCIDENTES) | `TaskDone` ou `TaskFailed` | `IncidentCleared` aos vizinhos | contrato adjudicado | reputação das fontes sobe ou cai para metade |
| Conceder corredor | Controlador (CONTROLO_SINAIS) | `CorridorRequest` | `CorridorGranted` ou `CorridorRefused`; depois `CorridorDone` (com o preço) ou `CorridorFailed` | pedido de uma das suas entradas; se colidir com outro corredor no eixo cruzado, leilão de prioridade para a ordem de passagem | verde na fase do veículo à chegada, ou logo a seguir ao corredor que passa antes; o corredor acaba no máximo 30 s depois da hora prevista |
| Aconselhar rotas | Controlador (ACONSELHAMENTO_ROTAS) | `VehicleApproaching`, `NeighbourState`, `IncidentConfirmed` | `RouteAdvice` | alguma saída bloqueada ou com fila de 80% da capacidade | cada veículo recebe cada conjunto de saídas uma só vez |
| Anunciar aproximação | Veículo ligado (VIAGEM_LIGADA) | entrada numa via que acaba num cruzamento | `VehicleApproaching` ao controlador desse cruzamento | — | o controlador guarda-o durante 180 s |
| Relatar obstáculo | Veículo ligado (VIAGEM_LIGADA) | a fila em que está | `IncidentReport` com confiança 0,9 | na fila de uma via bloqueada há 10 s | um só relato por bloqueio |
| Avaliar sugestão | Veículo ligado (VIAGEM_LIGADA) | `RouteAdvice` do controlador seguinte | nova rota, ou nenhuma | a rota que falta usa uma via a evitar e o condutor segue sugestões | desvio de, no máximo, mais 2 vias |
| Pedir corredor | Veículo de emergência (TRÂNSITO_EMERGÊNCIA) | entrada numa via que acaba num cruzamento | `CorridorRequest` com a urgência como lance (0 sem créditos) | — | sem resposta em 3 s repete, até 2 vezes; depois atravessa como sem corredor; desconta dos créditos o preço que vem no `CorridorDone` |
| Licitar | Unidade (RESPOSTA_INCIDENTE) | `CallForProposals` | `Proposal` com o tempo de chegada, ou `ProposalDeclined` | livre e sem outro lance pendente | um lance aceite compromete-a; caduca 10 s depois do prazo |
| Resolver incidente | Unidade (RESPOSTA_INCIDENTE) | `ProposalAccepted`, o local | `TaskDone` ou `TaskFailed` (`nothing found`) | adjudicação recebida | via livre, ou alarme falso comunicado |
| Informar a cidade | Controlador (VERIFICAÇÃO_INCIDENTES, GESTÃO_CONTRATOS) | mudança de estado de um incidente seu, ou das saídas quase cheias | `IncidentStatus`, `CongestionAlert` ao gestor | variante `system:bdi` | o gestor sabe sempre o último estado |
| Responder a uma observação | Controlador (VERIFICAÇÃO_INCIDENTES) | `ObservationRequest` | `ObservationReport` com a fila atual e a mínima dos últimos 30 s, ou `ObservationRefused` | leitura fresca da via | — |
| Intervir num contrato | Controlador (GESTÃO_CONTRATOS) | `InterventionRequest` | `InterventionDone` ou `InterventionRefused` | pedido do gestor; para libertar, unidade a mais de 5 s; para fechar, fila a zero nos últimos 30 s | libertar: o contrato espera; chamar já: novo concurso; fechar: `IncidentCleared`, e, se a unidade ainda não chegou, falso alarme com a reputação a metade |
| Questionar um incidente | Gestor (SUPERVISÃO_INCIDENTES) | incidente com credibilidade abaixo de 0,5 | `ObservationRequest` de 30 em 30 s | — | no máximo 10 perguntas; para quando há bloqueio |
| Reafetar uma unidade | Gestor (SUPERVISÃO_INCIDENTES) | incidente à espera, unidade a caminho de outro | `InterventionRequest` `release`, depois `call_now` | o que espera vale mais 0,3; unidade a mais de 10 s | a unidade vai primeiro ao que vale mais, ou a intenção é largada |
| Fechar um incidente | Gestor (SUPERVISÃO_INCIDENTES) | duas observações seguidas com a fila a esvaziar, de um incidente duvidoso ou depois da chegada da unidade | `InterventionRequest` `dismiss` | — | a via volta a contar; num falso alarme, a fiabilidade das fontes cai |
| Anunciar a rota | Veículo de emergência (TRÂNSITO_EMERGÊNCIA) | entrada numa via | `EmergencyRoute` ao gestor | variante `system:bdi` | rota vazia no fim da viagem |

Os quatro papéis do controlador partilham o que ele sabe. É por isso que o mesmo `NeighbourState` serve para decidir a fase, para explicar uma paragem sem a confundir com um incidente e para saber que saídas desaconselhar.

### Esquemas de mensagens

Implementados em `traffic/mas/messages.py`, seguindo as especificações em `FIPA.pdf`. Todos os corpos levam `sim_time`, `ttl_s`, `msg_id` e `reply_by`. O `ttl_s` deixa descartar conteúdo velho. Uma repetição leva o mesmo `msg_id`, mas quem a recebe reconhece-a pela conversa (`thread`) e pelo estado em que esta já está, não pelo `msg_id`, que serve só para seguir uma mensagem. Por ser aleatório, o `msg_id` fica fora do registo de eventos.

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
| `CorridorRequest` | request | fipa-request | emergência → controlador | `vehicle`, `from_link`, `eta_s`, `bid` |
| `CorridorGranted` | agree | fipa-request | controlador → emergência | `vehicle`, `green_at` |
| `CorridorRefused` | refuse | fipa-request | controlador → emergência | `vehicle`, `reason` |
| `CorridorDone` | inform (done) | fipa-request | controlador → emergência | `vehicle`, `price` |
| `CorridorFailed` | failure | fipa-request | controlador → emergência | `vehicle`, `reason` |
| `CorridorCancel` | cancel | fipa-request | emergência → controlador | `vehicle` |
| `CorridorCancelled` | inform (done) | fipa-request | controlador → emergência | `vehicle` |
| `NeighbourState` | inform | | controlador → vizinhos | `node`, `phase`, `mode`, `queues`, `blocked` |
| `IncidentReport` | inform | | sensor ou veículo → controlador | `link`, `kind`, `confidence` |
| `IncidentConfirmed` | inform | | controlador → vizinhos | `incident_id`, `link`, `kind`, `sources` |
| `IncidentCleared` | inform | | controlador → vizinhos | `incident_id`, `link` |
| `VehicleApproaching` | inform | | veículo ligado → controlador seguinte | `link` |
| `RouteAdvice` | inform | | controlador → veículos que se aproximam | `avoid_links`, `reason` |
| `IncidentStatus` | inform | | controlador → gestor | `incident_id`, `link`, `node`, `stage`, `sources`, `persistent`, `unit`, `arrive_at`, `real` |
| `CongestionAlert` | inform | | controlador → gestor | `node`, `links` |
| `EmergencyRoute` | inform | | emergência → gestor | `vehicle`, `links`, `urgency` |
| `ObservationRequest` | query-ref | fipa-query | gestor → controlador | `incident_id`, `link` |
| `ObservationReport` | inform | fipa-query | controlador → gestor | `incident_id`, `link`, `queue`, `min_queue`, `occupancy`, `capacity` |
| `ObservationRefused` | refuse | fipa-query | controlador → gestor | `incident_id`, `reason` |
| `InterventionRequest` | request | fipa-request | gestor → controlador | `incident_id`, `action` (`release`, `call_now`, `dismiss`), `hold_s`, `reason` |
| `InterventionDone` | inform (done) | fipa-request | controlador → gestor | `incident_id`, `action` |
| `InterventionRefused` | refuse | fipa-request | controlador → gestor | `incident_id`, `action`, `reason` |
| `NotUnderstood` | not-understood | o da mensagem recebida | qualquer → remetente | `reason` |

"Inform (done)" e "inform (result)" são as variantes `inform-done` e `inform-result` dos diagramas FIPA. Em ACL, ambas têm a performativa `inform`.

Como isto cumpre as especificações:

- **Identificação da conversa.** O FIPA exige um `conversation-id` único, atribuído por quem inicia e presente em todas as mensagens. No SPADE, esse parâmetro é o `thread`, e `encode` recusa uma mensagem de protocolo sem ele. Num Contract Net, todas as unidades usam o mesmo identificador e distinguem-se pelo remetente.
- **Fim do corredor.** Num FIPA-Request, só quem aceitou pode concluir o pedido, por isso é o controlador que envia `CorridorDone` quando vê o veículo atravessar. Se o veículo não chegar a tempo, envia `CorridorFailed`, e o corredor não fica preso. O `CorridorCancel` serve só para o veículo que muda de rota: usá-lo também na passagem normal transformaria uma exceção do protocolo no caso habitual.
- **Respostas sem `agree`.** No FIPA-Request e no FIPA-Query, o participante pode responder logo com o resultado, sem `agree`, quando faz o que lhe pedem de imediato. É o que o controlador faz com os pedidos do gestor.
- **Prazos.** O prazo dos lances vai no parâmetro `reply-by`, como pede a especificação do Contract Net. É a nossa única diferença em relação ao FIPA: o valor está em segundos simulados, não numa data, porque os agentes correm em tempo simulado.
- **Lances.** Um lance aceite compromete a unidade. Um lance que chegue depois do prazo é rejeitado com o motivo no `reason`.
- **Ordem das leituras.** O FIPA-Subscribe pressupõe que as leituras chegam por ordem. Com variação no atraso (`jitter_s`), isso pode falhar, e o controlador tem de usar o `sim_time` para ignorar uma leitura mais antiga do que a última.
- **Mensagens fora de protocolo.** São `inform` isolados, sem parâmetro `protocol` e sem conversa. O FIPA-ACL permite-o, por isso não inventamos um nome de protocolo para estes casos.

Não há mensagem de sinal de vida: o `NeighbourState` periódico já cumpre essa função, e assim poupam-se mensagens.

### Protocolos de interação

Cada protocolo FIPA é uma máquina de estados por conversa, dentro de um `SteppedBehaviour` (ver a decisão "Protocolos de interação"). Os prazos contam em segundos simulados. Valem para todos estas regras:

- a conversa tem um `thread` atribuído por quem a inicia, e todas as mensagens o levam;
- uma repetição vai na mesma conversa e com o mesmo `msg_id`, e o outro lado reconhece-a pela conversa e responde como da primeira vez;
- uma mensagem que não se consegue descodificar recebe `not-understood` na mesma conversa, e um `not-understood` nunca recebe outro como resposta.

| Protocolo | Base FIPA | Iniciador → parceiro | Prazo de resposta | Repetições | Como acaba |
|---|---|---|---|---|---|
| SubscreverLeituras | Subscribe | controlador → sensor | 3 s | 3 | cancelamento pelo controlador |
| TrocarEstado | `inform` | controlador → vizinho | — | não repete; a mensagem seguinte substitui a perdida | não acaba |
| RelatarIncidente e AnunciarIncidente | `inform` | fonte → controlador → vizinhos | — | o sensor relata de 240 em 240 s | `IncidentCleared` |
| ContratarUnidade | Contract Net | controlador → unidades | 3 s para os lances | nova chamada 30 s depois, se ninguém licitar | `TaskDone`, `TaskFailed` ou cancelamento |
| PedirCorredor | Request | veículo de emergência → controlador | 3 s | 2 | `CorridorDone`, `CorridorFailed` ou recusa |
| AnunciarAproximação e AconselharRota | `inform` | veículo → controlador → veículo | — | — | o veículo passa o cruzamento |
| InformarSituação | `inform` | controlador ou ambulância → gestor | — | não repete; a mensagem seguinte diz o estado novo | o incidente acaba, ou a ambulância chega |
| PedirObservação | Query | gestor → controlador | 5 s | a pergunta seguinte, 30 s depois | `inform` ou `refuse` |
| PedirIntervenção | Request | gestor → controlador | 5 s | não repete: sem resposta, conta como recusa | `inform-done` ou `refuse` |

#### SubscreverLeituras (FIPA-Subscribe)

```mermaid
sequenceDiagram
  participant C as Controlador
  participant S as Sensor
  C->>S: subscribe (ReadingSubscription: via, período)
  alt via que não é a do sensor, ou período abaixo de 1 s
    S-->>C: refuse (SubscriptionRefused)
  else aceite
    S-->>C: agree (SubscriptionAgreed)
    loop a cada período
      S-->>C: inform-result (SensorReading)
    end
    opt o controlador desiste
      C->>S: cancel (SubscriptionCancel)
      S-->>C: inform-done (SubscriptionCancelled)
    end
  end
```

- O controlador abre uma conversa por sensor no primeiro segundo da corrida.
- Sem resposta em 3 s, ou sem leituras durante 3 períodos, repete a subscrição até 3 vezes. Depois cancela-a, para o caso de o sensor a ter aceitado numa resposta que se perdeu.
- Uma leitura também conta como aceitação, pela mesma razão.
- Uma subscrição repetida na mesma conversa recebe outra vez `agree`, sem abrir uma segunda série de leituras. Uma conversa nova do mesmo controlador substitui a antiga: é o que acontece quando um controlador volta de uma avaria.
- O esquema `SubscriptionFailed` existe, mas o sensor nunca o envia. Um sensor que deixa de medir fica calado, e o controlador deteta o silêncio pela regra acima.

#### TrocarEstado (`inform` periódico)

Cada controlador envia, de 1 em 1 s, um `NeighbourState` a cada vizinho, com a fase, o modo (`adaptive` ou `fallback`), as filas das suas entradas (a média das últimas leituras, se tiverem ruído) e as entradas bloqueadas por um incidente que confirmou e ainda não fechou. Não há resposta nem conversa. Uma mensagem perdida não se repete, porque a seguinte chega um segundo depois e a anterior ainda vale 3 períodos. Um vizinho calado há 3 períodos sai do cálculo da pressão. É também o sinal de vida do sistema.

#### RelatarIncidente e AnunciarIncidente (`inform`)

```mermaid
sequenceDiagram
  participant F as Fonte (sensor, veículo ligado ou linha telefónica)
  participant C as Controlador no fim da via
  participant V as Controladores vizinhos
  F->>C: inform (IncidentReport: via, tipo, confiança)
  Note over C: junta os relatos da via numa janela de 300 s
  opt confirmado
    C->>V: inform (IncidentConfirmed: via, fontes)
    Note over C: abre ContratarUnidade (R5)
    C->>V: inform (IncidentCleared), quando a unidade acaba
  end
```

Os relatos não pedem resposta. A fonte não sabe se foi ouvida, e não precisa de saber: o sensor repete enquanto a paragem durar, e cada relato conta durante a janela de 300 s do verificador, venha de que fonte vier. O `ttl_s` que os relatos levam (120 s; 600 s na chamada telefónica) não entra nessa decisão: só as leituras, os estados dos vizinhos e as sugestões de rota são descartados pelo `ttl_s`. As regras de confirmação estão em "Deteção, verificação e resposta a incidentes".

#### ContratarUnidade (FIPA-Contract-Net)

```mermaid
sequenceDiagram
  participant C as Controlador (gestor)
  participant U1 as Reboque 1
  participant U2 as Reboque 2
  C->>U1: cfp (CallForProposals: incidente, via, reply-by)
  C->>U2: cfp (CallForProposals)
  U1-->>C: propose (Proposal: chega em 100 s)
  U2-->>C: propose (Proposal: chega em 150 s)
  Note over C: no prazo, escolhe o lance mais curto
  C->>U1: accept-proposal (ProposalAccepted)
  C->>U2: reject-proposal (ProposalRejected: motivo)
  alt a via fica livre
    U1-->>C: inform-done (TaskDone)
  else não há nada no local
    U1-->>C: failure (TaskFailed: nothing found)
  end
```

- Os lances têm 3 s, no `reply-by`. Uma unidade ocupada, ou com um lance pendente noutro concurso, responde `refuse` (`ProposalDeclined`).
- Um lance que chega depois do prazo é rejeitado como tal. Sem nenhum lance, o controlador chama outra vez 30 s depois, numa conversa nova.
- Se a unidade se calar até 900 s depois da chegada prometida, o controlador manda-a cancelar (`TaskCancel`, respondido com `TaskCancelled`) e reabre o concurso numa conversa nova. O mesmo acontece com um `TaskFailed` que não seja `nothing found` (R7).
- `nothing found` quer dizer falso alarme: o contrato fecha e as fontes perdem metade da reputação.

Na semente 1 do cenário `incident`, com o sistema completo, o diagrama é exatamente o que aconteceu, duas vezes:

- Às 7:45, o controlador de `I_1_2` confirmou pela regra da persistência um falso alarme do sensor avariado em `I_1_3>I_1_2`. Os dois reboques ofereceram 125 s, e ganhou `tow_1` pelo desempate. Chegou e respondeu `TaskFailed` com `nothing found` às 9:55, e o sensor perdeu metade da reputação.
- Às 11:19, o controlador de `I_2_2` confirmou o incidente verdadeiro com dois veículos ligados. `tow_1`, que tinha ficado em `I_1_2`, ofereceu 75 s e `tow_2` 150 s; às 11:23, `tow_1` foi aceite e `tow_2` rejeitado. `tow_1` chegou às 12:38 e enviou `TaskDone` às 15:39, quando a via ficou livre.

#### PedirCorredor (FIPA-Request)

```mermaid
sequenceDiagram
  participant E as Veículo de emergência
  participant C as Controlador do cruzamento seguinte
  E->>C: request (CorridorRequest: via de entrada, chegada prevista, lance)
  alt vem de uma entrada
    opt colide com um corredor concedido no eixo cruzado
      Note over C: leilão VCG: escolhe a ordem com menor atraso pesado pelos lances
    end
    C-->>E: agree (CorridorGranted: verde a partir de)
    Note over C: 15 s antes não sai da fase, e 5 s antes muda para ela (pela ordem decidida)
    alt o veículo atravessa
      C-->>E: inform-done (CorridorDone: preço)
    else não atravessa até 30 s depois da hora prevista
      C-->>E: failure (CorridorFailed)
    end
  else
    C-->>E: refuse (CorridorRefused: motivo)
  end
```

- Cada cruzamento é uma conversa. O veículo pede ao entrar na via, o que dá cerca de 23 s de antecedência.
- Sem resposta em 3 s, o veículo repete até 2 vezes e depois atravessa como se não houvesse sistema. A um pedido repetido, o controlador dá a mesma resposta.
- Depois de um `CorridorFailed`, se o veículo ainda estiver na via, pede outra vez, uma só vez, numa conversa nova.
- O leilão de prioridade não acrescenta mensagens: o lance vai no pedido e o preço na conclusão. Na variante `system:fcfs`, o pedido que colide é recusado (`CorridorRefused`, `conflicting corridor`).
- O controlador trata `CorridorCancel` e responde `CorridorCancelled`, mas nenhum veículo o envia, porque os veículos de emergência não mudam de rota.

#### AnunciarAproximação e AconselharRota (`inform`)

```mermaid
sequenceDiagram
  participant W as Controlador vizinho
  participant C as Controlador seguinte
  participant V as Veículo ligado
  W-->>C: inform (NeighbourState: filas, ou IncidentConfirmed)
  V->>C: inform (VehicleApproaching: via)
  opt há saídas bloqueadas ou com fila de 80% da capacidade
    C-->>V: inform (RouteAdvice: vias a evitar, motivo)
    Note over V: muda de rota se o condutor seguir sugestões e o desvio tiver no máximo mais 2 vias
  end
```

O controlador guarda cada veículo durante 180 s e só lhe volta a escrever quando o conjunto de saídas a evitar muda. Uma saída cheia deixa de contar abaixo de 60% da capacidade. O veículo só ouve o controlador do cruzamento seguinte, e nunca lhe diz o destino.

#### InformarSituação, PedirObservação e PedirIntervenção

```mermaid
sequenceDiagram
  participant A as Controlador de A
  participant G as Gestor de incidentes
  participant B as Controlador de B
  A-->>G: inform (IncidentStatus: A adjudicado, chega às 300)
  B-->>G: inform (IncidentStatus: B à espera)
  Note over G: B vale mais do que A, e a unidade ainda está longe
  G->>A: request (InterventionRequest: release, 120 s)
  alt a unidade ainda está a mais de 5 s
    A-->>G: inform-done (InterventionDone)
    G->>B: request (InterventionRequest: call_now)
    B-->>G: inform-done (InterventionDone)
  else
    A-->>G: refuse (InterventionRefused: motivo)
  end
  opt incidente duvidoso
    G->>A: query-ref (ObservationRequest: via)
    A-->>G: inform (ObservationReport: fila, fila mínima)
    Note over G: a fila esvaziou duas vezes
    G->>A: request (InterventionRequest: dismiss)
    A-->>G: inform-done, se as suas leituras concordarem
  end
```

- Os controladores mandam um `IncidentStatus` sempre que muda o estado de um incidente ou a unidade, e um `CongestionAlert` quando muda o conjunto das saídas quase cheias. As ambulâncias mandam um `EmergencyRoute` ao entrar em cada via, e um vazio no fim da viagem. Só quando o gestor existe.
- O gestor só fala com o controlador de cada incidente, que sabe pelo remetente do `IncidentStatus`. Nunca fala com as unidades.
- O controlador faz o que pode logo, por isso responde com o resultado, sem `agree`. Um pedido sem resposta em 5 s conta como recusado.
- Uma libertação deixa o contrato à espera, com a unidade cancelada. Se o cancelamento se perder, a unidade acaba a viagem e o relato dela continua a contar.

## Ligação aos conceitos das aulas

- **Atos de fala.** Cada mensagem tem uma performativa com o sentido do FIPA-ACL: um `inform` quer que o recetor acredite no conteúdo (uma leitura, um estado, um bloqueio), um `request` pede uma ação que o recetor decide fazer ou não (o corredor), e um `cfp` abre uma negociação. O controlador nunca muda o sinal de outro: só lhe diz o que sabe, e cada um decide (regra R4). É a diferença entre invocar um método e pedir a um agente autónomo.
- **Verificação como voto.** Confirmar um incidente é uma escolha social entre duas hipóteses, há ou não há bloqueio, com um voto ponderado por quota: cada fonte vota com o peso da reputação vezes a confiança, e a hipótese "há" ganha com pelo menos 2 votantes e peso 0,8. A persistência é a exceção, em que uma só fonte com boa reputação decide. A manipulação estratégica que as aulas discutem (votar contra as próprias preferências para mudar o resultado) não se põe, porque as fontes não têm preferências sobre o resultado. A reputação existe para os erros, não para a estratégia. Com só duas hipóteses, a votação reduz-se a uma maioria, aqui pesada, e os resultados de impossibilidade das aulas (Arrow e Gibbard-Satterthwaite) não se aplicam, porque só valem com mais de duas alternativas.
- **Contract Net como leilão.** É um leilão reverso de primeiro preço e licitação fechada, numa só ronda, com o tempo de chegada como preço (ver "Decisões"). Com unidades cooperativas, licitar a verdade é o natural, e o VCG não acrescentaria nada. O limite está noutro sítio: cada incidente tem o seu leilão, e uma unidade licita num de cada vez. Com vários incidentes ao mesmo tempo, a atribuição é gulosa: a unidade vai para o primeiro concurso que ouve, mesmo que valesse mais noutro. A atribuição ótima de várias unidades a vários incidentes seria um leilão combinatório, com o problema de determinação do vencedor que as aulas mostram ser NP-difícil. No `incident_stress`, com um só reboque e falsos alarmes, é isto que faz o incidente real esperar. O gestor de incidentes não resolve o leilão combinatório: decide, um par de incidentes de cada vez, se compensa tirar a unidade a um para a dar a outro, e pede-o aos dois controladores. É uma melhoria local sobre a atribuição gulosa, barata em mensagens, e não a atribuição ótima.
- **Leilão de prioridade como desenho de mecanismos.** Nas ambulâncias, os participantes têm interesses próprios: cada tripulação quer passar primeiro. É o caso em que as aulas pedem um mecanismo compatível com os incentivos, e por isso usamos o VCG, a generalização do leilão de Vickrey. Cada ambulância paga o custo social que impõe às outras, o preço não depende do seu próprio lance, e declarar a urgência verdadeira é estratégia dominante. É de lance fechado e de uma só ronda, porque o inglês e o holandês pedem várias rondas, e entre o pedido e o momento em que o controlador tem de agir há cerca de 3 s. O que se leiloa é a ordem de passagem num cruzamento, e não um conjunto de bens: a determinação do vencedor compara duas ordens e não tem o custo de um leilão combinatório (ver "Leilão de prioridade").
- **Ontologia e linguagem de conteúdo.** Todas as mensagens levam `ontology` = `urban-traffic` e `language` = `json` nos metadados. A ontologia são os esquemas de `traffic/mas/messages.py`: fixam os termos (via, fila, fase, incidente, corredor) e os campos de cada mensagem, e uma mensagem que não lhes obedeça recebe `not-understood`. Não é uma ontologia formal em OWL. É o acordo de vocabulário de que as aulas falam, feito em código e verificado em cada mensagem.
- **Arquiteturas de agentes.** Sensores e veículos são reativos, o controlador é híbrido em camadas, e o gestor de incidentes é um agente BDI escrito em AgentSpeak(L). O BDI está onde a deliberação faz sentido: no nível da cidade, sobre incidentes que duram minutos e recursos que não chegam para todos, e não no ciclo dos semáforos, segundo a segundo.
- **Raciocínio prático.** O gestor faz as duas partes do raciocínio prático do livro do Wooldridge. A deliberação escolhe o que quer: compara o valor dos incidentes e escolhe a que intenção se compromete. O raciocínio meios-fins escolhe como lá chegar: a biblioteca de planos em AgentSpeak, em que cada plano tem um evento, um contexto e um corpo. A estratégia de compromisso é *open-minded*: uma intenção larga-se quando é cumprida, quando é impossível ou quando deixa de servir os desejos (ver "Gestor de incidentes da cidade (BDI)").
- **Simulação baseada em agentes.** Os passos sincronizados são o escalonador por ticks (*time-stepped*) das ferramentas de ABMS: o ambiente avança de segundo a segundo, e em cada tick todos os agentes percebem e agem. A diferença para um ABMS clássico é que os agentes são agentes SPADE que comunicam por FIPA-ACL, e não regras dentro do simulador.
- **Metodologia.** As três fases do Gaia organizam este documento. Os modelos de papéis e de interações foram revistos no fim do desenho arquitetural, como o Gaia pede ("Papéis e interações finais"), e as regras organizacionais R1 a R7 são as restrições que todas as decisões de desenho respeitam.

## Modos de falha

A última coluna diz como ficou em código.

| Falha | Como é detetada | Reação do sistema | Estado |
|---|---|---|---|
| Controlador avariado | Os vizinhos deixam de receber `NeighbourState` durante 3 períodos | O cruzamento fica no plano fixo e os vizinhos deixam de contar com ele no cálculo da pressão | Implementado: o equipamento local segue o plano afinado durante a avaria, e o controlador que volta subscreve os sensores outra vez. Os vizinhos não assumem a verificação de incidentes nas vias do cruzamento avariado; o cenário com a avaria não tem incidentes. Ver em "Limitações" o que acontece a um incidente aberto quando o seu controlador avaria. |
| Sensor silencioso | O controlador deixa de receber leituras | O controlador repete a subscrição até 3 vezes e, enquanto faltar a leitura, segue o plano afinado | Implementado. A proposta inicial, estimar a fila pelos vizinhos, ficou por fazer: nenhum vizinho mede essa via. |
| Sensor com leituras erradas | As suas suspeitas não são corroboradas | A reputação desce e o voto dele pesa menos | Implementado: um alarme isolado custa 10% da reputação, um falso confirmado custa metade. Um alarme que o controlador explica por uma saída cheia não custa nada. |
| Leituras com ruído | O sensor declara confiança abaixo de 1 | Pesar a média das últimas leituras, e não só a última | Implementado: média das últimas 3 leituras válidas |
| Mensagem perdida | Falta de resposta no prazo | Repetir na mesma conversa e com o mesmo `msg_id`, um número limitado de vezes. As mensagens periódicas não se repetem: a seguinte substitui a perdida, e o `ttl_s` diz até quando a última serve. | Implementado no FIPA-Subscribe, no FIPA-Request e no `NeighbourState` |
| Aviso de incidente perdido | Nenhuma: o `IncidentConfirmed` e o `IncidentCleared` não pedem resposta | O estado do incidente segue também no `NeighbourState` de cada segundo, e o mais recente manda | Implementado; medido no cenário `incident_loss` |
| Nenhuma unidade licita | O prazo de `CallForProposals` passa sem propostas | Repetir o anúncio mais tarde | Implementado: nova chamada 30 s depois. A "área maior" deixou de fazer sentido, porque o controlador já chama todas as unidades que conhece. |
| Unidade falha a meio | `TaskFailed` ou tempo excedido | Reabrir o Contract Net (regra R7) | Implementado, numa conversa nova; uma unidade calada é mandada cancelar antes |
| Incidente sem segunda fonte | Só o sensor relata, por não haver veículos ligados na via | A paragem persistente confirma, se nada a explicar; no limite, a chamada telefónica completa a confirmação | Implementado |
| Corredor sem resposta | `CorridorRequest` sem resposta no prazo | O veículo repete e segue pelas regras normais, se for preciso | Implementado: repete até 2 vezes na mesma conversa e depois atravessa como sem corredor |
| Corredor não usado | O veículo aceite não atravessa no tempo previsto | O controlador envia `CorridorFailed` e retoma a decisão normal | Implementado: 30 s depois da hora prevista. Se o veículo ainda estiver na via, pede outra vez, uma só vez. |
| Corredores em conflito | As janelas de um pedido sobrepõem-se às de um corredor já concedido no outro eixo | O controlador concede os dois e decide a ordem de passagem com o leilão de prioridade; quem fica em segundo espera pela mudança de fase | Implementado; medido no cenário `emergencies`. A variante `system:fcfs` recusa o segundo, que atravessa como sem corredor. |
| Gestor de incidentes avariado | Nenhuma: ninguém depende dele | Os controladores contratam como na variante `system` | Por construção: os controladores só fazem o que ele pede |
| Pedido do gestor sem resposta | 5 s sem `InterventionDone` nem `InterventionRefused` | Conta como recusado e a intenção é largada, ou desfeita se já não servir | Implementado |
| Cancelamento de uma unidade libertada perdido | A unidade continua a viagem | O relato dela (`TaskDone` ou `TaskFailed`) continua a contar para o incidente | Implementado |
| `TaskDone` perdido | Sem o gestor, só o prazo de 900 s depois da chegada prevista; com ele, a fila volta a esvaziar | Sem o gestor, a via fica dada como bloqueada até o contrato reabrir e uma unidade não encontrar nada. Com ele, o controlador fecha o incidente logo que a fila esvazia, sem julgar as fontes | Implementado; visto no `incident_loss` |
| Mensagem incompreensível | `decode` rejeita o esquema ou o conteúdo | Responder `not-understood` na mesma conversa, que pode terminar a interação. Um `not-understood` nunca recebe outro como resposta. | Implementado nos sensores e controladores |

## Avaliação

### Métricas

Calculadas em `traffic/sim/metrics.py` a partir do registo de eventos, sem contar os veículos que partem no aquecimento de 300 s.

| Métrica | Em que nos ajuda | Estado |
|---|---|---|
| Tempo de viagem (média e p95) e atraso médio | Efeito global | Implementada |
| Atraso por lado de origem | Quem ganha e quem perde com cada política | Implementada |
| Débito, filas e fila máxima por via | Congestionamento | Implementada |
| Veículos por terminar | Evita médias enganadoras, por excluírem os mais lentos | Implementada |
| Maior paragem sem chegadas | Deteta bloqueio permanente | Implementada |
| Tempo e atraso do veículo de emergência, vermelhos atravessados | Prioridade | Implementada |
| Corredores concedidos, recusados e falhados | Funcionamento do protocolo | Implementada |
| Atraso das ambulâncias pesado pela urgência, atraso por nível de urgência, leilões de prioridade | O que o leilão de prioridade ganha | Implementada |
| Tempo de deteção, falsos alarmes, tempo até resolver | Incidentes | Implementada |
| Veículos que mudaram de rota, e vias acrescentadas por cada mudança | Uso das sugestões | Implementada |
| Atraso por grupo (trânsito do evento e de fundo) e, no de fundo, de quem atravessa a zona do evento e de quem fica fora dela | Efeito do desvio de rotas nos corredores vizinhos | Implementada |
| Mensagens enviadas, perdidas e por veículo | Custo da coordenação | Implementada |
| Peões que atravessaram, espera média, p95 e máxima, botões carregados | O que os carros custam aos peões e o contrário, nas passadeiras com botão | Implementada |

### Cenários

O enunciado exige pelo menos três cenários contrastantes.

| Cenário | O que testa | Parâmetros | Compara com | Estado |
|---|---|---|---|---|
| Hora de ponta direcional (`rush_hour`) | Adaptação dos sinais | 700 veículos/h por terminal de oeste para este durante 15 min, 150 nos outros sentidos | Plano fixo igual e afinado | Pronto |
| Incidente com sensores ruidosos e ambulâncias (`incident`) | Verificação, Contract Net, prioridade | Via bloqueada, ruído e sensor avariado, seis ambulâncias a atravessar | Resposta convencional; sem verificação; sem corredor | Pronto |
| Ambulâncias que se cruzam (`emergencies`) | Leilão de prioridade | Cinco pares de ambulâncias que chegam ao mesmo cruzamento por eixos cruzados, com 0 a 5 s de diferença e urgências diferentes, sobre o tráfego moderado do `incident`, sem incidentes | Regra de quem pede primeiro (`system:fcfs`); sem corredor; planos fixos; max-pressure com informação perfeita | Pronto |
| Chegada a um evento (`event`) e o mesmo com perdas e um controlador avariado (`event_stress`) | Efeito do desvio nos corredores vizinhos e robustez | 90 veículos/h por terminal para `T_east_2` durante 15 min, sobre 150 veículos/h em todos os sentidos; 30% de veículos ligados; no `event_stress`, 5% de perdas e `I_2_3` avariado entre 700 e 1300 s | Adesão de 0%, 30% e 100% às sugestões; plano igual e plano afinado para o evento (NS 22 s, EW 32 s); max-pressure com informação perfeita | Pronto |
| Incidente com perdas (`incident_loss`) | Os protocolos e os avisos de incidente com a rede a perder mensagens | O `incident` com 5% de mensagens perdidas | O mesmo sistema sem perdas | Pronto |
| Hora de ponta na rede real (`boavista_rush`) | O sistema fora da grelha | 150 veículos/h por entrada principal para cada outra direção, 50 para as ruas locais e 40 delas, sem peões | Plano afinado; max-pressure com informação perfeita | Pronto |
| Incidente na rede real (`boavista_incidente`) | Verificação, Contract Net e corredores numa rede irregular | A Avenida da Boavista bloqueada à entrada da Rotunda, ruído, um sensor avariado na Rua de Júlio Dinis, 10% de veículos ligados, seis ambulâncias, sem peões | As referências com resposta convencional; agentes só max-pressure | Pronto |
| Peões na rede real (`boavista_peoes`) | Passadeiras com botão e o controlador que pesa carros e peões | A hora de ponta da Boavista com 120 peões/h em cada uma das 9 passadeiras com semáforo | Plano fixo com os botões avariados e a funcionar; max-pressure com informação perfeita | Pronto |

### Resultados de referência

Hora de ponta na grelha 5×5, com as sementes 1 a 5 e a mesma procura em cada semente. Um ciclo de 60 s nos dois planos fixos. Os agentes correm com sensores sem ruído, leituras de 1 em 1 s e a latência mínima de 1 s, sem perdas. Todas as tabelas desta secção e das seguintes saem de `python -m traffic.experiments tables <tabela>`, com o nome indicado em cada uma, e correm-se com `python -m traffic.experiments run <tabela>`. A última coluna compara cada linha com outra, semente a semente, e dá o intervalo de 95% da diferença: com 5 sementes emparelhadas, uma diferença cujo intervalo não inclui o zero distingue-se da variação entre sementes.

Tabela `rush_reference`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | De oeste (s) | De norte (s) | Tempo de viagem médio (s) | Tempo de viagem p95 (s) | Fila total média | Maior fila numa via | Por terminar | Mensagens por veículo | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Plano igual (27 s + 27 s) | 167,4 ± 13,7 | 212,7 | 113,9 | 357,0 | 546,0 | 183,3 | 38,8 | 0,0 | 0,0 |  |  |
| Plano afinado (NS 18 s, EW 36 s) | 100,1 ± 4,2 | 88,8 | 142,2 | 289,7 | 393,8 | 112,2 | 16,0 | 0,0 | 0,0 | −67,3 ± 12,7 | Plano igual (27 s + 27 s) |
| Max-pressure, informação perfeita | 66,9 ± 2,9 | 73,0 | 64,7 | 256,5 | 341,0 | 68,7 | 12,4 | 0,0 | 0,0 | −33,2 ± 2,5 | Plano afinado (NS 18 s, EW 36 s) |
| Max-pressure, agentes | 70,2 ± 4,1 | 77,2 | 65,9 | 259,8 | 347,2 | 72,1 | 13,0 | 0,0 | 183,0 | +3,3 ± 1,9 | Max-pressure, informação perfeita |
| Plano afinado dentro de agentes (verificação) | 100,1 ± 4,2 | 88,8 | 142,2 | 289,7 | 393,8 | 112,2 | 16,0 | 0,0 | 0,0 | +0,0 ± 0,0 | Plano afinado (NS 18 s, EW 36 s) |

Daqui tiramos a principal consequência para a avaliação. Só com a divisão do verde afinada, o atraso desce 40% (−67,3 ± 12,7 s), à custa de quem atravessa a norte-sul, cujo atraso sobe 25%. Um sistema adaptativo tem de ser comparado também com o plano afinado para a procura de cada cenário: ganhar só ao plano igual provaria pouco, porque um técnico que conhecesse a procura conseguia esse ganho sem agentes.

O max-pressure com informação perfeita baixa o atraso em mais 33% (−33,2 ± 2,5 s) em relação ao plano afinado, mesmo no cenário para o qual esse plano foi afinado. E não o faz à custa do eixo norte-sul: quem vem de norte espera menos de metade (64,7 s contra 142,2 s). O plano fixo dá ao eixo principal a mesma fatia do ciclo quer haja carros quer não. O max-pressure só lhe dá verde quando há fila, e devolve-o ao eixo transversal nos intervalos.

A versão com informação perfeita é um limite superior. Os agentes ficam 3,3 ± 1,9 s acima dela e continuam 30% abaixo do plano afinado. O plano afinado dentro de agentes dá exatamente o mesmo que sem agentes, semente a semente, o que confirma a execução em passos sincronizados.

### Custo da descentralização

Na mesma hora de ponta, variámos o atraso da informação, o período das leituras e o ruído dos sensores. As duas linhas com atraso aplicam a regra com as filas exatas de 1 ou 2 s antes, sem agentes.

Tabela `rush_cost`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | De oeste (s) | Mensagens por corrida | Mensagens por veículo | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---|
| Informação perfeita | 66,9 ± 2,9 | 73,0 | 0 | 0,0 |  |  |
| Informação perfeita, 1 s de atraso | 70,0 ± 3,9 | 76,8 | 0 | 0,0 | +3,1 ± 2,5 | Informação perfeita |
| Informação perfeita, 2 s de atraso | 68,1 ± 3,6 | 73,3 | 0 | 0,0 | +1,2 ± 2,4 | Informação perfeita |
| Agentes, leituras de 1 em 1 s | 70,2 ± 4,1 | 77,2 | 378 100 | 183,0 | +0,2 ± 1,5 | Informação perfeita, 1 s de atraso |
| Agentes, leituras de 2 em 2 s | 68,2 ± 3,5 | 73,2 | 273 200 | 132,2 | −2,0 ± 1,6 | Agentes, leituras de 1 em 1 s |
| Agentes, leituras de 5 em 5 s | 70,8 ± 2,4 | 76,2 | 210 200 | 101,7 | +0,6 ± 2,2 | Agentes, leituras de 1 em 1 s |
| Agentes, ruído de 1 veículo | 70,1 ± 3,0 | 76,6 | 378 100 | 183,0 | −0,2 ± 1,6 | Agentes, leituras de 1 em 1 s |
| Agentes, ruído de 2 veículos | 73,0 ± 3,1 | 81,6 | 378 100 | 183,0 | +2,8 ± 1,2 | Agentes, leituras de 1 em 1 s |

O que daqui se tira:

- **Sem ruído, o custo dos agentes é a latência.** Os agentes ficam a +0,2 ± 1,5 s da regra com informação perfeita e 1 s de atraso, que é o atraso que as leituras levam a chegar. Os agentes aplicam a regra como deve ser, e a diferença para a informação perfeita está toda no tempo que a informação leva.
- **O período das leituras quase não pesa no atraso, e pesa muito nas mensagens.** Ler de 5 em 5 s em vez de 1 em 1 s muda o atraso em +0,6 ± 2,2 s e corta 44% das mensagens. As 168 000 mensagens de `NeighbourState` por corrida não dependem deste período.
- **O período de 2 s ganha ao de 1 s (−2,0 ± 1,6 s), mas é um artefacto do modelo.** O mesmo acontece com informação perfeita: dados com 2 s de atraso dão 68,1 s, e com 1 s dão 70,0 s. A causa provável é o escoamento de 0,5 veículos/s, que faz as filas mudarem ao ritmo de um veículo a cada 2 s. Uma leitura com 1 s de atraso apanha esse ritmo desfasado. Por isso não o apresentamos como vantagem de ler menos vezes, e mantivemos 1 s por omissão.
- **A média das leituras tira quase todo o custo do ruído.** Na versão anterior do controlador, que pesava só a última leitura, o ruído de 1 veículo dava 73,3 s e o de 2 veículos 80,8 s. Com a média das últimas 3 leituras, dão 70,1 s e 73,0 s: o ruído de 1 veículo deixa de se distinguir de zero (−0,2 ± 1,6 s) e o de 2 custa +2,8 ± 1,2 s.
- **O custo do ruído estava na pressão, não no vermelho máximo.** Uma entrada vazia lê mais de zero em 31% das leituras com ruído de 1 veículo, e por isso suspeitámos que o vermelho máximo disparasse a favor de fases vazias. Medimos sem agentes, com o mesmo ruído: saber a espera verdadeira de cada fase dá o mesmo atraso (72,2 s contra 72,0 s com ruído de 1, e 81,1 s contra 81,1 s com ruído de 2). O que custava era comparar pressões que diferem por poucos veículos com leituras que erram por um ou dois, e é isso que a média corrige.

A hora de ponta não tem ruído nos sensores (`sensors.noise_sd` = 0), para isolar o efeito da adaptação. O ruído entra nos cenários de incidente e do evento.

O plano afinado saiu de uma varredura com as sementes 101 a 110, diferentes das usadas nas corridas acima (`python -m traffic.experiments.tune_fixed_plan`). Quando passámos da grelha 4×4 para a 5×5, repetimos a varredura e a melhor divisão manteve-se. Mantivemos o ciclo fixo, por isso ainda pode não ser o melhor plano fixo possível: não experimentámos outros ciclos nem desfasamentos entre cruzamentos, a chamada onda verde.

O débito não aparece na tabela porque não distingue os planos neste cenário: todos os veículos chegam ao fim, e a diferença está no tempo que demoram.

### Resultados do cenário de incidente

Cenário `incident`, na grelha 5×5:

- **Procura:** 450 veículos/h por terminal de oeste para este e 200 nos outros sentidos, durante 1800 s. A corrida dura 3300 s, para a rede esvaziar.
- **Incidente:** bloqueio total da via `I_2_1>I_2_2`, no centro do corredor principal, aos 600 s, com 180 s de trabalho no local.
- **Unidades:** dois reboques, em `I_0_0` e `I_4_4`.
- **Sensores:** ruído de 1 veículo, e um sensor avariado em `I_1_3>I_1_2` com um falso alarme a cada 240 s, em média.
- **Veículos ligados:** 10% das viagens.
- **Resposta convencional:** chamada aos 600 s.

O plano afinado deste cenário (NS 20 s, EW 34 s) foi afinado sem o incidente.

**Quanto vale saber cedo.** Com a resposta convencional, variámos o tempo até à chamada. As linhas "sem incidente" correm o mesmo cenário sem a secção `incidents`.

Tabela `incident_early`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | Por terminar |
|---|---:|---:|
| Plano afinado, sem incidente | 97,7 ± 1,2 | 0,0 |
| Plano afinado, chamada aos 0 s | 113,6 ± 4,2 | 0,0 |
| Plano afinado, chamada aos 300 s | 209,2 ± 21,9 | 0,0 |
| Plano afinado, chamada aos 600 s | 356,4 ± 26,3 | 0,0 |
| Plano afinado, chamada aos 1200 s | 603,8 ± 108,0 | 142,6 |
| Informação perfeita, sem incidente | 54,5 ± 1,2 | 0,0 |
| Informação perfeita, chamada aos 0 s | 76,4 ± 5,0 | 0,0 |
| Informação perfeita, chamada aos 300 s | 155,4 ± 12,8 | 0,0 |
| Informação perfeita, chamada aos 600 s | 280,0 ± 19,1 | 0,0 |
| Informação perfeita, chamada aos 1200 s | 567,9 ± 26,7 | 0,0 |

Cada minuto até o incidente ser conhecido custa 20 a 25 s de atraso a todos os veículos da corrida. É o tempo de deteção, mais do que o controlo dos sinais, que decide este cenário.

**Verificação.** O sistema corre em três variantes da verificação: com a regra da paragem persistente (`system`, a versão principal), só com fontes independentes (`system:strict`) e sem verificação (`system:noverify`). Para medir só a verificação, nenhum condutor segue as sugestões de rota (`compliance` = 0). As ambulâncias têm corredor, que quase não muda o resto do trânsito (ver a secção seguinte).

Tabela `incident_verification`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | Tempo de viagem p95 (s) | Deteção (s) | Via bloqueada (s) | Falsos alarmes | Por terminar | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Plano afinado, resposta convencional | 356,4 ± 26,3 | 1 147,8 | — | 880,0 | — | 0,0 |  |  |
| Max-pressure, informação perfeita, resposta convencional | 280,0 ± 19,1 | 1 058,8 | — | 880,0 | — | 0,0 | −76,4 ± 29,4 | Plano afinado, resposta convencional |
| Max-pressure, agentes, resposta convencional | 285,9 ± 19,6 | 1 055,2 | — | 880,0 | — | 0,0 | +5,9 ± 3,8 | Max-pressure, informação perfeita, resposta convencional |
| Sistema (`system`) | 97,9 ± 37,9 | 495,2 | 119,8 | 389,8 | 1,0 | 0,0 | −188,0 ± 45,8 | Max-pressure, agentes, resposta convencional |
| Só fontes independentes (`system:strict`) | 86,1 ± 7,5 | 449,8 | 76,2 | 361,2 | 0,0 | 0,0 | −11,8 ± 39,8 | Sistema (`system`) |
| Sem verificação (`system:noverify`) | 82,4 ± 10,1 | 422,0 | 52,0 | 312,0 | 15,0 | 0,0 | −15,4 ± 37,8 | Sistema (`system`) |

**Cenário exigente** (`incident_stress`): o mesmo, com um só reboque e quatro sensores avariados, cada um com um falso alarme a cada 240 s, em média. As referências não mudam, porque a unidade mais próxima do incidente já era o `tow_1`. A última linha junta as sugestões de rota.

Tabela `incident_stress_verification`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | Tempo de viagem p95 (s) | Deteção (s) | Via bloqueada (s) | Falsos alarmes | Por terminar | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Plano afinado, resposta convencional | 356,4 ± 26,3 | 1 147,8 | — | 880,0 | — | 0,0 |  |  |
| Max-pressure, informação perfeita, resposta convencional | 280,0 ± 19,1 | 1 058,8 | — | 880,0 | — | 0,0 | −76,4 ± 29,4 | Plano afinado, resposta convencional |
| Max-pressure, agentes, resposta convencional | 285,9 ± 19,6 | 1 055,2 | — | 880,0 | — | 0,0 | +5,9 ± 3,8 | Max-pressure, informação perfeita, resposta convencional |
| Sistema (`system`) | 108,4 ± 35,6 | 538,8 | 124,6 | 435,4 | 3,6 | 0,0 | −177,5 ± 46,4 | Max-pressure, agentes, resposta convencional |
| Só fontes independentes (`system:strict`) | 86,1 ± 7,5 | 449,8 | 76,2 | 361,2 | 0,0 | 0,0 | −22,3 ± 39,8 | Sistema (`system`) |
| Sem verificação (`system:noverify`) | 153,5 ± 63,8 | 714,2 | 56,2 | — | 48,4 | 631,2 | +45,1 ± 92,2 | Sistema (`system`) |
| Sistema, adesão total | 89,1 ± 18,9 | 461,6 | 58,4 | 369,2 | 3,6 | 0,0 | −19,3 ± 39,4 | Sistema (`system`) |

O que daqui se tira:

- **O sistema corta o atraso em cerca de 65%** em relação aos mesmos agentes de sinais com a resposta convencional: −188,0 ± 45,8 s no `incident` e −177,5 ± 46,4 s no `incident_stress`. Em todas as sementes dos dois cenários, deteta o incidente muito antes da chamada dos 600 s.
- **A semente 2 decide as médias.** Nela, com o `system`, nenhum dos veículos ligados fica preso na via bloqueada, e sobra o sensor, que é uma só fonte. A regra da paragem persistente confirma com o segundo relato do sensor, aos 330 s, e o atraso dessa semente fica em 165 s no `incident` e 161 s no `incident_stress`. Nas outras sementes, o `system` fica entre 72 e 92 s, com uma exceção: na semente 4 do `incident_stress`, o único reboque estava a caminho de um falso alarme quando o incidente real foi confirmado, e o atraso subiu para 128 s (ver "Resultados do gestor de incidentes").
- **A regra da persistência é um seguro contra o pior caso, não um ganho na média.** Com `system:strict`, a semente 2 correu ao contrário: sem as confirmações dos falsos alarmes, os sinais mudaram um pouco, um veículo ligado chegou à via, e a confirmação veio aos 90 s (96 s de atraso). Entre as duas variantes, a diferença emparelhada não se distingue de zero em nenhum dos cenários (−11,8 ± 39,8 s e −22,3 ± 39,8 s). Se algum veículo ligado chega à via é quase um acaso. Numa série anterior de corridas, com outro ruído nos sensores, aconteceu o contrário na mesma semente: com `system:strict`, nenhum veículo chegou, a confirmação esperou pela chamada telefónica, aos 601 s, e o atraso subiu para 280 s, contra 157 s com a regra. Sem as chamadas, esse incidente nunca teria sido confirmado. É esse o caso que a regra cobre.
- **A regra custa cerca de um falso alarme por sensor avariado:** 1,0 por corrida com um sensor avariado e 3,6 com quatro. Cada falso alarme desfeito corta a reputação do sensor para metade e põe-na abaixo de 0,5. A partir daí, esse sensor deixa de confirmar sozinho.
- **Sem verificação, o resultado depende de quantas unidades há para gastar.** Com dois reboques e um sensor avariado, os 15,0 falsos alarmes por corrida custam pouco, e a deteção mais rápida (52 s) dá o melhor atraso (82,4 s, −15,4 ± 37,8 s em relação ao `system`). Com um só reboque e quatro sensores avariados, há 48 falsos alarmes por corrida. O único reboque passa o tempo a ir a sítios onde não há nada, e o incidente real espera por ele. Em três das cinco sementes ficam 919 a 1176 veículos por terminar, e em duas delas o incidente nem chega a ser resolvido até ao fim da corrida, por isso a tabela não mostra o tempo de via bloqueada. A verificação é o que deixa o sistema funcionar bem nos dois cenários.
- **Os sinais por agentes ficam a 2% do limite com informação perfeita** (+5,9 ± 3,8 s), como na hora de ponta.

### Resultados dos veículos de emergência

Cenário `incident`, com seis ambulâncias, de 300 em 300 s, entre os 400 e os 1900 s. Quatro atravessam a rede a direito, de um lado ao outro, e duas na diagonal, com 5 e 9 cruzamentos, respetivamente; 38 cruzamentos no total. Sem corredor, uma ambulância espera no máximo 15 s em cada vermelho (`red_crossing_s`). Nenhum condutor segue as sugestões de rota. As duas últimas linhas repetem a comparação no `incident_stress`.

Tabela `incident_emergency`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio da ambulância (s) | Pior atraso da ambulância (s) | Vermelhos atravessados | Atraso dos outros (s) | Deteção (s) | Corredores concedidos | Corredores falhados | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Plano afinado, resposta convencional | 44,8 | 75,0 | 1,8 | 356,4 ± 26,3 | — | — | — |  |  |
| Max-pressure, informação perfeita, resposta convencional | 41,0 | 64,2 | 1,3 | 280,0 ± 19,1 | — | — | — |  |  |
| Max-pressure, agentes, resposta convencional | 41,3 | 66,0 | 1,4 | 285,9 ± 19,6 | — | — | — |  |  |
| Sistema sem corredor (`system:nocorridor`) | 45,1 | 74,6 | 1,4 | 96,9 ± 35,6 | 117,2 | — | — |  |  |
| Sistema com corredor (`system`) | 0,0 | 0,0 | 0,0 | 97,9 ± 37,9 | 119,8 | 38,0 | 0,0 | +1,0 ± 4,4 | Sistema sem corredor (`system:nocorridor`) |
| Exigente, sem corredor | 39,2 | 65,2 | 1,2 | 107,2 ± 33,7 | 129,6 | — | — |  |  |
| Exigente, com corredor | 0,0 | 0,0 | 0,0 | 108,4 ± 35,6 | 124,6 | 38,0 | 0,0 | +1,2 ± 5,4 | Exigente, sem corredor |

O plano fixo não tem desvio entre sementes porque os sinais não dependem do trânsito, e a ambulância não depende dele.

O que daqui se tira:

- **O corredor tira todo o atraso às ambulâncias.** Em todas as sementes, cada ambulância pediu um corredor por cruzamento (38 pedidos), todos foram concedidos e concluídos, sem falhas, e nenhuma atravessou um vermelho. Sem corredor, perdem 39 a 45 s por viagem, à espera em vermelhos. O ganho depende da hipótese dos 15 s: se uma ambulância esperasse mais em cada vermelho, o corredor valeria mais.
- **O controlo adaptativo, sozinho, quase não ajuda as ambulâncias.** Passar do plano afinado ao max-pressure tira 3 a 4 s por viagem. A prioridade tem de ser pedida: o max-pressure olha para as filas, e uma ambulância é um veículo entre muitos.
- **O custo para os outros veículos não se distingue da variação entre sementes:** +1,0 ± 4,4 s no `incident` e +1,2 ± 5,4 s no `incident_stress`. As diferenças por semente vêm da deteção do incidente, não do corredor: os sinais mudam um pouco, o trânsito muda com eles, e isso decide se algum veículo ligado chega à via bloqueada. O cenário `emergencies`, com ambulâncias e sem incidentes, mede o custo do corredor sem esta interferência: os outros veículos esperam 57,9 ± 0,9 s sem corredor e 58,1 ± 0,8 s com ele (tabela `emergencies_auction`).
- **Os pedidos em conflito não aparecem neste cenário.** Com as ambulâncias a 300 s umas das outras, nunca duas pediram o mesmo cruzamento em eixos cruzados ao mesmo tempo. O cenário `emergencies` existe para isso (ver "Resultados do leilão de prioridade").

### Resultados do leilão de prioridade

Cenário `emergencies`: a grelha 5×5 e o tráfego moderado do `incident`, sem incidentes, e cinco pares de ambulâncias que chegam ao mesmo cruzamento por eixos cruzados. Por ordem: urgência 1 e 3 com 1 s de diferença, 1 e 3 com 2 s, 2 e 3 com 5 s, 2 e 2 com 1 s, e 3 e 1 com a mais urgente primeiro. Duas ambulâncias de urgência 3, duas de 2 e uma de 1 ficam para trás com a regra antiga; 50 cruzamentos no total. As três primeiras linhas são referências sem corredor. `system:fcfs` é o sistema com corredores e a regra antiga, que recusa o segundo pedido; `system` é o sistema com o leilão.

Tabela `emergencies_auction`:

Sementes 1 a 5. Diferença emparelhada: `weighted_emergency_delay_s`, semente a semente.

| Configuração | Atraso médio da ambulância (s) | Atraso pesado pela urgência (s) | Urgência 3 (s) | Urgência 2 (s) | Urgência 1 (s) | Pior atraso da ambulância (s) | Corredores recusados | Leilões | Atraso dos outros (s) | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Plano afinado | 32,4 | 33,0 | 35,5 | 28,7 | 32,0 | 45,0 | — | — | 97,0 ± 1,2 |  |  |
| Max-pressure, informação perfeita | 29,9 | 29,9 | 28,4 | 34,0 | 27,9 | 54,8 | — | — | 54,1 ± 0,9 |  |  |
| Sistema sem corredor (`system:nocorridor`) | 30,5 | 31,1 | 32,4 | 29,7 | 28,9 | 55,6 | — | — | 57,9 ± 0,9 |  |  |
| Quem pede primeiro (`system:fcfs`) | 2,6 | 2,9 | 3,8 | 1,3 | 2,3 | 9,8 | 5,0 | 0,0 | 58,5 ± 1,0 |  |  |
| Leilão de prioridade (`system`) | 2,0 | 1,3 | 0,4 | 1,0 | 5,2 | 7,2 | 0,0 | 5,0 | 58,1 ± 0,8 | −1,6 ± 1,4 | Quem pede primeiro (`system:fcfs`) |

Outras diferenças emparelhadas do leilão em relação a quem pede primeiro, com intervalo de confiança de 95%: urgência 3, −3,4 ± 2,2 s; urgência 1, +2,9 ± 2,1 s; atraso médio das ambulâncias, −0,6 ± 1,3 s; atraso dos outros veículos, −0,4 ± 0,5 s.

O que daqui se tira:

- **O leilão faz o que promete, e pouco mais.** Baixa o atraso pesado pela urgência em 1,6 s por ambulância, em todas as sementes, e as ambulâncias de urgência 3 quase deixam de esperar (3,8 → 0,4 s). Paga-o a de urgência 1, que espera mais 2,9 s. O atraso médio, sem pesos, não muda de forma que se distinga, e os outros veículos também não.
- **O leilão inverteu a ordem só quando compensava.** As estatísticas dos leilões vêm dos registos de eventos de uma repetição destas corridas com `traffic.experiments.run_agents`, que dá nomes diferentes aos agentes e, por isso, um ruído ligeiramente diferente. Nos 25 leilões (5 por semente), inverteu a ordem de chegada 10 vezes: nos dois pares em que a mais urgente chegava 1 a 2 s depois. No par com 5 s de diferença, no par com urgências iguais e no par em que a mais urgente chegava primeiro, manteve a ordem.
- **Os preços são os previstos.** Quem passou primeiro pagou 4 a 8 créditos, o atraso que impôs. Com 60 créditos por viagem, nenhuma ambulância ficou sem eles.
- **A regra antiga funcionava melhor do que parecia.** O recusado não tinha corredor, mas o max-pressure costumava mudar a fase logo a seguir, e com 5 s de diferença passava quase sem esperar. O ganho do leilão está nas chegadas quase simultâneas, e mede-se em segundos, não em dezenas de segundos: num cruzamento, a mudança de fase custa 3 s de limpeza. O leilão decide a quem cabe essa espera curta, não a elimina.
- **O primeiro desenho, que excluía o perdedor, era pior do que nada.** Dava o cruzamento ao lance mais alto e retirava o corredor do outro. Numa sonda com uma semente, numa primeira versão do cenário com cerca de 5 s entre as ambulâncias de cada par, as de urgência 1 e 2 perdiam 7 a 13 s, e o atraso total das ambulâncias subia de 3 s, com a regra antiga, para 39 s. Ordenar, em vez de excluir, foi o que tornou o leilão útil.
- **O modelo de atraso falha quando o verde mínimo pesa.** O controlador estima o atraso de cada ambulância em cada leilão (50 estimativas). Em 46, a espera real ficou a 1 s da estimada. Nas outras 4, foi 3 a 6 s maior, porque a fase da ambulância que passou primeiro tinha aberto há pouco e o verde mínimo atrasou a mudança. Com estimativas assim, o leilão pode escolher mal quando as duas ordens têm custos parecidos. Um modelo que soubesse há quanto tempo a fase está aberta acertaria nestes casos.

### Resultados das sugestões de rota

Cenário `incident`, com o sistema completo, corredores incluídos. Fizemos variar a fração de veículos ligados (`share`) e a dos seus condutores que seguem as sugestões (`compliance`).

Tabela `incident_advice`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | Veículos desviados | Vias a mais por desvio | Deteção (s) | Tempo de viagem p95 (s) | Mensagens por veículo | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 10% ligados, sem adesão | 97,9 ± 37,9 | — | — | 119,8 | 495,2 | 225,8 |  |  |
| 10% ligados, adesão total | 95,4 ± 36,1 | 13,2 | 0,9 | 120,4 | 482,0 | 225,8 | −2,5 ± 2,4 | 10% ligados, sem adesão |
| 30% ligados, sem adesão | 75,7 ± 5,0 | — | — | 19,2 | 394,8 | 227,1 |  |  |
| 30% ligados, adesão total | 70,1 ± 3,9 | 22,8 | 1,1 | 20,0 | 361,8 | 227,1 | −5,6 ± 2,2 | 30% ligados, sem adesão |
| 100% ligados, sem adesão | 76,0 ± 5,3 | — | — | 14,0 | 394,0 | 231,8 |  |  |
| 100% ligados, adesão total | 63,1 ± 1,5 | 71,8 | 1,0 | 15,6 | 337,2 | 231,8 | −12,9 ± 6,5 | 100% ligados, sem adesão |

O cenário principal fica com 10% de veículos ligados e adesão total. No `incident_stress`, a adesão total dá 89,1 ± 18,9 s (tabela `incident_stress_verification`). As ambulâncias continuam sem atraso em todas as configurações.

O que daqui se tira:

- **Mais veículos ligados ajudam de duas maneiras, e dá para as separar.** Sem adesão, passar de 10% a 100% só acelera a deteção (de 120 para 14 s), e o atraso desce de 97,9 para 76,0 s. Com adesão total, o desvio tira mais 12,9 ± 6,5 s, até 63,1 s. A deteção quase não muda com a adesão, porque os veículos só se desviam depois de o incidente ser confirmado.
- **Com 10% de veículos ligados, as sugestões ganham pouco** (−2,5 ± 2,4 s, no limite do que se distingue da variação entre sementes). Desviam-se cerca de 13 veículos por corrida. A sugestão só chega a quem avisa o controlador de que se aproxima, e o ganho cresce com a fração de veículos ligados.
- **Poucos desvios chegam para muito.** Com 100% de veículos ligados, só 72 veículos por corrida mudam de rota, com 1 via a mais em média, e o atraso de todos desce 17%. A sugestão vai só para quem ia usar a via bloqueada ou cheia, e cada veículo que não entra na fila tira uma espera aos que vêm atrás. Na grelha, muitos desvios não custam nada, porque há rotas igualmente curtas.
- **Com todos os condutores a seguir as sugestões, o sistema chega perto do limite.** Os 63,1 s comparam com os 54,5 s do max-pressure com informação perfeita no mesmo cenário sem incidente.
- **O custo em mensagens é pequeno.** Com 10% de veículos ligados há 225,8 mensagens por veículo, e com 100% há 231,8, avisos de aproximação e sugestões incluídos. Quase todas continuam a ser leituras dos sensores e estados dos vizinhos. A adesão não muda o número de mensagens.
- **Não há sinal de oscilações.** A adesão total dá o resultado mais estável entre sementes (desvio de 1,5 s com 100% de veículos ligados). O cenário do evento, com um pico para um só destino, põe isto à prova, e também lá não aparecem.

### Resultados do incidente com perdas

Cenário `incident_loss`: o `incident` com 5% das mensagens perdidas, cerca de 30 000 por corrida. Os avisos de incidente (`IncidentConfirmed` e `IncidentCleared`) são `inform` sem resposta, e por isso as vias bloqueadas seguem também em cada `NeighbourState` (ver "Deteção, verificação e resposta a incidentes").

Tabela `incident_loss`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | Deteção (s) | Via bloqueada (s) | Falsos alarmes | Veículos desviados | Atraso médio da ambulância (s) | Mensagens perdidas | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Sistema, sem perdas | 95,4 ± 36,1 | 120,4 | 390,4 | 1,0 | 13,2 | 0,0 | 0 |  |  |
| Sistema, 5% de perdas | 96,5 ± 34,3 | 125,4 | 402,2 | 1,2 | 15,0 | 0,0 | 29 887 | +1,1 ± 2,6 | Sistema, sem perdas |
| Max-pressure, agentes, sem perdas | 285,9 ± 19,6 | — | 880,0 | — | — | 41,3 | 0 |  |  |
| Max-pressure, agentes, 5% de perdas | 279,9 ± 19,8 | — | 880,0 | — | — | 37,4 | 29 796 | −6,0 ± 8,5 | Max-pressure, agentes, sem perdas |

O que daqui se tira:

- **As perdas quase não custam.** O sistema perde +1,1 ± 2,6 s, e o max-pressure por agentes nada que se distinga de zero. As leituras e os estados periódicos cobrem as perdas, porque a mensagem seguinte chega 1 s depois. Os protocolos repetem o que fica sem resposta. As ambulâncias continuam sem atraso: um pedido de corredor perdido repete-se na mesma conversa.
- **Os avisos de incidente perdiam-se mesmo.** Corremos o mesmo cenário com a versão anterior do sistema, em que as vias bloqueadas só iam no `IncidentConfirmed` e no `IncidentCleared`. Nas 5 sementes, perderam-se 5 `IncidentConfirmed` e 1 `IncidentCleared`. Um vizinho que perde o `IncidentCleared` trata a via, já livre, como cheia durante até 600 s e continua a desaconselhá-la.
- **Mas o efeito no atraso não se distingue da variação entre sementes.** Entre a versão anterior (89,7 ± 16,7 s) e a atual, a diferença emparelhada é de +6,9 ± 35,3 s, dominada outra vez pela semente 2, em que a deteção depende de algum veículo ligado chegar à via bloqueada. A correção fecha um buraco do protocolo que neste cenário custava pouco, porque só se perdeu um `IncidentCleared` em cinco corridas. Com mais perdas, ou com incidentes mais longos do que os 600 s, valeria mais.

### Resultados do gestor de incidentes

O gestor de incidentes só existe na variante `system:bdi`. Comparámo-lo com o sistema sem ele nos três cenários de incidente, com as mesmas sementes e os mesmos nomes de agentes, por isso com o mesmo ruído nos sensores e as mesmas perdas nas mensagens que não são dele (ver "Gestor de incidentes da cidade (BDI)"). Até ao seu primeiro pedido, as duas corridas são iguais evento a evento.

Tabela `incident_manager`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | Tempo de viagem p95 (s) | Via bloqueada (s) | Falsos alarmes | Viagens a falsos alarmes | Incidentes fechados pelo gestor | Unidades reafetadas | Observações pedidas | Por terminar | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Incidente, sistema (`system`) | 97,9 ± 37,9 | 495,2 | 389,8 | 1,0 | 1,0 | — | — | — | 0,0 |  |  |
| Incidente, com o gestor (`system:bdi`) | 97,6 ± 34,7 | 493,2 | 395,8 | 1,0 | 0,2 | 0,8 | 0,0 | 6,4 | 0,0 | −0,3 ± 4,2 | Incidente, sistema (`system`) |
| Exigente, sistema (`system`) | 108,4 ± 35,6 | 538,8 | 435,4 | 3,6 | 3,6 | — | — | — | 0,0 |  |  |
| Exigente, com o gestor (`system:bdi`) | 96,5 ± 28,0 | 488,4 | 391,4 | 3,6 | 0,0 | 3,6 | 0,2 | 12,2 | 0,0 | −11,9 ± 28,2 | Exigente, sistema (`system`) |
| Com perdas, sistema (`system`) | 96,5 ± 34,3 | 490,2 | 402,2 | 1,2 | 1,2 | — | — | — | 0,0 |  |  |
| Com perdas, com o gestor (`system:bdi`) | 107,5 ± 36,9 | 544,4 | 415,0 | 1,0 | 0,2 | 1,0 | 0,0 | 8,0 | 0,0 | +11,0 ± 20,3 | Com perdas, sistema (`system`) |

O que daqui se tira:

- **O gestor acaba com as viagens a falsos alarmes.** No `incident_stress`, com quatro sensores avariados, os controladores confirmam 3,6 falsos alarmes por corrida com ou sem gestor, porque a verificação é a mesma. Sem gestor, o reboque vai a todos e não encontra nada. Com ele, todos fecham antes de o reboque lá chegar: duas observações da fila a esvaziar, 30 s uma da outra, chegam para o gestor pedir o fecho, e o controlador confirma-o com as suas leituras. A via fica bloqueada 391 s em vez de 435 s, porque o reboque está livre quando o incidente real é confirmado.
- **A reafetação atua pouco, e quando atua vale muito.** Na semente 4 do `incident_stress`, o controlador de `I_3_3` confirmou um falso alarme aos 624 s e o reboque ganhou o concurso aos 628 s. O incidente real foi confirmado aos 651 s, por dois veículos ligados, e ficou à espera. O gestor comparou os dois (0,35 contra 0,9) e, aos 656 s, pediu a `I_3_3` que libertasse o reboque. `I_3_3` libertou-o aos 657 s, o gestor pediu a `I_2_2` que chamasse já, e o reboque foi adjudicado ao incidente real aos 663 s. A via ficou bloqueada 319 s em vez de 540 s, e o atraso médio dessa corrida desceu de 128 s para 78 s. Na mesma corrida, o controlador de `I_3_3` recusou o primeiro pedido de fecho do falso alarme, porque as suas próprias leituras ainda não mostravam a fila a esvaziar, e aceitou o segundo, 60 s depois.
- **No atraso médio, a diferença não se distingue da variação entre sementes** (−11,9 ± 28,2 s no `incident_stress`, −0,3 ± 4,2 s no `incident`). Fechar um falso alarme muda os sinais à volta dele, e isso decide, quase por acaso, se um veículo ligado chega à via bloqueada e quando o incidente real é confirmado. Na semente 5 do `incident_stress`, por exemplo, a deteção passou de 62 s para 88 s, e a via ficou bloqueada mais 51 s, sem nenhuma decisão do gestor sobre o incidente real.
- **No incidente com perdas, o gestor perde por azar numa semente** (+11,0 ± 20,3 s). Na semente 1, o `TaskDone` do reboque perdeu-se, e o controlador continuou a dar a via por bloqueada até o contrato reabrir, 900 s depois da chegada prevista. Sem o gestor, nessa semente, o mesmo `TaskDone` chegou: o falso alarme fechado aos 500 s mudou o resto da corrida. O gestor vigia a via depois da chegada da unidade, mas só pede o fecho quando a fila esvazia, e na via do corredor principal a fila ficou acima de 30 veículos durante minutos depois de o bloqueio sair. É um limite do critério, descrito em "Limitações conhecidas do modelo".
- **O custo em mensagens é pequeno.** O gestor faz 6 a 14 perguntas por corrida, e recebe um `IncidentStatus` por mudança de estado, um `CongestionAlert` por mudança de saídas cheias e um `EmergencyRoute` por via de cada ambulância. No `incident` e no `incident_stress`, uma corrida com o gestor tem 60 a 95 mensagens a mais, em cerca de 596 000; na semente 4 do `incident_stress` tem 4 a menos, porque o reboque deixou de ser chamado em vão.

### Resultados do cenário do evento

Cenário `event`, sementes 1 a 5, com 30% de veículos ligados. O plano afinado deste cenário (NS 22 s, EW 32 s) saiu da varredura do `tune_fixed_plan` com a procura do evento, como os dos outros cenários. "Na zona" e "fora da zona" separam o trânsito de fundo pela rota com que partiu.

Tabela `event`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | Trânsito do evento (s) | Fundo na zona (s) | Fundo fora da zona (s) | Tempo de viagem p95 (s) | Atraso médio da ambulância (s) | Veículos desviados | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Plano igual | 134,6 ± 16,6 | 159,0 | 138,7 | 97,7 | 555,6 | 32,5 | — |  |  |
| Plano afinado (NS 22 s, EW 32 s) | 107,4 ± 7,5 | 113,6 | 101,2 | 110,9 | 397,0 | 38,8 | — |  |  |
| Max-pressure, informação perfeita | 93,1 ± 9,8 | 126,4 | 94,3 | 50,2 | 413,0 | 24,9 | — | −14,2 ± 3,0 | Plano afinado (NS 22 s, EW 32 s) |
| Max-pressure, agentes | 94,4 ± 11,6 | 126,8 | 95,9 | 52,1 | 414,6 | 33,9 | — | +1,3 ± 4,5 | Max-pressure, informação perfeita |
| Sistema, sem adesão | 92,0 ± 9,5 | 123,2 | 92,4 | 53,1 | 407,8 | 1,6 | — | −15,4 ± 5,0 | Plano afinado (NS 22 s, EW 32 s) |
| Sistema, adesão de 30% | 91,2 ± 9,0 | 123,9 | 90,4 | 52,6 | 405,6 | 1,6 | 11,8 | −0,8 ± 1,6 | Sistema, sem adesão |
| Sistema, adesão total | 87,1 ± 7,4 | 119,8 | 84,4 | 51,9 | 396,4 | 1,6 | 35,6 | −4,9 ± 2,8 | Sistema, sem adesão |

Tabela `event_tuned_vs_system`, com a diferença emparelhada no trânsito do evento:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_event_s`, semente a semente.

| Configuração | Trânsito do evento (s) | Fundo na zona (s) | Fundo fora da zona (s) | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---|
| Plano afinado (NS 22 s, EW 32 s) | 113,6 ± 16,2 | 101,2 | 110,9 |  |  |
| Max-pressure, informação perfeita | 126,4 ± 17,4 | 94,3 | 50,2 | +12,8 ± 3,6 | Plano afinado (NS 22 s, EW 32 s) |
| Sistema, adesão total | 119,8 ± 14,9 | 84,4 | 51,9 | +6,2 ± 8,2 | Plano afinado (NS 22 s, EW 32 s) |

Com adesão de 30% mudam de rota 11,8 veículos por corrida, e com adesão total 35,6. Nenhuma corrida ficou bloqueada.

O que daqui se tira:

- **Contra um plano afinado para o evento, o ganho é menor do que na hora de ponta.** O max-pressure com informação perfeita baixa o atraso médio em 13% (−14,2 ± 3,0 s), e o sistema com adesão total em 19% (de 107,4 para 87,1 s). Numa primeira versão deste cenário, a referência era o plano afinado da hora de ponta (NS 18 s, EW 36 s), que dá 121,6 s e fazia o ganho parecer de 23%.
- **O ganho está longe do evento.** O trânsito de fundo fora da zona passa de 111 s com o plano afinado para cerca de 51 s com o max-pressure. O plano fixo dá a mesma fatia do ciclo em toda a grelha, quer haja carros quer não.
- **Perto do evento, o plano afinado aguenta-se, e ganha ao max-pressure.** O trânsito do evento espera 113,6 s com o plano afinado e 126,4 s com o max-pressure com informação perfeita (+12,8 ± 3,6 s). O sistema com adesão total fica em 119,8 s, e a diferença para o plano afinado não se distingue de zero (+6,2 ± 8,2 s). As sugestões recuperam a maior parte do que o max-pressure perde ali.
- **No cruzamento do evento, o max-pressure perde capacidade.** Durante o pico, `I_2_4` está saturado nas duas fases, e a regra muda de fase quase sempre ao fim do verde mínimo. Cada mudança custa 3 s de vermelho geral, e um plano com verdes longos perde menos tempo nisso. Experimentámos dar à regra um verde mínimo próprio, mais longo: com 20 s, o evento melhora, mas a hora de ponta piora muito (de 67 para 92 s). A correção teria de depender da fila, e fica por fazer. Por esta razão, a avaria do `event_stress` é a de `I_2_3` e não a de `I_2_4`.
- **A descentralização quase não custa.** Os agentes max-pressure ficam a +1,3 ± 4,5 s da informação perfeita, apesar do ruído de 1 veículo nos sensores.
- **As sugestões aliviam a zona sem empurrar o problema para os vizinhos.** Da adesão nula à total, o atraso médio desce 4,9 ± 2,8 s. O trânsito de fundo na zona é o que mais ganha (de 92,4 para 84,4 s), e o do evento também desce (de 123,2 para 119,8 s). Fora da zona quase nada muda (de 53,1 para 51,9 s): os desvios não sobrecarregam os corredores vizinhos a ponto de se notar.
- **As ambulâncias continuam sem atraso que se note.** Com corredores, esperam em média 1,6 s; sem eles, 25 a 34 s com o max-pressure e 33 a 39 s com os planos fixos.

### Resultados do evento com perdas e avaria

Cenário `event_stress`: o mesmo pico, 5% das mensagens perdidas e o controlador de `I_2_3` avariado entre 700 e 1300 s. As duas últimas linhas tiram uma das duas causas de cada vez.

Tabela `event_stress`:

Sementes 1 a 5. Diferença emparelhada: `mean_delay_s`, semente a semente.

| Configuração | Atraso médio (s) | Veículos desviados | Atraso médio da ambulância (s) | Pior atraso da ambulância (s) | Corredores concedidos | Mensagens perdidas | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Plano igual | 144,1 ± 20,5 | — | 35,0 | 45,0 | — | 0 |  |  |
| Plano afinado | 107,4 ± 7,5 | — | 38,8 | 45,0 | — | 0 |  |  |
| Max-pressure, informação perfeita | 90,5 ± 11,1 | — | 23,3 | 41,6 | — | 0 | −16,9 ± 4,7 | Plano afinado |
| Max-pressure, agentes | 91,8 ± 9,9 | — | 31,7 | 52,0 | — | 18 869 | +1,3 ± 4,0 | Max-pressure, informação perfeita |
| Sistema, sem adesão | 92,5 ± 12,0 | — | 4,0 | 9,4 | 18,0 | 19 025 |  |  |
| Sistema, adesão total | 91,6 ± 11,5 | 7,8 | 4,0 | 9,4 | 18,0 | 19 026 | −0,9 ± 0,8 | Sistema, sem adesão |
| Só as perdas, adesão total | 88,4 ± 9,0 | 34,2 | 1,2 | 5,0 | 20,0 | 19 153 | −3,2 ± 3,3 | Sistema, adesão total |
| Só a avaria, adesão total | 89,8 ± 10,1 | 8,0 | 2,8 | 8,2 | 18,0 | 0 | −1,8 ± 4,7 | Sistema, adesão total |

O plano afinado dá exatamente o mesmo que no `event`, como deve: durante a avaria, o cruzamento segue esse mesmo plano. Com o plano igual, a avaria pesa mais (de 134,6 para 144,1 s): durante ela, `I_2_3` segue um ciclo diferente do dos vizinhos.

O que daqui se tira:

- **O controlo dos sinais aguenta a avaria e as perdas.** Os agentes max-pressure ficam a +1,3 ± 4,0 s da informação perfeita, como no `event`. As leituras periódicas cobrem as perdas, porque a seguinte chega 1 s depois e a anterior ainda vale 3 s. Durante a avaria, os vizinhos deixam `I_2_3` fora da pressão. No regresso, o controlador novo volta a subscrever os quatro sensores, e cada um mantém uma só sequência de leituras.
- **O que se perde são as sugestões.** No `event_stress`, a adesão total quase não ganha à adesão nula (−0,9 ± 0,8 s), e os desvios caem de 36 para 8 por corrida. A avaria desliga o cruzamento cujas sugestões mudavam rotas: durante 10 minutos do pico, os veículos que avisam `I_2_3` de que se aproximam não recebem resposta.
- **A avaria custa mais do que as perdas.** Só com as perdas, o atraso é de 88,4 s, perto dos 87,1 s do `event`, e mudam de rota 34 veículos. Só com a avaria, o atraso é de 89,8 s e mudam de rota 8. Juntas, dão 91,6 s.
- **As ambulâncias continuam a passar.** Duas ambulâncias pedem corredor a `I_2_3` durante a avaria. Cada uma repete o pedido duas vezes, na mesma conversa, e depois atravessa como sem corredor. Mesmo assim, o atraso médio fica em 4 s e o máximo abaixo de 10 s. Nenhum corredor concedido falhou.
- **Ninguém assume os papéis do controlador avariado.** Os vizinhos de `I_2_3` não podem dar as sugestões por ele: sabiam das filas das suas vias pelo `NeighbourState`, que pára com a avaria. Para isso, um vizinho teria de subscrever ele próprio os sensores de `I_2_3`. Fica como melhoria, tal como a verificação de incidentes nas vias de um cruzamento avariado.

### Rede real da Boavista

Para ver se o sistema depende da grelha, corremos os mesmos agentes numa rede de ruas reais: a zona entre a Rotunda da Boavista e a FCUP, com os semáforos que o OpenStreetMap tem. A rede (`scenarios/maps/boavista.json`) sai de `traffic/sim/osm.py`, que funde os nós de cada cruzamento com semáforos num só, segue cada braço pela rua até ao cruzamento seguinte e cria entradas e saídas onde a rua sai da área. Tem 18 cruzamentos, 28 entradas e saídas e 70 vias, com o comprimento, as vias por sentido e a velocidade do OpenStreetMap. O anel da Rotunda é de sentido único, e o Túnel do Campo Alegre liga a Rotunda a Gonçalo Sampaio. Cada cruzamento continua com dois grupos de fase: a rua principal num e as que a cruzam no outro (no anel, o tráfego do anel contra a avenida que entra). Um cruzamento real com três ou quatro movimentos fica, assim, simplificado. As rotas passam a ser as mais rápidas em tempo de percurso, o que na grelha dá exatamente as mesmas de antes: os registos de eventos das referências dos sete cenários da grelha ficaram iguais byte a byte. Nenhum agente mudou para correr aqui.

**Hora de ponta.** O plano fixo é um só para todos os cruzamentos, como na grelha, e numa rede irregular isso custa mais: os verdes não se ajustam ao comprimento das vias nem aos cruzamentos que só têm aproximações num grupo. O max-pressure, com informação perfeita ou com agentes, corta o atraso para cerca de um terço. Os agentes ficam a menos de 1 s da informação perfeita, como na grelha.

| Configuração | Atraso médio (s) | Tempo de viagem médio (s) | Tempo de viagem p95 (s) | Fila total média | Por terminar | Mensagens por veículo | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Plano afinado (30 s + 30 s) | 111,3 ± 14,5 | 236,4 | 439,4 | 90,0 | 0,0 | 0,0 |  |  |
| Max-pressure, informação perfeita | 41,6 ± 2,6 | 166,7 | 278,0 | 33,3 | 0,0 | 0,0 | −69,6 ± 15,3 | Plano afinado (30 s + 30 s) |
| Max-pressure, agentes | 42,5 ± 1,9 | 167,6 | 279,8 | 34,1 | 0,0 | 111,4 | +0,9 ± 1,6 | Max-pressure, informação perfeita |

**Incidente e ambulâncias.** A Avenida da Boavista fica bloqueada à entrada da Rotunda aos 600 s, com um sensor avariado na Rua de Júlio Dinis e seis ambulâncias. Ao contrário da grelha, onde o max-pressure com a resposta convencional ganhava ao plano afinado (280,0 contra 356,4 s), aqui o max-pressure sem saber do incidente fica pior do que o plano fixo (+13,8 ± 12,5 s), provavelmente porque continua a dar verde à fila que o bloqueio não deixa andar. O sistema completo confirma o incidente em 110 s, contrata o reboque e a via fica livre em 404 s, contra 886 s com a chamada telefónica. O atraso médio desce de 120 s para 47 s, e o das ambulâncias, com os corredores verdes, de 36 s para 2 s.

| Configuração | Atraso médio (s) | Tempo de viagem p95 (s) | Deteção (s) | Via bloqueada (s) | Falsos alarmes | Atraso médio da ambulância (s) | Pior atraso da ambulância (s) | Por terminar | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Plano afinado, resposta convencional | 105,6 ± 3,7 | 422,0 | — | 886,0 | — | 64,7 | 107,0 | 0,0 |  |  |
| Max-pressure, informação perfeita, resposta convencional | 119,4 ± 13,3 | 653,0 | — | 886,0 | — | 43,7 | 74,6 | 0,0 | +13,8 ± 12,5 | Plano afinado, resposta convencional |
| Max-pressure, agentes, resposta convencional | 120,1 ± 11,8 | 660,0 | — | 886,0 | — | 35,8 | 61,2 | 0,0 | +0,7 ± 5,3 | Max-pressure, informação perfeita, resposta convencional |
| Sistema (`system`) | 47,4 ± 4,4 | 304,6 | 110,0 | 404,4 | 1,0 | 2,3 | 10,8 | 0,0 | −72,7 ± 10,2 | Max-pressure, agentes, resposta convencional |

#### Peões nas passadeiras com botão

Com peões no cenário, cada uma das 9 passadeiras com semáforo da área passa a ser um nó da rede, com os carros dos dois sentidos na fase `NS` e os peões na `EW`. No cenário ideal, todas têm um botão que funciona. No Porto quase todas têm botão, mas poucos funcionam, e o plano fixo representa esse caso: dá o verde aos peões em cada ciclo, haja ou não alguém. Os peões chegam ao acaso, 120 por hora a cada passadeira, de um gerador próprio, por isso os carros de cada semente são os mesmos com e sem peões. Não fazem fila como os carros: carregam no botão e atravessam todos ao mesmo tempo quando a fase deles fica verde.

O controlador da passadeira é o mesmo agente dos cruzamentos. O botão é equipamento da própria passadeira, como o sinal, e diz-lhe quantos peões esperam. Cada um soma 1 à pressão da fase dos peões, que de outro modo seria zero, porque não serve nenhuma via. Assim o controlador pesa os peões contra os carros parados à sua frente e contra o que há a jusante, e muda quando os peões pesam mais. O vermelho máximo de 60 s garante que quem carrega espera pouco mais do que isso, e um corredor verde de uma ambulância passa à frente dos peões (regra R2). Os corredores, a verificação de incidentes e a troca de estado com os vizinhos funcionam nas passadeiras sem código novo.

| Configuração | Atraso médio (s) | Peões | Espera média dos peões (s) | Espera p95 dos peões (s) | Maior espera de um peão (s) | Por terminar | Diferença emparelhada (IC 95%) | Em relação a |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Plano fixo, botões que não funcionam | 145,3 ± 14,5 | 352 | 10,1 ± 0,8 | 33,4 | 36,0 | 0,0 |  |  |
| Plano fixo, botões que funcionam | 134,9 ± 12,4 | 352 | 7,8 ± 0,2 | 23,6 | 26,0 | 0,0 | −10,4 ± 5,3 | Plano fixo, botões que não funcionam |
| Max-pressure com peões, informação perfeita | 56,2 ± 2,1 | 352 | 10,0 ± 0,6 | 38,2 | 65,6 | 0,0 | −78,7 ± 13,7 | Plano fixo, botões que funcionam |
| Max-pressure com peões, agentes | 55,2 ± 2,1 | 352 | 12,7 ± 1,1 | 48,4 | 65,2 | 0,0 | −1,0 ± 1,9 | Max-pressure com peões, informação perfeita |

Pôr os botões a funcionar já ganha nos dois lados: os carros perdem menos 10 s e os peões esperam menos 2 s, porque a passadeira deixa de parar o trânsito para ninguém. O max-pressure com peões corta o atraso dos carros para 55 s, um ganho perto de oito vezes o do botão, e a espera média dos peões fica parecida com a do plano fixo (10 a 13 s). O preço está na cauda: com o vermelho máximo de 60 s, alguns peões esperam até 65 s, contra 26 s com o botão a funcionar. Um vermelho máximo mais curto para a fase dos peões trocaria parte do ganho dos carros por uma espera máxima menor; não o afinámos.

### Limitações conhecidas do modelo

- **Fila única por via.** Um veículo que quer virar para uma via cheia bloqueia os que seguem em frente. As filas podem ser, por isso, piores do que numa via com mais faixas.
- **Bloqueio permanente.** Com o triplo da procura e 2 horas simuladas, as 3 sementes testadas pararam de vez com os dois planos fixos, com 2337 a 3773 veículos presos. Com o dobro da procura, todas esvaziaram. Na grelha 4×4, o triplo da procura bloqueava só 2 das 3 sementes. O modelo não desfaz estes bloqueios, ao contrário do que os condutores acabariam por fazer. A métrica `longest_stall_s` assinala estes casos, e uma corrida bloqueada deve ser relatada como tal e não pela média.
- **Velocidade fixa.** O tempo numa via não depende da sua ocupação; o efeito do congestionamento aparece só nas filas.
- **Ritmo de 2 s nas filas.** Com 0,5 veículos/s, uma fila só muda de 2 em 2 s. Isso cria efeitos que um tráfego real não teria, como o de o período de leitura de 2 s ser melhor do que o de 1 s (ver "Custo da descentralização").
- **Unidades sem trânsito.** As unidades deslocam-se à velocidade livre, como se o trânsito lhes desse passagem.
- **Desvio só no cruzamento seguinte e sem tempos de viagem.** O veículo escolhe o desvio pelo número de vias, não pelo tempo que vai levar, e só sabe das saídas do cruzamento que tem à frente. Uma aplicação de navegação real veria mais longe.
- **Veículos de emergência fora das filas.** Passam à frente de qualquer fila, não ocupam lugar nas vias e passam pelos bloqueios. Ao atravessarem um vermelho, o trânsito transversal não perde nada. O modelo mede bem o tempo perdido nos vermelhos, mas não o que o veículo atrasa os outros nem o que perderia numa via sem espaço para encostar.
- **Obstáculo visível de toda a via.** Um veículo ligado vê o bloqueio de qualquer ponto da fila da via bloqueada, e de nenhuma outra via.
- **Um incidente por via.** O simulador não aceita dois incidentes na mesma via, mesmo em momentos diferentes.
- **Incidente aberto num controlador que avaria.** O contrato e a verificação vivem no controlador e morrem com ele. A unidade acaba o trabalho, mas o `TaskDone` perde-se, e os vizinhos, sem estado do controlador avariado, acreditam no último bloqueio conhecido durante 600 s. O controlador que volta não sabe de nada: só reconfirma o incidente pela regra da persistência, cerca de 240 s depois, se a via ainda estiver parada. Se entretanto ficou livre, não reconfirma. Mas, se a reconfirmar por causa da fila que ainda se está a desfazer, manda uma unidade a uma via já livre, ela não encontra nada e as fontes perdem reputação sem culpa. Resolver isto pedia que outro agente guardasse ou herdasse o estado do incidente, e nenhum cenário junta uma avaria com um incidente.
- **Reputação só para fontes que voltam.** Cada viagem ligada é um agente novo, com um JID novo, por isso começa sempre com a reputação inicial. A reputação só se acumula nos sensores e na linha telefónica, que relatam muitas vezes ao mesmo controlador. Um veículo com a aplicação avariada nunca chega a pesar menos. Seria preciso um identificador persistente por veículo, que custa privacidade. Pelo mesmo motivo, cada controlador tem a sua própria tabela de reputação.
- **Max-pressure perde capacidade num cruzamento saturado.** A regra pode mudar de fase ao fim do verde mínimo, e num cruzamento cheio nas duas fases muda quase sempre. Os 3 s de vermelho geral de cada mudança pesam mais do que num plano com verdes longos (ver "Resultados do cenário do evento").
- **O gestor só vê a via voltar a andar quando a fila esvazia.** Depois de um bloqueio longo numa via muito procurada, a fila pode ficar perto da capacidade durante minutos, mesmo já com o bloqueio desfeito. Se o `TaskDone` se perder, o gestor não consegue fechar o incidente mais cedo do que o prazo do controlador. Um critério de movimento (a fila a descer de uma observação para a seguinte) pedia outra regra no controlador, com outro risco de enganos, e ficou por fazer.
- **O gestor de incidentes assume bloqueios totais.** A observação que desmente um incidente é a fila esvaziar na linha de paragem, o que um bloqueio total nunca deixa. Um bloqueio parcial deixa passar alguns veículos, e a fila pode chegar a zero em momentos de pouco trânsito. Todos os incidentes dos cenários são totais. Com bloqueios parciais, o controlador recusaria menos vezes o fecho, e um incidente real podia ser fechado como falso. Seria reconfirmado pelas fontes, mas com elas já penalizadas.
- **Os números do gestor não foram afinados.** A margem de 0,3, o fator 0,5 da credibilidade de uma só fonte, os 10 s de distância mínima e os 120 s de espera depois de uma libertação foram escolhidos pelo raciocínio de "Gestor de incidentes da cidade (BDI)". Não os variámos em sementes à parte, como o plano fixo e o max-pressure.
- **Rede real simplificada.** Na Boavista, cada cruzamento tem só dois grupos de fase, sem viragens protegidas, e as ruas sem semáforos entre dois cruzamentos não existem: os veículos que entrariam por elas não aparecem. Os sentidos, o número de vias e as velocidades são os do OpenStreetMap, que é mantido por voluntários. A procura é inventada, não contada, e o plano fixo é um só para todos os cruzamentos.
- **Peões sem largura nem tempo de travessia.** Os peões atravessam no segundo em que a fase deles fica verde, e o verde mínimo de 10 s faz de tempo de travessia. Não há peões nas passadeiras dos cruzamentos, só nas que ficam a meio das ruas.
- **Registos grandes.** Cada envio de mensagem fica no registo de eventos, e uma corrida da hora de ponta com agentes ocupa cerca de 90 MB. Os registos ficam fora do git, em `results/`.
