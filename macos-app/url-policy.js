'use strict';

const ORIGIN = 'https://ui.soilsense.kesug.com';
const HOME = `${ORIGIN}/`;
const ADMIN = `${ORIGIN}/admin`;

function trustedUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && url.origin === ORIGIN && !url.username && !url.password;
  } catch (_) { return false; }
}
function externalWebUrl(value) {
  try {
    const url = new URL(value);
    return (url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password;
  } catch (_) { return false; }
}
function safeFilename(value) {
  // No directory, control character or reserved filesystem name from a server.
  const name = String(value || '').split(/[\\/]/).pop().replace(/[\x00-\x1f\x7f:]/g, '_').trim().slice(0, 180);
  return !name || name === '.' || name === '..' ? 'ASTRA-download' : name;
}
module.exports = { ORIGIN, HOME, ADMIN, trustedUrl, externalWebUrl, safeFilename };
