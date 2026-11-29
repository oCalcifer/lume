# Instalar o Lume em um projeto

Ao receber o pedido **“implemente o Lume neste projeto”**, leia este arquivo e execute os passos abaixo. Confirme que `Lume/` está na raiz do projeto e que o Python é 3.11 ou posterior.

1. Na raiz do projeto, execute `python -B Lume/lume.py install`.
   - Se a busca por sentido já estiver instalada nesta máquina, o Lume passa a usá-la sozinho.
   - Se a máquina já recusou antes (`none`), o Lume não pergunta de novo.
   - Senão, a pergunta é feita uma única vez por máquina, com três opções: `none` (só busca por palavra), `small` (modelo pequeno) ou `large` (modelo grande). Num terminal, o `install` pergunta direto. Executado por um agente, ele devolve `semantic.ask_user` e `semantic.options`: faça a pergunta ao usuário e execute `python -B Lume/lume.py install --semantic RESPOSTA`. A decisão fica em `~/.lume/choice.json` e vale para os próximos projetos.
2. Execute `python -B Lume/lume.py validate`.
3. Abra uma nova sessão do cliente no projeto (direto ou pelo lançador) e confirme em `status` que ele recebeu um pedido do usuário (`last_hook_observed.prompt_observed: true`). Se a instalação começou numa sessão aberta antes dos hooks, continue-a na sessão nova. Relate quais clientes foram preparados e quais tiveram eventos observados.
4. Na primeira instalação, siga **Análise inicial** depois de verificar a integração.

Reexecutar `install` regenera os hooks dos dois clientes. Se o caminho do projeto ou do Python mudou, execute-o antes de abrir o cliente. A memória persistente fica em `memory/topics/` e `memory/tasks/`. O instalador registra a configuração gerada e os eventos locais em `memory/runtime/`. As regras de exclusão do Git são criadas dentro de `memory/`.

## Onde os hooks ficam

O `install` registra os hooks nos arquivos que cada cliente lê sozinho ao abrir o projeto, sem lançador nem instrução manual:

| Cliente | Arquivo | O que o Lume grava |
|---|---|---|
| Claude Code | `.claude/settings.local.json` | os hooks dos seis eventos |
| Codex | `.codex/hooks.json` | os hooks dos seis eventos |
| Codex | `.codex/config.toml` | o texto do resumo da compactação (`compact_prompt`) |

- **O que é preservado:** as demais configurações e hooks desses arquivos. Uma versão anterior dos hooks do Lume (outro Python, outro caminho, ou feita à mão) é trocada, não duplicada.
- **Texto do resumo:** fica no topo de `.codex/config.toml`, entre as marcas `# >>> Lume` e `# <<< Lume`, com o pedido padrão do Codex mais as instruções do Lume sobre o que preservar. Se o arquivo já define `compact_prompt` ou `experimental_compact_prompt_file` fora desse bloco, o Lume não mexe.
- **Mudou o caminho do projeto ou do Python:** execute `install` de novo.
- **Conferência:** `status` mostra `project_hooks_registered` em cada cliente e `codex.project_compact_prompt` (`lume`, `other` ou `absent`).
- **Só pelo lançador:** com `install --session-only`, o Lume grava apenas em `memory/` e os hooks valem só nas sessões abertas por `run`.

Na primeira sessão, cada cliente pede confiança no projeto: no Claude Code, pelo fluxo de confiança do workspace; no Codex, aceitando o projeto como confiável e revisando os hooks em `/hooks`. O Codex só lê `.codex/` em projetos confiáveis. Depois de enviar um pedido, `last_hook_observed.prompt_observed: true` no `status` comprova a entrega, quando a sessão e o horário correspondem ao teste.

Para manter o protocolo disponível quando o hook estiver ausente, inclua no `AGENTS.md` da raiz a instrução de ler `Lume/PROTOCOL.md`, recuperar o contexto com `resume` e registrar marcos e eventos revisados antes da resposta final.

## Busca por sentido (opcional, uma vez por máquina)

A busca por sentido usa embeddings calculados localmente, sem internet depois da instalação e sem custo por uso. O pacote `fastembed` e o modelo ficam num ambiente Python separado em `~/.lume` (ou na pasta indicada por `LUME_HOME`), instalados **uma única vez por máquina** e usados por todos os projetos com o Lume. Nenhum projeto carrega essa dependência, e a pasta `Lume/` continua só com a biblioteca padrão.

| Comando | O que faz |
|---|---|
| `semantic install [--size small\|large]` | Cria o ambiente separado, instala o pacote e baixa o modelo do perfil. Se o mesmo perfil já estiver instalado, não baixa nada; se for outro, troca e apaga o modelo anterior. |
| `semantic status` | Mostra pasta, modelo, pacote, espaço em disco e se o servidor está ativo. |
| `semantic start` / `semantic stop` | Inicia (e espera carregar) ou encerra o servidor. |
| `semantic reindex` | Calcula os vetores de todos os assuntos do projeto. |
| `semantic uninstall` | Apaga o ambiente e o modelo da máquina e registra a recusa (`none`); os projetos voltam para a busca por palavra. |

Perfis, medidos só no processador de um notebook (Intel Core i7 de 13ª geração), com 47 memórias de teste em português:

| Perfil | Modelo | Licença | Disco total | RAM do servidor | Cada pergunta | Indexar 47 registros |
|---|---|---|---|---|---|---|
| `small` | paraphrase-multilingual-MiniLM-L12-v2 | Apache 2.0 | uns 450 MB | baixa | uns 6 ms | uns 0,7 s |
| `large` (padrão) | EmbeddingGemma 300M (Google), precisão completa | Termos de Uso do Gemma | uns 1,4 GB | uns 0,9 GB | uns 16 ms | uns 10 s |

Em 50 perguntas de teste escritas com outras palavras, o `large` pôs o registro certo em primeiro lugar em 36 e no top 3 em 45; o `small` ficou bem atrás. Placa de vídeo não compensa para este uso: a pergunta já leva uns 16 ms no processador.

O servidor mantém o modelo na memória, atende só em `127.0.0.1` com um token aleatório, roda dentro da pasta compartilhada, sem janela, e encerra sozinho após 30 minutos sem uso. Os hooks o iniciam quando preciso; enquanto ele carrega, a busca daquele pedido segue só por palavra. Os vetores de cada projeto ficam num cache em `memory/runtime/embeddings.json`, fora do Git. O hook só calcula o vetor da pergunta: registros novos ou alterados são indexados por um processo invisível em segundo plano e, até lá, aparecem só pela busca por palavra.

## Abrir uma sessão integrada

No terminal na raiz do projeto:

```powershell
python -B Lume/lume.py run codex
python -B Lume/lume.py run claude
```

Com os hooks registrados no projeto, o lançador não os repete. Com `install --session-only`, ele passa a configuração por sessão. No Codex CLI, abra `/hooks` e revise os hooks do Lume quando solicitado. O cliente gerencia essa decisão de confiança na própria configuração. No Claude Code, siga o fluxo nativo de confiança do workspace. Os requisitos do cliente continuam valendo.

O lançador usa o cliente e a autenticação já disponíveis: procura o executável no PATH e, se não achar, nas extensões do VS Code. No VS Code, você pode executá-lo no terminal integrado.

## Análise inicial

A análise é feita pelo agente da sessão e grava somente em `memory/`. Depois de observar o primeiro pedido por hook, execute `python -B Lume/lume.py bootstrap begin`. Se o estado for `existing` ou `complete`, encerre esta etapa. Se for `in_progress`, inicie ou retome a leitura. O estado pode ser consultado com `bootstrap status`.

1. Examine a estrutura da raiz e leia primeiro os arquivos que explicam o projeto, como README, instruções locais, documentação de contexto e configuração. Abra trechos de código e outros artefatos quando forem necessários para entender o projeto. Concentre-se nas fontes que explicam o estado atual.
2. Crie ou atualize `project/overview` em `memory/topics/` usando `put topics`. Resuma o objetivo, como o material está organizado e o que a documentação indica sobre o estado atual. Aponte para os arquivos ou seções consultados usando `evidence`. Se o projeto estiver vazio, registre o que encontrou na inspeção da raiz e indique que o objetivo ainda precisa ser informado.
3. Registre separadamente decisões, restrições, fatos, estimativas e hipóteses que serão úteis em sessões futuras. Faça referência à documentação existente. Registre tarefas apenas quando houver evidência de trabalho em andamento ou de uma pendência já definida. Use os endereços e revisões existentes caso esteja retomando uma análise interrompida.
4. Execute `python -B Lume/lume.py validate` e `python -B Lume/lume.py bootstrap finish`. Consulte `resume` para conferir se a visão geral aparece, inclusive quando ainda não há uma tarefa ativa.

Quando a análise já está concluída ou o projeto possui memória criada por outro fluxo, reinstalar o Lume mantém os registros existentes. Uma análise interrompida permanece em `in_progress` para o próximo agente aproveitar os registros já criados.

## Conferir o funcionamento

1. Envie um pedido normal. Execute `python -B Lume/lume.py status` para conferir qual cliente entregou um evento e quando.
2. Em um projeto de teste, dê uma restrição e depois corrija-a em outro turno. Acrescente um teste que falhou e uma próxima ação. Provoque uma compactação real na mesma sessão. Verifique se o agente recupera a restrição vigente, o resultado e o próximo passo antes de agir.
3. Abra o outro agente pelo lançador, no mesmo projeto, e verifique se ele recupera o estado. Repita na direção inversa.
4. Em um assunto com evidência local, altere o arquivo de evidência por fora da memória. Execute `get topics <endereço>` e confira `effective_state: revalidate`.

Se faltar um evento, a integração daquela versão do cliente ainda exige verificação. A CLI de memória continua disponível para consultar e gravar diretamente. As ações comuns dos clientes, como persistir histórico, aprovações e confiança, são geridas por eles.

[Hooks no Codex](https://learn.chatgpt.com/docs/hooks) ·
[Configuração por sessão no Claude Code](https://code.claude.com/docs/en/settings) ·
[Hooks no Claude Code](https://code.claude.com/docs/en/hooks)
