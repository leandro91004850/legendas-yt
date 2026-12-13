"""
Legendas YT — tradução em tempo real de legendas do YouTube (Português <> Inglês).

Abre o vídeo dentro do app e mostra, sincronizada com o vídeo, a linha original + a tradução.

Quem busca a legenda no YouTube, traduz as falas e guarda tudo (vídeos recentes, preferências,
legendas com as traduções e as palavras de cada fala) é o servidor da API do Legendas YT;
servidor.py fala com ele. O endereço e a chave ficam no arquivo .env (oculto, fora do git).

Uso:
    python app.py                       # reabre o último vídeo assistido (ou o app vazio)
    python app.py "https://youtu.be/…"  # já abre com o vídeo
    python app.py --diagnostico [link]  # testa o servidor, os tradutores e as legendas, sem abrir janela
"""
from __future__ import annotations

import functools
import json
import logging
import os
import re
import socket
import sys
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from servidor import CHOICES, ServerError, Servidor, config_from_form, watch_url, write_env

BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
UI_DIR = BASE_DIR / "ui"
PREFERRED_PORT = 8765      # porta preferida da interface (se estiver ocupada, usa outra)
# Tamanho mínimo da janela. Abaixo de uns 720×460 a interface esconde o menu e a lista de falas
# e mostra só o vídeo ou só a legenda (3 falas), como o usuário escolher (ui/index.html, @media
# no fim do <style>).
MIN_WINDOW = (320, 200)
POLL_FAST = 0.5            # segundos entre consultas ao servidor até a legenda chegar
POLL = 1.0                 # e depois, enquanto as traduções vão chegando
RETRY_WAITS = (2, 5, 10, 20, 30)   # sem conexão com o servidor: espera (s) antes de tentar de novo
REOPEN_LIMIT = 3           # o servidor esqueceu o pedido (ex.: reiniciou): abre o vídeo de novo até 3 vezes
SERVER_PREFS = ("subSize", "show")   # preferências que o servidor guarda: tamanho da legenda, o que mostrar
LOCAL_PREFS = ("compact",)           # e a que fica neste computador (o servidor não a guarda): a janela pequena
LOCAL_PREFS_FILE = "preferencias-locais.json"

log = logging.getLogger("legendas")


def app_dir() -> Path:
    """Pasta do app (a do .exe, quando empacotado): tem o log e o arquivo .env do servidor."""
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def setup_logging() -> Path:
    path = app_dir() / "legendas-yt.log"
    try:
        handler = logging.FileHandler(path, encoding="utf-8")
    except OSError:
        path = Path(tempfile.gettempdir()) / "legendas-yt.log"
        handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    if sys.stderr:
        log.addHandler(logging.StreamHandler())
    log.setLevel(logging.INFO)
    return path


def extract_video_id(text: str) -> str | None:
    text = (text or "").strip()
    if re.fullmatch(r"[\w-]{11}", text):
        return text
    m = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/|/live/)([\w-]{11})", text)
    return m.group(1) if m else None


# --------------------------------------------------------------------------- #
# O que fica neste computador: a preferência que o servidor não guarda (o que a
# janela pequena mostra), num arquivo JSON no perfil do usuário.
# --------------------------------------------------------------------------- #
def data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    else:
        base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "LegendasYT"


def read_json(path: Path, default):
    """Conteúdo do arquivo, ou `default` se ele não existir, estiver estragado ou for de outro tipo."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        log.warning("Arquivo ilegível (%s): %r", path, e)
        return default
    return data if isinstance(data, type(default)) else default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# Gravações no servidor
# --------------------------------------------------------------------------- #
class Saver:
    """Grava no servidor, numa thread à parte, onde cada vídeo parou e as preferências: quem chama
    volta na hora, sem esperar a rede. De cada vídeo vai só a última posição (as do meio não
    importam). Sem conexão, o que não foi gravado fica guardado e vai na próxima tentativa: daqui a
    RETRY segundos, ou antes, se chegar algo novo."""
    RETRY = 15

    def __init__(self, server: Servidor):
        self._server = server
        self._cond = threading.Condition()
        self._positions: dict[str, tuple[float, float]] = {}
        self._prefs: dict = {}
        self._busy = False
        self._thread = None

    def position(self, vid: str, pos: float, dur: float) -> None:
        with self._cond:
            self._positions[vid] = (pos, dur)
            self._wake()

    def pref(self, key: str, value) -> None:
        with self._cond:
            self._prefs[key] = value
            self._wake()

    def _wake(self) -> None:          # com self._cond
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="gravacoes", daemon=True)
            self._thread.start()
        self._cond.notify_all()

    def flush(self, timeout: float = 10) -> bool:
        """Espera as gravações pendentes (ao fechar o app). False se o tempo acabou antes."""
        with self._cond:
            self._cond.notify_all()       # o que esperava nova tentativa vai agora
            return self._cond.wait_for(lambda: not (self._busy or self._positions or self._prefs), timeout)

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not (self._positions or self._prefs):
                    self._cond.wait()
                positions, self._positions = self._positions, {}
                prefs, self._prefs = self._prefs, {}
                self._busy = True
            failed = True
            try:
                failed = self._send(positions, prefs)
            except Exception:
                log.exception("Servidor: falha ao gravar")
            with self._cond:
                # o que não foi (sem conexão) volta, sem passar por cima do que chegou nesse meio-tempo
                for vid, value in positions.items():
                    self._positions.setdefault(vid, value)
                for key, value in prefs.items():
                    self._prefs.setdefault(key, value)
                self._busy = False
                self._cond.notify_all()
                if failed:
                    self._cond.wait(self.RETRY)

    def _send(self, positions: dict, prefs: dict) -> bool:
        """Manda as preferências e as posições, tirando de `prefs` e `positions` o que foi. Devolve
        True se parou por falta de conexão (o resto fica para a próxima tentativa)."""
        tasks = [None] if prefs else []
        for vid in [*tasks, *positions]:
            try:
                if vid is None:
                    self._server.save_prefs(dict(prefs))
                elif not self._server.save_position(vid, *positions[vid]):
                    log.info("Servidor: a posição de %s não foi gravada (o vídeo não está na lista)", vid)
            except ServerError as e:
                if e.retry:
                    return True
                log.warning("Servidor: gravação recusada (%s)", e)   # repetir não adianta
            if vid is None:
                prefs.clear()
            else:
                del positions[vid]
        return False


# --------------------------------------------------------------------------- #
# Ponte Python <-> interface
# --------------------------------------------------------------------------- #
class Api:
    """O que a interface (JavaScript) chama. O pywebview expõe ao JavaScript todo atributo público:
    o resto fica privado."""

    def __init__(self, server: Servidor | None = None):
        self._window = None
        self._job = 0            # pedido (vídeo aberto) de agora: a interface ignora o que vem dos antigos
        self._focus = (0, 0)     # (pedido, fala onde o vídeo está): o servidor traduz esse trecho primeiro
        self._vid = None         # vídeo aberto por último
        self._lock = threading.Lock()
        self._list_lock = threading.Lock()   # mudanças na lista de recentes, uma de cada vez
        self._retry_now = threading.Event()  # o servidor foi trocado na tela: quem espera tenta na hora
        self._env_path = app_dir() / ".env"
        self._server = server or Servidor.from_env(self._env_path)
        self._server.on_status = lambda msg: self._js("setServerStatus", msg)
        self._saver = Saver(self._server)
        self._local_path = data_dir() / LOCAL_PREFS_FILE
        self._local = {k: v for k, v in read_json(self._local_path, {}).items() if k in LOCAL_PREFS}

    def _shutdown(self):
        """Ao fechar o app: espera as gravações pendentes (até 10 s)."""
        if not self._saver.flush(10):
            log.warning("Servidor: o app fechou com gravações pendentes (onde o vídeo parou, preferências)")

    # ---- chamados pelo JavaScript ----
    def load(self, url, source="auto", keep_place=False, restoring=False):
        """Abre o vídeo. keep_place: aberto pela lista de recentes, fica no lugar dele. restoring: o
        app acabou de abrir e volta no último vídeo assistido. A legenda chega depois (_follow)."""
        vid = extract_video_id(url)
        if not vid:
            return {"ok": False, "error": "Link do YouTube inválido."}
        if source not in CHOICES:
            source = "auto"
        with self._lock:
            self._job += 1
            job = self._job
            # o mesmo vídeo de novo (trocou o idioma, nova tentativa) também não muda de lugar
            keep_place = bool(keep_place) or vid == self._vid
            self._vid = vid
        threading.Thread(target=self._follow, args=(job, vid, source, keep_place, bool(restoring)),
                         daemon=True).start()
        return {"ok": True, "videoId": vid, "job": job}

    def history(self):
        """Lista de vídeos recentes, na ordem do servidor; None sem conexão (a interface fica com a
        que já tem)."""
        try:
            return self._server.recent()
        except ServerError:
            return None

    def server_status(self):
        """Problema com o servidor, para o aviso na interface ("" se está tudo certo)."""
        self._server.check(verify=False)
        return self._server.status()

    # ---- servidor da API: botão do menu ----
    def server_config(self):
        """Endereço para a tela de configuração. A chave não vai para a tela: só se existe."""
        return {"url": self._server.url, "hasToken": bool(self._server.token)}

    def server_test(self, form):
        """Testa o endereço e a chave da tela sem gravá-los."""
        config, error = config_from_form(form, self._server.config)
        if error:
            return {"ok": False, "message": error}
        ok, msg = Servidor(config).check()
        return {"ok": ok, "message": f"Conectou: {msg}." if ok else msg}

    def server_save(self, form):
        """Grava o endereço e a chave da tela no .env e passa a usar esse servidor na hora, sem
        reabrir o app."""
        config, error = config_from_form(form, self._server.config)
        if error:
            return {"saved": False, "ok": False, "message": error}
        try:
            write_env(self._env_path, config)
        except (OSError, ValueError) as e:
            log.warning("Não consegui gravar %s: %r", self._env_path, e)
            return {"saved": False, "ok": False, "message": f"Não consegui gravar o arquivo {self._env_path}: {e}"}
        log.info("Servidor da API trocado pela tela: %s", config["API_URL"])
        self._server.reconfigure(config)
        ok, msg = self._server.check()
        self._retry_now.set()             # a legenda que esperava o servidor tenta de novo agora
        return {"saved": True, "ok": ok, "status": self._server.status(), "url": config["API_URL"],
                "message": (f"Gravado. Conectou: {msg}." if ok
                            else f"Gravado, mas o app não conseguiu usar o servidor. {msg}")}

    def remove_from_history(self, video_id):
        """Tira um vídeo da lista: manda ao servidor a lista sem ele. Devolve a lista como ficou no
        servidor (se ele não tirou o vídeo, a interface mostra o vídeo de volta), ou None se não deu
        para falar com o servidor."""
        if extract_video_id(str(video_id)) != video_id:
            return None
        with self._list_lock:
            try:
                items = self._server.recent()
                left = [h["id"] for h in items if h["id"] != video_id]
                if len(left) < len(items):
                    items = self._server.reorder(left)
            except ServerError as e:
                log.warning("Recentes: não consegui tirar %s da lista (%s)", video_id, e)
                return None
        if any(h["id"] == video_id for h in items):
            log.warning("Recentes: o servidor manteve %s na lista (o PUT /recentes não tira vídeos)", video_id)
        return items

    def move_in_history(self, video_id, delta):
        """Sobe (delta < 0) ou desce (delta > 0) um vídeo na lista de recentes: uma posição pelas
        setas, várias quando ele é arrastado. Aplica a mudança à lista atual do servidor."""
        try:
            steps = int(delta)
        except (TypeError, ValueError, OverflowError):
            return
        if extract_video_id(str(video_id)) != video_id or isinstance(delta, bool) or steps != delta or not steps:
            return
        with self._list_lock:
            try:
                ids = [h["id"] for h in self._server.recent()]
                if video_id not in ids:
                    return
                i = ids.index(video_id)
                j = max(0, min(len(ids) - 1, i + steps))
                if j != i:
                    ids.insert(j, ids.pop(i))
                    self._server.reorder(ids)
            except ServerError as e:
                log.warning("Recentes: não consegui mudar %s de lugar (%s)", video_id, e)

    def progress(self, video_id, seconds, duration):
        """A interface avisa onde o vídeo está, para retomar dali depois."""
        try:
            pos, dur = float(seconds), float(duration)
        except (TypeError, ValueError):
            return
        if extract_video_id(str(video_id)) == video_id and 0 <= pos < 1e7 and 0 <= dur < 1e7:
            self._saver.position(video_id, round(pos, 1), round(dur, 1))

    def prefs(self):
        """Preferências salvas da interface: tamanho da legenda e o que mostrar (do servidor) e o que
        a janela pequena mostra (deste computador)."""
        out = dict(self._local)
        try:
            saved = self._server.prefs()
        except ServerError:
            saved = {}
        out.update({k: v for k, v in saved.items() if k in SERVER_PREFS})
        return out

    def set_pref(self, key, value):
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            return
        if key in SERVER_PREFS:
            self._saver.pref(key, value)
        elif key in LOCAL_PREFS:
            with self._lock:
                if self._local.get(key) == value:
                    return
                self._local[key] = value
                try:
                    write_json(self._local_path, self._local)
                except OSError as e:
                    log.warning("Não consegui gravar %s: %r", self._local_path, e)

    def focus(self, job, index):
        """A interface avisa onde o vídeo está, para o servidor traduzir esse trecho primeiro."""
        try:
            index = int(index)
        except (TypeError, ValueError, OverflowError):
            return
        if job == self._job and index >= 0:
            self._focus = (job, index)

    def toggle_fullscreen(self):
        self._window.toggle_fullscreen()

    # ---- internos ----
    def _alive(self, job):
        return job == self._job

    def _js(self, fn, *args):
        if self._window:
            payload = ", ".join(json.dumps(a, ensure_ascii=True) for a in args)
            try:
                self._window.evaluate_js(f"window.app && window.app.{fn}({payload})")
            except Exception as e:      # janela fechando
                log.debug("evaluate_js(%s): %r", fn, e)

    def _sleep(self, job, seconds):
        """Espera, mas volta antes se outro vídeo foi aberto (False) ou se o servidor foi trocado."""
        end = time.time() + seconds
        while time.time() < end:
            if not self._alive(job):
                return False
            if self._retry_now.wait(0.25):
                self._retry_now.clear()
                break
        return self._alive(job)

    def _follow(self, job, vid, source, keep_place, restoring):
        """Abre o vídeo no servidor e acompanha a legenda até o fim: as falas, as traduções que vão
        chegando e as mensagens vão para a interface. Para quando outro vídeo é aberto.
        Sem conexão, tenta de novo daqui a pouco; se o servidor esqueceu o pedido (ex.: reiniciou),
        abre o vídeo de novo, sem mexer na lista."""
        remote = None                 # o pedido no servidor (job)
        since, have_meta, shown, focused = 0, False, None, None
        reopened = fails = 0
        while self._alive(job):
            try:
                if remote is None:
                    remote = self._server.open(watch_url(vid), source, keep_place, restoring)
                    keep_place = restoring = True    # reabrindo, a lista fica como está
                    since, focused = 0, None
                fjob, index = self._focus
                if fjob == job and index != focused:
                    self._server.focus(remote, index)
                    focused = index
                d = self._server.subtitles(remote, since, with_cues=not have_meta)
            except ServerError as e:
                if not self._alive(job):
                    return
                if e.status == 404 and remote is not None and reopened < REOPEN_LIMIT:
                    log.info("Vídeo %s: o servidor não tem mais o pedido (%s); abrindo de novo", vid, e)
                    remote, reopened = None, reopened + 1
                    continue
                if not e.retry:
                    log.warning("Vídeo %s: %s", vid, e)
                    self._js("setStatus", job, str(e), True)
                    return
                wait = RETRY_WAITS[min(fails, len(RETRY_WAITS) - 1)]
                fails += 1
                self._js("setStatus", job, f"{e} Tentando de novo em {wait} s…", True)
                shown = None             # quando o servidor voltar, a mensagem dele aparece de novo
                if not self._sleep(job, wait):
                    return
                continue
            fails = 0
            if not self._alive(job):
                return
            meta = d.get("meta")
            if not have_meta and isinstance(meta, dict) and isinstance(meta.get("cues"), list):
                have_meta = True
                log.info("Vídeo %s: %d falas em %s (%s) -> %s", vid, len(meta["cues"]), meta.get("sourceCode"),
                         "auto" if meta.get("generated") else "manual", meta.get("target"))
                self._js("onTranscript", job, meta)
            pairs = d.get("traducoes") if isinstance(d.get("traducoes"), list) else []
            if have_meta:            # tradução que chega antes das falas não teria onde ficar: vem de novo
                if pairs:
                    self._js("onTranslations", job, pairs)
                total = d.get("total")
                since = total if isinstance(total, int) and total >= since else since + len(pairs)
            # a mensagem vai quando muda; a de erro também volta depois das traduções, senão o
            # "Traduzindo… N%" da interface a esconderia
            msg = (str(d.get("mensagem") or ""), bool(d.get("erro")))
            if msg != shown or (pairs and have_meta and msg[1]):
                self._js("setStatus", job, *msg)
                shown = msg
            if d.get("fim"):
                return
            if not self._sleep(job, POLL if have_meta else POLL_FAST):
                return


# --------------------------------------------------------------------------- #
# Diagnóstico (python app.py --diagnostico [link])
# --------------------------------------------------------------------------- #
def diagnose(url: str | None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")   # console que não tem algum caractere: põe "?"
    print("Legendas YT — diagnóstico\n")
    env = app_dir() / ".env"
    server = Servidor.from_env(env)
    if not server.configured:
        print(f"[FALHA] {server.error}")
        print(f"        Arquivo: {env}" + ("" if env.exists() else " (não encontrado)"))
        return 1
    ok, msg = server.check()
    print(f"[OK]    Servidor da API: {msg}" if ok else f"[FALHA] Servidor da API: {msg}")
    if server.error:                  # sem conexão, chave recusada ou endereço errado
        print(f"        Endereço e chave em {env}")
        return 1
    try:
        d = server.diagnose(url)
    except ServerError as e:
        print(f"[FALHA] Diagnóstico do servidor: {e}")
        return 1
    print("\nNo servidor:")
    for line in d.get("linhas") or []:
        print(line)
    return 0 if ok and d.get("ok") else 1


# --------------------------------------------------------------------------- #
# Servidor local
# O player do YouTube exige página servida por http (não file://) e aberta por um
# NOME, não por IP: com a página em 127.0.0.1 (ou [::1], 192.168.…) o YouTube
# recusa alguns vídeos (ex.: VVHb0f-nx1Y, uma compilação de músicas) com "Este
# vídeo não está disponível", mesmo com a incorporação liberada pelo dono.
# Por isso a interface abre em http://localhost:PORTA.
# "localhost" pode virar 127.0.0.1 ou ::1, então o servidor escuta nos dois.
# --------------------------------------------------------------------------- #
HOST = "localhost"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class LocalServer(ThreadingHTTPServer):
    # No Windows, o SO_REUSEADDR que o http.server liga deixa outro programa (ex.: outra
    # cópia do app) escutar na mesma porta e responder no lugar deste. Porta exclusiva.
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class LocalServer6(LocalServer):
    address_family = socket.AF_INET6


def has_ipv6_loopback() -> bool:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


def start_server() -> int:
    handler = functools.partial(QuietHandler, directory=str(UI_DIR))
    ipv6 = socket.has_ipv6 and has_ipv6_loopback()
    for port in (PREFERRED_PORT, 0, 0, 0):
        servers = []
        try:
            servers.append(LocalServer(("127.0.0.1", port), handler))
            if ipv6:  # mesma porta no ::1, senão "localhost" pode cair em outro programa
                servers.append(LocalServer6(("::1", servers[0].server_port), handler))
        except OSError:  # porta ocupada: tenta outra
            for s in servers:
                s.server_close()
            continue
        for s in servers:
            threading.Thread(target=s.serve_forever, daemon=True).start()
        return servers[0].server_port
    raise OSError("Não consegui abrir o servidor local da interface.")


def main():
    args = sys.argv[1:]
    setup_logging()
    if args and args[0] in ("--diagnostico", "--diagnóstico", "--diag"):
        sys.exit(diagnose(args[1] if len(args) > 1 else None))

    import webview  # importado aqui para o diagnóstico rodar mesmo sem o pywebview

    port = start_server()
    url = f"http://{HOST}:{port}/index.html"
    if args:
        url += "?u=" + quote(args[0], safe="")

    api = Api()
    window = webview.create_window(
        "Legendas YT — PT ⇄ EN",
        url,
        js_api=api,
        width=1280,
        height=780,
        min_size=MIN_WINDOW,
        background_color="#0f0f10",
    )
    api._window = window
    webview.start()
    api._shutdown()  # espera as gravações pendentes no servidor (onde o vídeo parou, preferências)


if __name__ == "__main__":
    main()
