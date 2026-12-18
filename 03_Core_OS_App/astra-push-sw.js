/* Deliberately generic: no device, account or credential data on lock screens. */
self.addEventListener('push', event => {
  event.waitUntil(self.registration.showNotification('ASTRA priority update', {
    body: 'A device update needs your attention. Open ASTRA to view your inbox.',
    icon: '/icon-192.png', tag: 'astra-priority-update', renotify: true
  }));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const pages = await clients.matchAll({type:'window', includeUncontrolled:true});
    const sameOrigin = pages.find(page => new URL(page.url).origin === self.location.origin);
    if (sameOrigin) return sameOrigin.focus();
    return clients.openWindow('/');
  })());
});
