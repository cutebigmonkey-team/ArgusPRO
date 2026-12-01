import {createApp} from '../src/create-app.mjs';

let ready;

export async function getHandler() {
  if (!ready) {
    ready = createApp(process.env).then((app) => app.handle).catch((error) => {
      ready = undefined;
      throw error;
    });
  }
  return ready;
}
