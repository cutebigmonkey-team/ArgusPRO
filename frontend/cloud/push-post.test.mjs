import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createPushPostCard,notificationPostId,notificationPost} from './push-post.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

test('a notification only accepts a canonical ID, never a URL or fragment to navigate',()=>{
  assert.equal(notificationPostId('#/feed?notice=telegram%3Aexample%2F42'),'telegram:example/42');
  for(const hash of ['#/feed?notice=%','#/feed?notice=https%3A%2F%2Fother.example','https://example.com',
    '#/feed?notice=telegram%3Aexample%2F42&keyword=hidden','#/feed?notice=javascript%3Aalert(1)'])
    assert.equal(notificationPostId(hash),null);
  assert.equal(notificationPost([{id:'telegram:example/42',sample:true}],'telegram:example/42'),null);
});
test('an exact post excluded by a saved keyword opens without mutating the filter',()=>{
  const post={id:'telegram:example/42',platform:'telegram',origin:'general',text:'Hidden post',
    url:'https://t.me/example/42',published_at:'2026-12-03T21:00:00Z'};
  const snapshot={items:[post]};
  const preferences={feedKeyword:'entirely different term'};
  const feed=createWorkspaceData(snapshot,null,[],null,preferences);
  const response=JSON.parse(feed('/api/posts?origin=general'));
  assert.deepEqual(response.body.posts,[]);
  const elem=()=>({children:[],setAttribute(){},remove(){this.isConnected=false;},
    replaceChildren(...nodes){this.children=nodes;},append(...nodes){this.children.push(...nodes);}});
  const page={hash:'#/feed?notice=telegram%3Aexample%2F42'};
  const history={replaceState(_state,_unused,hash){page.hash=hash;}};
  const root={prepend(node){this.panel=node;node.isConnected=true;}};
  const card=createPushPostCard({createElement:elem},page,history);
  assert.equal(card.capture(),true);
  card.render(root,{items:[]},{loading:true,en:true});
  assert.equal(root.panel.children[1].textContent,'Looking up the publication…');
  card.render(root,snapshot,{loading:false,en:true});
  assert.equal(page.hash,'#/feed');
  assert.equal(root.panel.children[2].textContent,'Hidden post');
  assert.equal(root.panel.children[3].href,post.url);
  assert.equal(preferences.feedKeyword,'entirely different term');
  root.panel.children[4].onclick();
  assert.equal(root.panel.isConnected,false);
});

test('a social notification only renders the canonical publication URL in an isolated tab',()=>{
  for(const [url,expected] of [['https://twitter.com/desk/status/123?s=42#share','https://x.com/desk/status/123'],
    ['https://x.com/home',''],['https://x.com/desk','']]){
    const element=tag=>({tag,children:[],setAttribute(){},replaceChildren(...children){this.children=children;},
      append(...children){this.children.push(...children);}});
    const page={hash:'#/feed?notice=x%3A123'};
    const root={prepend(node){this.panel=node;node.isConnected=true;}};
    const card=createPushPostCard({createElement:element},page,{replaceState(_a,_b,hash){page.hash=hash;}});
    assert.equal(card.capture(),true);
    card.render(root,{items:[{platform:'x',id:'x:123',url,text:'Public'}]},{loading:false,en:false});
    const a=root.panel.children.find(c=>c.tag==='a');
    assert.equal(a?.href||'',expected);
    if(a)assert.deepEqual([a.target,a.rel,a.referrerPolicy],['_blank','noopener noreferrer','no-referrer']);
  }
});
