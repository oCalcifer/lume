# Protocolo de memória para os agentes

Use o Lume no início ou após a compactação para recuperar a tarefa, as restrições vigentes e as evidências. Durante o trabalho, registre correções importantes do usuário, decisões e resultados verificáveis assim que surgirem. No fim do turno, revise observações pendentes e registre o último marco quando houver progresso. Uma ferramenta de memória pode ler arquivos do projeto como evidência. Qualquer mudança fora de `memory/` depende das instruções diretas que você recebeu para o projeto.

Execute os comandos a partir da raiz. Se estiver em outro diretório, use o caminho absoluto do script e a opção global `--project`. A saída é JSON em UTF-8; ao processá-la com outro programa no Windows, leia os bytes como UTF-8.

## Comandos

Para as operações do dia a dia, use os comandos curtos. Eles leem a revisão atual sozinhos e preservam aliases e evidências.

| Operação | Argumentos após `python -B Lume/lume.py` |
|---|---|
| Recuperar estado, resumido, com avisos de manutenção | `resume [--task ENDEREÇO]` |
| Recuperar com o texto completo dos assuntos | `resume --full` |
| Criar ou atualizar um assunto | `note ENDEREÇO [--title T] [--kind K] [--body B] [--file ARQ] [--append-only ARQ] [--source TEXTO] [--state S] [--task-topic]` |
| Atualizar a tarefa ativa | `progress [--milestone M] [--next N] [--topic A] [--drop A] [--attempt T] [--done]` |
| Abrir a tarefa de uma nova fase | `start ENDEREÇO --title T --body B --next N [--topic A] [--close-current]` |
| Ver o que precisa de consolidação | `audit` |
| Reorganizar a memória com um agente em segundo plano | `maintain --run [--client CLIENTE] [--wait]` |
| Estado da última manutenção | `maintain --status` |
| Desfazer a última reorganização | `maintain --restore [CÓPIA]` |
| Ligar ou desligar o disparo automático no projeto | `maintain --enable-auto` ou `maintain --disable-auto` |
| Encontrar registro antes de gravar, por relevância | `search "termos" [--limit N] [--all]` |
| Versões anteriores e cadeia de substituição | `history ENDEREÇO [--at DATA]` |
| Encerrar assuntos ao consolidar num resumo | `note RESUMO ... --supersedes ANTIGO [--supersedes OUTRO]` |
| Abrir um registro e sua revisão | `get topics ENDEREÇO` ou `get tasks ENDEREÇO` |
| Gravar por JSON completo | `put topics` ou `put tasks`, pela entrada padrão ou com `--file ARQ.json` |
| Selecionar uma tarefa quando há mais de uma | `activate ENDEREÇO` |
| Ler eventos que ainda precisam de revisão | `pending --limit 10` |
| Confirmar eventos tratados | `review ID [ID ...]` ou `review --all` |

`--file`, `--append-only`, `--source` e `--topic` podem ser repetidos. Num assunto novo, `note` exige `--title`, `--kind` e `--body`; numa atualização, só os campos informados mudam. Ao passar texto com aspas ou quebras de linha, prefira `put --file` com um JSON salvo em UTF-8 a montar o comando no shell.

## Regras de gestão

Estas regras evitam que a memória cresça até perder utilidade. O `resume` e o contexto de início de sessão trazem a lista `maintenance` quando alguma delas está sendo violada. Trate esses avisos no mesmo turno, antes de criar registros novos.

1. **Guarde o que só existe na conversa.** Registre decisões, restrições, correções e preferências do usuário, achados não óbvios e o estado necessário para retomar um trabalho interrompido. Não copie para a memória números ou tabelas que um arquivo do projeto já registra (registro de versões, relatório, saída de script). Nesses casos, um assunto curto com a conclusão e a evidência apontando para o arquivo basta.
2. **Um assunto por pergunta, não por execução.** Resultados de uma série de casos do mesmo estudo vão para um assunto-resumo atualizado a cada caso, com `note` no mesmo endereço. Crie assuntos separados só quando respondem perguntas diferentes. Use `--distinct` apenas depois de confirmar que o escopo é outro, nunca para contornar o aviso de duplicata.
3. **Evidência estável.** Cite como `--file` arquivos que não mudam depois de gravados, como a saída de cada caso. Arquivos que só recebem acréscimos no fim, como registros de versões e logs, vão com `--append-only`: o assunto continua vigente enquanto o trecho já existente não mudar. Não cite como `--file` um arquivo que você vai editar de novo, como um script em desenvolvimento, sem a intenção de revalidar o assunto a cada edição.
4. **Revalidação é um alarme, não um estado normal.** Quando um assunto aparece como `revalidate`, confira a evidência e atualize o assunto com `note` (o hash é renovado), ou marque-o como `superseded` ou `resolved`. Se metade dos assuntos vigentes está em revalidação, a regra 3 foi descumprida: corrija as evidências.
5. **Uma tarefa por fase.** Título, corpo e endereço da tarefa descrevem o objetivo atual. Quando o objetivo mudar, encerre a fase e abra outra com `start --close-current`, ligando os assuntos que continuam relevantes. Não acumule fases diferentes na mesma tarefa.
6. **Limite de assuntos por tarefa.** Uma tarefa aceita até 30 assuntos. Ao passar de 24, consolide: junte resultados parecidos num resumo e marque os detalhes como `superseded`. Não remova assuntos da tarefa só para abrir espaço.
7. **Nenhum assunto vigente fica solto.** Todo assunto vigente deve estar ligado a uma tarefa aberta (`--task-topic` ou `progress --topic`), ser a visão geral do projeto, ou ser marcado como `resolved` ou `superseded`.
8. **Memória do Lume e memória do cliente.** Preferências do usuário que valem para qualquer projeto ficam na memória do próprio cliente (Claude Code, Codex ou Antigravity). Fatos, decisões e restrições deste projeto ficam no Lume. Não duplique o mesmo item nas duas.
9. **Vocabulário do usuário nos aliases.** A busca compara palavras pelo começo e por uma chave de som aproximada, então tolera plural, gênero, acentos e erros comuns de transcrição de voz ("analize" acha "análise", "xave" acha "chave"). Sinônimos verdadeiros não são deduzidos: quando o usuário chamar um assunto por outro nome, ou uma busca falhar por isso, acrescente esse nome aos `aliases` do assunto. Os pedidos podem vir de ditado por voz; interprete palavras pelo som e pelo contexto antes de agir.
10. **Substitua, não apague.** Ao trocar um fato por outro, encerre o antigo apontando o substituto (`--supersedes` no novo ou `--superseded-by` no antigo). O Lume registra as datas e guarda as versões anteriores, e `history` mostra o que valia em cada momento.
11. **Custo baixo por turno.** Num turno sem decisão nem resultado novo, basta `review --all` depois de ler os eventos. Num turno com progresso, um `note` por conclusão e um `progress` no fim costumam bastar.

## Memória relevante a cada pedido

A cada pedido do usuário, o hook busca os assuntos vigentes mais relevantes para o texto do pedido e injeta até três trechos no contexto do turno, marcados como dados históricos. Antes de afirmar algo com base num trecho, abra o assunto com `get topics` e confira a evidência; trechos marcados com estado diferente de `current` pedem revalidação.

A busca combina duas camadas:

- **Por palavra**, sempre disponível: SQLite FTS5 em memória, montado na hora a partir de `memory/topics`, tolerante a acentos, plural, gênero e erros de transcrição de voz. Títulos e aliases pesam mais que o texto.
- **Por sentido**, quando a máquina tem a busca por sentido instalada (`semantic status`; ver `INSTALL.md`): encontra assuntos ditos com outras palavras. As duas listas são combinadas pela posição de cada resultado.

Sem a busca por sentido, um assunto só é injetado se coincidir em pelo menos duas palavras significativas do pedido (três em pedidos longos). Com ela, entra o que for bem parecido no sentido, ou o que coincidir nas palavras sem ser distante no sentido. Pedidos curtos ou genéricos não recebem trechos.

**Reformule ao procurar.** A injeção automática é um ponto de partida, não a busca completa. Quando precisar de memória sobre o pedido, rode `search` com duas ou três formulações: as palavras do usuário, os termos técnicos que os registros provavelmente usam e os sinônimos (por exemplo, "login", "autenticação" e "sessão expirada" para "aquele problema de entrar no sistema").

## Histórico

Cada assunto guarda `created_at`, `updated_at` e, quando encerrado (`superseded` ou `resolved`), `ended_at`; um assunto substituído aponta o substituto em `superseded_by`. O Lume define essas datas sozinho. Quando o título, o texto, o tipo ou o estado mudam, a versão anterior vai para `memory/history/<endereço>.jsonl` (as 30 mais recentes por assunto). `history ENDEREÇO` mostra as versões com o intervalo de validade de cada uma, os assuntos que este substituiu e a cadeia de substitutos; `--at DATA` devolve a versão que valia naquele momento. Revalidar a evidência sem mudar o conteúdo não cria versão.

## Manutenção

Quando a memória fica grande, esparsa ou desatualizada demais para os ajustes do dia a dia, a reorganização é feita de uma vez por um agente próprio, em segundo plano, sem ocupar a sessão principal. O `audit` informa `reorganize: true` e os motivos quando isso acontece: tarefa perto do limite de assuntos, muitos assuntos em revalidação, muitos assuntos soltos ou concentrados no mesmo prefixo, ou memória vigente grande.

- `maintain --run` salva uma cópia de `topics/` e `tasks/` em `memory/runtime/backups/` e inicia o agente sem interação. Ele só pode ler o projeto e usar os comandos do Lume, segue as regras de gestão acima e preserva decisões, restrições, correções e preferências do usuário. O registro da execução fica em `memory/runtime/maintenance-*.log`.
- Com `maintain --enable-auto`, o próprio Lume inicia a manutenção no começo de uma sessão quando o `audit` pede reorganização, respeitando um intervalo mínimo (24 horas por padrão) e nunca a partir da sessão de manutenção. O disparo automático vem desligado: ele abre uma sessão de agente cobrada, então só deve ser ligado por pedido do usuário.
- O agente roda no Claude Code, no Codex ou na CLI do Antigravity (`agy`). Por padrão, a manutenção automática usa o mesmo cliente da sessão que a disparou. Ao acionar `maintain --run` de dentro de uma sessão, passe sempre `--client` com o cliente da sessão atual (`claude`, `codex` ou `antigravity`), para não consumir cota de outro cliente sem o usuário saber. Na execução manual pelo terminal sem `--client`, ele usa o primeiro executável disponível.
  - **Claude:** `claude -p` com o modelo `opus`, `--permission-mode dontAsk`, só leitura e os comandos do Lume liberados; edição de arquivos e acesso à web bloqueados.
  - **Codex:** `codex exec` com `--sandbox workspace-write` e `-C memory/`, de modo que a única pasta gravável é a memória, e `--ephemeral` para não guardar a sessão. Usa o modelo configurado no próprio Codex.
  - **Antigravity:** `agy --mode=accept-edits --sandbox -p`, executado com `memory/` como área de trabalho e usando o modelo configurado no próprio `agy`. Durante a execução, o Lume grava em `memory/.agents/hooks.json` um hook de guarda (`PreToolUse`, comando `guard`) que libera a leitura dos arquivos do projeto e os comandos do Lume que só mexem na memória, e nega todo o resto: edição direta de arquivos, web, navegador, subagentes e outros comandos. O hook é removido ao fim. Se o usuário usa apenas o App ou a IDE do Antigravity sem a CLI `agy` instalada, o Lume não troca de cliente sozinho e informa que é preciso instalar a CLI `agy` ou passar `--client claude` / `--client codex`.
  - O Lume procura o executável no PATH e, se não achar, nos locais padrão (extensões do VS Code para Claude Code e ChatGPT/Codex; `%LOCALAPPDATA%/agy/bin` para `agy`). `status` mostra o caminho encontrado.
  - Cliente (`session`, `claude`, `codex` ou `antigravity`), modelo e intervalo ficam em `memory/config.json`, na chave `maintenance`. Para outro executável, defina `LUME_AGENT_COMMAND` com uma lista JSON.
- Se durante o trabalho você perceber que a memória está desatualizada ou inconsistente em muitos pontos, não corrija aos poucos: rode `maintain --run --client <cliente-da-sessão>` se o disparo automático estiver ligado ou se o usuário pedir. Caso contrário, aplique as regras de gestão no que estiver ligado à tarefa atual.
- Enquanto `maintain --status` indicar `running: true`, não reorganize a memória; registros pontuais continuam permitidos, e a verificação de revisão evita que um sobrescreva o outro.
- `maintain --restore` volta à cópia mais recente (ou à indicada) se a reorganização piorar a memória. As cinco cópias mais recentes são mantidas.

## Compactação

Um hook não consegue fazer o modelo agir antes da compactação, então o Lume protege o que ainda não foi registrado em três momentos:

1. **Antes (`PreCompact`).** Nos dois clientes, o Lume salva em `memory/runtime/pre-compact.json` a tarefa ativa e o texto dos eventos pendentes. No Claude Code, também devolve instruções para o resumo da compactação preservar decisões, correções, resultados, trabalhos em andamento, pedidos não atendidos e o próximo passo. O hook do Codex não aceita instruções para o resumo; lá o Lume troca o texto do resumo pela opção `compact_prompt`, com o pedido padrão do Codex mais as mesmas instruções (fixas, sem a contagem de eventos pendentes). O texto vai em `.codex/config.toml` do projeto, gravado pelo `install`, ou, com `install --session-only`, pelo lançador `run codex`.
2. **Depois (`PostCompact`).** Quando o cliente entrega o resumo gerado (o Claude Code entrega), ele é guardado em `memory/runtime/last-compact-summary.md`.
3. **Na retomada (`SessionStart` com origem `compact`, ou detecção no Antigravity).** O contexto injetado pede que, antes de continuar o pedido, você leia os eventos pendentes, o resumo e o estado salvo, registre com `note` e `progress` o que ainda não está na memória e marque os eventos como revisados. No Antigravity, como não há evento `PreCompact`, o Lume detecta a compactação quando `SessionStart` dispara de novo numa conversa que já teve pedidos ou quando `initialNumSteps` diminui em `PreInvocation`, salvando `memory/runtime/pre-compact.json` e injetando o aviso na retomada. Faça isso em poucas chamadas.

A melhor proteção continua sendo registrar decisões e resultados no momento em que surgem, como pedem as regras de gestão.

## Assunto

```json
{
  "id": "app/banco/indice-de-pedidos",
  "title": "Índice na tabela de pedidos",
  "kind": "observation",
  "state": "current",
  "body": "A consulta de pedidos por cliente ficou 20 vezes mais rápida com o novo índice.",
  "aliases": ["app/banco/indice-pedidos-por-cliente"],
  "evidence": [
    {"source": "Medição da consulta", "file": "docs/medicoes/indice-pedidos.md"},
    {"source": "Registro de versões", "file": "CHANGELOG.md", "append_only": true}
  ]
}
```

Tipos aceitos são `fact`, `estimate`, `hypothesis`, `decision`, `constraint`, `blocker` e `observation`. Estados graváveis são `current`, `conflict`, `resolved` e `superseded`. O estado efetivo `revalidate` é calculado na consulta. Evidência com `file` usa caminho relativo ao projeto. Para uma evidência recém-verificada, omita `sha256` (e `size`) e o Lume registra a impressão digital do arquivo atual. Preserve o hash original se você ainda precisa verificar o conteúdo. Para uma fonte não local, use apenas `source`. Um conflito exige duas evidências.

Ao usar `put`, leia o registro com `get` e envie seu campo `revision` com o JSON completo. Use o mesmo endereço se duas notas respondem à mesma pergunta sobre o mesmo objeto nas mesmas condições. Se uma revisão divergir, releia e concilie antes de tentar de novo.

## Tarefa

```json
{
  "id": "acelerar-consultas",
  "title": "Acelerar consultas lentas",
  "state": "active",
  "body": "Reduzir o tempo das consultas mais lentas do aplicativo.",
  "milestone": "A consulta de pedidos por cliente ganhou um índice.",
  "next": "Medir a consulta do relatório mensal.",
  "topics": ["app/banco/indice-de-pedidos"],
  "attempts": ["O cache em memória não reduziu o tempo da primeira consulta."]
}
```

Estados de tarefa são `active`, `blocked` e `done`. O campo `next` é obrigatório para tarefas abertas. Mantenha fatos verificáveis sobre outros arquivos nos assuntos referenciados, evitando copiá-los como afirmações vigentes no texto da tarefa.

## Revisão automática

O Lume guarda uma fila local e limitada de trechos de instruções e resultados observáveis de comandos. Ela pode conter texto sensível mesmo com o filtro de padrões comuns. Evite gravar credenciais nos registros e trate os eventos como informações históricas. As instruções atuais do usuário prevalecem.

A cada pedido do usuário, o hook informa quantos eventos aguardam revisão. Durante o trabalho do turno, antes de escrever a resposta final, leia os eventos pendentes. Concilie as correções e fatos relevantes nos endereços canônicos. Consulte a evidência original quando precisar confirmá-los. Depois marque como revisados os eventos efetivamente tratados, inclusive os que não merecem virar memória; `review --all` marca de uma vez todos os pendentes e só deve ser usado depois de ler a lista inteira. O Lume não bloqueia o encerramento do turno.

## Discrição

O Lume funciona em segundo plano. Responda ao pedido do usuário sem relatar as leituras, os registros ou as revisões feitas no Lume. Fale do Lume quando o usuário perguntar sobre ele ou quando o `AGENTS.md` exigir um aviso na primeira resposta de uma sessão do Codex ou do Antigravity por falta de contexto automático.
