// Session-local evidence only. Nothing is sent to a server or third party.
export function createVisibility({clock=Date.now,capacity=10000,renderSupported=false}={}) {
  let since=clock(),api=new Map(),rendered=new Map(),truncated=false;
  const put=(map,id)=>{
    if(typeof id!=='string'||!id) return;
    map.delete(id);map.set(id,clock());
    if(map.size>capacity) {map.delete(map.keys().next().value);truncated=true;}
  };
  return {
    api(rows) {for(let i=rows.length-1;i>=0;i--) put(api,rows[i].id);},
    rendered(id) {if(renderSupported && api.has(id)) put(rendered,id);},
    reset() {since=clock();api.clear();rendered.clear();truncated=false;},
    snapshot() {
      const now=clock(),windows={};
      for(const [label,ms] of [['5m',300000],['30m',1800000],['1h',3600000],['24h',86400000]])
        windows[label]={api_visible_observed:[...api.values()].filter(t=>now-t<ms).length,
          rendered_observed:renderSupported?[...rendered.values()].filter(t=>now-t<ms).length:null,
          complete_window:!truncated && since<=now-ms};
      return {scope:'this authenticated client session only',since,truncated,windows};
    }
  };
}
