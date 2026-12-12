// Match one original article field at a time. A reference can be critical,
// neutral or incidental. It does not establish the author's opinion.
const normalized=value=>typeof value==='string'?value.normalize('NFC')
  .replace(/[\u00ad\u200b-\u200d\ufeff]/gu,'').replace(/\s+/gu,' '):'';
const bounded=terms=>new RegExp('(?<![\\p{L}\\p{N}_@])(?:'+terms.map(r=>r.source).join('|')+
  ')(?![\\p{L}\\p{N}_])(?! (?:РФ|Росії|России|Беларуси|Білорусі|Казахстана|Молдов[иы]|Польщі|Румунії|Німеччини|США)(?!\\p{L}))','iu');

const agency=bounded([
  /(?:ГУ|У)?Д[СC][НH][СC](?:У|України|ів(?:ець|ц(?:я|ю|ем|і|ям|ями|ях|ів)|к(?:а|и|у|ою|ам|ами|ах))|ник(?:и|ів|а|у|ам|ом|ами|ах)?|ниц(?:я|і|ю|ею))?/u,
  /Д\. ?С\. ?Н\. ?С/u,
  /(?:державн(?:а|ої|ій|у|ою) |держ)служб(?:а|и|і|у|ою)(?: України)? (?:з|із) (?:питань )?(?:надзвичайних ситуацій|НС)/u,
  /(?:ГУ)?ГСЧС(?:У|Украины|ник(?:и|ов|а|у|ам|ом|ами|ах)?)?/u,
  /(?:государственн(?:ая|ой|ую) |гос)служб(?:а|ы|е|у|ой) (?:Украины по (?:чрезвычайным ситуациям|ЧС)|по (?:чрезвычайным ситуациям|ЧС) Украины)/u,
  /(?:МЧС Украины|украинск(?:ое|ого|ому|им|ом) МЧС)/u,
  /(?:Ukraine['’ʼ]s|Ukrainian) (?:State Emergency Service|SES|DSNS)/u,
  /(?:State Emergency Service|DSNS|SES) (?:of )?Ukraine|State Service of Ukraine for Emergenc(?:ies|y Situations)/u,
  /#(?:DSNS|SESU|DSNSUkraine|ГУ_ДСНС|(?:ГУ_?)?ДСНС_?(?:Україн[аи]|Києва|Київ|[а-яіїєґ]{2,25}щин[аи]|Волині|Закарпаття|Буковини)|ГСЧС_Украины)/u,
]);

// Keep named subordinate institutions separate from direct agency mentions.
// A generic rescue crew, fire station, regional administration or forecast
// alone cannot establish that an article refers to a DSNS unit.
const units=bounded([
  /(?:\d{1,3})?ДПР[ЧЗ]|ГМРЦ ШР|НУЦЗ(?:У| України)|ЛДУБЖД/u,
  /державн(?:а|ої|ій|у|ою) пожежно[ \p{Pd}]рятувальн(?:а|ої|ій|у|ою) частин(?:а|и|і|у|ою)/u,
  /державн(?:ий|ого|ому|им) пожежно[ \p{Pd}]рятувальн(?:ий|ого|ому|им) заг(?:ін|ону|оном|оні)/u,
  /Національн(?:ий|ого|ому|им) університет(?:у|ом|і)? цивільного захисту України/u,
  /Львівськ(?:ий|ого|ому|им) державн(?:ий|ого|ому|им) університет(?:у|ом|і)? безпеки життєдіяльності/u,
  /(?:Укрг[іи]дрометцентр|Українськ(?:ий|ого|ому|им) (?:гідрометцентр|гідрометеорологічн(?:ий|ого|ому|им) центр))(?:у|а|і|ом|е)?/u,
]);

// Parse links separately. Never treat a URL slug, query, email or lookalike
// domain as the text of a publication or as an official account.
const links=/(?<![\p{L}\p{N}_@./=-])(?:https?:\/\/|(?:[a-z0-9-]{1,63}\.){0,5}dsns\.gov\.ua\b|(?:www\.)?(?:t\.me|telegram\.me|facebook\.com|instagram\.com|threads\.(?:net|com)|x\.com|twitter\.com|youtube\.com|tiktok\.com)\/)[^\s<>"«»“”]*/giu;
const networks=new Map([['t.me','telegram'],['telegram.me','telegram'],['facebook.com','facebook'],
  ['instagram.com','instagram'],['threads.net','threads'],['threads.com','threads'],
  ['twitter.com','x'],['x.com','x'],['youtube.com','youtube'],['tiktok.com','tiktok']]);
function identity(address){
  if(typeof address!=='string')return '';
  try{
    const url=new URL(/^https?:\/\//iu.test(address)?address:'https://'+address);
    if(url.username||url.password||url.port)return '';
    const host=url.hostname.replace(/^www\./u,'');
    if(host==='dsns.gov.ua'||host.endsWith('.dsns.gov.ua'))return 'site';
    const platform=networks.get(host);
    if(!platform)return '';
    let path=url.pathname.toLowerCase();
    if(platform==='telegram')path=path.replace(/^\/s\//u,'/');
    const handle=path.split('/')[1];
    return /^@?[a-z0-9_.-]+$/u.test(handle)?platform+':'+handle:'';
  }catch{return '';}
}
export function directMentionDetector(sources=[]){
  const accounts=new Set(['site','telegram:dsns_telegram','instagram:dsns_ukraine',
    'facebook:dsns.gov.ua','x:sesu_ua','tiktok:@dsns_official']);
  for(const s of sources){
    if(s?.origin!=='dsns')continue;
    const key=identity(s.url);
    // The official registry also contains partner and hydromet accounts.
    if(key.startsWith(s.platform+':')&&key.includes('dsns'))accounts.add(key);
  }
  const handles=new Set([...accounts].map(key=>key.split(':')[1]?.replace(/^@/u,'')));
  return value=>{
    let matched=false;
    const body=normalized(value).replace(links,token=>{
      if(accounts.has(identity(token.replace(/[.,!?:;)\]]+$/u,''))))matched=true;
      return '\n';
    });
    if(matched||agency.test(body))return true;
    for(const [,handle] of body.matchAll(/(?<![\p{L}\p{N}_.])@([a-z0-9_-]+(?:\.[a-z0-9_-]+)*)(?![\p{L}\p{N}_-])/giu))
      if(handles.has(handle.toLowerCase()))return true;
    return false;
  };
}
export const hasDirectMention=directMentionDetector();
export const hasUnitMention=value=>units.test(normalized(value).replace(links,'\n'));
