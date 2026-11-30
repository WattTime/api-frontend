/**
 * Google Apps Script web app: emails a WattTime API permissions-upgrade request.
 *
 * The Streamlit app POSTs {"key": <shared key>, "username": <username>}.
 * The key must match the script property SHARED_KEY; it keeps casual
 * visitors to the web-app URL from sending email through it. Requests go to
 * the address in the script property TO_EMAIL (kept out of this public file).
 *
 * Setup (once):
 *   1. script.google.com -> New project -> paste this file.
 *   2. Project Settings -> Script properties -> add SHARED_KEY = (same value as
 *      UPGRADE_REQUEST_KEY in the app's secrets) and TO_EMAIL = the address
 *      that should receive requests.
 *   3. Run testSend once from the editor and approve the Gmail permission.
 *   4. Deploy -> New deployment -> Web app; Execute as: Me; Who has access: Anyone.
 *   5. Copy the web-app URL (ends in /exec) into UPGRADE_REQUEST_URL in secrets.toml.
 * After editing this script, Deploy -> Manage deployments -> edit -> New version,
 * or the URL keeps serving the old code.
 */

function doPost(e) {
  const expected = PropertiesService.getScriptProperties().getProperty('SHARED_KEY');
  let data;
  try {
    data = JSON.parse(e.postData.contents);
  } catch (err) {
    return reply_(false, 'body is not JSON');
  }
  if (!expected || data.key !== expected) {
    return reply_(false, 'unauthorized');
  }
  const username = typeof data.username === 'string' ? data.username.trim() : '';
  if (!username || username.length > 200 || /[\u0000-\u001f]/.test(username)) {
    return reply_(false, 'invalid username');
  }
  sendRequestEmail_(username);
  return reply_(true);
}

function sendRequestEmail_(username) {
  const to = PropertiesService.getScriptProperties().getProperty('TO_EMAIL');
  if (!to) {
    throw new Error('Script property TO_EMAIL is not set');
  }
  const when = Utilities.formatDate(new Date(), 'UTC', "yyyy-MM-dd HH:mm 'UTC'");
  MailApp.sendEmail({
    to: to,
    subject: 'WattTime API permissions upgrade request: ' + username,
    body:
      'A user asked for their account to be upgraded to match their organization\'s license.\n\n' +
      'Username: ' + username + '\n' +
      'Requested: ' + when + '\n',
  });
}

function reply_(ok, error) {
  const payload = ok ? { ok: true } : { ok: false, error: error };
  return ContentService.createTextOutput(JSON.stringify(payload)).setMimeType(ContentService.MimeType.JSON);
}

/** Run from the editor once to grant the Gmail permission and check delivery. */
function testSend() {
  sendRequestEmail_('test-user-from-editor');
}
