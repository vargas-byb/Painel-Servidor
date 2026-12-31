const J=(o,s=200)=>new Response(JSON.stringify(o),{status:s,headers:{'content-type':'application/json','access-control-allow-origin':'*','access-control-allow-headers':'authorization,content-type,x-chave','access-control-allow-methods':'POST,OPTIONS','cache-control':'no-store'}});
const hex=b=>[...new Uint8Array(b)].map(x=>x.toString(16).padStart(2,'0')).join('');
const rnd=()=>hex(crypto.getRandomValues(new Uint8Array(24)));
async function hash(senha,sal){const k=await crypto.subtle.importKey('raw',new TextEncoder().encode(senha),'PBKDF2',false,['deriveBits']);return hex(await crypto.subtle.deriveBits({name:'PBKDF2',hash:'SHA-256',salt:new TextEncoder().encode(sal),iterations:20000},k,256))}
export default{async fetch(req,env){
  if(req.method==='OPTIONS')return J({});
  if(req.method!=='POST')return J({erro:'Atelas servidor no ar.'},404);
  const db=env.DB,agora=Math.floor(Date.now()/1000),rota=new URL(req.url).pathname;
  const um=(q,...a)=>db.prepare(q).bind(...a).first(),run=(q,...a)=>db.prepare(q).bind(...a).run(),todos=async(q,...a)=>(await db.prepare(q).bind(...a).all()).results;
  const ler=async k=>(await um('SELECT v FROM kv WHERE k=?',k))?.v,gravar=(k,v)=>run('INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v',k,String(v));
  const txt=await req.text();if(txt.length>200000)return J({erro:'Grande demais'},413);
  let d;try{d=JSON.parse(txt||'{}')}catch{return J({erro:'Pedido inválido'},400)}

  if(rota==='/agente'){
    const chave=await ler('chave');
    if(!chave||req.headers.get('x-chave')!==chave)return J({erro:'Chave inválida'},401);
    await gravar('status',JSON.stringify({...d,quando:agora}));
    const cmds=await todos('DELETE FROM cmds RETURNING id,acao,texto,quem,ts');
    return J({cmds:cmds.filter(c=>agora-c.ts<60).sort((a,b)=>a.id-b.id),rapido:agora-(+await ler('visto')||0)<60});
  }

  if(rota==='/login'||rota==='/parear'){
    const ip=req.headers.get('cf-connecting-ip')||'?',nome=String(d.nome||'').trim().slice(0,30);
    await run('DELETE FROM falhas WHERE ts<?',agora-3600);
    const f=await um('SELECT COUNT(CASE WHEN ip=? AND ts>? THEN 1 END) a,COUNT(CASE WHEN nome=? THEN 1 END) b FROM falhas',ip,agora-600,nome);
    if(f.a>=5||f.b>=30)return J({erro:'Muitas tentativas. Espere um pouco.'},429);
    // registra antes de conferir, para tentativas em paralelo contarem
    const t=await run('INSERT INTO falhas(ip,nome,ts) VALUES(?,?,?)',ip,nome,agora);
    const u=await um('SELECT * FROM users WHERE nome=?',nome);
    if(!u||await hash(String(d.senha||''),u.sal)!==u.hash)return J({erro:'Login ou senha errados.'},401);
    await run('DELETE FROM falhas WHERE rowid=?',t.meta.last_row_id);
    if(rota==='/parear'){
      if(!u.admin)return J({erro:'Só o administrador conecta o PC.'},403);
      let c=await ler('chave');if(!c){c=rnd();await gravar('chave',c)}
      return J({chave:c});
    }
    const token=rnd();
    await run('DELETE FROM sessions WHERE exp<?',agora);
    await run('INSERT INTO sessions(token,nome,exp) VALUES(?,?,?)',token,nome,agora+604800);
    return J({token,nome,admin:!!u.admin});
  }

  const token=(req.headers.get('authorization')||'').slice(7);
  const eu=await um('SELECT u.nome,u.admin FROM sessions s JOIN users u ON u.nome=s.nome WHERE s.token=? AND s.exp>?',token,agora);
  if(!eu)return J({erro:'Faça login.'},401);
  if(rota==='/sair'){await run('DELETE FROM sessions WHERE token=?',token);return J({})}
  if(rota==='/estado'){
    if(agora-(+await ler('visto')||0)>20)await gravar('visto',agora);
    const s=JSON.parse(await ler('status')||'{}');
    if(!eu.admin)delete s.linhas;
    return J({...s,online:agora-(s.quando||0)<25,admin:!!eu.admin,nome:eu.nome});
  }
  if(rota==='/cmd'){
    const ok=['ligar','desligar','reiniciar'].includes(d.acao)||(eu.admin&&['matar','backup','comando'].includes(d.acao));
    if(!ok)return J({erro:'Sem permissão.'},403);
    const s=JSON.parse(await ler('status')||'{}');
    if(agora-(s.quando||0)>=25)return J({erro:'O PC do servidor está desconectado.'},409);
    await run('INSERT INTO cmds(acao,texto,quem,ts) VALUES(?,?,?,?)',d.acao,String(d.texto||'').slice(0,300),eu.nome,agora);
    return J({msg:'Enviado.'});
  }
  if(rota==='/senha'){
    if(String(d.senha||'').length<6)return J({erro:'Use pelo menos 6 caracteres.'},400);
    const sal=rnd();await run('UPDATE users SET sal=?,hash=? WHERE nome=?',sal,await hash(String(d.senha),sal),eu.nome);
    await run('DELETE FROM sessions WHERE nome=? AND token<>?',eu.nome,token);
    return J({msg:'Senha trocada.'});
  }
  if(!eu.admin)return J({erro:'Sem permissão.'},403);
  if(rota==='/amigos')return J({lista:(await todos('SELECT nome FROM users WHERE admin=0 ORDER BY nome')).map(x=>x.nome)});
  if(rota==='/amigo'){
    const nome=String(d.nome||'').trim();
    if(d.apagar){await run('DELETE FROM users WHERE nome=? AND admin=0',nome);await run('DELETE FROM sessions WHERE nome=? AND nome<>?',nome,eu.nome);return J({msg:'Amigo removido.'})}
    if(!/^\w{3,20}$/.test(nome)||String(d.senha||'').length<6)return J({erro:'Nome: 3 a 20 letras/números. Senha: 6 ou mais.'},400);
    if(await um('SELECT 1 x FROM users WHERE nome=?',nome))return J({erro:'Esse nome já existe.'},409);
    const sal=rnd();await run('INSERT INTO users(nome,sal,hash,admin) VALUES(?,?,?,0)',nome,sal,await hash(String(d.senha),sal));
    return J({msg:'Amigo criado.'});
  }
  return J({erro:'Não encontrado'},404);
}};
