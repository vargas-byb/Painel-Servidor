# Painel-Servidor
Painel web para servidor Minecraft Fabric: ligar, reiniciar, desligar, console, jogadores, mods, backups e configurações.

## Instalar (no computador do servidor)
1. Instale o [Python 3](https://www.python.org/downloads/) (no Windows, marque **Add Python to PATH**). O Java o servidor já usa.
2. Baixe o projeto. Com o [Git](https://git-scm.com/downloads) instalado, rode `git clone https://github.com/vargas-byb/Painel-Servidor` (para atualizar depois: `git pull` dentro da pasta). Sem Git: **Code > Download ZIP** e extraia.
3. **Feche o servidor** se ele estiver aberto: o painel só controla o servidor que ele mesmo liga.
4. Abra `iniciar.bat` (Linux: `./iniciar.sh`) e responda as perguntas.
5. Acesse http://localhost:8080

## Controlar pelo site Atelas
Abra o `iniciar.bat` e informe o login e a senha de administrador do site (uma vez só). Depois, use a aba **Servidor** do Atelas. Amigos são criados lá: eles podem ligar, reiniciar e desligar, sem acesso ao console.

## Importante
- O computador precisa estar ligado e sem suspender. O site não liga o PC.
- Para abrir o painel junto com o Windows: `Win+R`, `shell:startup`, e coloque ali um atalho do `iniciar.bat`.
- O site é público: use senhas fortes. Nunca envie o `config.json` a ninguém.
- Trocar a senha: apague o `config.json` e abra o painel de novo.
