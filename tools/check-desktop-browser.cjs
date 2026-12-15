const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs/promises');
const readline = require('node:readline');
const {chromium} = require('playwright');

async function connect(browser, origin, viewport, deviceScaleFactor) {
  const context = await browser.newContext({locale: 'en-US', viewport, deviceScaleFactor, serviceWorkers: 'block'});
  await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  await context.addInitScript(() => {
    let text = '';
    Object.defineProperty(navigator, 'clipboard', {value: {
      readText: async () => text, writeText: async value => { text = value; }, read: async () => [], write: async () => {},
    }});
  });
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  await page.goto(origin);
  await page.waitForFunction(({width, height, scale}) => {
    const video = document.querySelector('#videoStream');
    return video?.getVideoPlaybackQuality().totalVideoFrames > 6 && window.devicePixelRatio === scale &&
      video.videoWidth === width * scale && video.videoHeight === height * scale;
  }, {...viewport, scale: deviceScaleFactor});
  return page;
}

async function enterText(page) {
  const sidebar = page.locator('#dashboard-root .sidebar');
  const toggle = page.locator('.toggle-handle');
  await page.mouse.click(640, 390);
  await page.keyboard.type('harbor');
  const input = await page.context().newCDPSession(page);
  await input.send('Input.imeSetComposition', {text: 'ta', selectionStart: 2, selectionEnd: 2});
  await input.send('Input.insertText', {text: '他'});
  await page.waitForTimeout(500);
  await page.keyboard.insertText('中文输入');
  await page.waitForTimeout(500);
  await page.keyboard.press('Control+a');
  await page.keyboard.press('Control+c');
  await toggle.click();
  await sidebar.locator('button[title="Clipboard"]').click();
  const clipboard = sidebar.locator('textarea');
  await page.waitForFunction(() => document.querySelector('#dashboard-root .sidebar textarea')?.value === 'harbor他中文输入');
  await clipboard.fill('剪贴板试验-ABC');
  await clipboard.blur();
  await page.waitForTimeout(800);
  await toggle.click();
  await page.mouse.click(640, 390);
  await page.keyboard.press('End');
  await page.keyboard.press('Control+v');
}

async function files(page) {
  await page.locator('.toggle-handle').click();
  const sidebar = page.locator('#dashboard-root .sidebar');
  await sidebar.locator('button[title="Files"]').click();
  await sidebar.locator('button[title="Download Files"]').click();
  await page.getByText('Downloads', {exact: true}).first().waitFor();
}

async function download(page, name, expected) {
  const row = page.getByText(name, {exact: true}).first().locator('../..');
  const [file] = await Promise.all([page.waitForEvent('download'), row.getByTitle('Download', {exact: true}).click()]);
  assert.equal(file.suggestedFilename(), name);
  const digest = data => crypto.createHash('sha256').update(data).digest('hex');
  assert.equal(digest(await fs.readFile(await file.path())), digest(expected));
}

async function main() {
  const lines = readline.createInterface({input: process.stdin})[Symbol.asyncIterator]();
  const {certificate, identifier, port} = JSON.parse((await lines.next()).value);
  assert.match(identifier, /^[a-f0-9]{16}$/);
  assert(Number.isInteger(port) && port >= 1024 && port <= 65535);
  const origin = `https://127.0.0.1:${port}`;
  const key = new crypto.X509Certificate(certificate).publicKey.export({type: 'spki', format: 'der'});
  const pin = crypto.createHash('sha256').update(key).digest('base64');
  const browser = await chromium.launch({channel: 'chrome', headless: true, chromiumSandbox: true,
    args: ['--ignore-certificate-errors-spki-list=' + pin, '--disable-background-networking']});
  try {
    const page = await connect(browser, origin, {width: 1280, height: 800}, 1);
    await enterText(page);
    await files(page);
    const name = `样本 ${identifier}.bin`;
    const payload = Buffer.alloc(256 * 4097);
    for (let index = 0; index < payload.length; index++) payload[index] = index % 256;
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.getByRole('button', {name: 'Upload', exact: true}).click()]);
    await chooser.setFiles({name, mimeType: 'application/octet-stream', buffer: payload});
    await download(page, name, payload);
    console.log('uploaded');
    assert.equal((await lines.next()).value, 'disconnect');
    await page.context().close();
    console.log('disconnected');
    assert.equal((await lines.next()).value, 'reconnect');
    const next = await connect(browser, origin, {width: 1024, height: 768}, 2);
    await files(next);
    await download(next, name, payload);
    await next.getByText('Downloads', {exact: true}).first().click();
    await download(next, `结果 ${identifier}.bin`, Buffer.concat([Buffer.from('harbor他中文输入剪贴板试验-ABC'), payload]));
    console.log('verified');
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error.message.split('\n')[0]);
  process.exitCode = 1;
  process.stdin.destroy();
});
