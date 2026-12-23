// Run through test_login_browser.py. All launches share one disposable profile.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require(process.env.LOOM_PLAYWRIGHT_MODULE || 'playwright');
const { origin, profile, credential } = JSON.parse(readFileSync(0, 'utf8'));
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const api = origin + '/v1/call';
const errors = [];
let logins = 0;

function inspect(request) {
  const { authorization, ...headers } = request.headers();
  const call = request.url() === api && request.method() === 'POST';
  if (call && !headers['x-loom-console']) errors.push('missing console header');
  if (call && request.postDataJSON().action === 'browser_login') {
    logins++;
    if (authorization !== 'Bearer ' + credential) errors.push('wrong login header');
  } else if (authorization !== undefined) {
    errors.push('authorization outside login');
  }
  if ([request.url(), request.postData(), JSON.stringify(headers)].some(v => v?.includes(credential))) {
    errors.push('credential outside login header');
  }
}

async function launch(test) {
  const context = await chromium.launchPersistentContext(profile, {
    headless: true,
    executablePath: process.env.LOOM_BROWSER_EXECUTABLE || undefined,
    args: ['--disable-background-networking']
  });
  try {
    context.setDefaultTimeout(10000);
    context.on('request', inspect);
    context.on('page', page => page.on('pageerror', error => errors.push(error.message)));
    await test(await context.newPage());
  } finally {
    await context.close();
  }
  assert.deepEqual(errors, []);
}

async function action(page, name, perform) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url() === api && r.request().postDataJSON().action === name),
    perform()
  ]);
  assert.equal(response.status(), 200, name);
  return response.json();
}

async function checkPage(page, authenticated) {
  if (authenticated) {
    await page.locator('#list').getByText('primary').waitFor();
    assert.ok(await page.locator('#login').isHidden());
  } else {
    await page.locator('#credential:enabled').waitFor();
    assert.ok(await page.locator('#app').isHidden());
    assert.equal(await page.locator('#list button').count(), 0);
    assert.equal(await page.locator('#result').textContent(), '');
  }
  assert.ok(!(await page.locator('#credential').inputValue()));
  assert.deepEqual(await page.evaluate(() => [
    localStorage.length, sessionStorage.length, document.cookie.length
  ]), [0, 0, 0]);
  const cookies = await page.context().cookies(api);
  assert.equal(cookies.length, authenticated ? 1 : 0);
  if (authenticated) {
    const [cookie] = cookies;
    assert.equal(cookie.name, '__Host-loom_devops');
    assert.ok(cookie.httpOnly && cookie.secure);
    assert.equal(cookie.sameSite, 'Strict');
    assert.ok(!cookie.value.includes(credential));
  }
}

async function resume(page, authenticated) {
  const result = await action(page, 'browser_resume', () =>
    page.url() === origin + '/' ? page.reload() : page.goto(origin));
  assert.equal(result.authenticated, authenticated);
  await checkPage(page, authenticated);
}

async function login(page, remember) {
  const box = page.locator('#remember');
  assert.ok(await box.isChecked());
  if (!remember) await box.uncheck();
  await page.locator('#credential').fill(credential);
  await action(page, 'browser_login', () => page.locator('#login button').click());
  await checkPage(page, true);
  const [cookie] = await page.context().cookies(api);
  if (remember) {
    const remaining = cookie.expires - Date.now() / 1000;
    assert.ok(Math.abs(remaining - 30 * 86400) < 60, 'remember for 30 days');
  } else {
    assert.equal(cookie.expires, -1);
  }
}

(async () => {
  await launch(async page => {
    await resume(page, false);
    await login(page, true);
    await resume(page, true);
    await resume(await page.context().newPage(), true);
  });
  await launch(async page => {
    await resume(page, true);
    const other = await page.context().newPage();
    await resume(other, true);
    await action(other, 'status', () => other.locator('#list').getByText('primary').click());
    await other.locator('#result').filter({hasText: /"version":\s*"one"/}).waitFor({state: 'attached'});
    await action(page, 'browser_logout', () => page.locator('#logout').click());
    await checkPage(page, false);
    await checkPage(other, false);
    await resume(other, false);
    await login(other, false);
    await resume(other, true);
  });
  await launch(page => resume(page, false));
  assert.equal(logins, 2, 'only explicit logins may send the credential');
})().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
