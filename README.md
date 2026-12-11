# Legendas YT — PT ⇄ EN

App desktop em Python que toca um vídeo do YouTube e mostra, sincronizadas, a
legenda original e a tradução (inglês → português ou português → inglês).
Tudo fica num banco PostgreSQL: vídeos recentes, preferências, legendas com as traduções e as
palavras de cada fala (veja [Banco de dados](#banco-de-dados-postgresql)).

## Instalar e rodar

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python app.py
# ou já abrindo um vídeo:
python app.py "https://www.youtube.com/watch?v=XXXXXXXXXXX"
```

Depois, preencha os dados de acesso ao PostgreSQL pelo botão do banco de dados, no menu do app
(veja [Banco de dados](#banco-de-dados-postgresql)).

**Windows 10/11:** funciona direto (usa o WebView2 do Edge, já instalado).
**Ubuntu:** instale um motor web para o pywebview, por exemplo
`sudo apt install python3-gi gir1.2-webkit2-4.1 gstreamer1.0-plugins-good gstreamer1.0-libav`
(ou `pip install "pywebview[qt]"`).

## Como usar

1. Cole o link do vídeo — ele abre e começa a tocar sozinho.
2. **Automático** escolhe a melhor legenda disponível (prefere a feita por humanos);
   force **Inglês → Português** ou **Português → Inglês** se quiser.
3. A tradução do começo chega em 1–2 s; o resto vai sendo preenchido enquanto o vídeo toca.
4. Extras: A−/A+ (tamanho da legenda), "Só tradução"/"Só original",
   ☰ lista de falas (clique para pular até a fala), ⛶ tela cheia com legendas (Esc sai).
   A janela pode ficar bem pequena (até 320×200): abaixo de uns 720×460, o menu e a lista de
   falas somem e fica, como escolhido em **Janela pequena** no menu:
   - **só vídeo**: o vídeo, com a legenda proporcional a ele;
   - **só legenda**: três falas no lugar do vídeo, que continua tocando escondido: a anterior,
     a atual (destacada, no meio) e a seguinte, que deslizam suavemente quando a fala muda.
     Clique numa fala para ir até ela; a barra de espaço pausa e continua o vídeo.

   Com o mouse sobre a janela pequena, o botão no canto de cima troca entre vídeo e legenda.
   Aumente a janela para o menu e a lista voltarem.
5. **Recentes** lista todos os vídeos guardados no banco de dados, sem limite, com o ponto onde
   você parou (o total aparece no topo da lista); clique para continuar dali. Para mudar a ordem
   (é a ordem da sequência do item 6), clique num vídeo, segure e arraste para cima ou para baixo:
   os outros abrem espaço e, perto da borda, a lista rola sozinha; Esc desiste. As setas ao lado de
   cada vídeo também o sobem ou descem uma posição. O **×** tira o vídeo da lista; a legenda e as
   palavras dele continuam no banco.
6. Quando um vídeo termina, o app toca o de baixo na lista de Recentes (marcado **a seguir**),
   de onde ele tinha parado, e assim por diante até o fim da lista. Um link novo entra no topo;
   um vídeo aberto pela lista fica no lugar dele, para a sequência seguir dali. Se um vídeo da
   sequência não puder tocar (ex.: o dono não permite reprodução fora do YouTube), o app pula
   para o seguinte.
7. Ao abrir o app de novo, ele volta no último vídeo assistido, parado onde estava,
   com o mesmo tamanho de legenda, o mesmo modo (original, tradução ou os dois) e o mesmo
   modo da janela pequena (só vídeo ou só legenda).
   O histórico e essas preferências ficam no banco de dados.

## Banco de dados (PostgreSQL)

O app guarda no PostgreSQL a lista de Recentes (com onde cada vídeo parou), as preferências, as
legendas de cada vídeo com a tradução de cada fala e as palavras de cada fala, separadas. Um vídeo
que já foi aberto volta do banco na hora, sem baixar a legenda nem traduzir de novo; se a tradução
tinha ficado pela metade, só o que falta vai para o tradutor.

1. Instale o PostgreSQL (versão 10 ou mais nova) ou use um servidor que você já tenha.
2. No app, clique no botão do banco de dados (o cilindro, no fim do menu) e preencha servidor,
   porta, banco, usuário e senha. **Testar** conecta sem gravar nada; **Salvar** grava e o app
   passa a usar esse banco na hora, sem reabrir. Servidor na nuvem que exige conexão segura:
   em "Conexão segura (SSL)", escolha **Exigir**. A senha salva não volta para a tela: deixe o
   campo em branco para mantê-la.
3. Os dados de acesso ficam no arquivo `.env` da pasta do app, que é oculto e fica fora do git
   (`.gitignore`), porque tem a senha. Dá para editá-lo à mão também (no Windows, `notepad .env`
   dentro da pasta); o modelo, sem senha, é o `.env.example`:
   ```
   DB_HOST=localhost
   DB_PORT=5432
   DB_NAME=legendas_yt
   DB_USER=postgres
   DB_PASSWORD=sua senha
   ```
   Para testar a conexão sem abrir a janela: a primeira linha de `python app.py --diagnostico`
   diz se conectou e quanto já está guardado. Se o banco `legendas_yt` ainda não existir, o app
   tenta criá-lo (em UTF8); as tabelas ele cria sozinho.

Na primeira conexão, o histórico e as preferências das versões antigas (arquivos em
`%APPDATA%\LegendasYT\` no Windows ou `~/.local/share/LegendasYT/` no Linux) são copiados para o
banco; os arquivos ficam onde estão. A lista de Recentes já teve um limite de 30 vídeos: na
primeira vez que esta versão abre, os vídeos do banco que tinham saído dela voltam, no fim da
lista (os mais novos primeiro). Sem banco (não configurado ou fora do ar) o app funciona, mas
não guarda nada: o motivo aparece em vermelho no topo da janela (clique nele para abrir a
configuração) e o botão do banco ganha um ponto vermelho; quando o servidor volta, o app reconecta
sozinho.

| Tabela | O que guarda |
|---|---|
| `videos` | um por vídeo do YouTube: título e canal |
| `recentes` | a lista Recentes, na ordem da tela, com onde cada vídeo parou: todos os vídeos, menos os tirados com × |
| `preferencias` | tamanho da legenda, o que mostrar sobre o vídeo e o que a janela pequena mostra |
| `legendas` | as faixas de legenda baixadas: idioma, se é automática, idioma da tradução |
| `legendas_escolhidas` | que faixa cada opção do seletor de idioma abriu em cada vídeo |
| `frases` | as falas: início, duração, texto original e tradução |
| `palavras` | cada palavra uma vez por idioma, em minúsculas |
| `frases_palavras` | as palavras de cada fala, na ordem; `da_traducao` diz se a palavra veio do texto original ou da tradução |
| `frases_en_pt` (view) | as falas com o inglês e o português lado a lado |

As palavras são só letras, em minúsculas, com apóstrofo ou hífen no meio (`don't`,
`inscreva-se`); números e pontuação ficam de fora. Exemplos de consulta:

```sql
-- as 50 palavras em inglês que mais aparecem
SELECT p.palavra, COUNT(*) AS vezes
  FROM frases_palavras fp JOIN palavras p ON p.id = fp.palavra_id
 WHERE p.idioma = 'en'
 GROUP BY p.palavra ORDER BY vezes DESC LIMIT 50;

-- as falas que têm a palavra "understand", com a tradução
SELECT DISTINCT f.titulo, f.ingles, f.portugues
  FROM frases_en_pt f
  JOIN frases_palavras fp ON fp.frase_id = f.frase_id
  JOIN palavras p ON p.id = fp.palavra_id
 WHERE p.idioma = 'en' AND p.palavra = 'understand';
```

## Como funciona

- `youtube-transcript-api` baixa a legenda do vídeo (manual ou automática), com tempos.
- `tradutor.py` traduz as falas em lotes pelo Google Tradutor (endpoint gratuito, sem chave),
  sempre uma tradução por fala:
  1. lote com uma fala por linha (o Google vê o contexto das frases);
  2. se o Google juntar duas falas numa linha, o mesmo lote vai de novo num pedido só, com cada
     fala num item separado: a resposta traz sempre uma tradução por fala;
  3. se isso também falhar, fala por fala (um pedido por fala, mais lento).
  O trecho onde o vídeo está é traduzido primeiro. Lotes que falharem são tentados de novo
  após 5, 15 e 30 s, e o erro aparece em vermelho no topo da janela.
- Se o Google falhar, entra a reserva: o MyMemory (gratuito, sem cadastro e sem e-mail). Ele aceita
  até 5.000 caracteres por dia (umas 200 falas, alguns minutos de vídeo) e 500 bytes por pedido,
  então as falas vão em lotes menores, a partir do trecho onde o vídeo está; se as linhas não
  baterem, o lote é dividido até casar. Quando a cota do dia acaba, o app avisa e espera o Google.
- Se o Google bloquear por excesso de pedidos (HTTP 429), o app para de mandar pedidos a ele,
  mostra a hora da próxima tentativa (depois de 2, 5, 10 e então a cada 15 min, ou do tempo que o
  Google pedir) e retoma sozinho; daí em diante, manda no máximo 1 pedido a cada 2 s.
- A reserva antiga, da Microsoft, saiu: o endpoint gratuito usado pelo Edge passou a responder
  404 (novembro de 2026), e o Bing Tradutor web junta as falas.
- A interface (`ui/index.html`) usa a API oficial do player do YouTube e consulta o tempo
  do vídeo 10×/s para mostrar a fala certa.
- A interface é servida por um servidor local e aberta em `http://localhost:8765` — por nome,
  não por IP: com a página em `127.0.0.1` o YouTube recusa alguns vídeos (ex.: compilações
  de música) com "Este vídeo não está disponível", mesmo quando o dono permite incorporar.

## Se a tradução não aparecer

1. Leia a mensagem em vermelho no topo da janela.
2. Rode o diagnóstico (não abre janela; testa o banco de dados, os dois modos do Google, a
   reserva MyMemory e as legendas do vídeo):
   ```bash
   python app.py --diagnostico "https://www.youtube.com/watch?v=XXXXXXXXXXX"
   ```
3. Os detalhes de cada erro ficam em `legendas-yt.log`, na pasta do app.
4. "O Google bloqueou temporariamente as traduções por excesso de pedidos (HTTP 429)": o Google
   barrou este IP por um tempo, que pode passar de uma hora (vídeos muito longos ou muitos vídeos
   seguidos). Não precisa fazer nada: enquanto isso o MyMemory traduz o trecho que está passando
   (até acabar a cota do dia), e o app mostra a hora da próxima tentativa no Google e volta a
   usá-lo sozinho.

## Limitações

- Precisa que o vídeo tenha legenda (manual ou automática). Sem legenda nenhuma, não há o que traduzir.
- Vídeos cujo dono bloqueou reprodução fora do YouTube (alguns clipes de gravadoras)
  não tocam no app — aparece "não permite reprodução fora do YouTube".
- As legendas vêm de uma biblioteca não oficial e a tradução usa os endpoints gratuitos do
  Google Tradutor e, na reserva, do MyMemory (5.000 caracteres por dia: não dá para um vídeo
  inteiro). Se algo parar de funcionar, atualize com
  `pip install -U -r requirements.txt` e rode o diagnóstico.

## Gerar um .exe (opcional)

```bash
pip install pyinstaller
pyinstaller --noconsole --onefile --name LegendasYT --add-data "ui;ui" app.py   # Windows
pyinstaller --noconsole --onefile --name LegendasYT --add-data "ui:ui" app.py   # Linux
```
O executável fica em `dist/`. Ponha o arquivo `.env` ao lado dele.
