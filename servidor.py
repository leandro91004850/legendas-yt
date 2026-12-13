"""
Cliente da API do Legendas YT: o servidor que busca as legendas no YouTube, traduz as falas e
guarda tudo no PostgreSQL (vídeos recentes, preferências, legendas com as traduções e as palavras
de cada fala). O app desktop toca o vídeo e mostra as legendas; o resto fica com o servidor.

O endereço da API e a chave de acesso ficam no arquivo .env da pasta do app, que é oculto e não vai
para o git, porque tem a chave (o modelo é o .env.example). Dá para preenchê-los pelo botão do
servidor, no menu do app:
    API_URL=http://servidor:8000
    API_TOKEN=a chave API_TOKEN do .env do servidor (só a chave, sem "Bearer")
Sem a chave, o servidor responde 401 em todas as rotas.

Rotas usadas (a documentação de todas fica em API_URL/docs)
  GET  /status?verificar=             a API está no ar; situação do banco de dados do servidor
  GET  /recentes                      a lista de vídeos, na ordem, com onde cada um parou
  PUT  /recentes                      nova ordem da lista: {"ids": [...]}
  POST /recentes/{video}/posicao      onde o vídeo parou: {"pos", "dur"} (segundos)
  GET  /preferencias                  tamanho da legenda (subSize) e o que mostrar (show)
  PUT  /preferencias                  grava as preferências enviadas
  POST /abrir                         abre um vídeo: {"url", "escolha", "manter_lugar", "restaurando"}
                                      -> {"job", "video"}; a legenda começa a ser preparada
  GET  /legendas/{job}?desde=&falas=  andamento: as falas (meta, só com falas=true), as traduções a
                                      partir da `desde`-ésima, o total delas, mensagem, erro e fim
  POST /legendas/{job}/foco           em que fala o vídeo está: {"indice"} (esse trecho é traduzido antes)
  GET  /diagnostico?url=              testa o banco, os tradutores e as legendas do vídeo
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests

log = logging.getLogger("legendas")

TIMEOUT = (5, 30)             # segundos: (conectar, ler)
DIAGNOSE_TIMEOUT = (5, 120)   # o diagnóstico testa os tradutores e o YouTube: demora mais
CHOICES = ("auto", "en", "pt")   # opções do seletor de idioma da interface
ENV_KEYS = ("API_URL", "API_TOKEN")
URL_EXAMPLE = "http://servidor:8000"
DOC_PATHS = ("/docs", "/redoc", "/openapi.json")   # colaram o endereço da documentação
NOT_CONFIGURED = ("Servidor da API não configurado: preencha o endereço e a chave no botão do servidor "
                  "(ou no arquivo .env da pasta do app).")
ENV_HEADER = """\
# Endereço e chave da API do Legendas YT.
# Arquivo oculto e fora do git (.gitignore), porque tem a chave: não envie para ninguém.
# Dá para mudar aqui ou pelo botão do servidor, no menu do app.
"""


def watch_url(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}"


# --------------------------------------------------------------------------- #
# Endereço, chave e o arquivo .env
# --------------------------------------------------------------------------- #
def normalize_url(text: str) -> str:
    """Endereço da API como o app usa: com http://, sem a barra do fim e sem o caminho da
    documentação (aceita o endereço do /docs, que é o que costuma ser copiado)."""
    url = (text or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    path = parts.path.rstrip("/")
    for suffix in DOC_PATHS:
        if path.lower().endswith(suffix):
            path = path[: -len(suffix)].rstrip("/")
            break
    return f"{parts.scheme.lower()}://{parts.netloc}{path}"


def url_problem(url: str) -> str:
    """Motivo de o endereço não servir, ou "" se ele serve."""
    try:
        parts = urlsplit(url)
        parts.port                      # porta que não é número levanta ValueError
    except ValueError:
        return f"Endereço inválido: use algo como {URL_EXAMPLE}."
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return f"Endereço inválido: use algo como {URL_EXAMPLE}."
    return ""


def normalize_token(text: str) -> str:
    """A chave sem espaços nas pontas e sem o "Bearer " (a documentação pede só a chave)."""
    token = (text or "").strip()
    if token[:7].lower() == "bearer ":
        token = token[7:].strip()
    return token


def read_env(path: Path) -> dict[str, str]:
    """Pares CHAVE=valor do arquivo .env. Linhas começadas por # são comentário; aspas em volta
    do valor são tiradas. Arquivo que não existe: {}."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return {}
    data = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (s.strip() for s in line.split("=", 1))
        if key.startswith("export "):
            key = key[7:].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        data[key] = value
    return data


def config_from_form(form, current: dict) -> tuple[dict, str]:
    """Endereço e chave vindos da tela de configuração -> chaves do .env, ou ({}, motivo do erro).
    Chave em branco mantém a que já estava salva."""
    if not isinstance(form, dict):
        return {}, "Dados inválidos."
    raw_url, raw_token = str(form.get("url") or ""), str(form.get("token") or "")
    if any(c in v for v in (raw_url, raw_token) for c in "\r\n\x00"):
        return {}, "Os campos não podem ter quebra de linha."
    url = normalize_url(raw_url)
    token = normalize_token(raw_token) or normalize_token(current.get("API_TOKEN", ""))
    if not url:
        return {}, f"Informe o endereço da API (ex.: {URL_EXAMPLE})."
    problem = url_problem(url)
    if problem:
        return {}, problem
    if not token:
        return {}, "Informe a chave da API (a API_TOKEN do .env do servidor)."
    return {"API_URL": url, "API_TOKEN": token}, ""


def _env_key(line: str) -> str | None:
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    key = line.split("=", 1)[0].strip()
    return key[7:].strip() if key.startswith("export ") else key


def _env_value(value: str) -> str:
    """Valor como o read_env lê de volta: entre aspas se tem espaço nas pontas ou aspas em volta."""
    if value != value.strip() or (len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"):
        return f'"{value}"'
    return value


def _set_hidden(path: Path, hidden: bool) -> None:
    """Liga ou desliga o atributo "oculto" do Windows (lá, arquivo oculto não pode ser substituído).
    No Linux, o nome começando por ponto já deixa o arquivo oculto."""
    if sys.platform != "win32":
        return
    import ctypes
    kernel32 = ctypes.windll.kernel32
    attrs = kernel32.GetFileAttributesW(str(path))
    if attrs == -1:                        # o arquivo não existe
        return
    new = ((attrs & ~0x80) | 0x2) if hidden else (attrs & ~0x2) or 0x80   # 0x2 oculto, 0x80 normal
    if new != attrs:
        kernel32.SetFileAttributesW(str(path), new)


def write_env(path: Path, config: dict) -> None:
    """Grava o endereço e a chave no .env: troca as linhas API_* e mantém o resto (comentários e
    outras chaves). O arquivo fica oculto e, onde existe essa permissão, só o dono pode lê-lo."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = ENV_HEADER.splitlines()
    out, written = [], set()
    for line in lines:
        key = _env_key(line)
        if key not in ENV_KEYS:
            out.append(line)
        elif key not in written and config.get(key):
            out.append(f"{key}={_env_value(config[key])}")
            written.add(key)
    out += [f"{key}={_env_value(config[key])}" for key in ENV_KEYS if key not in written and config.get(key)]
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    try:
        _set_hidden(path, False)
        os.replace(tmp, path)
    finally:
        _set_hidden(path, True)
        tmp.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# A API
# --------------------------------------------------------------------------- #
class ServerError(Exception):
    """Falha ao usar a API. A mensagem já vem pronta para mostrar ao usuário.
    status: o código HTTP (None: sem resposta). retry: vale tentar de novo depois (servidor fora do
    ar ou com erro; chave ou endereço errados, que o usuário pode corrigir na tela); False: o pedido
    é que não serve (ex.: link inválido)."""

    def __init__(self, message: str, status: int | None = None, retry: bool = False):
        super().__init__(message)
        self.status = status
        self.retry = retry


class Servidor:
    """A API do Legendas YT. Cada método faz um pedido e devolve a resposta já lida, ou levanta
    ServerError. Um problema de conexão, de chave ou de endereço fica em `error` até um pedido dar
    certo; o do banco de dados do servidor, que ele mesmo avisa, fica em `db_error`. Quando o aviso
    muda, on_status é chamado com o novo (o de status(); "" = tudo certo)."""

    def __init__(self, config: dict | None = None):
        self.config = dict(config or {})
        self.error = "" if self.configured else NOT_CONFIGURED
        self.db_error = ""
        self.on_status = None
        self._session = self._new_session()

    @classmethod
    def from_env(cls, path: Path) -> Servidor:
        return cls(read_env(path))

    @property
    def url(self) -> str:
        return normalize_url(self.config.get("API_URL", ""))

    @property
    def token(self) -> str:
        return normalize_token(self.config.get("API_TOKEN", ""))

    @property
    def configured(self) -> bool:
        return bool(self.url and self.token) and not url_problem(self.url)

    def status(self) -> str:
        """O aviso para a interface: "" se está tudo certo."""
        return self.error or self.db_error

    def _new_session(self) -> requests.Session:
        s = requests.Session()
        s.headers["User-Agent"] = "LegendasYT-desktop"
        if self.token:
            s.headers["Authorization"] = f"Bearer {self.token}"
        return s

    def reconfigure(self, config: dict) -> None:
        """Passa a usar outro endereço ou outra chave (tela de configuração). Pedidos em andamento
        terminam com os dados antigos."""
        self.config = dict(config)
        self._session = self._new_session()
        self.error = "" if self.configured else NOT_CONFIGURED
        self.db_error = ""
        self._notify()

    # ---- avisos ----
    def _notify(self) -> None:
        if self.on_status:
            # numa thread à parte: quem avisa a interface não segura quem fez o pedido
            threading.Thread(target=lambda: self.on_status(self.status()), daemon=True).start()

    def _set_error(self, msg: str, detail: str = "") -> None:
        if msg == self.error:
            return
        was, self.error = self.error, msg
        if msg:
            log.warning("Servidor da API (%s): %s%s", self.url or "sem endereço", msg, f" [{detail}]" if detail else "")
        elif was:
            log.info("Servidor da API respondendo: %s", self.url)
        self._notify()

    def _set_db_error(self, msg: str) -> None:
        msg = f"Banco de dados do servidor: {msg}" if msg else ""
        if msg != self.db_error:
            self.db_error = msg
            if msg:
                log.warning("Servidor da API (%s): %s", self.url, msg)
            self._notify()

    def _fail(self, msg: str, status: int | None = None, detail: str = "") -> ServerError:
        """Problema de conexão, de chave ou de endereço: fica no aviso até um pedido dar certo."""
        self._set_error(msg, detail)
        return ServerError(msg, status, retry=True)

    # ---- pedidos ----
    def request(self, method: str, path: str, *, params=None, json=None, timeout=TIMEOUT):
        """Faz o pedido e devolve o JSON da resposta (ServerError se não der)."""
        if not self.configured:
            self._set_error(NOT_CONFIGURED)
            raise ServerError(NOT_CONFIGURED, retry=True)
        try:
            r = self._session.request(method, self.url + path, params=params, json=json, timeout=timeout)
        except requests.Timeout as e:
            raise self._fail(f"O servidor da API em {self.url} não respondeu a tempo: ele está no ar?",
                             detail=type(e).__name__) from None
        except requests.RequestException as e:
            raise self._fail(f"Sem conexão com o servidor da API em {self.url}: ele está no ar? "
                             "Confira o endereço.", detail=type(e).__name__) from None
        try:
            data = r.json()
        except ValueError:
            data = None
        detail = data.get("detail") if isinstance(data, dict) else None
        if r.status_code in (401, 403):
            raise self._fail('O servidor da API recusou a chave: confira a API_TOKEN (só a chave, sem "Bearer").',
                             r.status_code)
        if (r.status_code == 404 and detail == "Not Found") or (r.ok and data is None):
            raise self._fail(f"Em {self.url} não está a API do Legendas YT: confira o endereço "
                             f"(ex.: {URL_EXAMPLE}).", r.status_code, f"{method} {path} -> HTTP {r.status_code}")
        self._set_error("")                 # o servidor respondeu
        if r.status_code >= 500:
            raise ServerError(f"Erro no servidor da API (HTTP {r.status_code}).", r.status_code, retry=True)
        if r.status_code >= 400:
            msg = detail if isinstance(detail, str) and detail else f"O servidor da API recusou o pedido (HTTP {r.status_code})."
            raise ServerError(msg, r.status_code)
        return data

    def check(self, verify: bool = True) -> tuple[bool, str]:
        """Confere a API: (deu certo?, mensagem para a tela). verify=True também conta o que o banco
        do servidor tem guardado."""
        try:
            d = self.request("GET", "/status", params={"verificar": "true" if verify else "false"})
        except ServerError as e:
            return False, str(e)
        db = d.get("banco") if isinstance(d, dict) else None
        db = db if isinstance(db, dict) else {}
        version = f"API {d.get('versao')}" if isinstance(d, dict) and d.get("versao") else "API"
        if db.get("ok") is False:
            msg = db.get("mensagem") or "sem conexão."
            self._set_db_error(msg)
            return False, f"A {version} respondeu, mas o banco de dados do servidor não: {msg}"
        self._set_db_error("")
        info = db.get("mensagem")
        return True, f"{version} em {self.url}" + (f"; banco do servidor: {info}" if info else "")

    def _videos(self, d) -> list[dict]:
        if not isinstance(d, dict) or not isinstance(d.get("videos"), list):
            raise ServerError("Resposta inesperada do servidor da API (lista de vídeos).", retry=True)
        self._set_db_error(str(d.get("banco") or ""))
        return [x for x in d["videos"] if isinstance(x, dict) and isinstance(x.get("id"), str)]

    def recent(self) -> list[dict]:
        """A lista de vídeos (Recentes), na ordem: {id, url, source, at, title, author, pos, dur}."""
        return self._videos(self.request("GET", "/recentes"))

    def reorder(self, ids: list[str]) -> list[dict]:
        """Manda a nova ordem da lista; devolve a lista como ficou no servidor."""
        return self._videos(self.request("PUT", "/recentes", json={"ids": list(ids)}))

    def save_position(self, vid: str, pos: float, dur: float) -> bool:
        """Onde o vídeo parou. False se o servidor não gravou (o vídeo não está na lista)."""
        d = self.request("POST", f"/recentes/{quote(vid, safe='')}/posicao", json={"pos": pos, "dur": dur})
        return bool(isinstance(d, dict) and d.get("ok"))

    def prefs(self) -> dict:
        d = self.request("GET", "/preferencias")
        return d if isinstance(d, dict) else {}

    def save_prefs(self, values: dict) -> dict:
        """Grava as preferências enviadas; devolve todas as que o servidor guarda."""
        d = self.request("PUT", "/preferencias", json=values)
        return d if isinstance(d, dict) else {}

    def open(self, url: str, choice: str, keep_place: bool = False, restoring: bool = False) -> str:
        """Abre o vídeo: o servidor começa a preparar a legenda. Devolve o código do pedido (job).
        keep_place: o vídeo fica onde está na lista (link novo vai para o topo). restoring: o app
        acabou de abrir e volta no último vídeo assistido (a lista não muda)."""
        d = self.request("POST", "/abrir", json={"url": url, "escolha": choice if choice in CHOICES else "auto",
                                                 "manter_lugar": bool(keep_place), "restaurando": bool(restoring)})
        job = d.get("job") if isinstance(d, dict) else None
        if not isinstance(job, str) or not job:
            raise ServerError("Resposta inesperada do servidor da API ao abrir o vídeo.", retry=True)
        return job

    def subtitles(self, job: str, since: int = 0, with_cues: bool = False) -> dict:
        """Andamento da legenda: {mensagem, erro, pronto, fim, meta (com with_cues), traducoes
        ([[fala, tradução], ...] a partir da `since`-ésima), total}."""
        d = self.request("GET", f"/legendas/{quote(job, safe='')}",
                         params={"desde": int(since), "falas": "true" if with_cues else "false"})
        if not isinstance(d, dict):
            raise ServerError("Resposta inesperada do servidor da API (legenda).", retry=True)
        return d

    def focus(self, job: str, index: int) -> bool:
        """Em que fala o vídeo está: o servidor traduz esse trecho primeiro."""
        d = self.request("POST", f"/legendas/{quote(job, safe='')}/foco", json={"indice": int(index)})
        return bool(isinstance(d, dict) and d.get("ok"))

    def diagnose(self, url: str | None = None) -> dict:
        """O diagnóstico do servidor: {ok, linhas: [...]} (banco, tradutores e, com url, as legendas)."""
        d = self.request("GET", "/diagnostico", params={"url": url} if url else None, timeout=DIAGNOSE_TIMEOUT)
        return d if isinstance(d, dict) else {}
