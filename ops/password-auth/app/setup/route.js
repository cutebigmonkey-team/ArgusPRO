import {getHandler} from '../../lib/runtime.mjs';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request) {
  const handle = await getHandler();
  return handle(request);
}
