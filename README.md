# Painel-Servidor
Painel web para servidor Minecraft Fabric: ligar, reiniciar, desligar, console, jogadores, mods, backups e configurações.

## Instalar (no computador do servidor)
1. Instale o [Python 3](https://www.python.org/downloads/) (no Windows, marque **Add Python to PATH**). O Java o servidor já usa.
2. Baixe o projeto. Com o [Git](https://git-scm.com/downloads) instalado, rode `git clone https://github.com/vargas-byb/Painel-Servidor` (para atualizar depois: `git pull` dentro da pasta). Sem Git: **Code > Download ZIP** e extraia.
3. **Feche o servidor** se ele estiver aberto: o painel só controla o servidor que ele mesmo liga.
4. Abra `iniciar.bat` (Linux: `./iniciar.sh`) e responda as perguntas.
5. Acesse http://localhost:8080

## Acessar de qualquer lugar (grátis)
1. No computador do servidor, instale o [Tailscale](https://tailscale.com/download) e faça login.
2. No Prompt de Comando como administrador (Linux: com sudo): `tailscale funnel --bg 8080`
3. Autorize no link que aparecer. O endereço `https://...ts.net` mostrado funciona em qualquer celular ou PC.

Para desligar o acesso externo: `tailscale funnel reset`

## Importante
- O computador precisa estar ligado e sem suspender. O site não liga o PC.
- Para abrir o painel junto com o Windows: `Win+R`, `shell:startup`, e coloque ali um atalho do `iniciar.bat`.
- O endereço é público: use uma senha forte e única. Nunca envie o `config.json` a ninguém.
- Trocar a senha: apague o `config.json` e abra o painel de novo.
