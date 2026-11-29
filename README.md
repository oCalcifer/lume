# Lume

Memória local para continuar o trabalho após a compactação da conversa, em uma nova sessão ou ao trocar entre Codex e Claude Code. Requer Python 3.11 ou posterior. Usa a biblioteca padrão e os agentes já disponíveis no ambiente.

O repositório contém a ferramenta. Distribua a pasta inteira como `Lume/` na raiz de cada projeto. A instalação registra os hooks onde cada cliente os lê sozinho (`.claude/settings.local.json` e `.codex/`) e um lembrete no `AGENTS.md` para o Codex avisar enquanto os hooks não forem aprovados; fora isso, o Lume escreve somente em `memory/`. O código em `Lume/` é mantido no repositório da ferramenta.

Na primeira instalação, o agente lê o projeto e registra uma visão geral com fontes consultáveis. Instalações posteriores preservam a memória existente.

- [Instalação e ativação](INSTALL.md)
- [Protocolo de uso para os agentes](PROTOCOL.md)

Na raiz do projeto consumidor, execute os testes locais assim:

```powershell
python -B -m unittest discover -s Lume/tests -v
```

Os testes usam pastas temporárias. A validação com versões reais dos clientes inclui o teste manual descrito no guia de instalação.
