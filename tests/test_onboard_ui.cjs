// Run through test_onboard_ui.py. Serve the real document and intercept every request.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require(process.env.LOOM_PLAYWRIGHT_MODULE || 'playwright');
const html = readFileSync(0, 'utf8');
const origin = 'http://127.0.0.1:8585';
const base = {
  environment: 'west', host: 'west', base: true, purpose: '测试', capacity: 8,
  used: 0, remaining: 8, revision: 0, paused: false, offline: false,
  domains: ['*.example.com'], dockerfile: true,
};
const repo = {
  repository: 'https://github.com/example/hello', project: 'hello',
  kind: 'static', commit: '0123456789'.repeat(4), port: 80,
};
const domain = 'hello.example.com';
const service = {environment: base.environment, deployment: 'dep-hello', name: 'git-hello'};
const job = {...service, project: repo.project, operation_id: 'op-hello', action: 'publish'};
const deployed = {
  ...service, kind: 'deployment', project: repo.project, state: 'running',
  domains: [domain], ingress_status: 'pending', ingress: [{domain, path: '/'}],
};

async function mockSite(page) {
  const calls = [], errors = [];
  const inputs = action => calls.filter(c => c.action === action).map(c => c.input);
  const environments = new Map([[base.environment, base]]);
  let published = false, user;
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const request = route.request();
    if (request.url() === origin + '/' && request.method() === 'GET') {
      return route.fulfill({contentType: 'text/html; charset=utf-8', body: html});
    }
    if (request.url() !== origin + '/v1/call' || request.method() !== 'POST') {
      errors.push('unexpected request ' + request.url());
      return route.abort();
    }
    const {action, input} = request.postDataJSON();
    calls.push({action, input});
    const reply = (json, status = 200) => route.fulfill({json, status});
    if (action === 'browser_logout') user=undefined;
    if (action === 'browser_login') user=request.headers().authorization?.match(/^Bearer fixture-(manager|legacy|viewer)$/)?.[1];
    if (action.startsWith('browser_')) return reply(user
      ? {authenticated:true,ref:'tab-'+user,expires_at:Date.now()+600000}
      : {authenticated:false});
    if (!user) return reply({error: 'denied'}, 403);
    if (action === 'discover') {
      const items = Array.from(environments.keys(), environment => ({kind: 'environment', environment}));
      if (published) items.push({kind: 'project', project: repo.project}, deployed);
      const choices = {sources: [], slots: []};
      if (user !== 'legacy') choices.onboarding = {
        environments: [...environments.values()], projects: published ? [{...repo, host: base.host}] : [],
        can_manage: user === 'manager',
      };
      return reply({items, choices});
    }
    if (action === 'status') {
      return reply(input.target.deployment ? {...deployed, release_id:'release-demo', ingress_revision:1,
        ingress_status:'verified',routes:[{ingress_id:'entry',domain,path:'/',public_check:'passed',url:'https://'+domain+'/'}]}
        : environments.get(input.target.environment));
    }
    if (action === 'preview_github') {
      if (input.domain === 'taken.example.com') return reply({error: 'domain_conflict'}, 409);
      return reply({
        ...repo, ...service, domain: input.domain, updating: published,
        plan_ref: 'plan-' + inputs(action).length, expires_in_seconds: 300, expires_at: Date.now() + 300000,
      });
    }
    if (action === 'publish_github') return reply({...job, plan_ref: input.plan_ref, status: 'queued'});
    if (action === 'get_operation') {
      published = true;
      environments.set(base.environment, {...base, used: 1, remaining: 7});
      return reply({...job, status: 'succeeded', ingress_status: 'pending', actual:'release-demo',
        ingress_revision:1, ingress:[{ingress_id:'entry',domain,path:'/',public_check:'pending'}]});
    }
    if (action === 'configure_environment') {
      const {environment, purpose, capacity, paused, expected_revision} = input;
      const updated = {...base, base: false, environment, purpose, capacity, paused, revision: expected_revision + 1};
      environments.set(environment, updated);
      return reply(updated);
    }
    errors.push('unexpected action ' + action);
    return route.abort();
  });
  return {inputs, errors};
}

async function run(page, scenario) {
  page.setDefaultTimeout(5000);
  const {inputs, errors} = await mockSite(page);
  const el = id => page.locator('#' + id);
  const field = name => el('fields').locator('[name="' + name + '"]');
  async function login(actor) {
    await el('credential').fill('fixture-' + actor);
    await el('credential').press('Enter');
    await el('app').waitFor();
    assert.equal(await el('credential').inputValue(), '');
  }
  async function close(id) {
    await el(id).locator('.close').click();
    await el(id).waitFor({state: 'hidden'});
  }
  async function review() {
    await el('preview').click();
    await page.locator('#confirm:enabled').waitFor();
    return el('planView').innerText();
  }
  async function logout() {
    if (page.viewportSize().width === 390) await el('toggle').click();
    await el('logout').click();
    await el('credential').waitFor();
    for (const id of ['fields', 'planView', 'details', 'result', 'list']) {
      assert.equal(await el(id).textContent(), '', id);
    }
    assert.ok(await el('confirm').isDisabled());
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
  }

  await page.goto(origin);
  await login('manager');
  assert.equal(inputs('discover')[0].include_choices, true);
  if (scenario === 'github') {
    await el('create').filter({hasText: 'GitHub'}).click();
    await field('repository').waitFor();
    assert.ok(await el('advanced').isHidden());
    await field('repository').fill('https://example.com/example/hello');
    await field('domain').fill(domain);
    await el('preview').click();
    await page.locator('#message[data-error]').waitFor();
    await field('repository').fill(repo.repository);
    await field('domain').fill('https://' + domain);
    await el('preview').click();
    await el('message').filter({hasText: '域名'}).waitFor();
    assert.deepEqual(inputs('preview_github'), []);
    await field('domain').fill('taken.example.com');
    await el('preview').click();
    await el('message').filter({hasText: '已被使用'}).waitFor();
    assert.ok(await el('confirm').isDisabled());

    await field('domain').fill('first.example.com');
    assert.match(await review(), /first\.example\.com/);
    await el('revise').click();
    await el('domainHint').getByText(domain, {exact: true}).click();
    await el('githubOptions').locator('summary').click();
    await field('project').fill(repo.project);
    await field('port').fill(String(repo.port));
    assert.ok(await el('confirm').isDisabled());
    const plan = await review();
    assert.ok(plan.includes(domain) && plan.includes(repo.commit.slice(0, 7)), plan);
    assert.doesNotMatch(await el('editor').innerText(), /fixture-manager/);
    assert.equal(await el('planView').locator('a[href*="' + domain + '"]').count(), 0);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.ok(await el('editor').locator('.scroll').evaluate(e => e.scrollWidth <= e.clientWidth));
    const draft = {repository: repo.repository, environment: base.environment};
    assert.deepEqual(inputs('preview_github'), [
      {...draft, domain: 'taken.example.com'}, {...draft, domain: 'first.example.com'},
      {...draft, domain, project: repo.project, port: repo.port},
    ]);
    assert.deepEqual(inputs('publish_github'), []);
    await el('confirm').click();
    await el('record').getByText('排队中').waitFor();
    assert.deepEqual(inputs('publish_github'), [{plan_ref: 'plan-3'}]);
    await el('progress').click();
    await el('record').getByText(/公网地址仍在验证/).waitFor();
    assert.deepEqual(inputs('get_operation')[0], {operation_id: job.operation_id});
    assert.equal(await el('record').locator('a').count(), 0);
    await el('record').locator('a[href="https://' + domain + '/"]').waitFor();
    assert.equal(inputs('publish_github').length, 1);
    await el('record').getByText('查看运行情况').click();
    await el('change').click();
    assert.equal(await field('repository').inputValue(), repo.repository);
    assert.ok(!await field('repository').isEditable());
    assert.equal(await field('environment').inputValue(), base.environment);
    assert.equal(await field('domain').inputValue(), domain);
    // Change the address while the first preview is in flight. Its late reply
    // must neither arm confirmation nor block the next preview.
    await page.route(origin + '/v1/call', async route => {
      await field('domain').fill('changed.example.com');
      await route.fallback();
    }, {times: 1});
    const stale = page.waitForResponse(r => r.request().postDataJSON()?.action === 'preview_github');
    await el('preview').click();
    await (await stale).finished();
    assert.ok(await el('confirm').isDisabled());
    assert.match(await review(), /changed\.example\.com/);
    assert.deepEqual(inputs('publish_github'), [{plan_ref: 'plan-3'}]);
    await close('editor');
    await close('drawer');
    await logout();
    await login('legacy');
    assert.ok(await el('create').isHidden());
    await el('tasks').getByText('上线新服务').click();
    assert.equal(await el('action').inputValue(), 'publish');
  } else {
    const openEnvironments = () => el('menu').locator('[data-page="environment"]').click();
    const openRow = name => el('list').getByText(name, {exact: true}).click();
    await openEnvironments();
    await openRow(base.environment);
    await el('editEnvironment').click();
    for (const key of ['environment', 'base', 'capacity']) assert.ok(!await field(key).isEditable(), key);
    await close('editor');
    await close('drawer');

    await el('create').click();
    const purpose = '展示 <em>QA</em> & 测试';
    const child = {environment: 'staging', base: base.environment, purpose, capacity: 3, paused: false};
    await field('environment').fill(child.environment);
    await field('base').selectOption(child.base);
    await field('purpose').fill(purpose);
    await field('capacity').fill(String(base.capacity + 1));
    await el('preview').click();
    await page.locator('#message[data-error]').waitFor();
    assert.ok(await el('confirm').isDisabled());
    await field('capacity').fill(String(child.capacity));
    assert.ok((await review()).includes(purpose));
    assert.equal(await el('planView').locator('em').count(), 0);
    assert.deepEqual(inputs('configure_environment'), []);
    await el('confirm').click();
    await openRow(child.environment);
    await el('editEnvironment').click();
    const create = {...child, expected_revision: 0};
    assert.deepEqual(inputs('configure_environment'), [create]);
    assert.equal(await field('purpose').inputValue(), purpose);
    assert.ok(!await field('base').isEditable());
    await field('capacity').fill('4');
    await field('paused').check();
    await review();
    assert.deepEqual(inputs('configure_environment'), [create]);
    await el('confirm').click();
    await el('editor').waitFor({state: 'hidden'});
    assert.deepEqual(inputs('configure_environment'), [create, {
      ...child, capacity: 4, paused: true, expected_revision: 1,
    }]);
    if (await el('drawer').isVisible()) await close('drawer');
    await logout();
    await login('viewer');
    await openEnvironments();
    assert.ok(await el('create').isHidden());
    await openRow(child.environment);
    await el('details').getByText(purpose, {exact: true}).waitFor();
    await el('details').getByText('已暂停', {exact: true}).waitFor();
    assert.ok(await el('editEnvironment').isHidden());
    assert.equal(await el('details').locator('em').count(), 0);
    await el('change').click();
    await el('create').click();
    assert.equal(await field('environment').inputValue(), child.environment);
    assert.ok(await el('preview').isDisabled());
    await field('environment').selectOption(base.environment);
    assert.ok(await el('preview').isEnabled());
  }
  assert.deepEqual(errors, []);
}

(async () => {
  const scenario = process.argv[2];
  const viewport = scenario === 'github' ? {width: 390, height: 844} : {width: 1280, height: 800};
  const browser = await chromium.launch({headless: true, executablePath: process.env.LOOM_BROWSER_EXECUTABLE});
  try {
    await run(await browser.newPage({viewport}), scenario);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
