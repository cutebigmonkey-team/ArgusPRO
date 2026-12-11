import test from 'node:test';
import assert from 'node:assert/strict';
import {directMentionDetector,hasDirectMention,hasUnitMention} from './dsns-mentions.mjs';

test('direct mentions include declensions, regional abbreviations, tags and original spacing',()=>{
  for(const value of ['За даними ГУ ДСНС у регіоні.', 'ГУДСНС інформує', 'ДСНСівці', 'Робота дснсників',
    'До ДСНСівців звернулися мешканці.', 'У Д.С.Н.С.', '#ДСНСУкраїни', '#ДСНС_України',
    '#ДСНСКиївщини', '#ГУ_ДСНС', '#ДСНС_Україна', 'За даними Держслужби з надзвичайних ситуацій',
    'Державної служби України із надзвичайних ситуацій', 'Державна служба\nз надзвичайних ситуацій',
    'Д\u200BСНС', 'ГУ\u00a0ДСНC', 'У Державній службі України з НС'])
    assert.equal(hasDirectMention(value),true,value);
});

test('Russian and English references distinguish the Ukrainian agency from foreign services',()=>{
  for(const value of ['По данным ГСЧС', 'Госслужба Украины по ЧС', 'Государственной службы Украины по чрезвычайным ситуациям',
    'Госслужба по чрезвычайным ситуациям Украины', 'МЧС Украины', 'Ukraine’s State Emergency Service',
    'State Emergency Service of Ukraine', "Ukraine's SES", 'Ukrainian DSNS', '#DSNS', 'DSNS Ukraine'])
    assert.equal(hasDirectMention(value),true,value);
  for(const value of ['ГСЧС России','МЧС РФ','МЧС в Украине','МЧС Беларуси', 'ДСНС Росії',
    'Emergency services in Ukraine','SES', 'SES Australia', 'The State Emergency Service of another country',
    'спасатели и пожарные', 'Госслужба по ЧС', 'Data source names (DSNs)', 'Держслужба з надзвичайних ситуацій Польщі'])
    assert.equal(hasDirectMention(value),false,value);
});

test('links require an exact public domain or account and do not donate wording from the URL',()=>{
  for(const value of ['Повідомляє @DSNS_telegram.', 'https://t.me/s/dsns_telegram/12345.',
    'https://x.com/sesu_ua/status/123', 'Джерело: dsns.gov.ua', 'https://region.dsns.gov.ua/news/123',
    'instagram.com/dsns_ukraine/', 't.me/dsns_telegram/23', 'facebook.com/dsns.gov.ua/posts/123'])
    assert.equal(hasDirectMention(value),true,value);
  for(const value of ['https://t.me/dsns_telegram_fake', 'https://t.me/dsns_telegram.extra',
    'https://dsns.gov.ua.evil.example', 'https://dsns.gov.ua@evil.example', 'https://foo-dsns.gov.ua',
    'https://example.org/?link=https://dsns.gov.ua', 'https://example.org/ДСНС',
    'name@dsns.gov.ua', 'mail@dsns_telegram', '@dsns_telegram_extra', '@dsns_telegram.fake'])
    assert.equal(hasDirectMention(value),false,value);
});

test('a registered local profile is matched only on its own platform or by exact handle',()=>{
  const check=directMentionDetector([
    {platform:'telegram',origin:'dsns',url:'https://t.me/dsns_test_region'},
    {platform:'instagram',origin:'general',url:'https://instagram.com/dsns_other'},
    {platform:'telegram',origin:'dsns',url:'https://instagram.com/dsns_wrong'},
    {platform:'telegram',origin:'dsns',url:'https://t.me/weather_test'},
  ]);
  assert.equal(check('Джерело: @dsns_test_region'),true);
  assert.equal(check('https://telegram.me/s/dsns_test_region/123'),true);
  assert.equal(hasDirectMention('https://t.me/dsns_test_region/123'),false);
  for(const value of ['https://instagram.com/dsns_test_region','@dsns_other','@dsns_wrong',
    'https://t.me/weather_test/1','@dsns_test_region2'])assert.equal(check(value),false,value);
});

test('explicit institutions and fire-rescue units can be reported separately from agency names',()=>{
  for(const value of ['3 ДПРЧ', 'Відділення 12-ДПРЗ', 'державної пожежно-рятувальної частини',
    'державного пожежно-рятувального загону', 'Укргідрометцентру', 'Український гідрометеорологічний центр',
    'ЛДУБЖД', 'НУЦЗ України', 'Національний університет цивільного захисту України']){
    assert.equal(hasUnitMention(value),true,value);
    assert.equal(hasDirectMention(value),false,value);
  }
  for(const value of [null, {}, '', 'ДСНСabc', 'псевдоДСНС', 'рятувальники', 'пожежа в Україні', 'вогнеборці',
    'Служба 101', 'пожежно-рятувальна частина', 'ГУ', 'РУ', '101', 'обласний гідрометцентр',
    'https://example.org/ЛДУБЖД','Гідрометцентр Росії','МНС','МВС України']){
    assert.equal(hasDirectMention(value),false,String(value));
    assert.equal(hasUnitMention(value),false,String(value));
  }
});
