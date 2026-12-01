import {getHandler} from '../../../lib/runtime.mjs';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

async function proxy(request) {
  const handle = await getHandler();
  return handle(request);
}

export const GET = proxy;
export const POST = proxy;
export const OPTIONS = proxy;
