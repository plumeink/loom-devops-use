"""Check the network panel against an isolated API fixture in a disposable browser."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path


class IngressUI(unittest.TestCase):
    def test_intents_and_logout(self):
        node = shutil.which("node")
        module = os.getenv("LOOM_PLAYWRIGHT_MODULE", "playwright")
        if (
            not node
            or subprocess.run(
                [node, "-e", "require.resolve(process.argv[1])", module],
                check=False,
                stderr=subprocess.DEVNULL,
            ).returncode
        ):
            self.skipTest("requires installed Playwright or LOOM_PLAYWRIGHT_MODULE")
        env = dict(os.environ)
        env.pop("LOOM_DEVOPS_DATABASE_URL", None)
        result = subprocess.run(
            [node, "-e", BROWSER_TEST],
            check=False,
            input=(Path(__file__).resolve().parents[1] / "web/index.html").read_text(
                encoding="utf-8"
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


BROWSER_TEST = r"""
const assert = require('node:assert/strict');
const html = require('node:fs').readFileSync(0, 'utf8');
const { chromium } = require(process.env.LOOM_PLAYWRIGHT_MODULE || 'playwright');
const env = {kind:'environment',environment:'test'};
const dep = {kind:'deployment',deployment:'dep-x',domains:['old.example.com']};
const old = {domain:'old.example.com',endpoint:'web',path:'/music',ingress_id:'ing-x',
  edges:['bj'],strategy:'single',backends:[{group:'default',weight:100}],access:'authenticated'};
const network = {zones:['example.com'],edges:['bj'],tunnels:['west'],endpoints:['web']};
const requests = [], errors = [];
async function check(page) {
  page.setDefaultTimeout(4000);
  page.on('pageerror', e => errors.push(String(e)));
  await page.route('**/*', async route => {
    const request = route.request();
    if (request.url() === 'http://127.0.0.1:8585/') {
      return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
    }
    if (request.url() !== 'http://127.0.0.1:8585/v1/call') return route.abort();
    const {action,input} = request.postDataJSON();
    requests.push({action,input});
    if (action === 'discover') return route.fulfill({json:{items:input.query?[dep]:[env,dep]}});
    if (action === 'status') return route.fulfill({json:input.target.environment?{...env,network}:
      {...dep,ingress_revision:3,ingress_status:'pending',ingress:[old],
       public_checks:[{domain:old.domain,business:'pending',code:'dns_not_ready'}]}});
    if (action === 'preflight') return route.fulfill({json:{state:'ready',plan_ref:'plan-x',approval:'approved'}});
    if (action === 'set_ingress') return route.fulfill({json:{operation_id:'op-1'}});
    errors.push('unexpected call: '+action);
    return route.abort();
  });
  const $ = id => page.locator('#'+id);
  const button = name => $('routes').getByRole('button',{name});
  const draft = async () => JSON.parse(await $('args').inputValue());
  const preview = async () => {
    await $('preview').click();
    await page.waitForSelector('#confirm:enabled');
    assert.equal(requests.at(-1).action,'preflight');
    return requests.at(-1).input;
  };
  await page.goto('http://127.0.0.1:8585/');
  await page.getByLabel('管理凭据').fill('fixture');
  await page.getByLabel('管理凭据').press('Enter');
  await $('list').getByText('test').click();
  for (const key of Object.values(network)) await $('routes').getByText(key[0]).waitFor();
  await page.getByLabel('搜索').fill(old.domain);
  await page.getByLabel('搜索').press('Enter');
  await $('list').getByText('test').waitFor({state:'detached'});
  assert.equal(requests.at(-1).input.query,old.domain);
  await $('list').getByText(old.domain).click();
  await button('撤下').waitFor();
  assert.match(await $('networkIntro').innerText(),/等待公网验证/);
  assert.match(await $('routes').innerText(),/解析尚未就绪/);
  assert.equal(await $('routes').locator('a').count(),0);
  assert.match(await $('routes').innerText(),/old\.example\.com\/music/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await $('args').fill(JSON.stringify({deployment:dep.deployment,revision:'r1'}));
  await $('publishDomain').fill('new.example.com');
  assert.deepEqual(await preview(),{action:'publish',input:{
    deployment:dep.deployment,revision:'r1',ingress:[{domain:'new.example.com'}]}});
  await button('增加别名').click();
  assert.ok(await $('confirm').isDisabled());
  await $('routeDomain').fill('alias.example.com');
  await $('prepareRoute').click();
  const alias = {domain:'alias.example.com',path:'/music',endpoint:'web',
                 backends:old.backends,access:'authenticated'};
  const base = {deployment:dep.deployment,expected_revision:3};
  const remove = [{ingress_id:'ing-x',fallback:'deny'}];
  assert.deepEqual(await draft(),{...base,add:[alias]});
  await button('更换域名').click();
  await $('routeDomain').fill('alias.example.com');
  await $('prepareRoute').click();
  assert.deepEqual(await draft(),{...base,add:[alias],remove});
  await button('撤下').click();
  assert.deepEqual(await draft(),{...base,remove});
  await $('routeDomain').fill('other.example.com');
  await $('prepareRoute').click();
  assert.deepEqual(await preview(),{action:'set_ingress',input:{
    ...base,add:[{domain:'other.example.com',path:'/'}]}});
  assert.equal(requests.filter(r=>r.action==='set_ingress').length,0);
  await $('confirm').click();
  await $('result').getByText(/op-1/).waitFor();
  assert.deepEqual(requests.at(-1),{action:'set_ingress',input:{plan_ref:'plan-x',confirm:true}});
  await button('增加别名').click();
  await $('routeDomain').fill('private.example.com');
  await $('logout').click();
  assert.ok(await $('ingressForm').isHidden());
  for (const id of ['routeDomain','routeEndpoint','publishDomain']) assert.equal(await $(id).inputValue(),'');
  assert.equal(await $('routes').innerText(),'');
  assert.equal((await $('args').inputValue()).includes(dep.deployment),false);
  assert.ok(await $('confirm').isDisabled());
  assert.deepEqual(errors,[]);
}
(async () => {
  const browser = await chromium.launch({headless:true,executablePath:process.env.LOOM_BROWSER_EXECUTABLE});
  try {await check(await browser.newPage({viewport:{width:390,height:844}}))}
  finally {await browser.close()}
})().catch(e => { console.error(e); process.exitCode=1; });
"""
