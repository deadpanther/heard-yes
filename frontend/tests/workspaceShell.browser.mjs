// Real routes + disposable backend only. Never supply a real staff credential file.
// Usage: node frontend/tests/workspaceShell.browser.mjs <tools/node_modules> <owner-fixture-access.json> [base-url] [output-dir]
import assert from 'node:assert/strict';
import { readFile, mkdir, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';

const [tools, credentialFile, target = 'http://127.0.0.1:3001', output = 'dist/obsidian-ui-check'] = process.argv.slice(2);
if (!tools || !credentialFile) throw new Error('Provide browser tools and the disposable owner fixture access file.');
const origin = new URL(target);
if (!['127.0.0.1', 'localhost'].includes(origin.hostname) || origin.protocol !== 'http:' || origin.username || origin.password)
  throw new Error('This check requires a loopback HTTP disposable fixture.');
const access = JSON.parse(await readFile(credentialFile, 'utf8'));
if (access.synthetic_only !== true || access.fixture !== 'owner-workspace' || typeof access.owner !== 'string')
  throw new Error('Refusing access without the disposable fixture marker.');
const require = createRequire(import.meta.url);
const { chromium } = require(resolve(tools, 'playwright'));
await mkdir(output, { recursive: true });
await rm(resolve(output, 'checks.json'), { force: true });
await rm(resolve(output, 'failure.png'), { force: true });
const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, reducedMotion: 'reduce' });
const checks = [];
const syntheticName = `Harbor Guided Front Desk ${Date.now().toString(36)}`;
let stage = 'onboarding';
const nav = () => page.getByRole('navigation', { name: 'Workspace navigation', exact: true });
// Next keeps earlier routes hidden. Labels must belong to the current, visible page.
const main = () => page.getByRole('main');
async function geometry(name) {
  const size = await page.evaluate(() => {
    const content = [...document.querySelectorAll('.dashboard-content')].find((node) => node.checkVisibility());
    return { viewport: innerWidth, documentWidth: document.documentElement.scrollWidth,
      contentWidth: content?.clientWidth ?? null, contentScrollWidth: content?.scrollWidth ?? null };
  });
  assert.ok(size.documentWidth <= size.viewport);
  if (size.contentWidth !== null) assert.ok(size.contentScrollWidth <= size.contentWidth + 1);
  await page.screenshot({ path: resolve(output, name + '.png'), fullPage: true });
  checks.push({ name, ...size, passed: true });
}
async function signInAdmin(button) {
  const previousStage = stage;
  const submit = page.getByRole('button', { name: button, exact: true });
  await submit.waitFor();
  stage = previousStage + '-fill';
  await main().getByLabel('Admin credential', { exact: true }).fill(access.owner);
  stage = previousStage + '-submit';
  await submit.click();
  stage = previousStage;
}
try {
  await page.goto(new URL('/getting-started', origin).href);
  await page.getByRole('heading', { name: 'Three steps to make it yours' }).waitFor();
  await geometry('getting-started-desktop');
  await page.getByText('Creating the first administrator?', { exact: true }).click();
  await page.getByText('uv run --locked python -m app.workflows.cli add-user --id owner-admin --role admin', { exact: true }).waitFor();

  stage = 'mobile-navigation';
  await page.setViewportSize({ width: 390, height: 844 });
  await geometry('getting-started-mobile');
  const menu = page.getByRole('button', { name: 'Open navigation', exact: true });
  await menu.click();
  const drawer = page.getByRole('dialog', { name: 'Workspace navigation', exact: true });
  await drawer.waitFor();
  assert.equal(await page.locator('.dashboard-body').evaluate((node) => node.inert), true);
  const first = drawer.getByRole('link').first(), last = drawer.getByRole('link').last();
  await last.focus(); await page.keyboard.press('Tab');
  assert.equal(await first.evaluate((node) => node === document.activeElement), true);
  await page.keyboard.press('Shift+Tab');
  assert.equal(await last.evaluate((node) => node === document.activeElement), true);
  await page.keyboard.press('Escape');
  assert.equal(await drawer.count(), 0);
  assert.equal(await menu.evaluate((node) => node === document.activeElement), true);
  await menu.click(); await page.setViewportSize({ width: 1024, height: 900 });
  await drawer.waitFor({ state: 'detached' });
  assert.equal(await page.locator('.dashboard-body').evaluate((node) => node.inert), false);
  checks.push({ name: 'drawer-focus-escape-and-resize', passed: true });

  stage = 'admin-dirty-draft';
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole('link', { name: 'Start business setup', exact: true }).click();
  await signInAdmin('Continue to business setup');
  const businessName = main().getByLabel('Business name', { exact: true });
  await businessName.waitFor();
  const resizer = page.getByRole('separator', { name: 'Resize sidebar', exact: true });
  const oldWidth = Number(await resizer.getAttribute('aria-valuenow'));
  await resizer.focus(); await page.keyboard.press('ArrowRight');
  assert.equal(Number(await resizer.getAttribute('aria-valuenow')), oldWidth + 10);
  await nav().getByRole('link', { name: 'Business setup', exact: true }).click();
  await businessName.waitFor(); // The active route must keep its credential.
  await businessName.fill(syntheticName);
  await nav().getByRole('link', { name: 'Team access', exact: true }).click();
  const leave = page.getByRole('dialog', { name: 'Keep your setup changes?', exact: true });
  await leave.waitFor(); await leave.getByRole('button', { name: 'Keep editing', exact: true }).click();
  assert.equal(await businessName.inputValue(), syntheticName);
  await page.getByRole('link', { name: 'Try caller view', exact: true }).click();
  await leave.waitFor(); await leave.getByRole('button', { name: 'Keep editing', exact: true }).click();

  stage = 'mobile-admin-draft';
  await page.setViewportSize({ width: 390, height: 844 });
  await geometry('admin-business-mobile');
  await menu.click();
  await drawer.getByRole('link', { name: 'Team access', exact: true }).click();
  await leave.waitFor();
  assert.equal(await drawer.count(), 0);
  await leave.getByRole('button', { name: 'Keep editing', exact: true }).click();
  assert.equal(await businessName.inputValue(), syntheticName);
  checks.push({ name: 'active-route-and-dirty-draft-guards', passed: true });

  stage = 'preview-and-save';
  for (let index = 0; index < 4; index++) await page.getByRole('button', { name: /^Next:/ }).click();
  await page.getByRole('button', { name: 'Run draft preview', exact: true }).click();
  await page.getByText('Script passed', { exact: true }).first().waitFor();
  assert.equal(await page.getByText('Script passed', { exact: true }).count(), 3);
  await geometry('admin-review-mobile');
  await page.getByRole('button', { name: 'Save setup', exact: true }).click();
  await page.getByRole('status').filter({ hasText: /Setup saved as revision/ }).waitFor();
  await page.getByRole('link', { name: 'Try caller view', exact: true }).click();
  await page.getByRole('heading', { level: 1, name: /Harbor Guided Front Desk/ }).waitFor();
  assert.equal(await nav().count(), 0);
  await geometry('caller-mobile');
  await page.goBack();
  await page.getByRole('button', { name: 'Continue to business setup', exact: true }).waitFor();
  assert.equal(await main().getByLabel('Admin credential', { exact: true }).inputValue(), '');
  checks.push({ name: 'synthetic-preview-save-caller-and-back-signout', passed: true });

  stage = 'booking-dirty-draft';
  await page.setViewportSize({ width: 1440, height: 1000 });
  await nav().getByRole('link', { name: 'Booking rules', exact: true }).click();
  stage = 'booking-signin';
  await signInAdmin('Load booking settings');
  const duration = main().getByLabel('Service duration (minutes)', { exact: true });
  stage = 'booking-provider-load';
  await duration.waitFor(); await duration.fill('45');
  stage = 'booking-veto';
  page.once('dialog', (dialog) => dialog.dismiss());
  await nav().getByRole('link', { name: 'Team access', exact: true }).click();
  assert.equal(new URL(page.url()).pathname, '/booking');
  assert.equal(await duration.inputValue(), '45');
  stage = 'booking-confirmed-leave';
  page.once('dialog', (dialog) => dialog.accept());
  await nav().getByRole('link', { name: 'Team access', exact: true }).click();
  await page.getByRole('button', { name: 'Continue to team access', exact: true }).waitFor();
  assert.equal(await main().getByLabel('Admin credential', { exact: true }).inputValue(), '');
  checks.push({ name: 'booking-veto-and-confirmed-leave', passed: true });

  stage = 'overview-and-staff';
  await nav().getByRole('link', { name: 'Overview', exact: true }).click();
  await main().getByLabel('Staff credential', { exact: true }).fill(access.owner);
  await page.getByRole('button', { name: 'Open overview', exact: true }).click();
  await page.getByRole('heading', { name: 'Keep your front desk ready', exact: true }).waitFor();
  await geometry('overview-desktop');
  await page.setViewportSize({ width: 390, height: 844 });
  await geometry('overview-mobile');
  await menu.click(); await drawer.getByRole('link', { name: 'Callbacks', exact: true }).click();
  await page.getByRole('button', { name: 'Open queue', exact: true }).waitFor();
  await main().getByLabel('Staff token', { exact: true }).fill(access.owner);
  await page.getByRole('button', { name: 'Open queue', exact: true }).click();
  await page.getByRole('group', { name: 'Search total and current page' }).waitFor();
  await geometry('callbacks-mobile');
  await page.goBack();
  await page.getByRole('button', { name: 'Open overview', exact: true }).waitFor();
  assert.equal(await main().getByLabel('Staff credential', { exact: true }).inputValue(), '');
  checks.push({ name: 'overview-callback-navigation-clears-credentials', passed: true });

  // The docked sidebar reduces content width. Check the adjacent breakpoints on every remaining workspace.
  for (const route of ['team', 'booking', 'diagnostics', 'workbench']) {
    stage = `layout-${route}`;
    await page.goto(new URL('/' + route, origin).href);
    if (route === 'workbench') {
      await main().getByLabel('Staff credential', { exact: true }).fill(access.owner);
      await page.getByRole('button', { name: 'Sign in securely', exact: true }).click();
      await page.getByRole('heading', { name: 'Every request, accounted for.', exact: true }).waitFor();
    } else {
      await signInAdmin(route === 'team' ? 'Continue to team access' : route === 'booking' ? 'Load booking settings' : 'Continue to diagnostics');
      if (route === 'team') await page.getByText('Last active admin. Enroll another admin before revoking this access.').waitFor();
      if (route === 'booking') await main().getByLabel('Service duration (minutes)', { exact: true }).waitFor();
      if (route === 'diagnostics') await page.getByRole('heading', { name: 'No saved provider observations' }).waitFor();
    }
    for (const width of [320, 768, 960, 1280]) {
      stage = `layout-${route}-${width}`;
      await page.setViewportSize({ width, height: 900 });
      await geometry(`${route}-${width}`);
    }
  }

  const report = { passed: true, checks };
  await writeFile(resolve(output, 'checks.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report));
} catch (error) {
  // Keep tokens, form values, DOM and Playwright call logs out of reports.
  await page.screenshot({ path: resolve(output, 'failure.png'), mask: [page.locator('input[type="password"]')] }).catch(() => {});
  const report = { passed: false, stage, route: new URL(page.url()).pathname, error: error.name };
  await writeFile(resolve(output, 'checks.json'), JSON.stringify(report, null, 2));
  console.error(JSON.stringify(report));
  process.exitCode = 1;
} finally { await browser.close(); }
