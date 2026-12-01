/**
 * Google Apps Script web app for the api-frontend Streamlit app. Two actions:
 *
 *   Upgrade request: POST {"key": <shared key>, "username": <username>}
 *     -> emails the request to the address in script property TO_EMAIL.
 *   Usage log:       POST {"key": <shared key>, "action": "log", "row": {...}}
 *     -> appends the row to the "usage" tab of the Google Sheet whose ID is in
 *        script property SHEET_ID. Values go under the header with the same
 *        name, so columns can be reordered; missing ones are added at the right.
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

// Fields the app sends for each usage row. Columns in the sheet are matched by
// header name, so they can be reordered, and other columns (notes, formulas)
// can be added; a field with no column yet gets one added at the right.
const LOG_COLUMNS = ['time_utc', 'session', 'username', 'step', 'seconds_since_start', 'seconds_since_previous',
                     'signal', 'region', 'host',
                     'user_local_time', 'browser', 'os', 'device',
                     'date_range_days', 'quick_range', 'download_seconds', 'download_chunks',
                     'units', 'resolution', 'color_style', 'error'];

function cellValue_(v) {
  if (typeof v === 'number') return v;
  // Strings only, single line, bounded; a leading = + - @ is neutralised so a
  // value can never run as a spreadsheet formula.
  const t = String(v === undefined || v === null ? '' : v).replace(/[\u0000-\u001f]/g, ' ').slice(0, 200);
  return /^[=+\-@]/.test(t) ? "'" + t : t;
}

function logRow_(row) {
  if (!row || typeof row !== 'object') {
    return reply_(false, 'missing row');
  }
  const id = PropertiesService.getScriptProperties().getProperty('SHEET_ID');
  if (!id) {
    return reply_(false, 'SHEET_ID is not set');
  }
  // Rows from several testers can arrive at once; one at a time keeps the header
  // check and the append from interleaving.
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const book = SpreadsheetApp.openById(id);
    const tab = book.getSheetByName('usage') || book.insertSheet('usage');
    if (tab.getLastRow() === 0) {
      tab.appendRow(LOG_COLUMNS);
      tab.setFrozenRows(1);
    }
    const width = Math.max(tab.getLastColumn(), 1);
    const header = tab.getRange(1, 1, 1, width).getValues()[0].map(function (h) {
      return String(h).trim();
    });
    LOG_COLUMNS.forEach(function (name) {
      if (header.indexOf(name) === -1) {
        header.push(name);
        tab.getRange(1, header.length).setValue(name);
      }
    });
    const values = header.map(function (name) {
      return LOG_COLUMNS.indexOf(name) === -1 ? '' : cellValue_(row[name]);
    });
    tab.appendRow(values);
  } finally {
    lock.releaseLock();
  }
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
           step: 'test_from_editor', seconds_since_start: 0, seconds_since_previous: 0,
           signal: '', region: '', host: 'script editor',
           user_local_time: ''});
}
