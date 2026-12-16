import {defaults,validatePreferences,formatDate,matchingPosts,tabs,profileDisplayName} from './preferences.mjs';
import {createDevicePush,createMobilePushPrompt} from './web-push.mjs';
import {helpArticles} from './help.mjs';
import {platformLabel} from './catalog.mjs';
import {interfaceEnglish} from './interface-language.mjs';
const el=(tag,text='',cls='')=>{const n=document.createElement(tag);n.textContent=text;n.className=cls;return n;};
const labels=['Всі пости','ДСНС ресурси','Джерела','Ключові слова','Аналітика','Коментарі','Карти','Телебачення','ARGUS_AI','Аналітична довідка','Сповіщення','Налаштування'];
const english=['All posts','DSNS resources','Sources','Keywords','Analytics','Comments','Maps','Television','ARGUS_AI','Analytical reports','Notifications','Settings'];
const dictionary=Object.fromEntries([...labels.map((v,i)=>[v,english[i]]),
  ['Персоналізація','Personalization'],['Профіль','Profile'],['Довідка','Help'],['Вийти','Sign out'],['Пости','Posts'],
  ['Період публікації','Publication period'],['Закрити','Close'],
  ['Попередній місяць','Previous month'],['Наступний місяць','Next month'],
  ['Оновити','Refresh'],['Завантаження…','Loading…'],['Згенерувати довідку','Generate report'],['Фільтри','Filters'],
  ['Усі платформи','All platforms'],['Усі регіони','All regions'],['Усі джерела','All sources'],['Застосувати','Apply'],
  ['Скасувати','Cancel'],['Зберегти','Save'],['Скинути','Reset'],['Пошук','Search'],['Попередня','Previous'],['Наступна','Next'],
  ['Пошук за текстом публікації...','Search publication text...'],['Оберіть період','Select period'],['Додати джерело','Add source'],
  ['Назва','Name'],['Платформа','Platform'],['Регіон','Region'],['Статус','Status'],['Активні','Active'],['Неактивні','Inactive']]);

export function createControlCenter(drive,{onChange=()=>{},getSnapshot=()=>null}={}) {
  const devicePush=createDevicePush(drive.devicePushRequest);
  const mobilePush=createMobilePushPrompt(devicePush);
  let preferences=defaults(),version=null,identity=null,epoch=0,observer=null,pageEpoch=0,system=null;
  let deliveredAt=0,seenErrors=new Set(),noticeQueue=[],timer=null,audioContext=null,saving=false;
  const t=(uk,en)=>preferences.language==='en'?en:uk;
  const tr=text=>preferences.language==='en'?(dictionary[text]||interfaceEnglish[text]||text):text;
  const button=(text,action)=>{const b=el('button',text,'btn btn--secondary');b.type='button';b.onclick=action;return b;};
  const link=(text,href)=>{const a=el('a',text,'btn btn--secondary');a.href=href;return a;};
  const standaloneLink=(text,href)=>{
    const a=link(text+' · '+t('нова вкладка','new tab'),href);
    a.target='_blank';a.rel='noopener noreferrer';return a;
  };
  function field(parent,title,value,options=null,type='text') {
    const label=el('label','','control-field');label.append(el('span',title));
    const input=el(options?'select':'input');
    input.setAttribute('aria-label',title);
    if(options)for(const option of options){const [v,n]=Array.isArray(option)?option:[option,option];input.add(new Option(n,String(v)));}
    else input.type=type;
    if(type==='checkbox')input.checked=value;else input.value=String(value??'');
    if(type==='checkbox'){label.classList.add('control-field--check');}
    label.append(input);parent.append(label);return input;
  }
  function apply() {
    const p=preferences,html=document.documentElement;
    html.classList.toggle('dark',p.theme==='dark'||p.theme==='system'&&matchMedia('(prefers-color-scheme: dark)').matches);
    html.lang=p.language;html.dataset.density=p.density;html.dataset.images=p.images;html.dataset.videos=p.videos;html.dataset.previews=p.previews;
    html.style.setProperty('--blue-600',p.accent);html.style.setProperty('--blue-500',p.accent);
    html.style.setProperty('--blue-700',p.accent);html.style.setProperty('--blue-50','color-mix(in srgb, '+p.accent+' 10%, white)');
    html.style.setProperty('--argus-font-size',p.fontSize+'px');
    decorate();
  }
  function decorate() {
    if(!identity)return;
    const toggle=document.querySelector('.theme-switch');if(toggle){toggle.classList.toggle('theme-switch--on',document.documentElement.classList.contains('dark'));toggle.setAttribute('aria-label',t('Змінити тему','Change theme'));}
    const name=document.querySelector('.sidebar__user-name'),role=document.querySelector('.sidebar__user-role'),avatar=document.querySelector('.sidebar__avatar');
    const display=profileDisplayName(identity,preferences,t('Обліковий запис ARGUS','ARGUS account'));
    if(name&&name.textContent!==display)name.textContent=display;
    if(name&&name.title!==display)name.title=display;
    const showMailbox=identity.provider==='password' && display===identity.emailAddress;
    if(name)name.classList.toggle('sidebar__user-name--mailbox',showMailbox);
    const email=showMailbox?'':identity.emailAddress||'';
    if(role&&role.textContent!==email)role.textContent=email;
    if(role&&role.title!==email)role.title=email;
    const src=preferences.avatar||identity.photoLink;
    if(avatar&&src&&avatar.querySelector('img')?.getAttribute('src')!==src){const img=el('img');img.src=src;img.alt='';img.referrerPolicy='no-referrer';avatar.replaceChildren(img);}
    if(avatar&&!src){const initials=String(display||'ARGUS').trim().split(/\s+/).slice(0,2).map(word=>Array.from(word)[0]||'').join('').toLocaleUpperCase();if(avatar.textContent!==initials||avatar.querySelector('img'))avatar.textContent=initials;}
    for(const a of document.querySelectorAll('.sidebar__nav a')) {
      const i=preferences.tabOrder.indexOf(a.getAttribute('href')?.replace(/^#/,''));
      if(i>=0&&a.style.order!==String(i))a.style.order=i;
    }
  }
  const media=matchMedia('(prefers-color-scheme: dark)');media.addEventListener('change',()=>{if(identity)apply();});
  document.addEventListener('pointerdown',()=>{if(identity&&preferences.notifications.sound){try{audioContext||=new AudioContext();void audioContext.resume();}catch{}}});
  async function load() {
    const current=++epoch;
    const [user,saved]=await Promise.all([drive.readIdentity(),drive.readPreferences()]);
    if(current!==epoch)return;
    identity=user;preferences=saved.value;version=saved.version;
    if(version===null){const theme=localStorage.getItem('argus-theme');if(['dark','light'].includes(theme))preferences.theme=theme;}
    apply();
    observer?.disconnect();observer=new MutationObserver(records=>{
      // A feed redraw or map update doesn't need to re-sort the sidebar.
      const chrome='.sidebar,.sidebar__nav,.sidebar__user-button,.theme-switch';
      if(records.some(record=>[...record.addedNodes].some(node=>node.nodeType===1 &&
        (node.matches(chrome)||node.querySelector(chrome)))))decorate();
    });
    observer.observe(document.getElementById('app-root'),{childList:true,subtree:true});
    timer=setInterval(flushNotifications,1000);
    if(globalThis.location?.hash!=='#/notifications')void mobilePush.offer({eligible:identity?.provider==='password',language:preferences.language}).catch(()=>{});
    return user;
  }
  function clear({revokeDevicePush=false}={}) {
    mobilePush.close();
    if(revokeDevicePush)void devicePush.revokeOnLogout();
    epoch++;pageEpoch++;observer?.disconnect();observer=null;clearInterval(timer);timer=null;
    identity=null;preferences=defaults();version=null;system=null;seenErrors.clear();noticeQueue=[];deliveredAt=0;
    audioContext?.close();audioContext=null;apply();
  }
  async function save(value,status,submit) {
    if(saving)return;saving=true;
    const current=epoch;submit.disabled=true;status.removeAttribute('role');status.textContent=t('Збереження…','Saving…');
    try {
      const result=await drive.savePreferences(validatePreferences(value),version);
      if(current!==epoch)return;
      const languageChanged=preferences.language!==result.value.language;
      preferences=result.value;version=result.version;apply();onChange();
      status.textContent=identity.provider==='password'
        ?t('Збережено в цьому браузері.','Saved in this browser.')
        :t('Збережено у вашому приватному Drive.','Saved in your private Drive.');
      if(languageChanged){document.getElementById('cloud-status').textContent=status.textContent;window.dispatchEvent(new PopStateEvent('popstate'));}
    }catch(error){if(current===epoch){status.role='alert';status.textContent=error.message;}}
    finally{saving=false;submit.disabled=false;}
  }
  function personal(main,profile=false) {
    const nav=main.previousElementSibling;
    if(nav?.matches('nav'))nav.classList.add('control-personal-nav');
    const p=structuredClone(preferences),form=el('form','','settings-card'),grid=el('div','','control-grid');form.append(grid);main.append(form);
    const fields={};
    form.classList.add('control-personal');
    let imagePending=false;
    if(profile) {
      form.classList.add('control-personal-profile');
      const password=identity.provider==='password';
      const display=profileDisplayName(identity,p,t('Обліковий запис ARGUS','ARGUS account'));
      const header=el('div','','control-personal-identity');
      const image=el('img','','control-avatar');
      image.alt=t('Аватар','Avatar');image.referrerPolicy='no-referrer';
      const initials=el('span',Array.from(display)[0].toLocaleUpperCase(),'control-personal-initial');
      initials.setAttribute('aria-hidden','true');
      const caption=el('div');
      caption.append(el('p',[display,display===identity.emailAddress?'':identity.emailAddress].filter(Boolean).join(' · ')),
        el('span',password?t('Вхід за електронною адресою та паролем','Email and password'):t('Вхід через Google','Google sign-in'),'control-muted'));
      header.append(image,initials,caption);
      form.prepend(header);
      fields.name=field(grid,t('Ім’я в ARGUS','ARGUS display name'),p.name);fields.name.maxLength=100;
      fields.name.placeholder=profileDisplayName(identity,{},'');
      const upload=field(grid,t('Аватар: PNG, JPEG або WebP до 8 КБ','Avatar: PNG, JPEG or WebP up to 8 KB'),'',null,'file');
      upload.accept='image/png,image/jpeg,image/webp';
      const choose=t('Вибрати зображення','Choose image');
      const filename=el('span',choose,'control-personal-filename');
      upload.setAttribute('aria-label',choose+' · '+upload.getAttribute('aria-label'));
      filename.setAttribute('aria-hidden','true');
      upload.parentElement.classList.add('control-personal-upload');
      upload.parentElement.append(filename);
      let imageRevision=0;
      const clearImage=button(t('Прибрати власний аватар','Remove custom avatar'),()=>{
        ++imageRevision;
        p.avatar='';upload.value='';filename.textContent=choose;imagePending=false;
        status.removeAttribute('role');
        showAvatar();
        status.textContent=t('Щоб прибрати аватар, збережіть зміни.','Save to remove the avatar.');
        upload.focus();
      });
      const showAvatar=()=>{
        const src=p.avatar||identity.photoLink;
        image.hidden=!src;initials.hidden=!!src;
        clearImage.disabled=!p.avatar&&!imagePending;
        if(src)image.src=src;else image.removeAttribute('src');
      };
      image.onerror=()=>{image.hidden=true;initials.hidden=false;};
      upload.onchange=async()=>{
        const file=upload.files[0];if(!file)return;
        const revision=++imageRevision;
        const fail=()=>{
          imagePending=false;upload.value='';filename.textContent=choose;showAvatar();
          status.role='alert';
          status.textContent=t('Завеликий або непідтримуваний файл.','File too large or unsupported.');
        };
        if(file.size>8000||!['image/png','image/jpeg','image/webp'].includes(file.type))return fail();
        imagePending=true;clearImage.disabled=false;status.removeAttribute('role');
        status.textContent=t('Перевіряємо зображення…','Checking image…');
        const reader=new FileReader();
        reader.onerror=()=>{if(revision===imageRevision)fail();};
        reader.onload=async()=>{
          const preview=new Image();
          preview.src=String(reader.result);
          try{await preview.decode();}
          catch{if(revision===imageRevision)fail();return;}
          if(revision!==imageRevision||!form.isConnected)return;
          imagePending=false;p.avatar=preview.src;filename.textContent=file.name;showAvatar();
          status.textContent=t('Перегляньте аватар і збережіть зміни.','Check the preview and save your changes.');
        };
        reader.readAsDataURL(file);
      };
      showAvatar();
      const options=el('div','','control-personal-options');
      if(password)options.append(el('p',t('Ім’я й аватар зберігаються в цьому браузері. Адреса для входу залишиться без змін.','Your display name and avatar are saved in this browser. Your sign-in address stays the same.'),'control-muted'));
      else options.append(standaloneLink(t('Захист облікового запису Google','Google account security'),'https://myaccount.google.com/security'),
        standaloneLink(t('Активні сеанси Google','Active Google sessions'),'https://myaccount.google.com/device-activity'));
      options.append(clearImage);form.append(options);
    } else {
      grid.remove();
      const group=(title,description)=>{
        const section=el('section','','control-preference-group');
        section.append(el('h2',title),el('p',description,'control-muted'));
        const groupGrid=el('div','','control-grid');
        section.append(groupGrid);form.append(section);return groupGrid;
      };
      const appearance=group(t('Інтерфейс','Interface'),t('Зовнішній вигляд і мова робочого простору.','Workspace appearance and language.'));
      const feed=group(t('Стрічка й медіа','Feed and media'),t('Частота оновлення, обсяг сторінки й відображення матеріалів.','Refresh cadence, page size and media visibility.'));
      const region=group(t('Дата й навігація','Date and navigation'),t('Часова зона та сторінка, з якої починається робота.','Time zone and the first page you open.'));
      fields.theme=field(appearance,t('Тема','Theme'),p.theme,[['system',t('Системна','System')],['light',t('Світла','Light')],['dark',t('Темна','Dark')]]);
      fields.accent=field(appearance,t('Акцентний колір','Accent colour'),p.accent,null,'color');
      const code=el('span',p.accent.toUpperCase(),'control-personal-hex');
      fields.accent.parentElement.append(code);
      fields.accent.oninput=()=>{code.textContent=fields.accent.value.toUpperCase();};
      fields.language=field(appearance,t('Мова','Language'),p.language,[['uk','Українська'],['en','English']]);
      fields.fontSize=field(appearance,t('Розмір шрифту','Font size'),p.fontSize,[12,14,16,18]);
      fields.density=field(feed,t('Щільність стрічки','Feed density'),p.density,[['standard',t('Стандартна','Standard')],['compact',t('Компактна','Compact')]]);
      fields.pageSize=field(feed,t('Публікацій на сторінці','Posts per page'),p.pageSize,[10,20,50,100]);
      fields.refreshSeconds=field(feed,t('Оновлення стрічки, секунд','Feed refresh, seconds'),p.refreshSeconds,[7,15,30,60]);
      fields.feedKeyword=field(feed,t('Постійний фільтр стрічки','Persistent feed keyword'),p.feedKeyword);fields.feedKeyword.maxLength=200;
      fields.feedKeyword.placeholder=t('Усі публікації','All publications');
      const media=el('div','','control-personal-media');
      feed.append(media);
      for(const [key,uk,en] of [['images','Зображення','Images'],['videos','Відео','Video'],['previews','Текстові прев’ю','Text previews']])fields[key]=field(media,t(uk,en),p[key],null,'checkbox');
      fields.startPage=field(region,t('Стартова сторінка','Start page'),p.startPage,tabs.map((v,i)=>[v,t(labels[i],english[i])]));
      fields.timezone=field(region,t('Часова зона IANA','IANA time zone'),p.timezone);fields.timezone.setAttribute('list','argus-timezones');
      const zones=el('datalist');zones.id='argus-timezones';for(const z of ['Europe/Kyiv','Europe/London','UTC','America/New_York','Asia/Tokyo'])zones.append(new Option(z,z));region.append(zones);
      fields.dateFormat=field(region,t('Формат дати','Date format'),p.dateFormat,[['short',t('Короткий','Short')],['long',t('Повний','Long')],['iso','ISO']]);
      const zonePreview=el('p','','control-muted control-personal-preview');
      zonePreview.id='personal-time-preview';
      fields.timezone.setAttribute('aria-describedby',zonePreview.id);
      zonePreview.setAttribute('role','status');
      const previewDate=()=>{
        const timezone=fields.timezone.value.trim();
        try{
          const formatted=formatDate(new Date(),{...p,timezone,dateFormat:fields.dateFormat.value});
          zonePreview.textContent=t('Приклад відображення','Preview')+' · '+formatted+' · '+timezone;
          fields.timezone.removeAttribute('aria-invalid');
        }catch{
          fields.timezone.setAttribute('aria-invalid','true');
          zonePreview.textContent=t('Оберіть часовий пояс зі списку або введіть назву IANA, наприклад Europe/Kyiv.','Choose a time zone or enter an IANA name such as Europe/Kyiv.');
        }
      };
      fields.timezone.onchange=fields.dateFormat.onchange=previewDate;
      region.append(zonePreview);previewDate();
      const order=el('details','','control-tab-order');
      order.append(el('summary',t('Порядок вкладок у групах меню','Tab order within menu groups')));form.append(order);
      const drawOrder=focus=>{
        order.querySelectorAll('.control-order').forEach(n=>n.remove());
        p.tabOrder.forEach((path,i)=>{
          const row=el('div','','control-order');
          const name=t(labels[tabs.indexOf(path)],english[tabs.indexOf(path)]);
          row.append(el('span',name));
          for(const [delta,mark] of [[-1,'↑'],[1,'↓']]){
            const next=i+delta;
            const b=button(mark,()=>{
              [p.tabOrder[i],p.tabOrder[next]]=[p.tabOrder[next],p.tabOrder[i]];
              drawOrder({path,delta:next===0||next===p.tabOrder.length-1?-delta:delta});
              status.textContent=name+' · '+(next+1)+' / '+p.tabOrder.length;
            });
            b.disabled=next<0||next>=p.tabOrder.length;
            b.setAttribute('aria-label',mark+' '+name);
            b.title=(delta<0?t('Перемістити вище','Move up'):t('Перемістити нижче','Move down'))+' · '+name;
            row.append(b);
          }
          order.append(row);
          if(focus?.path===path)row.children[focus.delta===-1?1:2].focus();
        });
      };
      drawOrder();
    }
    const status=el('p','','control-status');status.setAttribute('aria-live','polite');const actions=el('div','','control-actions');
    const submit=button(t('Зберегти','Save'),null);submit.type='submit';submit.classList.add('control-save');actions.append(submit);
    if(!profile)actions.append(button(t('Відновити стандартні параметри','Restore defaults'),async()=>{
      if(confirm(t('Відновити параметри інтерфейсу? Профіль і сповіщення збережуться.','Restore interface defaults? Profile and notifications will be preserved.'))){await save({...defaults(),name:p.name,avatar:p.avatar,notifications:p.notifications},status,submit);if(status.role!=='alert')personalReload(main);}
    }));
    if(profile){
      const exit=button(t('Вийти з ARGUS','Sign out of ARGUS'),()=>{
        document.getElementById('cloud-logout')?.click();
      });
      actions.append(exit);
    }
    form.append(actions,status);
    form.onsubmit=async event=>{
      event.preventDefault();
      if(imagePending)return;
      if(fields.timezone){
        fields.timezone.value=fields.timezone.value.trim();
        fields.timezone.onchange();
        if(fields.timezone.getAttribute('aria-invalid')==='true'){fields.timezone.focus();return;}
      }
      for(const [key,input] of Object.entries(fields)){
        p[key]=input.type==='checkbox'?input.checked:['fontSize','pageSize','refreshSeconds'].includes(key)?Number(input.value):input.value;
      }
      await save(p,status,submit);
      if(profile && form.isConnected && status.role!=='alert'){
        const current=profileDisplayName(identity,p,t('Обліковий запис ARGUS','ARGUS account'));
        form.querySelector('.control-personal-identity p').textContent=[current,current===identity.emailAddress?'':identity.emailAddress].filter(Boolean).join(' · ');
        form.querySelector('.control-personal-initial').textContent=Array.from(current)[0].toLocaleUpperCase();
      }
    };
  }
  function personalReload(main){main.replaceChildren();personal(main);}
  function notificationForm(main) {
    const cards=el('div','','control-notifications');
    main.append(cards);
    const background=el('section','','settings-card control-notifications-card');
    const title=el('h2',t('Сповіщення на пристрої','Device notifications'));
    const description=el('p',t('Після підключення сповіщення надходитимуть, навіть коли ARGUS закрито. На екрані блокування текст публікацій приховано.','Connected devices receive notifications even when ARGUS is closed. Post content stays off the lock screen.'));
    const status=el('p','','control-push-status');
    status.setAttribute('role','status');status.setAttribute('aria-live','polite');
    const action=button('',async()=>{
      const previous=devicePush.state();
      action.disabled=true;
      status.textContent=t('Зачекайте…','Please wait…');
      try {
        const next=previous==='ready'?await devicePush.enable(preferences.language):
          ['active','revoke_error'].includes(previous)?await devicePush.disable():await inspect();
        paint(next);
      } catch {paint('error');}
    });
    const actions=el('div','','control-actions');actions.append(action);
    background.append(title,description,status,actions);cards.append(background);
    function paint(state) {
      if(!background.isConnected)return;
      const texts={
        checking:t('Перевіряю цей пристрій…','Checking this device…'),
        account:t('Фонові сповіщення підключаються через вхід за електронною адресою та паролем.','Background notifications require email and password sign-in.'),
        install:t('На iPhone/iPad з iOS/iPadOS 16.4+: додайте ARGUS на Початковий екран і відкрийте з іконки.','On iOS/iPadOS 16.4+, add ARGUS to the Home Screen and open its icon.'),
        unsupported:t('Цей браузер не підтримує фонові сповіщення.','This browser does not support background Web Push.'),
        worker:t('Модуль сповіщень ще готується. Оновіть сторінку або перевірте знову.','Notification support is still loading. Reload or check again.'),
        denied:t('Дозвіл вимкнено. Змініть його в налаштуваннях браузера або пристрою.','Permission is blocked. Change it in browser or device settings.'),
        server:t('Сервер фонових сповіщень ще не підключено.','The background notification service is not connected.'),
        ready:t('Можна підключити цей пристрій.','This device can be connected.'),
        active:t('Сервер підтвердив підписку цього пристрою.','The server confirmed this device subscription.'),
        revoke_error:t('Сервер не підтвердив відключення. Спробуйте знову або вимкніть дозвіл у налаштуваннях пристрою.','The server did not confirm removal. Try again or disable notifications in device settings.'),
        error:t('Не вдалося підтвердити підписку. Спробуйте ще раз.','The subscription could not be confirmed. Try again.'),
      };
      status.dataset.state=state;status.textContent=texts[state]||texts.checking;
      action.textContent=state==='ready'?t('Увімкнути на цьому пристрої','Enable on this device'):
        ['active','revoke_error'].includes(state)?t('Вимкнути на цьому пристрої','Disable on this device'):t('Перевірити знову','Check again');
      action.disabled=state==='checking';
      action.hidden=['account','install','unsupported'].includes(state);
    }
    const inspect=()=>devicePush.check({eligible:identity?.provider==='password'});
    paint('checking');void inspect().then(paint,()=>paint('error'));

    const form=el('form','','settings-card control-notifications-card'),grid=el('div','','control-grid');
    const switches=el('div','','control-grid notification-switches');
    const hint=el('p',t('Якщо заповнено обидва списки, потрібен збіг у кожному. Можна вказати до 50 значень по 200 символів у кожному списку.','When both lists are filled, each must have a match. Each list allows 50 entries of up to 200 characters.'),'notification-hint');
    hint.id='notification-filters-hint';
    form.append(el('h2',t('У відкритому ARGUS','While ARGUS is open')),
      el('p',t('Ці правила діють лише у відкритій стрічці. Фонові сповіщення налаштовуються окремо.','These rules only apply to the open feed. Background notifications are independent.')),switches,
      el('h3',t('Фільтри публікацій','Publication filters')),hint,grid);
    cards.append(form);
    const n=preferences.notifications,fields={};
    for(const [key,uk,en] of [['enabled','Нові публікації','New publications'],['errors','Помилки колекторів','Collector errors'],['sound','Звуковий сигнал','Sound'],['push','Сповіщення браузера','Browser notifications']])fields[key]=field(switches,t(uk,en),n[key],null,'checkbox');
    fields.keywords=field(grid,t('Ключові слова через кому','Keywords separated by commas'),n.keywords.join(', '));
    fields.sources=field(grid,t('ID джерел через кому','Source IDs separated by commas'),n.sources.join(', '));
    fields.keywords.placeholder=t('Без обмежень','No restrictions');
    fields.sources.placeholder=t('Усі джерела','All sources');
    const entries=f=>f.value.split(',').map(v=>v.trim()).filter(Boolean);
    const invalid=values=>values.length>50||values.some(v=>v.length>200);
    for (const f of [fields.keywords,fields.sources]) {
      const count=el('span','','notification-count');
      count.id=f===fields.keywords?'notification-keyword-count':'notification-source-count';
      f.parentElement.classList.add('notification-filter');
      f.parentElement.append(count);
      f.setAttribute('aria-describedby',hint.id+' '+count.id);
      f.oninput=()=>{
        const values=entries(f);
        if(invalid(values))f.setAttribute('aria-invalid','true');
        else f.removeAttribute('aria-invalid');
        count.textContent=values.length+' / 50';
      };
      f.oninput();
    }
    fields.frequency=field(grid,t('Мінімальний інтервал','Minimum interval'),n.frequency,
      [[0,t('Одразу','Immediately')],[30,t('30 секунд','30 seconds')],[60,t('1 хвилина','1 minute')],[300,t('5 хвилин','5 minutes')],[900,t('15 хвилин','15 minutes')]]);
    fields.priority=field(grid,t('Пріоритет','Priority'),n.priority,[['all',t('Усі','All')],['critical',t('Лише підтверджені критичні','Verified critical only')]]);
    const saveStatus=el('p','','control-status');saveStatus.setAttribute('aria-live','polite');
    const permission=button(t('Надати дозвіл браузера','Allow browser notifications'),async()=>{
      permission.disabled=true;
      saveStatus.removeAttribute('role');
      try {
        const granted=await globalThis.Notification.requestPermission();
        saveStatus.textContent=granted==='granted'?t('Дозвіл надано.','Permission granted.'):
          granted==='denied'?t('Дозвіл заблоковано. Змініть його в налаштуваннях браузера.','Permission is blocked. Change your browser settings.'):
            t('Дозвіл не надано.','No permission granted.');
      }catch {saveStatus.textContent=t('Браузер не надав дозволу на сповіщення.','The browser did not grant permission.');}
      finally{permission.disabled=false;}
    });
    const soundError=t('Не вдалося відтворити звук. Перевірте налаштування браузера.','Could not play audio. Check your browser settings.');
    const sound=button(t('Перевірити звук','Test sound'),()=>{
      saveStatus.removeAttribute('role');
      try{beep();saveStatus.textContent=t('Сигнал надіслано аудіопристрою.','Signal sent to the audio device.');}
      catch{saveStatus.role='alert';saveStatus.textContent=soundError;}
    });
    const submit=el('button',t('Зберегти','Save'),'btn btn--primary');
    submit.type='submit';
    const localActions=el('div','','control-actions');localActions.append(permission,sound,submit);form.append(localActions,saveStatus);
    form.onsubmit=async e=>{
      e.preventDefault();
      if(saving)return;
      const next={};
      for(const [key,f] of Object.entries(fields)) {
        if(key==='keywords'||key==='sources'){
          const values=entries(f);
          if(invalid(values)){
            f.setAttribute('aria-invalid','true');
            saveStatus.role='alert';
            saveStatus.textContent=t('Укажіть до 50 значень, кожне до 200 символів.','Use up to 50 entries of at most 200 characters each.');
            f.focus();
            return;
          }
          next[key]=values;
        }else next[key]=f.type==='checkbox'?f.checked:key==='frequency'?Number(f.value):f.value;
      }
      if(next.push&&globalThis.Notification?.permission!=='granted'){
        saveStatus.role='alert';
        saveStatus.textContent=globalThis.Notification
          ?t('Спершу надайте браузеру дозвіл на сповіщення.','Grant browser permission first.')
          :t('Браузер не підтримує сповіщення. Зніміть позначку «Сповіщення браузера».','Notifications are unavailable. Uncheck “Browser notifications”.');
        (globalThis.Notification?permission:fields.push).focus();
        return;
      }
      let soundFailed=false;
      if(next.sound)try{beep();}catch{soundFailed=true;}
      await save({...preferences,notifications:next},saveStatus,submit);
      if(soundFailed && saveStatus.role!=='alert')saveStatus.textContent+=' '+soundError;
    };
  }
  function beep(){audioContext||=new AudioContext();void audioContext.resume();const o=audioContext.createOscillator(),g=audioContext.createGain();g.gain.value=.08;o.connect(g);g.connect(audioContext.destination);o.start();o.stop(audioContext.currentTime+.15);}
  function flushNotifications() {
    if(!identity||!noticeQueue.length||Date.now()-deliveredAt<preferences.notifications.frequency*1000)return;
    const count=noticeQueue.length;noticeQueue=[];deliveredAt=Date.now();
    const text=t('Нових сповіщень: ','New notifications: ')+count;
    const badge=document.getElementById('cloud-alerts');if(badge){badge.hidden=false;badge.textContent=text;}
    if(preferences.notifications.sound){try{beep();}catch{}}
    if(preferences.notifications.push&&globalThis.Notification?.permission==='granted')
      void foregroundNotice(text,epoch);
  }
  async function foregroundNotice(text,current) {
    if(document.visibilityState!=='visible'||document.hasFocus?.()===false)return;
    try {
      // A device with a background subscription must not show duplicate
      // desktop alerts based on the foreground archive poll.
      const registration=await globalThis.navigator?.serviceWorker?.getRegistration('/');
      if(await registration?.pushManager?.getSubscription()||current!==epoch)return;
      if(registration?.showNotification)await registration.showNotification('ARGUS',{body:text,tag:'argus-foreground-updates'});
      else new globalThis.Notification('ARGUS',{body:text,tag:'argus-foreground-updates'});
    } catch {/* In-app badge remains available even without a system permission. */}
  }
  function observePosts(posts){noticeQueue.push(...matchingPosts(posts,preferences.notifications).map(p=>p.id));flushNotifications();}
  function observeErrors(report) {
    const rows=report?.sources||Object.entries(report?.live?.sources||{}).map(([id,r])=>({id,last_checked_at:r.checked,status:r.status,failures:r.status&&!['ok','no_new_posts','no_public_posts'].includes(r.status)?1:0}));
    for(const r of rows){const key=r.id+':'+r.last_checked_at+':'+r.status;if(r.failures>0&&!seenErrors.has(key)&&preferences.notifications.errors)noticeQueue.push(key);seenErrors.add(key);}
    if(seenErrors.size>10000)seenErrors=new Set([...seenErrors].slice(-5000));flushNotifications();
  }
  async function command(action,patch,status,submit) {
    const current=epoch,revision=system.revision;submit.disabled=true;status.role='status';
    try {
      const id=await drive.submitControl({action,revision,...(patch?{patch}:{})});
      status.textContent=t('Команда збережена. Очікує застосування worker; це ще не успішна зміна.','Command saved. Waiting for the worker; the change is not applied yet.');
      for(let i=0;i<30&&current===epoch&&status.isConnected;i++) {
        await new Promise(r=>setTimeout(r,10000));if(current!==epoch||!status.isConnected)return;
        system=await drive.readControlState();const receipt=system?.audit?.find(r=>r.id===id);
        if(receipt){status.role=receipt.status==='applied'?'status':'alert';status.textContent=receipt.status+': '+receipt.detail;return;}
      }
      if(current===epoch&&status.isConnected)status.textContent=t('Підтвердження ще немає. Оновіть діагностику; не надсилайте команду повторно.','No confirmation yet. Refresh diagnostics; do not resend the command.');
    }catch(e){if(current===epoch){status.role='alert';status.textContent=e.message;}}
    finally{submit.disabled=false;}
  }
  async function admin(main,current,section='monitoring') {
    if(identity.role!=='owner'){main.append(el('p',t('Системне керування доступне лише власнику архіву.','System management is restricted to the archive owner.')));return;}
    const message=el('p',t('Завантаження стану…','Loading state…'));main.append(message);
    try {
      const state=await drive.readControlState();if(current!==pageEpoch)return;
      system=state;message.remove();
      if(!state){main.append(el('p',t('Worker не публікує протокол керування. Потрібне розгортання відповідного backend; команди недоступні.','The worker does not publish the control protocol. Deploy the matching backend before submitting commands.')));return;}
      main.append(el('p',t('Стан на ','State as of ')+formatDate(state.updated_at,preferences)));
      if(Date.now()-Date.parse(state.updated_at)>900000)main.append(el('p',t('Стан застарів. Перевірте worker перед змінами.','State is stale. Check the worker before making changes.')));
      observeErrors(state);
      if(section!=='ai'){
        const sourceCard=el('section','','settings-card');sourceCard.append(el('h2',t('Моніторинг джерел','Source monitoring')));main.append(sourceCard);
        const select=field(sourceCard,t('Джерело','Source'),state.sources[0]?.id||'',state.sources.map(r=>[r.id,r.name+' · '+platformLabel(r.platform)]));
        const editor=el('div');sourceCard.append(editor);
        const drawSource=()=>{
          editor.replaceChildren();const row=state.sources.find(r=>r.id===select.value);if(!row)return;
          const grid=el('div','','control-grid');editor.append(grid);
          const enabled=field(grid,t('Збирати нові публікації','Collect new publications'),row.enabled,null,'checkbox');
          const priority=field(grid,t('Пріоритет −10…10','Priority −10…10'),row.priority,null,'number');priority.min=-10;priority.max=10;
          const interval=field(grid,t('Інтервал перевірки, секунд','Polling interval, seconds'),row.interval,null,'number');interval.min=60;interval.max=86400;
          const retries=field(grid,t('Повторні спроби після помилки','Retries after failure'),row.retry_limit,null,'number');retries.min=0;retries.max=20;
          const delay=field(grid,t('Мінімальна пауза після помилки, секунд','Minimum error backoff, seconds'),row.retry_delay,null,'number');delay.min=60;delay.max=86400;
          editor.append(el('p','ID: '+row.id+' · '+(row.status||t('Не перевірено','Not checked'))+' · '+t('Остання перевірка: ','Last check: ')+(row.last_checked_at?formatDate(row.last_checked_at,preferences):'—')+' · '+t('Останній успіх: ','Last success: ')+(row.last_success_at?formatDate(row.last_success_at,preferences):'—')));
          const status=el('p','','control-status');status.setAttribute('aria-live','polite');
          const submit=button(t('Застосувати до колектора','Apply to collector'),()=>{
            if(!enabled.checked&&!confirm(t('Призупинити збір цього джерела?','Pause collection for this source?')))return;
            if([priority,interval,retries,delay].some(f=>!f.reportValidity()))return;
            void command('update',{sources:{[row.id]:{enabled:enabled.checked,priority:Number(priority.value),interval:Number(interval.value),retry_limit:Number(retries.value),retry_delay:Number(delay.value)}}},status,submit);
          });editor.append(submit,status);
          if(row.failures>0){const retry=button(t('Відновити бюджет повторних спроб','Reset retry budget'),()=>{
            if(confirm(t('Скинути лічильник помилок? Захисні паузи платформи залишаться чинними.','Reset the failure count? Platform cooldowns will remain in force.')))void command('retry_source',{sources:{[row.id]:{}}},status,retry);
          });editor.append(retry);}
        };select.onchange=drawSource;drawSource();
        const adapters=el('details');adapters.append(el('summary',t('Стан підключених платформ','Connected platform status')),
          el('pre',JSON.stringify(state.platforms,null,2)),el('p',t('Увімкнений адаптер не гарантує доступу до кожного джерела. Дивіться статус конкретного джерела.','An enabled adapter does not guarantee access to every source. Inspect individual source status.')));main.append(adapters);
      }
      if(section==='ai'){
        const ai=el('section','','settings-card');ai.append(el('h2',t('AI для аналітики й довідок','AI for analytics and reports')),el('p',(state.ai.model||t('Модель не вказана','Model not specified'))+' · '+t('Ключ налаштований: ','Key configured: ')+state.ai.configured));main.append(ai);
        const aiGrid=el('div','','control-grid');ai.append(aiGrid);
        const model=state.ai.available_models?.length?field(aiGrid,t('Модель аналітики й довідок','Analytics and report model'),state.ai.model,[...new Set([state.ai.model,...state.ai.available_models].filter(Boolean))]):null;
        if(model)ai.append(el('p',t('Поточна версія зберігається, доки ви не виберете іншу. jev-latest і jev-preview — псевдоніми, які провайдер може оновлювати.','The current version is kept until you select another. jev-latest and jev-preview are aliases the provider may update.')));
        if(!model)ai.append(el('p',t('Натисніть «Перевірити API», а потім оновіть діагностику, щоб вибрати модель із підтвердженого списку провайдера.','Test the API, then refresh diagnostics to select a model from the verified provider list.')));
        const aiEnabled=field(aiGrid,t('Автоматична аналітика','Automatic analytics'),state.ai.enabled,null,'checkbox');
        const concurrent=field(aiGrid,t('Одночасних запитів','Concurrent requests'),state.ai.concurrency,[1,2]);
        const count=field(aiGrid,t('Публікацій за цикл','Publications per cycle'),state.ai.max_posts,null,'number');count.min=1;count.max=4;
        const aiInterval=field(aiGrid,t('Інтервал AI, секунд','AI interval, seconds'),state.ai.interval,null,'number');aiInterval.min=300;aiInterval.max=86400;
        ai.append(el('p',t('Цей сервіс обслуговує аналітику й оцінки для довідок. Генеративні параметри, чат, DeepSeek, локальні та резервні моделі не підключені до цього worker.','This service supplies analytics and report assessments. Generation parameters, chat, DeepSeek, local and fallback models are not connected to this worker.')));
        const aiStatus=el('p','','control-status');aiStatus.setAttribute('aria-live','polite');
        const saveAI=button(t('Застосувати AI','Apply AI settings'),()=>{if(count.reportValidity()&&aiInterval.reportValidity())void command('update',{ai:{enabled:aiEnabled.checked,concurrency:Number(concurrent.value),max_posts:Number(count.value),interval:Number(aiInterval.value),...(model&&model.value!==state.ai.model?{model:model.value}:{})}},aiStatus,saveAI);});
        const testAI=button(t('Перевірити API','Test API'),()=>command('test_ai',null,aiStatus,testAI));ai.append(saveAI,testAI,aiStatus);

        const chat=el('section','','settings-card');chat.append(el('h2','ARGUS_AI · DeepSeek'));main.append(chat);
        const result=el('p');chat.append(result);
        const probe=button(t('Перевірити сервер чату','Check chat server'),async()=>{probe.disabled=true;try{const response=await drive.aiRequest('/api/ai/status');const data=await response.json();result.textContent=JSON.stringify({provider:data.providers?.primary,configured:data.providers?.configured,fallback:data.providers?.fallback,index:data.index},null,2);}catch(e){result.textContent=e.message;}finally{probe.disabled=false;}});chat.append(probe);
      }
      const audit=el('details');audit.append(el('summary',t('Журнал адміністративних змін','Administrative audit log')),el('pre',JSON.stringify(state.audit,null,2)));main.append(audit);
    }catch(e){if(current===pageEpoch){message.role='alert';message.textContent=e.message;if(!message.isConnected)main.append(message);main.append(button(t('Повторити','Retry'),()=>{main.replaceChildren();void admin(main,current,section);}));}}
  }
  function help(main) {
    const nav=main.previousElementSibling;
    if(nav?.matches('nav'))nav.classList.add('control-personal-nav');
    const section=el('section','','control-help');
    const tools=el('div','','control-help-search');
    const search=el('input');search.type='search';
    search.placeholder=t('Пошук у довідці','Search help');
    search.setAttribute('aria-label',search.placeholder);
    const clear=button(t('Очистити','Clear'),()=>{search.value='';draw();search.focus();});
    const count=el('p','','control-muted');count.setAttribute('role','status');
    const list=el('div','','control-help-results');
    const topics=helpArticles.map(([uk,en,bodyUk,bodyEn,path])=>{
      const title=t(uk,en),body=t(bodyUk,bodyEn);
      const item=el('details');
      item.append(el('summary',title),el('p',body),link(t('Відкрити розділ','Open section'),'#'+path));
      return {item,text:(title+' '+body).toLocaleLowerCase()};
    });
    const draw=()=>{
      const words=search.value.trim().toLocaleLowerCase().split(/\s+/);
      const matches=topics.filter(topic=>words.every(word=>topic.text.includes(word)));
      list.replaceChildren(...matches.map(topic=>topic.item));
      clear.disabled=!search.value;
      count.textContent=matches.length
        ?t('Знайдено тем','Topics found')+' · '+matches.length+' / '+topics.length
        :t('Збігів немає. Спробуйте інше слово або очистьте пошук.','No results. Try a different word or clear the search.');
    };
    tools.append(search,clear);section.append(tools,count,list);main.append(section);
    search.oninput=draw;draw();
  }
  async function overview(main,section,current) {
    const card=el('section','','settings-card');main.append(card);
    card.append(el('h2',section==='archive'?t('Архів','Archive'):section==='collectors'?t('Колектори','Collectors'):t('Система','System')));
    const status=el('p',t('Завантаження…','Loading…'),'control-status');status.setAttribute('role','status');card.append(status);
    try {
      const [monitor,state]=await Promise.all([drive.readMonitor(),section==='collectors'&&identity.role==='owner'?drive.readControlState():null]);if(current!==pageEpoch)return;
      const snapshot=getSnapshot();
      const runtime=[monitor?.runtime,monitor?.live?.runtime].filter(Boolean)
        .sort((a,b)=>(Date.parse(b.at)||0)-(Date.parse(a.at)||0))[0];
      status.textContent=monitor?t('Звіт зі сховища завантажено.','Storage report loaded.'):t('Актуального звіту зі сховища немає.','No current storage report is available.');
      if(section==='archive') {
        card.append(el('p',t('Записів у поточному архіві: ','Records in current archive: ')+(snapshot?.items?.length??'—')),
          el('p',t('Остання синхронізація: ','Last synchronization: ')+(snapshot?.updated_at?formatDate(snapshot.updated_at,preferences):'—')),
          el('p',t('Цей розділ лише показує стан архіву й не видаляє дані.','This page only shows archive status; it does not delete data.')),
          standaloneLink(t('Відкрити архів','Open archive'),'./archive/'));
      } else if(section==='collectors') {
        const platforms=['telegram','rss','facebook','instagram','x','threads','tiktok','youtube','vk','ok','mailru','max','rutube','yandex','reddit','gdelt'];
        const rows=Object.values(state?.sources||monitor?.sources||monitor?.live?.sources||{}).filter(Boolean);
        const queues=runtime?.platform_queues||{},coverage=monitor?.coverage?.platforms||{};
        const names=new Set([...platforms,...Object.keys(queues),...Object.keys(coverage),
          ...Object.keys(runtime?.windows?.['5m']?.platforms||{}),...Object.keys(runtime?.windows?.['1h']?.platforms||{}),
          ...rows.map(r=>r.platform).filter(Boolean)]);
        const count=value=>Number.isSafeInteger(value)&&value>=0?String(value):'—';
        // Incomplete measurement windows are not totals. In particular, never
        // replace a missing worker count with a zero from the archive summary.
        const metric=(platform,period,read,legacy)=>{
          if(!runtime?.windows&&!runtime?.window_complete)return count(legacy);
          const window=runtime.windows?.[period],data=window?.platforms?.[platform];
          if(!data||data.complete_window===false||runtime.window_complete?.[period]===false||
             (window.complete_window??runtime.window_complete?.[period])!==true)return '—';
          return count(read(data));
        };
        const at=runtime?.at||monitor?.updated_at;
        card.append(el('p',t('Час звіту: ','Report time: ')+(at?formatDate(at,preferences):'—')),
          el('p',t('«—» означає, що даних немає або період спостережень ще не завершено.',
            '«—» means data is unavailable or the observation window is incomplete.')));
        const table=el('table'),head=el('tr');for(const label of [t('Платформа','Platform'),t('Джерел у звіті','Sources in report'),t('Останній стан','Latest status')])head.append(el('th',label));table.append(head);
        for(const platform of names) {
          const matches=rows.filter(r=>r.platform===platform),summary=coverage[platform],queue=queues[platform];
          const registered=count(queue?.registered??summary?.registered??(matches.length||null));
          const completed=metric(platform,'5m',data=>data.observed?.distinct_completed_sources,summary?.successful_sources_5m);
          const archived=metric(platform,'1h',data=>data.unique_durable_insertions_observed,summary?.new_posts_1h);
          const status=queue||summary||completed!=='—'||archived!=='—'
            ? [t('Активних: ','Active: ')+count(queue?.active??summary?.active),
               t('Джерел перевірено за 5 хв: ','Sources checked in 5 min: ')+completed,
               t('Прострочено на 5 хв або більше: ','Overdue by 5 min or more: ')+count(queue?.overdue_5m),
               t('Додано в архів за годину: ','Archived in 1 hour: ')+archived].join(' · ')
            : [...new Set(matches.map(r=>r.status||r.collector_status).filter(Boolean))].join(', ')||t('Немає даних у звіті','No data in report');
          const tr=el('tr');tr.append(el('td',platformLabel(platform)),el('td',registered),el('td',status));table.append(tr);
        }
        const wrap=el('div','','control-table');wrap.append(table);
        card.append(wrap,button(t('Оновити звіт','Refresh report'),()=>{main.replaceChildren();void overview(main,section,++pageEpoch);}),
          standaloneLink(t('Повний моніторинг','Full monitoring'),'./monitor/'));
      } else {
        const facts=el('dl','','control-facts');
        const time=value=>value?formatDate(value,preferences):'—';
        for(const [label,value] of [
          [t('Версія інтерфейсу','Frontend version'),window.ARGUS_CLOUD_CONFIG?.buildSha||'—'],
          [t('Оновлення архіву','Archive update'),time(snapshot?.updated_at)],
          [t('Останній сигнал воркера','Last worker heartbeat'),time(runtime?.at)],
          [t('Остання доставка','Last delivery'),time(runtime?.last_successful_delivery)],
        ]){const fact=el('div');fact.append(el('dt',label),el('dd',value));facts.append(fact);}
        const errors=(monitor?.stages||[]).filter(r=>!['ok','success','completed'].includes(r.status));
        const log=el('details');log.append(el('summary',t('Журнал станів і помилок','Status and error log')),
          errors.length?el('pre',JSON.stringify(errors,null,2)):el('p',t('Записів про помилки в цьому звіті немає.','No errors are listed in this report.')));
        const details=el('details');details.append(el('summary',t('Технічні дані воркера','Worker technical details')),el('pre',JSON.stringify(runtime||null,null,2)));
        const refresh=button(t('Оновити діагностику','Refresh diagnostics'),()=>{main.replaceChildren();void overview(main,section,++pageEpoch);});
        card.append(facts,refresh,log,details);
      }
    }catch(error){if(current===pageEpoch){status.role='alert';status.textContent=error.message;
      card.append(button(t('Повторити','Retry'),()=>{main.replaceChildren();void overview(main,section,++pageEpoch);}));
    }}
  }
  function settings(main) {
    const sections=[
      ['general','Загальні','General','Тема, мова, стрічка та навігація','Theme, language, feed and navigation'],
      ['profile','Профіль','Profile','Обліковий запис і персональні дані','Account and personal details'],
      ['notifications','Сповіщення','Notifications','Правила й канали повідомлень','Notification rules and channels'],
      ['monitoring','Моніторинг','Monitoring','Перевірки та параметри джерел','Source checks and controls'],
      ['collectors','Колектори','Collectors','Покриття й останній доступний стан','Coverage and latest available status'],
      ['archive','Архів','Archive','Історія та синхронізація даних','History and data synchronization'],
      ['system','Система','System','Версія та діагностика','Version and diagnostics'],
      ['ai','AI','AI','Параметри та зв’язок із сервісами AI','Settings and AI service connectivity'],
    ];
    const layout=el('div','','control-settings-layout');
    const menu=el('div','','control-settings-menu');
    const nav=el('nav','','control-settings-nav');nav.setAttribute('aria-label',t('Секції налаштувань','Settings sections'));
    const picker=field(menu,t('Розділ налаштувань','Settings section'),'general',sections.map(([id,uk,en])=>[id,t(uk,en)]));
    picker.parentElement.classList.add('control-settings-picker');menu.append(nav);
    const panel=el('section','','control-settings-panel');panel.setAttribute('aria-labelledby','control-settings-section-title');
    const header=el('header','','control-settings-panel-head');
    const title=el('h2');title.id='control-settings-section-title';
    const description=el('p','','control-muted');header.append(title,description);
    const content=el('div','','control-settings-content');content.id='control-settings-section-content';panel.append(header,content);
    layout.append(menu,panel);main.append(layout);
    const draw=key=>{
      const section=sections.find(([id])=>id===key);
      if(!section)return;
      picker.value=key;
      title.textContent=t(section[1],section[2]);description.textContent=t(section[3],section[4]);
      content.replaceChildren();const revision=++pageEpoch;
      for(const b of nav.children)b.setAttribute('aria-pressed',String(b.dataset.section===key));
      if(key==='general')personal(content);else if(key==='profile')personal(content,true);else if(key==='notifications')notificationForm(content);
      else if(['archive','collectors','system'].includes(key))void overview(content,key,revision);
      else void admin(content,revision,key);
    };
    for(const [key,uk,en] of sections){const b=button(t(uk,en),()=>draw(key));b.dataset.section=key;b.setAttribute('aria-controls',content.id);nav.append(b);}
    picker.onchange=()=>draw(picker.value);
    draw('general');
  }
  function mount(main,section='settings') {
    if(section==='notifications')mobilePush.close();
    ++pageEpoch;main.replaceChildren();main.classList.add('control-center');main.classList.toggle('control-center--settings',section==='settings');
    main.classList.toggle('control-center--notifications',section==='notifications');
    const heading={personalization:['Персоналізація','Personalization'],profile:['Профіль','Profile'],settings:['Налаштування','Settings'],help:['Довідка','Help'],notifications:['Сповіщення','Notifications']}[section];
    const title=el('h1',t(...heading));title.tabIndex=-1;
    if(section==='settings'){
      const pageHead=el('header','','control-settings-head');
      pageHead.append(title,el('p',t('Керуйте своїм робочим простором та переглядайте стан системи.','Manage your workspace and check system health.'),'control-muted'));
      if(identity?.provider==='password')pageHead.append(el('p',t('Особисті параметри зберігаються лише в цьому браузері.','Personal preferences are saved only in this browser.'),'control-muted'));
      main.append(pageHead);
    }else if(section==='notifications'){
      const pageHead=el('header','','control-notifications-head');
      pageHead.append(title,el('p',t('Виберіть, про які події та як повідомляти.','Choose which events to hear about and how.'),'control-muted'));
      main.append(pageHead);
    }else{
      main.append(title);
      const nav=el('nav');nav.setAttribute('aria-label',t('Центр керування','Control center'));
      for(const [key,uk,en] of [['personalization','Персоналізація','Personalization'],['profile','Профіль','Profile'],['settings','Налаштування','Settings'],['help','Довідка','Help'],['notifications','Сповіщення','Notifications']]){
        const a=link(t(uk,en),'#/'+key);if(key===section)a.setAttribute('aria-current','page');nav.append(a);
      }
      main.append(nav);
    }
    title.focus();
    const content=el('div');main.append(content);
    if(!identity){content.append(el('p',t('Профіль не завантажено. Увійдіть повторно.','Profile is not loaded. Sign in again.')));return;}
    if(section==='personalization')personal(content);else if(section==='profile')personal(content,true);else if(section==='help')help(content);else if(section==='notifications')notificationForm(content);else settings(content);
  }
  return {load,clear,mount,apply,translate:tr,observePosts,observeErrors,preferences:()=>preferences,
    formatDate:(value,dateOnly=false)=>formatDate(value,preferences,dateOnly),
    async toggleTheme(){const s=document.getElementById('cloud-status');const b=document.querySelector('.theme-switch');if(b)await save({...preferences,theme:document.documentElement.classList.contains('dark')?'light':'dark'},s,b);}};
}
