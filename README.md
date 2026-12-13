# Legendas YT — PT ⇄ EN

App desktop em Python que toca um vídeo do YouTube e mostra, sincronizadas, a
legenda original e a tradução (inglês → português ou português → inglês).
O app é cliente da API do Legendas YT: o servidor busca a legenda no YouTube, traduz as falas e
guarda tudo num banco PostgreSQL (vídeos recentes, preferências, legendas com as traduções e as
palavras de cada fala). Veja [Servidor da API](#servidor-da-api).

## Instalar e rodar

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python app.py
# ou já abrindo um vídeo:
python app.py "https://www.youtube.com/watch?v=XXXXXXXXXXX"
```

Depois, preencha o endereço e a chave da API pelo botão do servidor, no menu do app
(veja [Servidor da API](#servidor-da-api)).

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
5. **Recentes** lista todos os vídeos guardados no servidor, sem limite, com o ponto onde
   você parou (o total aparece no topo da lista); clique para continuar dali. Para mudar a ordem
   (é a ordem da sequência do item 6), clique num vídeo, segure e arraste para cima ou para baixo:
   os outros abrem espaço e, perto da borda, a lista rola sozinha; Esc desiste. As setas ao lado de
   cada vídeo também o sobem ou descem uma posição. O **×** tira o vídeo da lista; a legenda e as
   palavras dele continuam no banco do servidor.
6. Quando um vídeo termina, o app toca o de baixo na lista de Recentes (marcado **a seguir**),
   de onde ele tinha parado, e assim por diante até o fim da lista. Um link novo entra no topo;
   um vídeo aberto pela lista fica no lugar dele, para a sequência seguir dali. Se um vídeo da
   sequência não puder tocar (ex.: o dono não permite reprodução fora do YouTube), o app pula
   para o seguinte.
7. Ao abrir o app de novo, ele volta no último vídeo assistido, parado onde estava,
   com o mesmo tamanho de legenda, o mesmo modo (original, tradução ou os dois) e o mesmo
   modo da janela pequena (só vídeo ou só legenda).
   O histórico, o tamanho da legenda e o modo ficam no servidor; o modo da janela pequena fica
   neste computador (o servidor não guarda essa preferência), em
   `%APPDATA%\LegendasYT\preferencias-locais.json` no Windows ou
   `~/.local/share/LegendasYT/preferencias-locais.json` no Linux.

## Servidor da API

Quem busca as legendas, traduz e guarda tudo é o servidor da API do Legendas YT (FastAPI). A
documentação das rotas fica no próprio servidor, em `http://servidor:8000/docs`. Um vídeo que já
foi aberto volta do banco na hora, sem baixar a legenda nem traduzir de novo.

1. No app, clique no botão do servidor (no fim do menu) e preencha:
   - **Endereço**: o do servidor, por exemplo `http://servidor:8000`. Dá para colar o endereço da
     documentação (`…:8000/docs`): o app tira o `/docs`.
   - **Chave (API_TOKEN)**: a chave `API_TOKEN` do `.env` do servidor, só a chave, sem `Bearer`.

   **Testar** confere o endereço e a chave sem gravar nada; **Salvar** grava e o app passa a usar
   esse servidor na hora, sem reabrir. A chave salva não volta para a tela: deixe o campo em branco
   para mantê-la.
2. O endereço e a chave ficam no arquivo `.env` da pasta do app, que é oculto e fica fora do git
   (`.gitignore`), porque tem a chave. Dá para editá-lo à mão também (no Windows, `notepad .env`
   dentro da pasta); o modelo, sem chave, é o `.env.example`:
   ```
   API_URL=http://servidor:8000
   API_TOKEN=sua chave
   ```
   Para testar sem abrir a janela: `python app.py --diagnostico` diz se conectou e quanto o banco do
   servidor já tem guardado, e mostra o diagnóstico do próprio servidor (tradutores e, com um link,
   as legendas do vídeo). As linhas `DB_*` de versões antigas do `.env` não são mais usadas.

Sem servidor (não configurado, fora do ar ou com a chave recusada) o vídeo toca, mas sem legenda e
sem guardar nada: o motivo aparece em vermelho no topo da janela (clique nele para abrir a
configuração) e o botão do servidor ganha um ponto vermelho. O app tenta de novo sozinho (logo
depois de salvar um endereço ou uma chave nova, na hora); onde cada vídeo parou e as preferências
mudadas nesse meio-tempo vão para o servidor quando ele volta. Se o servidor reiniciar no meio de
uma legenda, o app abre o vídeo de novo e a legenda continua.

O app usa estas rotas (todas pedem a chave no cabeçalho `Authorization: Bearer …`):

| Rota | Para quê |
|---|---|
| `GET /status` | o botão do servidor e o diagnóstico: a API e o banco do servidor estão no ar? |
| `POST /abrir` | abrir um vídeo: o servidor começa a preparar a legenda e devolve um `job` |
| `GET /legendas/{job}` | as falas, as traduções que chegaram desde a última consulta e a mensagem |
| `POST /legendas/{job}/foco` | em que fala o vídeo está: esse trecho é traduzido primeiro |
| `GET /recentes`, `PUT /recentes` | a lista de Recentes; a nova ordem (setas, arrastar e o ×) |
| `POST /recentes/{video}/posicao` | onde o vídeo parou |
| `GET /preferencias`, `PUT /preferencias` | tamanho da legenda e o que mostrar sobre o vídeo |
| `GET /diagnostico` | `python app.py --diagnostico` |

O × manda ao servidor a lista sem o vídeo (`PUT /recentes`). Se o servidor não tirar o vídeo da
lista, ele volta para a tela, com o aviso no topo da lista e o detalhe no `legendas-yt.log`.

### O banco de dados do servidor

O servidor guarda tudo no PostgreSQL, nestas tabelas:

| Tabela | O que guarda |
|---|---|
| `videos` | um por vídeo do YouTube: título e canal |
| `recentes` | a lista Recentes, na ordem da tela, com onde cada vídeo parou: todos os vídeos, menos os tirados com × |
| `preferencias` | tamanho da legenda e o que mostrar sobre o vídeo |
| `legendas` | as faixas de legenda baixadas: idioma, se é automática, idioma da tradução |
| `legendas_escolhidas` | que faixa cada opção do seletor de idioma abriu em cada vídeo |
| `frases` | as falas: início, duração, texto original e tradução |
| `palavras` | cada palavra uma vez por idioma, em minúsculas |
| `frases_palavras` | as palavras de cada fala, na ordem; `da_traducao` diz se a palavra veio do texto original ou da tradução |
| `frases_en_pt` (view) | as falas com o inglês e o português lado a lado |

As palavras são só letras, em minúsculas, com apóstrofo ou hífen no meio (`don't`,
`inscreva-se`); números e pontuação ficam de fora. Exemplos de consulta, direto no banco do servidor:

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

- No servidor: a legenda do vídeo (manual ou automática, com tempos) vem do YouTube, e as falas
  são traduzidas em lotes pelo Google Tradutor, sempre uma tradução por fala, com o MyMemory de
  reserva quando o Google falha ou bloqueia por excesso de pedidos (HTTP 429).
- No app (`servidor.py` fala com a API): abrir um vídeo é um `POST /abrir`; depois o app consulta
  `GET /legendas/{job}` a cada 0,5–1 s, pedindo só as traduções novas, até o servidor dizer que
  terminou. As falas e as traduções vão para a interface conforme chegam. Quando o vídeo está num
  trecho ainda sem tradução, o app avisa o servidor (`/foco`), que traduz esse trecho primeiro.
- Onde o vídeo parou (a cada 5 s tocando, e ao pausar, terminar ou trocar de vídeo) e as
  preferências vão para o servidor numa thread à parte: a interface não espera a rede.
- A chave fica só no Python: a página da interface nunca a vê.
- A interface (`ui/index.html`) usa a API oficial do player do YouTube e consulta o tempo
  do vídeo 10×/s para mostrar a fala certa.
- A interface é servida por um servidor local e aberta em `http://localhost:8765` — por nome,
  não por IP: com a página em `127.0.0.1` o YouTube recusa alguns vídeos (ex.: compilações
  de música) com "Este vídeo não está disponível", mesmo quando o dono permite incorporar.

## Se a tradução não aparecer

1. Leia a mensagem em vermelho no topo da janela.
2. Rode o diagnóstico (não abre janela; testa o servidor, o banco dele, os tradutores e as
   legendas do vídeo):
   ```bash
   python app.py --diagnostico "https://www.youtube.com/watch?v=XXXXXXXXXXX"
   ```
3. Os detalhes de cada erro do app ficam em `legendas-yt.log`, na pasta do app; os da tradução,
   no log do servidor.
4. "O Google bloqueou temporariamente as traduções por excesso de pedidos (HTTP 429)": o Google
   barrou o IP do servidor por um tempo, que pode passar de uma hora (vídeos muito longos ou
   muitos vídeos seguidos). Não precisa fazer nada: enquanto isso o MyMemory traduz o trecho que
   está passando (até acabar a cota do dia, de 5.000 caracteres), e o servidor volta ao Google
   sozinho.

## Limitações

- Precisa do servidor da API no ar. Sem ele, o vídeo toca, mas sem legenda.
- Precisa que o vídeo tenha legenda (manual ou automática). Sem legenda nenhuma, não há o que traduzir.
- Vídeos cujo dono bloqueou reprodução fora do YouTube (alguns clipes de gravadoras)
  não tocam no app — aparece "não permite reprodução fora do YouTube".
- Com o endereço em `http://`, a chave vai sem criptografia pela rede. Para um servidor na
  internet, prefira `https://` (um proxy reverso com certificado na frente da API) ou uma VPN.

## Gerar um .exe (opcional)

```bash
pip install pyinstaller
pyinstaller --noconsole --onefile --name LegendasYT --add-data "ui;ui" app.py   # Windows
pyinstaller --noconsole --onefile --name LegendasYT --add-data "ui:ui" app.py   # Linux
```
O executável fica em `dist/`. Ponha o arquivo `.env` ao lado dele.
