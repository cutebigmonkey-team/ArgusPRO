import test from 'node:test';
import assert from 'node:assert/strict';
import {archiveReport} from './archive-report.mjs';

const now=new Date('2031-06-17T12:00:00Z');
const selection={period:'24h',platform:'all',region:'all'};
const post=(source,overrides={})=>({
  id:'record',platform:source.platform,source_id:source.id,source_url:source.url,
  origin:'general',published_at:'2031-06-17T08:00:00Z',text:'ДСНС провела навчання.',...overrides
});
const media=(sources,items)=>archiveReport({items},null,selection,now,sources).statistics.media_mentions_lower_bound;
const channel={platform:'telegram',id:'channel',url:'https://t.me/glavcomua',category:'public_information'};

test('registered editorial accounts are matched by platform and address even without a media category',()=>{
  for(const [platform,url] of [
    ['telegram','https://t.me/glavcomua'],['telegram','https://t.me/RBC_ua_news'],
    ['threads','https://www.threads.net/@lviv_media'],['max','https://max.ru/mash'],
    ['vk','https://vk.com/club26284064'],['ok','https://ok.ru/group/51773151707254'],
    ['rutube','https://rutube.ru/channel/24141691/']
  ]){
    const source={...channel,platform,url};
    assert.equal(media([source],[post(source)]),1,url);
    assert.equal(media([],[post(source)]),0,url);
    assert.equal(media([source],[post(source,{source_id:'unknown'})]),0,url);
    assert.equal(media([source],[post(source,{capture_mode:'search_preview'})]),0,url);
    assert.equal(media([source],[post(source,{origin:'dsns'})]),0,url);
  }
  assert.equal(media([channel],[post(channel,{source_id:'',source_url:'https://t.me/s/GlavcomUA/'})]),1);
});

test('registered identity must not conflict with an address, ownership or a second publisher',()=>{
  const row=post(channel);
  for(const source of [
    {...channel,origin:'dsns'}, {...channel,category:'public_official'},
    {...channel,references:[{kind:'verified_public_profile',owner_kind:'politician'}]},
    {...channel,url:channel.url+'2',category:'media'}
  ])assert.equal(media([source],[row]),0);
  for(const url of [channel.url+'/42',channel.url+'?a=1',channel.url+'#profile',
      'https://t.me.example.org/glavcomua','https://x@t.me/glavcomua','https://t.me/other']){
    const fake={...channel,url};
    assert.equal(media([fake],[post(fake,{source_name:'Главком',url:channel.url+'/42'})]),0,url);
  }
  assert.equal(media([channel,{...channel,id:'copy',url:channel.url.toUpperCase()+'/'}],[row]),0);
  assert.equal(media([channel,{...channel,url:channel.url+'2'}],[row]),0);
});

test('a reciprocal channel discovery can identify a newsroom, an unverified link cannot',()=>{
  const source={...channel,id:'discovery-local',url:'https://t.me/local_editorial'};
  const ref={kind:'discovered_public_channel',url:'https://suspilne.media/poltava/',verified_at:'2031-06-15T12:00:00Z'};
  const count=(change,overrides={})=>media([{...source,references:[{...ref,...change}],...overrides}],[post(source)]);
  assert.equal(count({}),1);
  assert.equal(count({kind:'site_submission'}),0);
  assert.equal(count({verified_at:null}),0);
  assert.equal(count({url:'https://suspilne.media.example.com/'}),0);
  assert.equal(count({url:'https://dsns.gov.ua/'}),0);
  assert.equal(count({},{category:'government'}),0);
  assert.equal(count({},{url:source.url+'/12'}),0);
});

test('Mail.ru counts registered news feeds, including the exact legacy mapping, never arbitrary portal pages',()=>{
  const feed={id:'sheet-2ee07aff1d7a6cb7fecbde0e',platform:'mailru',url:'https://news.mail.ru/rss/'};
  assert.equal(media([feed],[post(feed)]),1);
  assert.equal(media([{...feed,url:'https://mail.ru/'}],[post(feed)]),1);
  const finance={...feed,id:'finance',url:'https://finance.mail.ru/'};
  assert.equal(media([finance],[post(finance)]),1);
  for(const url of ['https://mail.ru','https://my.mail.ru/user','https://finance.mail.ru/article/item/',
      'https://news.mail.ru.other.invalid/rss','https://news.mail.ru/rss/?target=other']){
    const other={...feed,url,id:'other'};
    assert.equal(media([other],[post(other)]),0,url);
    assert.equal(media([other],[post(feed,{source_id:other.id})]),0,url);
  }
});

test('official and government releases are not external newsroom reports even in RSS',()=>{
  const source={id:'press',platform:'rss',url:'https://example.org/press/'};
  for(const other of [
    {...source,origin:'dsns'},{...source,category:'government'},
    {...source,url:'https://kyiv.dsns.gov.ua/news/'},{...source,url:'https://mvs.gov.ua/news/'},
    {...source,url:'https://mchs.gov.ru/'},{...source,url:'https://kprf.ru/'}
  ])assert.equal(media([other],[post(other)]),0);
  assert.equal(media([source],[post(source,{origin:'dsns'})]),0);
  assert.equal(media([source],[post(source)]),0);
  assert.equal(media([{...source,category:'local_media'}],[post(source)]),1);
  const feed={...source,url:'https://www.ukrinform.ua/sitemap/last.xml',category:'syndication'};
  assert.equal(media([feed],[post(feed)]),1);
});
