#!/usr/bin/env python3
"""Painel web para servidor Minecraft Fabric. Só usa a biblioteca padrão do Python (3.8+)."""
import collections
import ctypes
import getpass
import glob
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

AQUI = os.path.dirname(os.path.abspath(__file__))
ARQ_CONFIG = os.path.join(AQUI, "config.json")
ARQ_HTML = os.path.join(AQUI, "painel.html")
WINDOWS = os.name == "nt"
SESSAO_SEGUNDOS = 12 * 3600
MAX_UPLOAD = 200 * 1024 * 1024


def hash_senha(senha, sal):
    return hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), 200_000).hex()


def salvar_config(cfg):
    with open(ARQ_CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    if not WINDOWS:
        os.chmod(ARQ_CONFIG, 0o600)


def achar_jar(pasta):
    for padrao in ("fabric-server-launch.jar", "fabric-server-mc*.jar", "fabric-server*.jar", "server.jar"):
        achados = sorted(glob.glob(os.path.join(glob.escape(pasta), padrao)))
        if achados:
            return os.path.basename(achados[-1])
    return None


def assistente():
    print("\n=== Configuração do painel (só na primeira vez) ===\n")
    while True:
        pasta = input("Cole o caminho da pasta do servidor Minecraft: ").strip().strip('"')
        if os.path.isdir(pasta):
            break
        print("  Essa pasta não existe, tente de novo.")
    jar = achar_jar(pasta)
    resposta = input(f"Nome do arquivo .jar do servidor [{jar or 'não encontrado'}]: ").strip().strip('"')
    jar = resposta or jar
    while not jar or not os.path.isfile(os.path.join(pasta, jar)):
        jar = input("  Arquivo não encontrado. Digite o nome do .jar: ").strip().strip('"')
    while True:
        ram = input("Quanta RAM para o servidor, em GB [4]: ").strip() or "4"
        if ram.isdigit() and int(ram) > 0:
            break
    while True:
        senha = getpass.getpass("Crie uma senha para o painel (mín. 10 caracteres; não aparece ao digitar): ")
        if len(senha) < 10:
            print("  Senha curta demais.")
        elif senha != getpass.getpass("Repita a senha: "):
            print("  As senhas não são iguais.")
        else:
            break
    rede = input("Permitir acesso direto pela rede de casa? (s/N): ").strip().lower().startswith("s")
    sal = secrets.token_hex(16)
    cfg = {
        "pasta": os.path.abspath(pasta),
        "jar": jar,
        "java": "java",
        "ram_gb": int(ram),
        "host": "0.0.0.0" if rede else "127.0.0.1",
        "porta": 8080,
        "sal": sal,
        "senha_hash": hash_senha(senha, sal),
        "reiniciar_se_cair": True,
        "ligar_junto_com_painel": False,
    }
    salvar_config(cfg)
    print("\nPronto! Configuração salva em config.json\n")
    return cfg


class Servidor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.estado = "desligado"  # desligado | ligando | ligado | desligando
        self.log = collections.deque(maxlen=1500)
        self.n = 0
        self.jogadores = set()
        self.inicio = None
        self.pediu_parar = False
        self.quedas = []
        self.trava = threading.RLock()
        self.trava_op = threading.Lock()  # uma operação demorada por vez
        self.backup_status = ""

    def registrar(self, linha):
        with self.trava:
            self.n += 1
            self.log.append((self.n, linha[:2000]))

    def rodando(self):
        return self.proc is not None and self.proc.poll() is None

    def ligar(self):
        with self.trava:
            if self.rodando():
                return "O servidor já está ligado."
            c = self.cfg
            cmd = [c["java"], f"-Xms1G", f"-Xmx{c['ram_gb']}G",
                   "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8",
                   "-jar", c["jar"], "nogui"]
            extra = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
            try:
                self.proc = subprocess.Popen(
                    cmd, cwd=c["pasta"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, **extra)
            except OSError as e:
                self.registrar(f"[painel] Não consegui iniciar o Java: {e}")
                return "Não consegui iniciar o Java. Veja o console."
            self.estado, self.inicio, self.pediu_parar = "ligando", time.time(), False
            self.jogadores.clear()
            self.registrar("[painel] Ligando o servidor...")
            threading.Thread(target=self._ler, args=(self.proc,), daemon=True).start()
            return "Ligando o servidor."

    def _ler(self, proc):
        prefixo = r"\]:(?: \[[^\]]*\])? "
        entrou = re.compile(prefixo + r"([A-Za-z0-9_.]{1,20}) joined the game$")
        saiu = re.compile(prefixo + r"([A-Za-z0-9_.]{1,20}) left the game$")
        for bruto in iter(proc.stdout.readline, b""):
            linha = bruto.decode("utf-8", "replace").rstrip()
            self.registrar(linha)
            if self.estado == "ligando" and re.search(r"Done \([\d.,]+s\)!", linha):
                self.estado = "ligado"
            m = entrou.search(linha)
            if m:
                self.jogadores.add(m.group(1))
            m = saiu.search(linha)
            if m:
                self.jogadores.discard(m.group(1))
        codigo = proc.wait()
        with self.trava:
            self.estado, self.inicio = "desligado", None
            self.jogadores.clear()
            self.registrar(f"[painel] Servidor desligado (código {codigo}).")
            caiu = not self.pediu_parar and codigo != 0
        if caiu and self.cfg.get("reiniciar_se_cair"):
            agora = time.time()
            self.quedas = [t for t in self.quedas if agora - t < 600] + [agora]
            if len(self.quedas) <= 3:
                self.registrar("[painel] O servidor caiu. Religando em 10 segundos...")
                time.sleep(10)
                if not self.pediu_parar:
                    self.ligar()
            else:
                self.registrar("[painel] Caiu 4 vezes em 10 minutos; parei de religar. Veja o erro acima.")

    def comando(self, texto):
        texto = texto.replace("\r", " ").replace("\n", " ").strip().lstrip("/")
        if not texto:
            return False
        with self.trava:
            if not self.rodando():
                return False
            try:
                self.proc.stdin.write((texto + "\n").encode("utf-8"))
                self.proc.stdin.flush()
            except OSError:
                return False
            self.registrar("> " + texto)
            if texto.split()[0] == "stop":
                self.pediu_parar = True
                self.estado = "desligando"
            return True

    def parar(self):
        self.pediu_parar = True
        proc = self.proc
        if not self.rodando():
            return
        self.comando("stop")
        try:
            proc.wait(timeout=90)
        except subprocess.TimeoutExpired:
            self.registrar("[painel] Não respondeu em 90s; forçando o encerramento.")
            proc.kill()
            proc.wait()

    def matar(self):
        self.pediu_parar = True
        if self.rodando():
            self.registrar("[painel] Encerramento forçado.")
            self.proc.kill()

    def em_segundo_plano(self, funcao):
        if not self.trava_op.acquire(blocking=False):
            return False

        def rodar():
            try:
                funcao()
            except Exception as e:  # mostra no console em vez de sumir
                self.registrar(f"[painel] Erro: {e}")
            finally:
                self.trava_op.release()

        threading.Thread(target=rodar, daemon=True).start()
        return True

    def reiniciar(self):
        self.parar()
        for _ in range(100):  # espera a leitura do processo antigo terminar
            if self.estado == "desligado":
                break
            time.sleep(0.1)
        self.ligar()

    # ---------- backups ----------
    def pasta_backups(self):
        p = os.path.join(self.cfg["pasta"], "backups-painel")
        os.makedirs(p, exist_ok=True)
        return p

    def backup(self):
        nome_mundo = ler_properties(self.cfg).get("level-name") or "world"
        base = self.cfg["pasta"]
        mundos = [os.path.join(base, nome_mundo + s) for s in ("", "_nether", "_the_end")]
        mundos = [m for m in mundos if os.path.isdir(m)]
        if not mundos:
            self.backup_status = "Não achei a pasta do mundo."
            return
        ligado = self.rodando()
        self.backup_status = "Fazendo backup..."
        destino = os.path.join(self.pasta_backups(), time.strftime("mundo-%Y-%m-%d_%H-%M-%S.zip"))
        parcial = destino + ".parcial"
        try:
            if ligado:
                if self.estado != "ligado":
                    self.backup_status = "Espere o servidor terminar de ligar/desligar."
                    return
                ultimo = self.n
                self.comando("save-off")
                self.comando("save-all flush")
                for _ in range(120):
                    with self.trava:
                        novas = [l for i, l in self.log if i > ultimo]
                    if any(l.endswith("]: Saved the game") for l in novas):
                        break
                    time.sleep(0.5)
                else:
                    self.backup_status = "O servidor não confirmou o salvamento; backup cancelado."
                    return
            with zipfile.ZipFile(parcial, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
                for mundo in mundos:
                    for raiz, _, arquivos in os.walk(mundo):
                        for a in arquivos:
                            if a == "session.lock":
                                continue
                            caminho = os.path.join(raiz, a)
                            z.write(caminho, os.path.relpath(caminho, base))
            os.replace(parcial, destino)
            self.backup_status = "Backup criado: " + os.path.basename(destino)
        except Exception as e:
            self.backup_status = f"Backup falhou: {e}"
        finally:
            if ligado:
                self.comando("save-on")
            if os.path.exists(parcial):
                os.remove(parcial)
            self.registrar("[painel] " + self.backup_status)


def memoria_processo(pid):
    """RAM usada pelo servidor, em bytes (Windows e Linux)."""
    try:
        if WINDOWS:
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                    (n, ctypes.c_size_t) for n in (
                        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                        "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                        "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

            k32 = ctypes.WinDLL("kernel32")
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            h = k32.OpenProcess(0x1000, False, pid)
            if not h:
                return None
            pmc = PMC()
            pmc.cb = ctypes.sizeof(pmc)
            ok = k32.K32GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
            k32.CloseHandle(h)
            return pmc.WorkingSetSize if ok else None
        with open(f"/proc/{pid}/status") as f:
            for linha in f:
                if linha.startswith("VmRSS:"):
                    return int(linha.split()[1]) * 1024
    except Exception:
        return None
    return None


def ler_properties(cfg):
    dados = {}
    try:
        with open(os.path.join(cfg["pasta"], "server.properties"), encoding="utf-8", errors="replace") as f:
            for linha in f:
                if "=" in linha and not linha.startswith("#"):
                    k, v = linha.rstrip("\r\n").split("=", 1)
                    dados[k] = v
    except OSError:
        pass
    return dados


def gravar_properties(cfg, novos):
    caminho = os.path.join(cfg["pasta"], "server.properties")
    with open(caminho, encoding="utf-8", errors="replace") as f:
        linhas = f.read().splitlines()
    for i, linha in enumerate(linhas):
        if "=" in linha and not linha.startswith("#"):
            k = linha.split("=", 1)[0]
            if k in novos:
                valor = str(novos[k]).replace("\r", "").replace("\n", "")
                linhas[i] = f"{k}={valor}"
    shutil.copyfile(caminho, caminho + ".bak")
    with open(caminho, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(linhas) + "\n")


def nome_seguro(nome, finais):
    """Aceita só um nome de arquivo simples, com uma das extensões dadas."""
    if (not nome or nome != os.path.basename(nome) or any(c in nome for c in '/\\:*?"<>|\0')
            or nome.startswith(".") or not nome.lower().endswith(finais)):
        raise ValueError("Nome de arquivo inválido.")
    return nome


def listar(pasta, finais):
    if not os.path.isdir(pasta):
        return []
    itens = []
    for n in sorted(os.listdir(pasta), key=str.lower):
        c = os.path.join(pasta, n)
        if n.lower().endswith(finais) and os.path.isfile(c):
            itens.append({"nome": n, "mb": round(os.path.getsize(c) / 1048576, 1)})
    return itens


NUVEM = "https://atelas-servidor.eltin777dogeras.workers.dev"


def chamar(rota, dados, chave=""):
    req = urllib.request.Request(
        cfg_url + rota, json.dumps(dados).encode(),
        {"Content-Type": "application/json", "User-Agent": "painel-atelas", "X-Chave": chave})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


cfg_url = os.environ.get("PAINEL_NUVEM", NUVEM)


def parear(cfg):
    print("\n=== Conectar ao site Atelas (Enter vazio para pular) ===")
    while True:
        nome = input("Login de administrador do site: ").strip()
        if not nome:
            return
        try:
            cfg["nuvem_chave"] = chamar("/parear", {"nome": nome, "senha": getpass.getpass("Senha do site: ")})["chave"]
            salvar_config(cfg)
            print("Conectado!\n")
            return
        except urllib.error.HTTPError as e:
            print("  Recusado:", json.loads(e.read() or b"{}").get("erro", e.code))
        except (OSError, ValueError) as e:
            print("  Não consegui falar com o site:", e)


def agente(s):
    """Mostra o estado no site e executa os pedidos feitos lá (só conexões de saída)."""
    avisou = False
    while True:
        espera = 10
        try:
            ram = memoria_processo(s.proc.pid) if s.rodando() else None
            with s.trava:
                linhas = [l[:300] for _, l in list(s.log)[-150:]]
                jogadores = sorted(s.jogadores)
            r = chamar("/agente", {
                "estado": s.estado, "jogadores": jogadores, "linhas": linhas,
                "ram": round(ram / 1073741824, 2) if ram else 0, "ram_max": s.cfg["ram_gb"],
                "uptime": int(time.time() - s.inicio) if s.inicio else 0,
                "backup": s.backup_status}, s.cfg["nuvem_chave"])
            avisou = False
            for c in r["cmds"]:
                acao = c["acao"]
                s.registrar(f"[site] {c['quem']} pediu: {acao} {c['texto']}")
                if acao == "comando":
                    s.comando(c["texto"])
                elif acao == "matar":
                    s.matar()
                elif acao in ("ligar", "desligar", "reiniciar", "backup"):
                    funcao = {"ligar": s.ligar, "desligar": s.parar, "reiniciar": s.reiniciar, "backup": s.backup}[acao]
                    if not s.em_segundo_plano(funcao):
                        s.registrar("[site] Ignorado: outra operação em andamento.")
            if r.get("rapido"):
                espera = 3
        except Exception as e:  # sem internet etc.: tenta de novo
            if not avisou:
                print("Sem conexão com o site:", e)
                avisou = True
        time.sleep(espera)


sessoes = {}
falhas = {}
trava_login = threading.Lock()


class Painel(BaseHTTPRequestHandler):
    server_version = "Painel"
    sys_version = ""
    timeout = 120
    srv = None  # definido no main

    def log_message(self, *args):
        pass

    def responder(self, codigo, corpo=b"", tipo="application/json", extra=()):
        if isinstance(corpo, (dict, list)):
            corpo = json.dumps(corpo, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corpo)

    def erro(self, codigo, msg):
        self.close_connection = True
        self.responder(codigo, {"erro": msg})

    def token(self):
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except Exception:
            return None
        return c["sessao"].value if "sessao" in c else None

    def logado(self):
        t = self.token()
        return bool(t) and sessoes.get(t, 0) > time.time()

    def ip(self):
        ip = self.client_address[0]
        if ip in ("127.0.0.1", "::1"):  # veio por túnel (Tailscale/Cloudflare)
            fwd = self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
            return fwd or ip
        return ip

    def corpo_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= 100_000:
            raise ValueError("Pedido grande demais.")
        dados = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(dados, dict):
            raise ValueError("Pedido inválido.")
        return dados

    # ---------- GET ----------
    def do_GET(self):
        try:
            self.rota_get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, OSError) as e:
            self.erro(400, str(e))

    def rota_get(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        s = self.srv
        cfg = s.cfg
        if url.path == "/":
            with open(ARQ_HTML, "rb") as f:
                return self.responder(200, f.read(), "text/html; charset=utf-8")
        if not self.logado():
            return self.erro(401, "Faça login.")
        if url.path == "/api/status":
            desde = int(q.get("desde", 0))
            with s.trava:
                linhas = [[i, l] for i, l in s.log if i > desde]
                jogadores = sorted(s.jogadores)
            disco = shutil.disk_usage(cfg["pasta"])
            ram = memoria_processo(s.proc.pid) if s.rodando() else None
            return self.responder(200, {
                "estado": s.estado,
                "uptime": int(time.time() - s.inicio) if s.inicio else 0,
                "jogadores": jogadores,
                "max": ler_properties(cfg).get("max-players", "?"),
                "ram_gb": round(ram / 1073741824, 2) if ram else 0,
                "ram_max": cfg["ram_gb"],
                "disco_livre_gb": round(disco.free / 1073741824, 1),
                "linhas": linhas, "ultimo": s.n,
                "backup": s.backup_status,
            })
        if url.path == "/api/mods":
            return self.responder(200, listar(os.path.join(cfg["pasta"], "mods"), (".jar", ".jar.disabled")))
        if url.path == "/api/backups":
            return self.responder(200, listar(s.pasta_backups(), (".zip",))[::-1])
        if url.path == "/api/properties":
            p = ler_properties(cfg)
            p.pop("rcon.password", None)
            p.pop("management-server-secret", None)
            return self.responder(200, p)
        if url.path == "/api/opcoes":
            return self.responder(200, {k: cfg.get(k) for k in ("ram_gb", "reiniciar_se_cair", "ligar_junto_com_painel")})
        if url.path == "/api/baixar":
            nome = nome_seguro(q.get("nome", ""), (".zip",))
            caminho = os.path.join(s.pasta_backups(), nome)
            with open(caminho, "rb") as f:
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(os.path.getsize(caminho)))
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(nome)}")
                self.end_headers()
                shutil.copyfileobj(f, self.wfile)
            return
        self.erro(404, "Não encontrado.")

    # ---------- POST ----------
    def do_POST(self):
        try:
            self.rota_post()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, OSError, KeyError, TypeError) as e:
            self.erro(400, str(e))

    def login(self):
        ip, agora = self.ip(), time.time()
        dados = self.corpo_json()
        with trava_login:  # também impede várias tentativas em paralelo
            for chave in list(falhas):
                falhas[chave] = [t for t in falhas[chave] if agora - t < 600]
                if not falhas[chave]:
                    del falhas[chave]
            if len(falhas.get(ip, [])) >= 5 or sum(map(len, falhas.values())) >= 50:
                return self.erro(429, "Muitas tentativas. Espere 10 minutos.")
            cfg = self.srv.cfg
            if not hmac.compare_digest(hash_senha(str(dados.get("senha", "")), cfg["sal"]), cfg["senha_hash"]):
                falhas.setdefault(ip, []).append(agora)
                time.sleep(1)
                return self.erro(401, "Senha errada.")
            falhas.pop(ip, None)
        for t in [t for t, fim in list(sessoes.items()) if fim < agora]:
            sessoes.pop(t, None)
        t = secrets.token_urlsafe(32)
        sessoes[t] = agora + SESSAO_SEGUNDOS
        cookie = f"sessao={t}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSAO_SEGUNDOS}"
        if self.headers.get("X-Forwarded-Proto") == "https":
            cookie += "; Secure"
        self.responder(200, {"ok": True}, extra=[("Set-Cookie", cookie)])

    def rota_post(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        # Cabeçalho próprio: outro site não consegue enviar sem permissão (proteção CSRF).
        if self.headers.get("X-Painel") != "1":
            return self.erro(403, "Pedido recusado.")
        if url.path == "/api/login":
            return self.login()
        if not self.logado():
            return self.erro(401, "Faça login.")
        s = self.srv
        cfg = s.cfg
        mods = os.path.join(cfg["pasta"], "mods")

        def ok(msg):
            self.responder(200, {"msg": msg})

        if url.path == "/api/enviar-mod":
            nome = nome_seguro(q.get("nome", ""), (".jar",))
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= MAX_UPLOAD:
                return self.erro(413, "Arquivo vazio ou maior que 200 MB.")
            os.makedirs(mods, exist_ok=True)
            destino = os.path.join(mods, nome)
            parcial = destino + ".parcial"
            try:
                with open(parcial, "wb") as f:
                    while n:
                        pedaco = self.rfile.read(min(n, 65536))
                        if not pedaco:
                            raise ValueError("Envio interrompido.")
                        f.write(pedaco)
                        n -= len(pedaco)
                os.replace(parcial, destino)
            finally:
                if os.path.exists(parcial):
                    os.remove(parcial)
            return ok("Mod enviado. Reinicie o servidor para carregar.")

        d = self.corpo_json()
        if url.path == "/api/sair":
            sessoes.pop(self.token(), None)
            return ok("Até mais.")
        if url.path == "/api/acao":
            acao = d.get("acao")
            if acao == "matar":
                s.matar()
                return ok("Encerramento forçado.")
            funcoes = {"ligar": s.ligar, "desligar": s.parar, "reiniciar": s.reiniciar, "backup": s.backup}
            if acao not in funcoes:
                return self.erro(400, "Ação desconhecida.")
            if not s.em_segundo_plano(funcoes[acao]):
                return self.erro(409, "Espere a operação atual terminar.")
            return ok({"ligar": "Ligando...", "desligar": "Desligando...",
                       "reiniciar": "Reiniciando...", "backup": "Backup iniciado."}[acao])
        if url.path == "/api/comando":
            if not s.comando(str(d.get("texto", ""))):
                return self.erro(409, "O servidor está desligado.")
            return ok("Comando enviado.")
        if url.path == "/api/mod":
            nome = nome_seguro(d.get("nome"), (".jar", ".jar.disabled"))
            caminho = os.path.join(mods, nome)
            if d.get("acao") == "apagar":
                os.remove(caminho)
                return ok("Mod apagado.")
            novo = caminho[:-len(".disabled")] if nome.endswith(".disabled") else caminho + ".disabled"
            os.rename(caminho, novo)
            return ok("Feito. Reinicie o servidor para aplicar.")
        if url.path == "/api/apagar-backup":
            os.remove(os.path.join(s.pasta_backups(), nome_seguro(d.get("nome"), (".zip",))))
            return ok("Backup apagado.")
        if url.path == "/api/properties":
            novos = {k: v for k, v in d.items() if k in ler_properties(cfg)
                     and not k.startswith(("rcon", "management-server"))}
            gravar_properties(cfg, novos)
            return ok("Salvo. Reinicie o servidor para aplicar.")
        if url.path == "/api/opcoes":
            ram = int(d["ram_gb"])
            if not 1 <= ram <= 128:
                return self.erro(400, "RAM deve ser de 1 a 128 GB.")
            cfg.update(ram_gb=ram, reiniciar_se_cair=bool(d.get("reiniciar_se_cair")),
                       ligar_junto_com_painel=bool(d.get("ligar_junto_com_painel")))
            salvar_config(cfg)
            return ok("Opções salvas.")
        self.erro(404, "Não encontrado.")


def main():
    if os.path.exists(ARQ_CONFIG):
        with open(ARQ_CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
    else:
        cfg = assistente()
    if not cfg.get("nuvem_chave"):
        parear(cfg)
    servidor = Servidor(cfg)
    Painel.srv = servidor
    try:
        http = ThreadingHTTPServer((cfg["host"], cfg["porta"]), Painel)
    except OSError as e:
        sys.exit(f"Não consegui abrir a porta {cfg['porta']} (o painel já está aberto?): {e}")
    http.daemon_threads = True

    def encerrar(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, encerrar)
    print(f"Painel no ar: http://localhost:{cfg['porta']}")
    print("Deixe esta janela aberta. Para fechar com segurança, aperte Ctrl+C.")
    if cfg.get("ligar_junto_com_painel"):
        servidor.ligar()
    if cfg.get("nuvem_chave"):
        threading.Thread(target=agente, args=(servidor,), daemon=True).start()
        print("Controle pelo site Atelas ativado.")
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        print("\nDesligando o servidor Minecraft antes de sair...")
        servidor.parar()


if __name__ == "__main__":
    main()
