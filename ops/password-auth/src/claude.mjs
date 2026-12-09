// Only user-entered conversation text crosses this boundary.
export async function askClaude(env, messages, signal, fetcher = fetch) {
  const setting = env.ARGUS_CLAUDE_DAILY_REQUESTS;
  const limit = setting === 'unlimited' ? null : Number(setting);
  if (!env.ANTHROPIC_API_KEY || (limit !== null && (!Number.isSafeInteger(limit) || limit < 1)))
    return {status:503, data:{error:'Чат ще не налаштовано.'}};
  if (!Array.isArray(messages) || !messages.length || messages.length > 9 || !(messages.length % 2)
      || messages.some((m,i) => m?.role !== (i % 2 ? 'assistant' : 'user') ||
        typeof m.content !== 'string' || !m.content.trim() || m.content.length > 4000)
      || messages.reduce((n,m) => n + m.content.length, 0) > 6500)
    return {status:400, data:{error:'Повідомлення завелике або має неправильний формат.'}};
  const day = new Date().toISOString().slice(0,10);
  const slot = await env.AUTH_DB.prepare(
    `INSERT INTO claude_usage(day, requests) VALUES (?, 1)
     ON CONFLICT(day) DO UPDATE SET requests = requests + 1
     WHERE ? IS NULL OR requests < ?
     RETURNING requests`
  ).bind(day,limit,limit).first();
  if (!slot) return {status:429, data:{error:'Денний ліміт запитів вичерпано.'}};
  const response = await fetcher('https://api.anthropic.com/v1/messages',{
    method:'POST', redirect:'error', signal:AbortSignal.any([signal,AbortSignal.timeout(40000)]),
    headers:{'Authorization':'Bearer '+env.ANTHROPIC_API_KEY,'anthropic-version':'2026-10-21','Content-Type':'application/json'},
    body:JSON.stringify({model:'claude-haiku-5-5',max_tokens:768,
      messages:messages.map(({role,content})=>({role,content})),system:'Відповідай українською. Ти не маєш доступу до приватного архіву ARGUS.'})
  });
  if (!response.ok) return {status:502, data:{error:'Сервіс відхилив запит ('+response.status+').'}};
  const body=await response.json();
  const answer=body.content?.filter(b=>b.type==='text').map(b=>b.text).join('\n').trim();
  return answer ? {status:200,data:{answer}} : {status:502,data:{error:'Отримано порожню відповідь.'}};
}
