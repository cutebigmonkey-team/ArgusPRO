import {createTelevision} from './assets/30c3b9343aa43f3208a6a72b/television.mjs';
const tv=createTelevision(null,{storageKey:'argus-tv-acceptance-v1'});
await tv.mount(document.querySelector('#tv-check'));
