/**
 * Google Apps Script web app for the api-frontend Streamlit app. Two actions:
 *
 *   Upgrade request: POST {"key": <shared key>, "username": <username>}
 *     -> emails the request to the address in script property TO_EMAIL.
 *   Usage log:       POST {"key": <shared key>, "action": "log", "row": {...}}
 *     -> appends the row to the "usage" tab of the Google Sheet whose ID is in
 *        script property SHEET_ID (the tab and its header are created if missing).
 *
 * The key must match the script property SHARED_KEY; it keeps casual visitors
 * to the web-app URL from using it. Addresses and IDs live in script
 * properties, not in this public file.
 *
 * Setup (once):
 *   1. script.google.com -> New project -> paste this file.
 *   2. Project Settings -> Script properties -> add
 *        SHARED_KEY = (same value as UPGRADE_REQUEST_KEY in the app's secrets)
 *        TO_EMAIL   = the address that should receive upgrade requests
 *        SHEET_ID   = the ID in the usage sheet's URL (between /d/ and /edit)
 *   3. Run testSend and testLog once from the editor and approve the Gmail and
 *      Google Sheets permissions.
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
  if (data.action === 'log') {
    return logRow_(data.row);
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

// Columns of the usage tab, in order; matches the row the app sends.
const LOG_COLUMNS = ['time_utc', 'session', 'username', 'step', 'seconds', 'signal', 'region', 'host',
                     'user_local_time'];

function logRow_(row) {
  if (!row || typeof row !== 'object') {
    return reply_(false, 'missing row');
  }
  const values = LOG_COLUMNS.map(function (c) {
    const v = row[c];
    if (typeof v === 'number') return v;
    // Strings only, single line, bounded; a leading = + - @ is neutralised so a
    // value can never run as a spreadsheet formula.
    const t = String(v === undefined || v === null ? '' : v).replace(/[\u0000-\u001f]/g, ' ').slice(0, 200);
    return /^[=+\-@]/.test(t) ? "'" + t : t;
  });
  const id = PropertiesService.getScriptProperties().getProperty('SHEET_ID');
  if (!id) {
    return reply_(false, 'SHEET_ID is not set');
  }
  const book = SpreadsheetApp.openById(id);
  const tab = book.getSheetByName('usage') || book.insertSheet('usage');
  if (tab.getLastRow() === 0) {
    tab.appendRow(LOG_COLUMNS);
    tab.setFrozenRows(1);
  } else {
    // Columns added since the tab was created: bring the header row up to date.
    const header = tab.getRange(1, 1, 1, LOG_COLUMNS.length).getValues()[0];
    if (header.join('|') !== LOG_COLUMNS.join('|')) {
      tab.getRange(1, 1, 1, LOG_COLUMNS.length).setValues([LOG_COLUMNS]);
    }
  }
  tab.appendRow(values);
  return reply_(true);
}

function reply_(ok, error) {
  const payload = ok ? { ok: true } : { ok: false, error: error };
  return ContentService.createTextOutput(JSON.stringify(payload)).setMimeType(ContentService.MimeType.JSON);
}

/** Run from the editor once to grant the Gmail permission and check delivery. */
function testSend() {
  sendRequestEmail_('test-user-from-editor');
}

/** Run from the editor once to grant the Sheets permission; adds one test row. */
function testLog() {
  logRow_({time_utc: 'test', session: 'editor', username: 'test-user-from-editor',
           step: 'test_from_editor', seconds: 0, signal: '', region: '', host: 'script editor',
           user_local_time: ''});
}
