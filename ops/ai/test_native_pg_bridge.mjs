import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

export class PGlite {
  static multiSession = true;
  constructor() {
    if (!process.env.ARGUS_CI_PY?.startsWith('/')) throw Error('exact CI fixture Python required');
    this.waiters = [];
    this.child = spawn(process.env.ARGUS_CI_PY, [fileURLToPath(new URL('./test_native_pg_bridge.py', import.meta.url))],
                       {stdio: ['pipe','pipe','inherit']});
    createInterface({input:this.child.stdout}).on('line', line => {
      const waiter=this.waiters.shift(), value=JSON.parse(line);
      if (value.error) waiter.reject(Object.assign(new Error(value.error),{code:value.code}));
      else waiter.resolve(value);
    });
    this.child.on('exit', code => {
      for (const waiter of this.waiters.splice(0)) waiter.reject(Error('native fixture stopped '+code));
    });
  }
  request(sql, bindings, wantRows) {
    return new Promise((resolve,reject) => {
      this.waiters.push({resolve,reject});
      this.child.stdin.write(JSON.stringify([sql,bindings,wantRows])+'\n');
    });
  }
  exec(sql) { return this.request(sql,[],false); }
  query(sql,values=[]) { return this.request(sql,values,true); }
  async close() {
    if (this.child.exitCode !== null) return;
    await new Promise(resolve => {this.child.on('exit',resolve);this.child.stdin.end();});
  }
}
