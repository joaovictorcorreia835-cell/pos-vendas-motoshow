# CRM — Chamamento de Revisões

O painel do Pós-Vendas opera a fila persistente do **Yamaha Bot** por meio de API HTTPS autenticada. Não copia credenciais da Z-API nem inicia um segundo remetente. O banco das campanhas continua no Bot; o módulo não altera as tabelas de estoque, oficina e faturamento no Pós-Vendas.

## Operação (piloto)

1. Acesse como administrador. A opção **CRM — Chamamento** fica no menu e na visão geral.
2. Baixe o modelo CSV (ou use uma planilha XLSX). Cabeçalhos: NOME, TELEFONE, MODELO, PERIODO_REVISAO e CIDADE opcional. Reconhece também NOME DO CLIENTE, CELULAR DO CLIENTE, TIPO DA PROXIMA REVISAO e outras variantes. A planilha deve usar somente contatos elegíveis e autorizados. Filtra linhas já enviadas/retornadas se houver colunas de controle legadas.
3. Selecione unidade habilitada e confirme a autorização de contato. Até 500 contatos por campanha. Telefones duplicados, cidades divergentes, campos inválidos e ausentes impedem a criação.
4. A importação cria apenas rascunho. Confira a lista antes de assinalar confirmação explícita e iniciar. Não há disparo automático na importação.
5. Acompanhe envio aceito pela Z-API, resposta, lembrete, agendamento vinculado e status de revisão. Pause/retome ou cancele a campanha. Não há reenvio automático de resultado incerto.
6. Mensagem orienta AGENDAR, CONSULTOR e SAIR. SAIR bloqueia novos chamamentos. Um único lembrete após 90 min sem resposta (respeitando a fila e a janela); agendamento ativo, atendimento ativo ou chamamento recente bloqueiam o contato.

## Implantação segura — duas aplicações

- Revisar e aprovar os PRs dos dois repositórios; não publicar apenas um lado com disparos ativos.
- Fazer backup dos bancos dos dois serviços. Homologar com SQLite/PostgreSQL de teste e credenciais fictícias; não reutilizar clientes reais.
- No **yamaha-bot**, configurar `CRM_CHAMAMENTO_TOKEN` com um segredo aleatório de pelo menos 32 caracteres. Usar o mesmo valor no Pós-Vendas, apenas como variável de ambiente no servidor. Nunca no navegador, planilha ou código. Definir `CRM_CHAMAMENTO_UNIDADES=Parauapebas` no piloto; outros nomes/cidades separados por vírgula somente depois de testar o fluxo.
- No **pos-vendas-motoshow**, configurar `CRM_YAMAHA_BOT_URL=https://<host-do-yamaha-bot>` e `CRM_CHAMAMENTO_TOKEN`.
- Inicialmente configurar no Bot `CRM_CHAMAMENTO_ATIVO=false`. Isso permite criar/visualizar rascunhos, mas impede ativação de campanha. Não alterar `MENSAGENS_BOT_ATIVAS` existente sem validar o atendimento atual. A fila só envia quando ambas as chaves permitem e a Z-API está configurada.
- Subir primeiro o Bot (inclui tabelas aditivas e hook do Gunicorn), depois o Pós-Vendas. Conferir login, menu, integração e importação em rascunho.
- Parar qualquer script legado de disparo de revisão externo **antes** de habilitar o CRM. O script legado deste repositório bloqueia quando a nova flag estiver ligada, mas programas executados separadamente com outra configuração não podem ser detectados.
- Com aprovação expressa do responsável, habilitar a flag do CRM e reiniciar/deployar o Bot. Fazer piloto com 1–2 números de teste autorizados; conferir uma resposta, um agendamento, o descadastro e a pausa. Só depois iniciar uma lista real.
- O worker usa o processo Gunicorn existente. A hospedagem precisa manter o serviço ativo; se houver suspensão/hibernação, a fila persiste mas os horários podem atrasar. A janela é segunda a sábado, 08h–18h de Brasília, intervalo mínimo de 90 s e pausa de 30 min após 25 tentativas. Mensagem em trânsito pode terminar após a pausa.
- Rollback: pausar/cancelar a campanha no painel, desligar `CRM_CHAMAMENTO_ATIVO` no servidor do Bot e redeployar. Não apagar as tabelas novas ou descadastros.

## Limites desta primeira entrega

- Acesso somente de administradores. Preparar perfis específicos e escopo por unidade antes de ampliar o acesso.
- A base de clientes é importada; não há seleção automática por vencimento via Sances. Não há migração de planilhas de disparos antigos; linhas legadas com status de enviado são ignoradas.
- Agendamento é vinculado quando há AGENDAR explícito, envio confirmado, telefone, unidade e modelo correspondentes e um único candidato. O fluxo de agendamento e suas regras existentes permanecem no Bot. Não é prova de faturamento e casos ambíguos não são classificados como conversão.
- Revisão concluída é o status registrado no Bot, não uma confirmação automática pela OS faturada. Próxima fase: conciliação por chassi/OS e faturamento via Sances.
- A fila só controla seus próprios novos disparos e o descadastro desses chamamentos, não outros atendimentos do Bot. O aceite do provedor não comprova entrega/leitura.
- Não executar scripts externos de chamamento em paralelo.
