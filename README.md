# Previsor

Bot que compete sozinho nos torneios FutureEval da Metaculus.

## Como prevê

1. **Investigação.** Um Claude com pesquisa web apura o estado atual e outro o registo histórico. Recebem também notícias de uma segunda fonte independente: AskNews, se houver chave, ou o índice aberto GDELT.
2. **Quatro previsões independentes**, cada uma com a sua lente: taxas de base, causas e história, leitura jurídica da pergunta, crítica das provas.
3. **Revisão final.** Um revisor confirma na web os factos decisivos e dá a sua própria previsão, que conta a dobrar. Usa o esforço máximo só nos torneios que o indicam (`revisao`, em `config.json`), e nunca nos testes, nas perguntas com motor estatístico ou a menos de uma hora do fecho. Acima de `teto_usd_por_execucao` (equivalente em preço de tabela), o bot passa a poupar.
4. **Referências externas.** Uma triagem rápida vê se a pergunta é sobre um preço ou taxa diária (e então junta-se o motor estatístico, com metade do peso) e procura a mesma pergunta no Polymarket, na Kalshi e no Manifold, cujos preços todos os previsores veem. Se for sobre resultados de uma empresa cotada nos EUA, junta as contas dos últimos doze trimestres, lidas na API pública da SEC.
5. **Combinação** das previsões, com limites que evitam certezas excessivas, e envio com um comentário privado.

Concorre também ao Market Pulse (perguntas de mercado em grupo; só conta a previsão em vigor no fecho, por isso revê-a nas quatro horas anteriores à pontuação e ao fecho) e ao Animal Futures (torneio 33016; perguntas longas, renovadas a cada 21 dias). Nos dois, as regras admitem bots a prémio e uma só inscrição por pessoa, como bot ou como humano.

O motor (`previsor/mercado.py`) lê as cotações no Yahoo Finance e na FRED. O fluxo **Verificar as cotações** confirma que todas as fontes respondem e que a triagem lê bem perguntas antigas.

Se se esgotar só uma família de modelos, o bot usa a outra. Se se esgotar tudo, tenta outra vez de dez em dez minutos; faltando menos de uma hora, envia só o motor, se a pergunta o permitir.

## Pôr a funcionar

Em *Settings > Secrets and variables > Actions*, criar os segredos:

- `METACULUS_TOKEN`: a chave do bot, em metaculus.com > Settings > My Forecasting Bots.
- `CLAUDE_CODE_OAUTH_TOKEN`: obtida no Terminal com `claude setup-token`.
- `ASKNEWS_API_KEY` (opcional): em my.asknews.app; gratuita para quem concorre à Metaculus e só para as competições.
- `ARENA_API_KEY` (opcional): chave semanal da Prophet Arena (prophetarena.co/weekly). Com ela, o bot responde todos os sábados ao conjunto da semana, em modo económico.
- `SEC_EMAIL` (opcional): um endereço de contacto, que a SEC exige a quem lê a sua API. Não se envia nem se recebe nada por ele. Sem este segredo, o bot corre sem as contas das empresas.

Depois, em *Actions*, correr **Ensaio na zona de testes**. Se ficar verde, mudar `"ativo"` para `true` em `config.json`.

## Regras do torneio a respeitar

- Ninguém pode ver como o bot prevê uma pergunta aberta e depois alterá-lo ou repetir a previsão.
- Uma só previsão por pergunta, sempre com comentário. O código garante a primeira parte e assinala erro se a segunda falhar.
- Para afinar o bot, usar só perguntas já fechadas ou a zona de testes.

## Ficheiros

`config.json` (torneios, modelos, ritmo) · `previsor/pedidos.py` (instruções) · `previsor/prever.py` (percurso) · `previsor/distribuicao.py` (curvas numéricas) · `previsor/metaculus.py` e `previsor/claude.py` (ligações) · `testes/`
