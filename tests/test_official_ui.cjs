// Run through test_official_ui.py. Only the rendered console runs in the browser.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require(process.env.LOOM_PLAYWRIGHT_MODULE || 'playwright');
const html = readFileSync(0, 'utf8');
const origin = 'http://127.0.0.1:8585';
const environment = 'west';
const launches = {
  launch: {environment, service: 'postgres', project: 'data', name: 'pg-1', source: 'trusted', revision: '17'},
  registry: {environment, service: 'registry', project: 'packages', name: 'index-2', source: 'index', revision: 'v2'},
  chat: {environment, service: 'chat', project: 'messages', name: 'team-2', source: 'team', revision: 'v3'},
};
const ra = {kind: 'deployment', environment, project: 'tools', name: 'agent-1', deployment: 'dep-ra', state: 'running'};
const redis = {kind: 'deployment', environment, project: 'cache', name: 'cache-1', deployment: 'dep-redis', state: 'stopped'};

async function mockSite(page, scenario, choice) {
  const restricted = scenario === 'restricted', linked = scenario === 'links';
  const {service, source, project, revision, name} = choice;
  const slot = {environment, project, name};
  const deployed = {kind: 'deployment', ...slot, deployment: 'dep-' + service, state: 'running'};
  const job = {action: 'publish', ...slot, deployment: deployed.deployment, operation_id: 'op-' + service};
  const registration = service !== 'chat';
  const calls = [], errors = [];
  const actions = ['publish', 'build', 'deploy', 'get_operation', 'save_project', 'change_runtime', 'preflight', 'status'];
  const ready = {state: 'ready', approval: 'approved', expires_in_seconds: 300};
  let published = false;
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
    const reply = json => route.fulfill({json});
    if (action === 'browser_resume') return reply({authenticated: true, ref: 'tab', expires_at: Date.now() + 600000});
    if (action === 'discover') {
      if (!input.include_choices) errors.push('missing discover choices');
      const deployments = published ? [ra, redis, deployed] : [ra, redis];
      const items = [
        {kind: 'environment', environment},
        ...deployments.map(d => ({kind: 'project', project: d.project})),
        ...deployments,
      ];
      const sources = [
        {source, official: service, project, registered: published || !registration, current: revision, revisions: [revision], can_launch: !restricted},
        {source: 'agent', official: 'ra', project: ra.project, registered: true, current: 'v1', revisions: ['v1'], can_launch: true},
        {source: 'store', official: 'redis', project: redis.project, registered: true, current: '7', revisions: ['7'], can_launch: true},
      ];
      const links = linked ? [
        {id: 'ops', official: 'oic', environment, name: '运维主机'},
        {id: 'work', official: 'oic', environment, name: '工作区主机'},
        {id: 'proxy', official: 'nginx', environment, name: '内网代理'},
        {id: 'db', official: 'postgres', environment, name: '业务数据库'},
      ] : [];
      if (linked) items.push({kind: 'environment', environment: 'other'});
      if (!registration && !published) items.push({kind: 'project', project});
      const slots = published ? [] : [slot];
      if (service !== 'postgres') slots.unshift({...slot, name: 'spare'});
      return reply({items, choices: {links, actions, intents: restricted ? [] : ['start'], sources, slots}});
    }
    if (action === 'status') {
      const dep = [ra, redis, deployed].find(d => d.deployment === input.target.deployment);
      if (dep) return reply(dep);
    }
    calls.push({action, input});
    if (action === 'official_status') return reply({states: {ops:'running', work:'stopped'}});
    if (action === 'preview_official' && input.name === 'spare') {
      return route.fulfill({status: 409, json: {error: 'official_site_mismatch'}});
    }
    if (action === 'preview_official') return reply({
      ...ready, action: 'publish', plan_ref: 'plan-' + service, registration, service,
      source, revision, target: {environment, project, deployment: deployed.deployment},
    });
    if (action === 'publish_official') return reply({...job, status: 'queued'});
    if (action === 'get_operation') {
      if (scenario === 'failed') return reply({...job, status: 'failed', code: 'official_service_unavailable'});
      published = true;
      return reply({...job, status: 'succeeded'});
    }
    if (action === 'preflight') return reply({
      ...ready, action: 'change_runtime', intent: 'start', plan_ref: 'plan-start',
      target: {environment, project: redis.project, deployment: redis.deployment},
    });
    if (action === 'change_runtime') return reply({
      action, operation_id: 'op-start', status: 'succeeded', deployment: redis.deployment,
    });
    errors.push('unexpected action ' + action);
    return route.abort();
  });
  return {calls, errors};
}

async function run(page, scenario) {
  page.setDefaultTimeout(5000);
  const choice = scenario === 'failed' ? launches.chat : launches[scenario] || launches.launch;
  const {service} = choice;
  const {calls, errors} = await mockSite(page, scenario, choice);
  const card = id => page.locator('#taskBody [data-service="' + id + '"]');
  const open = async () => {
    await page.locator('#tasks').getByText('发现服务', {exact: true}).click();
    await page.locator('#picker').waitFor();
    await card(service).waitFor();
  };
  async function noLaunch(id) {
    await card(id).waitFor();
    for (const button of await card(id).getByRole('button', {name: /一键拉起|启动/}).all()) {
      assert.ok(await button.isDisabled(), id);
    }
  }
  async function fits(selector) {
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.ok(await page.locator(selector).evaluate(e => e.scrollWidth <= e.clientWidth), selector);
  }
  const confirm = page.locator('#editor #confirm:enabled');
  await page.goto(origin);
  await open();
  if (launches[scenario]) {
    await fits('#picker');
    await fits('#taskBody');
    const search = page.locator('#taskBody input[type=search]');
    await card('redis').waitFor();
    await search.fill(({registry: '托管', chat: '适配器'})[service] || service);
    await card('redis').waitFor({state: 'hidden'});
    const title = {registry: 'OI Registry', chat: 'Loom Chat', postgres: 'PostgreSQL'}[service];
    await card(service).getByText(title, {exact: true}).waitFor();
    await search.clear();
    await card('redis').waitFor();
    const note = {
      registry: /现有 OIC.*托管.*索引.*查询与发布分别授权/,
      chat: /同时启动.*回环地址.*Chat 服务.*同机 OI 适配器.*会话持久保存.*按绑定身份访问/,
    }[service];
    if (note) {
      assert.match(await card(service).innerText(), note);
      await card(service).getByRole('combobox').selectOption({index: 1});
    }
    await card(service).getByRole('button', {name: '一键拉起'}).click();
    await confirm.waitFor();
    await fits('#editor .scroll');
    const purpose = await page.locator('#purpose').innerText();
    assert.equal(purpose.includes('登记项目'), service !== 'chat');
    if (note) {
      assert.match(purpose, note);
      assert.match(purpose, /通过 OIS 验证.*不新增公网端口或域名/);
    } else assert.doesNotMatch(purpose, /OIC|OIS/);
    const plan = await page.locator('#planView').innerText();
    for (const value of [choice.name, choice.project, environment, choice.revision, choice.source]) {
      assert.ok(plan.includes(value), plan);
    }
    const preview = {action: 'preview_official', input: choice};
    assert.deepEqual(calls, [preview]);
    await confirm.click();
    await page.locator('#record').getByText('已完成').waitFor();
    assert.deepEqual(calls, [
      preview,
      {action: 'publish_official', input: {plan_ref: 'plan-' + service, confirm: true}},
      {action: 'get_operation', input: {operation_id: 'op-' + service}},
    ]);
    await page.locator('#record').getByText('查看运行情况').click();
    await page.locator('#details').getByText('运行中', {exact: true}).waitFor();
    assert.equal(await page.locator('#summary').innerText(), choice.name);
    if (note) {
      await page.locator('#drawer .close').click();
      await open();
      await card(service).getByText('运行中', {exact: true}).waitFor();
      await noLaunch(service);
      assert.doesNotMatch(await card(service).innerText(), note);
    }
  } else if (scenario === 'failed') {
    const launch = card(service).getByRole('button', {name: '一键拉起'});
    await launch.click();
    await page.locator('#planView').getByText(/站点配置.*部署位置不符/).waitFor();
    assert.ok(await page.locator('#confirm').isDisabled());
    assert.deepEqual(calls, [{action: 'preview_official', input: {...choice, name: 'spare'}}]);
    await page.locator('#revise').click();
    await card(service).getByRole('combobox').selectOption({index: 1});
    await launch.click();
    await confirm.click();
    await page.locator('#record').getByText(/服务未通过 OIS 验证/).waitFor();
    assert.equal(await page.locator('#record').getByText('查看运行情况').count(), 0);
    assert.deepEqual(calls.slice(1), [
      {action: 'preview_official', input: choice},
      {action: 'publish_official', input: {plan_ref: 'plan-chat', confirm: true}},
      {action: 'get_operation', input: {operation_id: 'op-chat'}},
    ]);
  } else if (scenario === 'links') {
    await card('oic').getByText('运行中', {exact:true}).waitFor();
    await card('oic').getByText('已停止', {exact:true}).waitFor();
    await card('nginx').getByText('待核实', {exact:true}).waitFor();
    assert.equal(await card('oic').getByText('只读').count(), 2);
    assert.equal(await card('oic').getByRole('button').count(), 0);
    const body = page.locator('#taskBody');
    await body.getByRole('button',{name:/已接入/}).click();
    assert.equal(await body.locator('[data-service]').count(), 5);
    await card('postgres').getByText('可新建独立实例').waitFor();
    await card('postgres').getByText('业务数据库').waitFor();
    await body.locator('input[type=search]').fill('运维主机');
    assert.equal(await body.locator('[data-service]').count(), 1);
    await card('oic').getByText('运维主机').waitFor();
    await fits('#taskBody');
    await page.locator('#taskScope select').selectOption('other');
    await card('oic').getByText('待接入').waitFor();
    assert.equal(await body.getByText('只读').count(), 0);
    assert.deepEqual(calls, [{action:'official_status',input:{environment}}]);
  } else if (scenario === 'existing') {
    await noLaunch('ois');
    await noLaunch('ra');
    await card('ra').getByRole('button', {name: '查看服务'}).click();
    await page.locator('#details').getByText('运行中', {exact: true}).waitFor();
    assert.equal(await page.locator('#summary').innerText(), ra.name);
    assert.deepEqual(calls, []);
    await page.locator('#drawer .close').click();
    await open();
    await card('redis').getByRole('button', {name: '启动', exact: true}).click();
    await confirm.waitFor();
    await page.locator('#revise').click();
    await card('redis').waitFor();
    assert.deepEqual(calls.map(c => c.action), ['preflight']);
    calls.length = 0;
    await card('redis').getByRole('button', {name: '启动', exact: true}).click();
    await confirm.waitFor();
    const start = {action: 'preflight', input: {
      action: 'change_runtime', input: {deployment: redis.deployment, intent: 'start'},
    }};
    assert.deepEqual(calls, [start]);
    await confirm.click();
    await page.locator('#record').getByText('已完成').waitFor();
    assert.deepEqual(calls, [start, {action: 'change_runtime', input: {plan_ref: 'plan-start', confirm: true}}]);
  } else {
    // The site can list a source and a free slot while withholding launch approval.
    for (const id of ['postgres', 'redis', 'ois', 'registry', 'chat']) await noLaunch(id);
    for (const id of ['registry', 'chat']) {
      assert.doesNotMatch(await card(id).innerText(), /现有 OIC|同时启动/);
      await card(id).getByRole('button', {name: '接入说明'}).click();
      await card(id).getByText(/已接入 OIS 的 OIC/).waitFor();
    }
    await card('postgres').getByText('需授权').waitFor();
    await card('ois').getByText('待接入').waitFor();
    await card('ois').getByRole('button', {name: '接入说明'}).click();
    await card('ois').getByText(/OIS 配置/).waitFor();
    await page.locator('#taskBody').getByRole('button', {name: /可拉起/}).click();
    await page.locator('#taskBody').getByText('查看全部').waitFor();
    assert.equal(await page.locator('#taskBody [data-service]').count(), 0);
    assert.deepEqual(calls, []);
  }
  assert.deepEqual(errors, []);
}

(async () => {
  const scenario = process.argv[2];
  const viewport = ['links', 'launch', 'chat'].includes(scenario) ? {width: 390, height: 844} : {width: 1280, height: 800};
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
