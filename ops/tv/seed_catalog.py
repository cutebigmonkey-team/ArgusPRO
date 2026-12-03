"""Reproducible candidate registry. Playback sources require separate verification."""
import json
from pathlib import Path

GROUPS = {
 'Україна': ('Україна','uk','Українська', [
 ('suspilne','Суспільне Новини','https://suspilne.media/','SuspilneNews'),
 ('24tv','24 Канал','https://24tv.ua/online/24-kanal','24Channel'),
 ('espreso','Еспресо','https://espreso.tv/','EspresoTv'),
 ('5kanal','5 канал','https://www.5.ua/live','5channel'),
 ('kyiv24','Київ24','https://tv.kyiv24.news/','Kyiv24Live'),
 ('priamyi','Прямий','https://prm.ua/online/','Priamyi'),
 ('freedom','FREEДОМ','https://uatv.ua/','FREEDOM_TV'),
 ('myukraine','Ми — Україна','https://weukraine.tv/','weukrainetv')]),
 'Росія': ('Росія','ru','Російська', [
 ('russia24','Россия 24','https://smotrim.ru/channel/21',''),
 ('russia1','Россия 1','https://smotrim.ru/channel/1',''),
 ('1tv','Первый канал','https://www.1tv.ru/live',''),
 ('ntv','НТВ','https://www.ntv.ru/air/',''),
 ('rentv','РЕН ТВ','https://ren.tv/live',''),
 ('rbc','РБК','https://tv.rbc.ru/',''),
 ('moscow24','Москва 24','https://www.m24.ru/live',''),
 ('rt','RT','https://www.rt.com/on-air/','')]),
 'Європа': ('','en','Англійська', [
 ('bbc','BBC News','https://www.bbc.com/watch-live-news/','BBCNews','Велика Британія'),
 ('sky','Sky News','https://news.sky.com/watch-live','SkyNews','Велика Британія'),
 ('euronews','Euronews','https://www.euronews.com/live','euronews','Франція'),
 ('dw','Deutsche Welle','https://www.dw.com/en/live-tv/channel-english','dwnews','Німеччина'),
 ('france24','France 24','https://www.france24.com/en/live','France24_en','Франція'),
 ('bfmtv','BFMTV','https://www.bfmtv.com/en-direct/','BFMTV','Франція','fr','Французька'),
 ('tvp','TVP Info','https://www.tvp.info/na-zywo','tvpinfo','Польща','pl','Польська'),
 ('rai','Rai News 24','https://www.rainews.it/notiziari/rainews24','rainews','Італія','it','Італійська')]),
 'США': ('США','en','Англійська', [
 ('abc','ABC News Live','https://abcnews.go.com/Live','ABCNews'),
 ('cbs','CBS News 24/7','https://www.cbsnews.com/live/','CBSNews'),
 ('nbc','NBC News NOW','https://www.nbcnews.com/now','NBCNews'),
 ('cnn','CNN','https://www.cnn.com/live-tv','CNN'),
 ('bloomberg','Bloomberg TV','https://www.bloomberg.com/live','markets'),
 ('cnbc','CNBC','https://www.cnbc.com/live-tv/','CNBC'),
 ('livenow','LiveNOW from FOX','https://www.livenowfox.com/live','LiveNOWfromFOX')]),
 'Китай': ('Китай','zh','Китайська', [
 ('cgtn','CGTN','https://www.cgtn.com/tv','cgtn','Китай','en','Англійська'),
 ('cctv13','CCTV-13','https://tv.cctv.com/live/cctv13/',''),
 ('phoenix','Phoenix TV','https://phtv.ifeng.com/','')]),
 'Індія': ('Індія','en','Англійська', [
 ('ndtv','NDTV','https://www.ndtv.com/live','NDTV'),
 ('wion','WION','https://www.wionews.com/live-tv','WION'),
 ('indiatoday','India Today','https://www.indiatoday.in/livetv','indiatoday'),
 ('timesnow','Times Now','https://www.timesnownews.com/live-tv','TimesNow'),
 ('news18','News18','https://www.news18.com/livetv/','cnnnews18'),
 ('republic','Republic TV','https://www.republicworld.com/livetv','RepublicWorld')]),
 'Японія': ('Японія','ja','Японська', [
 ('nhkworld','NHK World-Japan','https://www3.nhk.or.jp/nhkworld/en/live/','NHKWORLDJAPAN','Японія','en','Англійська'),
 ('nhk','NHK News','https://www3.nhk.or.jp/news/',''),
 ('ntvnews','NTV News','https://news.ntv.co.jp/','ntv_news'),
 ('tbs','TBS NEWS DIG','https://newsdig.tbs.co.jp/','tbsnewsdig')]),
 'Африка': ('','en','Англійська', [
 ('africanews','Africanews','https://www.africanews.com/live/','africanews','Республіка Конго'),
 ('sabc','SABC News','https://www.sabcnews.com/','sabcnews','ПАР'),
 ('channels','Channels Television','https://www.channelstv.com/live/','ChannelsTelevision','Нігерія'),
 ('enca','eNCA','https://www.enca.com/','encanews','ПАР'),
 ('ntvkenya','NTV Kenya','https://ntvkenya.co.ke/live/','NTVKenya','Кенія'),
 ('citizen','Citizen TV','https://www.citizen.digital/tv','citizentvkenya','Кенія','sw','Суахілі / англійська')]),
 'Бразилія': ('Бразилія','pt','Португальська', [
 ('globonews','GloboNews','https://g1.globo.com/globonews/',''),
 ('cnnbrasil','CNN Brasil','https://www.cnnbrasil.com.br/ao-vivo/','CNNbrasil'),
 ('bandnews','BandNews TV','https://www.band.com.br/bandnews','BandNewsTV'),
 ('record','Record News','https://record.r7.com/record-news/','recordnews'),
 ('jovempan','Jovem Pan News','https://jovempan.com.br/','jovempannews'),
 ('tvbrasil','TV Brasil','https://tvbrasil.ebc.com.br/','tvbrasil')]),
 'Міжнародні': ('','en','Англійська', [
 ('aljazeera','Al Jazeera English','https://www.aljazeera.com/video/live','aljazeeraenglish','Катар'),
 ('trt','TRT World','https://www.trtworld.com/live','trtworld','Туреччина')])
}
def seed():
 rows=[]
 for region,(country,lang,language,items) in GROUPS.items():
  for item in items:
   id,name,url,handle,*extra=item
   rows.append(dict(id=id,name=name,region=region,country=extra[0] if extra else country,
    language=extra[2] if len(extra)>2 else language,languageCode=extra[1] if len(extra)>1 else lang,
    officialUrl=url,candidateHandle=handle,sources=[],status='UNKNOWN',
    reason='Вбудоване джерело ще не перевірено',processingAllowed=False))
 return {'format':'argus-tv-catalog-v1','channels':rows}
if __name__=='__main__':
 target=Path(__file__).resolve().parents[2]/'frontend/cloud/tv-catalog.json'
 target.write_text(json.dumps(seed(),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
