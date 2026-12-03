// Network-only: never serve cached odds or schedules.
self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('fetch',event=>{if(event.request.mode==='navigate')event.respondWith(fetch(event.request).catch(()=>new Response('<h1>Hoist Parlay</h1><p>Internet connection required. Reconnect and reload.</p>',{headers:{'Content-Type':'text/html; charset=utf-8'},status:503})));});
