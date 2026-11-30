# Lume

[English](README.md) | **Português (Brasil)**

Memória local para continuar o trabalho após a compactação da conversa, em uma nova sessão ou ao trocar entre Claude Code, ChatGPT (Codex) e Gemini no Antigravity. Requer Python 3.11 ou posterior. Usa apenas a biblioteca padrão na pasta do projeto e os agentes já disponíveis no ambiente.

## Como instalar em um projeto

O jeito mais simples é pedir direto ao seu agente. Abra o projeto no Claude Code, no Codex ou no Antigravity e envie:

```text
Baixe https://github.com/oCalcifer/lume na pasta Lume/ da raiz deste projeto, leia Lume/INSTALL.md e implemente o Lume neste projeto.
```

Se você já tiver copiado ou clonado a pasta `Lume/` na raiz do projeto, basta pedir:

```text
Leia Lume/INSTALL.md e implemente o Lume neste projeto.
```

Escreva o pedido no idioma que você quer usar: o agente passa a conversar com você e a gravar a memória sempre no idioma do pedido de instalação (você pode pedir para trocar depois).

Durante a instalação, o agente pergunta para quais modelos/clientes você quer ativar o suporte (**Claude Code**, **ChatGPT / Codex**, **Gemini no Antigravity**, ou mais de um deles) e, uma única vez por computador, se deseja ativar a busca por sentido local. Depois disso, você conversa normalmente com o seu agente: o Lume passa a lembrar e atualizar o contexto nos bastidores.

Se preferir baixar pelo terminal antes de chamar o agente, execute na raiz do projeto:

```powershell
git clone https://github.com/oCalcifer/lume.git Lume
python -B Lume/lume.py install
```

- [Guia completo de instalação e ativação](INSTALL.md) (em inglês)
- [Protocolo de uso para os agentes](PROTOCOL.md) (em inglês)

Os guias estão em inglês porque são lidos pelo agente; ele continua falando com você em português.

Para rodar a suíte de testes locais (usa pastas temporárias):

```powershell
python -B -m unittest discover -s Lume/tests -v
```

---

## Como o Lume funciona por dentro (guia detalhado)

> **Nota:** Se você só quer usar o Lume no dia a dia, a parte inicial acima já é suficiente. A seção abaixo é para quem deseja entender em detalhes como o projeto foi pensado e como cada peça funciona nos bastidores.

### 1. O problema que o Lume resolve

Trabalhar em projetos longos com agentes de IA costuma esbarrar em três limites:

1. **Compactação de contexto:** quando a conversa fica grande, o cliente resume o histórico automaticamente e detalhes importantes (decisões tomadas, restrições do usuário, testes que já falharam, caminhos de arquivos) acabam se perdendo.
2. **Troca de sessão ou de ferramenta:** abrir uma nova conversa ou alternar entre Claude Code, Codex e Antigravity normalmente obriga a reexplicar em que pé o trabalho parou.
3. **Arquivos únicos de memória que envelhecem mal:** anotar tudo num único `MEMORY.md` faz o texto crescer sem controle, misturar assuntos encerrados com regras atuais e continuar afirmando coisas sobre arquivos que já mudaram.

O Lume resolve isso criando uma memória estruturada, verificável por hash de arquivos e acionada automaticamente por **hooks**, sem exigir que o usuário fique pedindo para o agente "salvar" ou "ler" anotações.

### 2. Uso invisível guiado por hooks

Depois de instalado, o Lume fica invisível na conversa: o agente responde apenas ao seu pedido, enquanto os hooks cuidam do ciclo de memória nos momentos certos:

1. **Abertura da sessão (`SessionStart`):** o Lume entrega ao agente um panorama enxuto contendo a tarefa ativa, o último marco concluído, o próximo passo combinado e o resumo dos assuntos ligados àquela tarefa.
2. **A cada pedido do usuário (`UserPromptSubmit` / `PreInvocation`):** o Lume registra o pedido numa fila temporária de revisão e busca automaticamente na memória até **três assuntos relevantes** para o tema daquela mensagem, injetando-os como contexto histórico do turno.
3. **Após comandos de terminal (`PostToolUse`):** falhas e códigos de saída de comandos executados no projeto são anotados na fila temporária (ignorando chamadas ao próprio Lume e mascarando padrões comuns de chaves, senhas e tokens).
4. **Antes da resposta final:** seguindo o [PROTOCOL.md](PROTOCOL.md), o agente transforma decisões, correções do usuário, descobertas verificáveis e avanços de etapa em registros permanentes na pasta `memory/`, marcando os eventos temporários como revisados.

### 3. Como a pasta `memory/` é organizada

Fora os arquivos de hooks dos clientes escolhidos, tudo o que o Lume grava fica dentro de `memory/` na raiz do projeto, em arquivos Markdown simples com um cabeçalho JSON legível:

* **`memory/topics/` (Assuntos):** unidades de conhecimento separadas por tema (por exemplo, `banco/indice-pedidos.md` ou `projeto/preferencias.md`). Cada assunto tem um tipo claro:
  * `decision` (decisão tomada), `constraint` (restrição ou preferência que precisa ser respeitada), `fact` (fato verificado), `observation` (resultado observado), `hypothesis` (hipótese em aberto), `estimate` (estimativa) ou `blocker` (impedimento).
* **`memory/tasks/` (Tarefas):** representam a fase atual do trabalho. Guardam o objetivo da fase, o último marco atingido (`milestone`), o próximo passo obrigatório (`next`), tentativas que já deram errado (`attempts`, para outro agente não repetir o mesmo beco sem saída) e a lista dos assuntos relacionados.
* **`memory/history/` (Histórico de versões):** nada é sobrescrito sem rastro. Quando o conteúdo ou o estado de um assunto muda, a versão anterior vai para um arquivo `.jsonl` com o intervalo de datas em que valeu. Ao substituir uma decisão antiga por uma nova (`--supersedes`), o Lume mantém a cadeia completa de substituição consultável pelo comando `history`.
* **`memory/runtime/` (Execução local, fora do Git):** guarda a fila temporária de eventos (`journal.json`), a tarefa ativa, o cache local de vetores de busca (`embeddings.json`), cópias de segurança e a trava de concorrência (`.lume.lock`).

### 4. Evidências verificáveis (detecção automática de memória desatualizada)

Um assunto no Lume não precisa ser uma afirmação solta no ar: ele pode apontar para arquivos reais do projeto como **evidência** (`evidence`).

* Quando o agente registra um fato baseado em um arquivo (como um relatório, esquema ou resultado de medição), o Lume grava o hash **SHA-256** daquele arquivo.
* Para arquivos que apenas crescem no final (como `CHANGELOG.md` ou logs), o modo `--append-only` confere o hash apenas do trecho que já existia: novos acréscimos no fim não invalidam o registro, mas qualquer reescrita do passado é detectada.
* Se um arquivo de evidência for modificado por fora, o Lume muda automaticamente o estado efetivo daquele assunto para **`revalidate`** (revalidar) na próxima leitura e evita injetar o texto antigo como verdade pronta até que o agente confira o arquivo atualizado.

### 5. Busca em duas camadas: palavras (com tolerância a voz) e sentido

Para encontrar o assunto certo sem entupir a janela de contexto da IA com toda a pasta `memory/`, o Lume combina duas buscas:

* **Busca por palavra (sempre ativa, zero dependências extras):** cria na hora um índice SQLite FTS5 em memória a partir de `memory/topics/`. Ela ignora acentos, variações de plural/gênero e erros fonéticos comuns de transcrição de ditado por voz (por exemplo, buscar por *"analize"* encontra *"análise"*, e *"tracera"* encontra *"traseira"*), dando peso maior a títulos e apelidos (`aliases`).
* **Busca por sentido (opcional, gratuita e 100% local):** se ativada na instalação, o Lume instala o pacote `fastembed` e o modelo **EmbeddingGemma** (~1,4 GB) num ambiente isolado único do computador (`~/.lume`), compartilhado por todos os seus projetos e sem depender de internet depois do download. Um pequeno servidor local invisível (`127.0.0.1` com token aleatório) mantém o modelo em memória enquanto há uso e desliga sozinho após 30 minutos ocioso. Isso permite achar memórias mesmo quando você pergunta usando palavras completamente diferentes das que foram salvas.

### 6. Proteção durante a compactação da conversa

Quando uma conversa longa sofre compactação automática ou manual (`/compact`), o risco é perder decisões recentes que o agente ainda não tinha gravado em `memory/`. O Lume atua em três frentes:

1. **Antes ou na detecção da compactação:** salva em `memory/runtime/pre-compact.json` a tarefa ativa e os eventos recentes ainda não revisados. No Claude Code (`PreCompact`) e no Codex (`compact_prompt` em `.codex/config.toml`), orienta o próprio resumo da compactação a preservar decisões, resultados verificáveis, processos em andamento e o próximo passo.
2. **Registro do resumo (`PostCompact`):** quando o cliente entrega o texto resumido, o Lume o guarda em `memory/runtime/last-compact-summary.md`.
3. **Na retomada pós-compactação:** tanto no Claude Code e no Codex quanto no Antigravity (onde a queda no número de passos da trajetória ou novo `SessionStart` sinaliza a compactação), o Lume avisa o agente para consolidar os eventos pendentes antes de prosseguir.

### 7. Auditoria e manutenção ("faxina") em segundo plano

Para impedir que a memória vire um depósito desorganizado ao longo de semanas de uso, o comando `audit` verifica regras objetivas de saúde: excesso de assuntos numa mesma tarefa, assuntos vigentes soltos (fora de qualquer tarefa), concentração excessiva num mesmo prefixo, acúmulo de itens pedindo revalidação ou assuntos longos demais ou sem uma frase curta de resumo na abertura (a parte que o agente vê ao abrir a sessão). O `note` e o `migration apply` dão o mesmo aviso assim que o assunto é gravado.

Quando uma reorganização maior é necessária, o comando `maintain` faz primeiro uma **cópia de segurança automática** de `topics/` e `tasks/` (permitindo desfazer com `maintain --restore`) e inicia um agente em segundo plano, sem abrir janelas, autorizado apenas a ler o projeto e executar comandos do Lume para consolidar resumos e atualizar evidências. Ele nunca troca de ferramenta por conta própria sem o usuário saber (respeitando a cota do cliente escolhido).

### 8. Confiança dos hooks e rede de segurança

Cada ferramenta protege a execução de hooks de um jeito: no Claude Code e no Antigravity, os hooks do projeto acompanham a confiança do workspace; no Codex, cada hook novo ou alterado exige aprovação explícita do usuário.

Quando Codex ou Antigravity fazem parte dos clientes escolhidos na instalação, o Lume mantém um bloco delimitado no `AGENTS.md` da raiz. Se os hooks já estiverem rodando, o agente trabalha em silêncio; se por algum motivo o contexto automático não chegar na primeira mensagem da sessão (por exemplo, aprovação pendente no Codex ou hook desativado), o próprio agente avisa como habilitar na interface em uso e já recupera a memória manualmente para você não perder o ritmo.

## Licença

MIT, veja [LICENSE](LICENSE). Você pode usar, modificar e vender o Lume, desde que mantenha o aviso de copyright. O modelo opcional da busca por sentido (EmbeddingGemma) é baixado à parte e segue os termos de uso do Gemma.
