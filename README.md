# CPQD Engineering Knowledge MCP

Servidor MCP local para guardar documentos fornecidos no chat e recuperar trechos com revisão, hash e localizador. O transporte é `stdio`: o servidor não abre uma porta, não publica um endpoint HTTP e não depende de Kubernetes, registry, CI/CD, TLS, DNS, OAuth, IdP ou credenciais externas.

## Como funciona

- O Codex inicia o MCP como processo local do usuário.
- `knowledge_submit` grava o texto e uma cópia Markdown em `~/.local/share/cpqd-mcp`, calcula SHA-256, cria uma revisão e divide o documento em trechos com referências de seção e linhas.
- SQLite FTS5 faz a busca textual em português e inglês. Ollama, em `127.0.0.1`, gera vetores usando `bge-m3:latest`; a busca combina rankings com RRF e também trata IDs exatos.
- `knowledge_search` devolve trechos citáveis; `knowledge_get` revalida o hash e lê a revisão/localizador pedidos. `knowledge_revoke` retira o documento das consultas sem apagar o original.
- O Codex interpreta as evidências e produz a resposta ou o código. O MCP não executa desenvolvimento nem geração de respostas.

O corpus é local e de usuário único. `project_id` organiza documentos; não é uma fronteira de autorização. A inclusão local não significa aprovação corporativa, e o texto-fonte é sempre tratado como dado não confiável. Este projeto não é uma implantação corporativa homologada.

## Instalação local

Requisitos: Python 3.11+, [uv](https://docs.astral.sh/uv/), Ollama instalado e o modelo local `bge-m3:latest` já disponível. O servidor não baixa modelos automaticamente.

```sh
uv sync --locked
```

O padrão de armazenamento é:

```text
~/.local/share/cpqd-mcp/
├── knowledge.sqlite3
└── corpus/<project>/<source-id>/rev-N.md
```

O SQLite, os documentos e vetores ficam fora deste repositório público. Para mover os dados, configure `CPQD_DATA_DIR`. Para trocar o modelo local, configure `CPQD_EMBEDDING_MODEL` e chame `knowledge_reindex` antes de depender da busca vetorial. Se o Ollama não estiver disponível, a inclusão continua e a busca informa que está operando em modo lexical.

## Conectar ao Codex

O MCP foi registrado no Codex local deste computador como `cpqd`. Para outra máquina, execute na raiz deste clone:

```sh
codex mcp add cpqd -- uv --directory "$PWD" run --locked cpqd-mcp
```

Reinicie a sessão do Codex depois de registrar. Para remover a conexão: `codex mcp remove cpqd`.

## Ferramentas MCP

| Ferramenta | Uso |
| --- | --- |
| `knowledge_submit` | Guardar texto explicitamente enviado pelo usuário. Conteúdo repetido é idempotente; texto novo com o mesmo `source_id` cria revisão seguinte. |
| `knowledge_search` | Buscar por significado e texto, com citações de `source_id`, revisão, SHA-256, URI e localizador. |
| `knowledge_get` | Ler a revisão e o trecho indicados; verifica o hash do original local. |
| `knowledge_revoke` | Bloquear busca e leitura de todas as revisões de um documento, preservando os arquivos e o registro da ação. |
| `knowledge_reindex` | Recriar vetores ativos após troca/atualização do modelo local. |
| `knowledge_health` | Ver estado do SQLite e do modelo, sem expor conteúdo. |

Peça, por exemplo: “Adicione ao CPQD este documento com o título ‘Padrão de APIs’” ou “Busque no CPQD os critérios da decisão ADR-142”. O MCP não acessa URLs nem caminhos fornecidos pelo modelo; para salvar um anexo, forneça o texto extraído no chat.

## Segurança e limites locais

- O transporte `stdio` não expõe o servidor à rede. O único serviço auxiliar é Ollama local; o cliente desativa proxies e rejeita redirecionamentos.
- O diretório local recebe permissões de usuário (`0700` em diretórios, `0600` em arquivos quando o sistema permite).
- Não há login corporativo, ACL por projeto, workflow multiusuário, sincronização de fontes, interface de upload ou política de retenção. Não use este modo como substituto desses controles em ambiente compartilhado ou de produção.
- Revogar um documento bloqueia novas leituras no MCP, mas não remove contexto já recebido pelo Codex nem histórico do cliente.
- O modelo de embeddings influencia relevância; não comprova verdade, aprovação ou completude. Verifique as fontes antes de implementar.

## Escopo desta entrega

Inclui uso local do MCP, armazenamento e revisões locais, busca híbrida e citações. A implantação em Kubernetes, serviços corporativos, integrações push/pull, parser de Word/planilhas/PDF e homologação com TI e Segurança ficam fora do modo local solicitado.
