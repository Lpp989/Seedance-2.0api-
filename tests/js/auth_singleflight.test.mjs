import fs from 'node:fs';
import vm from 'node:vm';

let protectedCalls = 0;
let refreshCalls = 0;
globalThis.location = {replace() { throw new Error('unexpected redirect'); }};
globalThis.window = {
  AppModules: {},
  fetch: async (url) => {
    if (url === '/api/auth/refresh') {
      refreshCalls += 1;
      await new Promise(resolve => setTimeout(resolve, 20));
      return {ok: true, status: 200};
    }
    protectedCalls += 1;
    return {ok: protectedCalls > 2, status: protectedCalls > 2 ? 200 : 401};
  },
};

vm.runInThisContext(fs.readFileSync('app/static/js/pages/auth.js', 'utf8'));
const results = await Promise.all([
  window.apiFetch('/api/tasks'),
  window.apiFetch('/api/conversations'),
]);
if (refreshCalls !== 1) throw new Error(`expected one refresh, got ${refreshCalls}`);
if (protectedCalls !== 4) throw new Error(`expected two retries, got ${protectedCalls} calls`);
if (!results.every(result => result.ok)) throw new Error('retry did not succeed');
