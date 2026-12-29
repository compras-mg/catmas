# CATMAS compacto, somente GitHub

## Estado

A redução compatível já foi publicada em 29/12/2026, commit
`2817931f682b26ccae183678a52ecbefbefc03eb`. Os oito arquivos v1 passaram de
812.409.054 para 3.348.880 bytes. Permanecem 8.320 registros; 2.035.087
permutações de listas saíram da consulta ativa. Os valores originais continuam
no commit `a9942689db4a9e55013415a190caa9964c07c248`, sem reescrita de histórico.
Todos os registros retidos, fontes, IDs e hashes foram conferidos e os oito
arquivos menores foram verificados no site público. Isto não é nova extração.

Esta pasta contém a próxima versão, preparada e testada localmente. Ela ainda
precisa ser instalada e executada na máquina Windows. Nenhum serviço externo,
conta de armazenamento ou mensalidade adicional é necessário.

## Formato v2

- Bases atuais: gzip dividido em partes de até 16 MiB, com hashes por parte e
  hash do arquivo completo. As páginas reconstituem exatamente os mesmos bytes.
- Diferenças: somente registros novos, em objetos gzip imutáveis; cada bloco
  descomprimido tem no máximo 1 MiB. Registros individuais maiores bloqueiam a
  carga com erro explícito, preservando a publicação anterior.
- Índices: páginas compactadas por ano, também limitadas a 1 MiB. O manifesto
  aponta para os índices da versão. Não se acrescentam dados eternamente a oito
  arquivos de tamanho ilimitado.
- Listas de fornecimento e elementos: comparação como multiconjunto, conservando
  duplicatas, caixa e acentos. Ordem e espaços junto ao separador não geram evento.
  Especificação e complemento continuam comparados literalmente. Nulo e vazio
  continuam diferentes. Essa regra pressupõe ponto e vírgula como separador.
- Entradas e saídas do universo extraído têm registros próprios; não significam
  automaticamente criação ou exclusão no sistema de origem.
- Migração: preserva todos os registros v1 ativos, com IDs, valores, classificação
  e fontes. Não remove mais dados históricos durante a migração v2.
- Publicação: um commit e um push sem force; conflito exige retomar a partir da
  versão remota. Recibo é escrito antes do envio. A rotina confirma somente após
  conferir bases, páginas e objetos servidos.

Os nomes visíveis das bases deixam de ser `data.db.gz` e `history.db.gz` após
ativação v2; todas as páginas do pacote precisam ser publicadas juntas. O
publicador confere os hashes das páginas atuais antes de substituí-las, para
não apagar alterações concorrentes. A pasta `site-v2` integra o pacote Windows.

## Instalação no Windows

1. Parar a execução em andamento, sem apagar lotes preparados ou logs.
2. Copiar a pasta do pacote mantendo `deployment/windows/site-v2`.
3. Executar com Python 3.11 ou superior:

   `python deployment/windows/instalar_v2.py --destino "C:\Users\USUARIO\Documents\CATMAS-Extracao-Python-v3"`

4. O instalador usa a mesma trava do extrator, valida trechos conhecidos da rotina,
   cria backups e instala a marca `ativar-v2.json` por último. Não altera usuários,
   credenciais, agendamentos ou consultas.
5. Na pasta instalada, executar `uv run --offline --script rotina_integrada.py all --scheduled`.
   Havendo lote pendente, ele é retomado antes de extrair novamente. `retry` retoma
   apenas o lote existente. Não crie outra tarefa agendada.
6. Conferir o sucesso real, a data da carga e exemplos no Buscador, Histórico e
   Rastreador. A tarefa agendada existente usará a rotina instalada.

## Retenção e limites

O novo comparador não usa o cache acumulado de cópias completas: lê apenas a
base atual remota e a nova base preparada, temporariamente. Arquivos antigos da
instalação não são apagados por este pacote. Uma limpeza desses lotes exige
inventário local e confirmação de que não há pendências.

O Git conserva versões antigas nos commits mesmo quando um arquivo deixa de
aparecer na árvore atual. Esta solução controla tamanho dos arquivos publicados
e das novas diferenças; não promete armazenamento ilimitado no GitHub. Um
eventual expurgo de commits antigos seria outra operação, não incluída e não
executada. O limite total de publicação do Pages continua exigindo monitoramento.

## Validação

Testes Python cobrem comparação por identidade, listas, duplicatas, nulos, texto
literal, migração, tamanho máximo, repetição, concorrência, publicação Git real,
retomada e segunda carga. O leitor JavaScript foi executado contra a migração dos
8.320 registros reais: todos os valores, IDs e fontes coincidiram nos oito grupos.
Recomposição das partes da base e sintaxe das páginas também conferidas.

Faltam implantação e execução no Windows, disparo automático e navegação visual
da versão v2 com uma carga real. A compactação compatível v1 já foi publicada e
verificada; não depende desta instalação para liberar margem ao envio atual.
