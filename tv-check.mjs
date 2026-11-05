import {createTelevision} from './assets/b3e534d5425f533af83fa83e/television.mjs';
const tv=createTelevision(null,{storageKey:'argus-tv-acceptance-v1'});
await tv.mount(document.querySelector('#tv-check'));
