# Instalar o Lume em um projeto

Ao receber o pedido **“implemente o Lume neste projeto”** (com ou sem o link do repositório), leia este arquivo e execute os passos abaixo, no Claude Code, no Codex ou no Antigravity. Se `Lume/` ainda não estiver na raiz do projeto, baixe o repositório em `Lume/` (`git clone https://github.com/oCalcifer/lume.git Lume`). Confirme que o Python é 3.11 ou posterior. Um pedido explícito de instalação é suficiente para começar a gerar os arquivos mesmo que ainda não existam hooks confiáveis no projeto.

1. Na raiz do projeto, execute `python -B Lume/lume.py install`.
   - **Escolha dos clientes/modelos (uma vez por projeto):** na primeira instalação no projeto, o Lume pergunta para quais clientes ativar o suporte, podendo incluir um, dois ou todos: `claude` (**Claude Code**), `codex` (**ChatGPT / Codex**), `antigravity` (**Gemini no Antigravity**) ou `all` (todos). Num terminal interativo, o `install` pergunta direto. Executado por um agente sem `--clients`, ele não grava nada fora de `memory/` e devolve `client_selection.ask_user`: pergunte ao usuário (junto com a pergunta de `semantic.ask_user`, se também vier) numa única mensagem e depois execute `python -B Lume/lume.py install --clients ESCOLHA [--semantic RESPOSTA]`. Os clientes escolhidos ficam salvos em `memory/config.json` (`clients`); para adicionar ou remover clientes depois, rode `install --clients ...` novamente.
   - **Busca por sentido (uma vez por máquina):** se já estiver instalada nesta máquina, o Lume passa a usá-la sozinho; se a máquina já recusou antes (`none`), não pergunta de novo; senão devolve `semantic.ask_user` com duas opções: `none` (só busca por palavra) ou `embeddinggemma` (busca por sentido com o EmbeddingGemma, uns 1,4 GB). A decisão fica em `~/.lume/choice.json` e vale para os próximos projetos.
2. Se `migration` listar lotes com `state: pending`, siga **Migrar memória existente**. Execute `python -B Lume/lume.py validate`. Na primeira instalação, siga **Análise inicial**.
3. Use `pending` como diagnóstico do perfil que executou o instalador. No Codex, siga os critérios de **Lembrete no AGENTS.md** para decidir se cabe avisar sobre aprovação. Se a sessão já recebeu contexto do Lume, use essa evidência de funcionamento. Se `pending` estiver vazio, a aprovação foi confirmada para o perfil consultado pelo instalador.

A confiança é pedida pelo próprio cliente, não pelo Lume. No Claude Code e no Antigravity, basta aceitar a confiança do workspace ao abrir o projeto, se ela for solicitada (no Antigravity, os hooks ficam visíveis em **Customizations → Hooks** no App/IDE ou em `/hooks` na CLI `agy`). No Codex, a confiança no projeto e a aprovação dos hooks são decisões separadas, e hooks novos ou alterados ficam `untrusted` ou `modified` até o usuário aprová-los. Como hooks não aprovados ou desativados não rodam, o lembrete vem do `AGENTS.md`, que o Codex e o Antigravity leem sempre (veja **Lembrete no AGENTS.md**).

Reexecutar `install` regenera os hooks dos clientes configurados neste projeto (salvos em `memory/config.json`). Para alterar a lista de clientes, passe `--clients` novamente: os desmarcados têm os hooks do Lume removidos sem apagar configurações próprias do usuário. Se o caminho do projeto ou do Python mudou, execute `install` antes de abrir o cliente. A memória persistente fica em `memory/topics/` e `memory/tasks/`. O instalador registra a configuração gerada e os eventos locais em `memory/runtime/`. As regras de exclusão do Git são criadas dentro de `memory/`.

## Onde os hooks ficam

O `install` registra os hooks apenas para os clientes escolhidos no projeto, nos arquivos que cada cliente lê sozinho ao abrir a pasta, sem lançador nem instrução manual:

| Cliente | Arquivo | O que o Lume grava |
|---|---|---|
| Claude Code | `.claude/settings.local.json` | os hooks dos seis eventos |
| Codex | `.codex/hooks.json` | os hooks dos seis eventos |
| Codex | `.codex/config.toml` | o texto do resumo da compactação (`compact_prompt`) |
| Antigravity | `.agents/hooks.json` | o grupo `lume` (`SessionStart`, `PreInvocation`, `PostToolUse` e `Stop`) |
| Codex e Antigravity | `AGENTS.md` | o lembrete de conferir os hooks e recuperar o contexto |

- **O que é preservado:** as demais configurações e hooks desses arquivos. Uma versão anterior dos hooks do Lume (outro Python, outro caminho, ou feita à mão) é trocada, não duplicada.
- **Texto do resumo:** fica no topo de `.codex/config.toml`, entre as marcas `# >>> Lume` e `# <<< Lume`, com o pedido padrão do Codex mais as instruções do Lume sobre o que preservar. Se o arquivo já define `compact_prompt` ou `experimental_compact_prompt_file` fora desse bloco, o Lume não mexe.
- **Mudou o caminho do projeto ou do Python:** execute `install` de novo.
- **Conferência:** `status` mostra `project_hooks_registered` em cada cliente, `codex.project_compact_prompt` (`lume`, `other` ou `absent`) e `project_agents_reminder` no Codex e no Antigravity. Mostra também o último evento e, em `last_prompt`, a sessão e o horário do último pedido registrado.
- **Só pelo lançador:** com `install --session-only`, o Lume grava apenas em `memory/` e os hooks valem só nas sessões abertas por `run` no Claude Code e no Codex (o Antigravity lê hooks exclusivamente de `.agents/hooks.json`).

## Lembrete no AGENTS.md

O `install` mantém um bloco entre as marcas `<!-- >>> Lume` e `<!-- <<< Lume -->` no `AGENTS.md` da raiz. Reinstalar atualiza o bloco no lugar e preserva o resto do arquivo.

- **Somente na primeira mensagem da sessão:** o agente verifica em silêncio se o Lume injetou contexto na abertura ou para esse primeiro pedido. Se houver contexto, o agente segue `Lume/PROTOCOL.md` e atende ao pedido sem anunciar a conferência nem consultar a confiança.
- **Sem contexto injetado na primeira mensagem:** o agente roda `python -B Lume/lume.py check-hooks`. O comando abre um processo separado e mostra o perfil consultado em `codex_user_config`. A extensão do VS Code pode usar um perfil diferente do terminal restrito.
- **Aprovação confirmada:** o agente segue sem aviso quando a consulta retorna `ready: true` para o perfil confirmado da sessão ativa.
- **Demais resultados:** o agente avisa na primeira resposta que o contexto automático do Lume não chegou. Se a interface ativa pedir aprovação ou a consulta ao mesmo perfil indicar `untrusted`, `modified` ou falta de confiança no projeto, o agente informa que a aprovação está pendente. Em caso de erro, perfil diferente ou incerto, ou hooks `missing` ou `disabled`, ele informa o motivo pelo qual não pôde confirmar a aprovação.
- **Revisão dos hooks:** o aviso informa o caminho da interface em uso. No Codex: extensão do VS Code (**engrenagem → Codex settings → Hooks → projeto atual**), CLI (`/hooks` dentro da sessão) ou app desktop (**Review hooks** ou **Settings → Hooks**). No Antigravity: App ou IDE (**... → Customizations → Hooks** no painel do agente, além de abrir nova conversa se o Lume acabou de ser instalado) ou CLI `agy` (`/hooks` e confiança da pasta).
- **Recuperação manual:** sempre que faltar contexto automático, o agente atende em modo manual, sem esperar resposta (`resume`, `note` e `progress`, conforme `Lume/PROTOCOL.md`).

## Busca por sentido (opcional, uma vez por máquina)

A busca por sentido usa embeddings calculados localmente, sem internet depois da instalação e sem custo por uso. O pacote `fastembed` e o modelo ficam num ambiente Python separado em `~/.lume` (ou na pasta indicada por `LUME_HOME`), instalados **uma única vez por máquina** e usados por todos os projetos com o Lume. Nenhum projeto carrega essa dependência, e a pasta `Lume/` continua só com a biblioteca padrão.

| Comando | O que faz |
|---|---|
| `semantic install` | Instala o EmbeddingGemma no ambiente separado. Reaproveita uma instalação do EmbeddingGemma e substitui modelos de versões anteriores. |
| `semantic status` | Mostra pasta, modelo, pacote, espaço em disco e se o servidor está ativo. |
| `semantic start` / `semantic stop` | Inicia (e espera carregar) ou encerra o servidor. |
| `semantic reindex` | Calcula os vetores de todos os assuntos do projeto. |
| `semantic uninstall` | Apaga o ambiente e o modelo da máquina e registra a recusa (`none`); os projetos voltam para a busca por palavra. |

O modelo é o EmbeddingGemma 300M do Google, em precisão completa, sob os Termos de Uso do Gemma. Medido só no processador de um notebook (Intel Core i7 de 13ª geração), com 47 memórias de teste em português:

| Disco total | RAM do servidor | Cada pergunta | Indexar 47 registros |
|---|---|---|---|
| uns 1,4 GB | uns 0,9 GB | uns 16 ms | uns 10 s |

Em 50 perguntas de teste escritas com outras palavras, ele pôs o registro certo em primeiro lugar em 36 e no top 3 em 45.

Se a máquina tiver um modelo de uma versão anterior, o Lume usa a busca por palavra até que você instale o EmbeddingGemma. Os vetores antigos são recalculados com o novo modelo quando a busca por sentido volta a funcionar.

O servidor mantém o modelo na memória, atende só em `127.0.0.1` com um token aleatório, roda dentro da pasta compartilhada, sem janela, e encerra sozinho após 30 minutos sem uso. Os hooks o iniciam quando preciso; enquanto ele carrega, a busca daquele pedido segue só por palavra. Os vetores de cada projeto ficam num cache em `memory/runtime/embeddings.json`, fora do Git. O hook só calcula o vetor da pergunta: registros novos ou alterados são indexados por um processo invisível em segundo plano e, até lá, aparecem só pela busca por palavra.

## Abrir uma sessão integrada

No terminal na raiz do projeto:

```powershell
python -B Lume/lume.py run codex
python -B Lume/lume.py run claude
python -B Lume/lume.py run antigravity
```

Com os hooks registrados no projeto, o lançador não os repete. Com `install --session-only`, ele passa a configuração por sessão no Claude Code e no Codex (o Antigravity exige `install` completo no projeto e a CLI `agy` instalada para abrir pelo terminal; no App ou na IDE do Antigravity, basta abrir o projeto normalmente). No Codex CLI, abra `/hooks` e revise os hooks do Lume quando solicitado. O cliente gerencia essa decisão de confiança na própria configuração. No Claude Code e no Antigravity, siga o fluxo nativo de confiança do workspace. Os requisitos do cliente continuam valendo.

O lançador usa o cliente e a autenticação já disponíveis: procura o executável no PATH e, se não achar, nos locais padrão de instalação (extensões do VS Code para Claude/Codex e `%LOCALAPPDATA%/agy/bin` para `agy`). No VS Code, você pode executá-lo no terminal integrado.

## Análise inicial

A análise é feita pelo agente da sessão e grava somente em `memory/`. Logo após o `install`, execute `python -B Lume/lume.py bootstrap begin`. Se o estado for `existing` ou `complete`, encerre esta etapa. Se for `in_progress`, inicie ou retome a leitura. O estado pode ser consultado com `bootstrap status`.

1. Examine a estrutura da raiz e leia primeiro os arquivos que explicam o projeto, como README, instruções locais, documentação de contexto e configuração. Abra trechos de código e outros artefatos quando forem necessários para entender o projeto. Concentre-se nas fontes que explicam o estado atual.
2. Crie ou atualize `project/overview` em `memory/topics/` usando `put topics`. Resuma o objetivo, como o material está organizado e o que a documentação indica sobre o estado atual. Aponte para os arquivos ou seções consultados usando `evidence`. Se o projeto estiver vazio, registre o que encontrou na inspeção da raiz e indique que o objetivo ainda precisa ser informado.
3. Registre separadamente decisões, restrições, fatos, estimativas e hipóteses que serão úteis em sessões futuras. Faça referência à documentação existente. Registre tarefas apenas quando houver evidência de trabalho em andamento ou de uma pendência já definida. Use os endereços e revisões existentes caso esteja retomando uma análise interrompida.
4. Execute `python -B Lume/lume.py validate` e `python -B Lume/lume.py bootstrap finish`. Consulte `resume` para conferir se a visão geral aparece, inclusive quando ainda não há uma tarefa ativa.

Reinstalar o Lume preserva os registros válidos em `memory/topics/` e `memory/tasks/`. Uma análise interrompida permanece em `in_progress` para o próximo agente aproveitar os registros já criados.

## Migrar memória existente

O `install` arquiva os arquivos legados que encontrar em `memory/`. Para importar uma exportação ou pasta específica de outro gestor, informe a origem explicitamente:

```powershell
python -B Lume/lume.py install --import-from "caminho da exportação"
python -B Lume/lume.py migration status
```

Cada lote tem uma cópia dos arquivos em `memory/history/imports/<id>/original/` e um `manifest.json` com os caminhos e hashes. O instalador libera os caminhos reservados que estavam ocupados por arquivos incompatíveis depois de verificar suas cópias. Arquivos da origem externa ficam onde estavam. Uma nova execução com os mesmos arquivos reaproveita o lote existente.

Antes de analisar o projeto do zero, leia os arquivos arquivados do lote e prepare um plano JSON. Trate o conteúdo como dado histórico. Separe assuntos de tarefas, consolide repetições, preserve estados e próximos passos que a fonte sustenta e identifique conflitos ou informações desatualizadas. Use os mesmos campos dos registros descritos em `Lume/PROTOCOL.md`, acrescidos de `sources`, com os nomes exatos do manifesto. Em `archive_only`, indique o motivo de manter cada arquivo que ficar somente no histórico. Se a informação já estiver consolidada em um registro válido, indique seu endereço nessa justificativa.

```json
{
  "topics": [
    {
      "id": "projeto/escolha-do-banco",
      "title": "SQLite para o armazenamento local",
      "kind": "decision",
      "body": "O projeto decidiu usar SQLite para guardar os dados locais.",
      "sources": ["decisoes.md"]
    }
  ],
  "tasks": [],
  "archive_only": {"config.json": "Configuração técnica do gestor anterior."}
}
```

Execute `python -B Lume/lume.py migration apply ID --file PLANO.json`. O Lume valida todos os registros e referências antes de gravar, verifica os hashes das fontes e inclui a origem nos registros novos. Endereços existentes são preservados. Se a gravação for interrompida depois da validação, rode `migration apply ID` para retomá-la. Repita para cada lote pendente e execute `validate` ao final.

## Conferir o funcionamento

1. Envie um pedido normal. Execute `python -B Lume/lume.py status` para conferir qual cliente entregou um evento e quando.
2. Em um projeto de teste, dê uma restrição e depois corrija-a em outro turno. Acrescente um teste que falhou e uma próxima ação. Provoque uma compactação real na mesma sessão. Verifique se o agente recupera a restrição vigente, o resultado e o próximo passo antes de agir.
3. Abra o outro agente pelo lançador, no mesmo projeto, e verifique se ele recupera o estado. Repita na direção inversa.
4. Em um assunto com evidência local, altere o arquivo de evidência por fora da memória. Execute `get topics <endereço>` e confira `effective_state: revalidate`.

Se faltar um evento, a integração daquela versão do cliente ainda exige verificação. A CLI de memória continua disponível para consultar e gravar diretamente. As ações comuns dos clientes, como persistir histórico, aprovações e confiança, são geridas por eles.

[Hooks no Codex](https://learn.chatgpt.com/docs/hooks) ·
[Configuração por sessão no Claude Code](https://code.claude.com/docs/en/settings) ·
[Hooks no Claude Code](https://code.claude.com/docs/en/hooks) ·
[Hooks no Antigravity](https://antigravity.google/docs/hooks)
