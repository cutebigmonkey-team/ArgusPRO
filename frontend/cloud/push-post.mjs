import {originalPostUrl, toPost} from './workspace-data.mjs';

const POST_ID=/^(?:[a-f0-9]{64}|[a-z][a-z0-9_-]{0,23}:[A-Za-z0-9_-][A-Za-z0-9_./:-]{0,159})$/;
export function notificationPostId(hash) {
  const prefix='#/feed?notice=';
  if(!hash.startsWith(prefix)||hash.length>620)return null;
  try {
    const id=decodeURIComponent(hash.slice(prefix.length));
    return POST_ID.test(id)?id:null;
  } catch {return null;}
}
export const notificationPost=(items,id)=>!id?null:
  items?.find(post=>post.id===id&&!post.sample)||null;

export function createPushPostCard(document,location,history) {
  let id=null, panel=null, previous=null;
  const hide=()=>{panel?.remove();panel=null;previous=null;};
  return {
    capture(){
      const next=notificationPostId(location.hash);
      if(!location.hash.startsWith('#/feed?notice='))return false;
      id=next;
      hide();
      // The installed shell routes exact hashes. Keep the notification
      // selection separately; leave the feed's saved filters untouched.
      history.replaceState(history.state,'','#/feed');
      return true;
    },
    hide,
    render(root,snapshot,{loading,en}){
      if(!id||location.hash!=='#/feed'){if(panel)hide();return;}
      if(panel?.isConnected&&previous?.snapshot===snapshot&&previous.loading===loading&&previous.en===en)return;
      const post=notificationPost(snapshot?.items,id);
      if(!panel?.isConnected){
        panel=document.createElement('section');
        panel.className='argus-push-post';
        panel.setAttribute('aria-labelledby','argus-push-post-title');
        root.prepend(panel);
      }
      previous={snapshot,loading,en};
      const heading=document.createElement('h2');
      heading.id='argus-push-post-title';
      heading.textContent=en?'Post from your notification':'Публікація зі сповіщення';
      const content=document.createElement('p');
      content.textContent=post?(post.title||post.source_name||post.platform):
        loading?(en?'Looking up the publication…':'Шукаю публікацію…'):
          (en?'This publication is not in the available archive.':'Цієї публікації немає в доступному архіві.');
      const close=document.createElement('button');
      close.type='button';
      close.textContent=en?'Close':'Закрити';
      close.onclick=()=>{id=null;hide();};
      panel.replaceChildren(heading,content);
      const text=post?.text||post?.content;
      if(typeof text==='string'&&text){
        const excerpt=document.createElement('p');
        excerpt.textContent=text.slice(0,2000);
        panel.append(excerpt);
      }
      if(post && (text?.length>2000 || post.files?.length || post.text_may_be_truncated)){
        const read=document.createElement('button');
        read.type='button';
        read.className='post-reader-open';
        read.setAttribute('aria-haspopup','dialog');
        read.textContent=en?'Open post':'Відкрити пост';
        read.argusPost=toPost(post);
        panel.append(read);
      }
      const url=post&&originalPostUrl(post.platform,post.url);
      if(url){
        const link=document.createElement('a');
        link.href=url;
        link.target='_blank';
        link.rel='noopener noreferrer';
        link.referrerPolicy='no-referrer';
        link.textContent=en?'Open original':'Відкрити оригінал';
        panel.append(link);
      }
      panel.append(close);
    },
  };
}
