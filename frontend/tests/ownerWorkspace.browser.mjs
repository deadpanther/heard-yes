// Actual routed pages and backend, using only credentials from the disposable owner fixture.
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';

const [tools, credentialFile, target = 'http://127.0.0.1:3000', output = 'dist/owner-layout'] = process.argv.slice(2);
if (!tools || !credentialFile) throw new Error('Usage: ownerWorkspace.browser.mjs <tools/node_modules> <synthetic-credential-file> [base-url] [output-dir]');
const origin = new URL(target);
if (!['127.0.0.1', 'localhost'].includes(origin.hostname) || origin.protocol !== 'http:' || origin.username || origin.password)
  throw new Error('Use a loopback HTTP disposable fixture, never a live deployment.');
let access;
try { access = JSON.parse(await readFile(credentialFile, 'utf8')); }
catch { throw new Error('The synthetic credential file could not be read.'); }
if (access.synthetic_only !== true || access.fixture !== 'owner-workspace' || typeof access.owner !== 'string')
  throw new Error('Refusing credentials without the disposable owner fixture marker.');
const require = createRequire(import.meta.url);
const { chromium } = require(resolve(tools, 'playwright'));
const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
const checks = [];
let stage = 'overview';
await mkdir(output, { recursive: true });
async function geometry(name) {
  const size = await page.evaluate(() => ({ viewport: innerWidth, content: document.documentElement.scrollWidth }));
  await page.screenshot({ path: resolve(output, name + '-390.png'), fullPage: true });
  if (size.viewport !== 390 || size.content > 390) throw new Error('Incorrect viewport or horizontal overflow');
  checks.push({ page: name, ...size, passed: true });
}
try {
  await page.goto(new URL('/overview', origin).href);
  await page.getByLabel('Staff credential', { exact: true }).fill(access.owner);
  await page.getByRole('button', { name: 'Open overview', exact: true }).click();
  await page.getByRole('heading', { name: 'Keep your front desk ready' }).waitFor();
  await geometry('overview');
  stage = 'team';
  await page.goto(new URL('/team', origin).href);
  await page.getByLabel('Admin credential', { exact: true }).fill(access.owner);
  await page.getByRole('button', { name: 'Continue to team access', exact: true }).click();
  await page.getByText('Last active admin. Enroll another admin before revoking this access.').waitFor();
  await geometry('team');
  stage = 'booking';
  await page.goto(new URL('/booking', origin).href);
  await page.getByLabel('Admin credential', { exact: true }).fill(access.owner);
  await page.getByRole('button', { name: 'Load booking settings', exact: true }).click();
  await page.getByLabel('Service duration (minutes)', { exact: true }).waitFor();
  await geometry('booking');
  stage = 'diagnostics';
  await page.goto(new URL('/diagnostics', origin).href);
  await page.getByLabel('Admin credential', { exact: true }).fill(access.owner);
  await page.getByRole('button', { name: 'Continue to diagnostics', exact: true }).click();
  await page.getByRole('heading', { name: 'No saved provider observations' }).waitFor();
  await geometry('diagnostics');
  stage = 'setup-preview';
  await page.goto(new URL('/admin', origin).href);
  await page.getByLabel('Admin credential', { exact: true }).fill(access.owner);
  await page.getByRole('button', { name: 'Continue to business setup', exact: true }).click();
  await page.getByRole('button', { name: /5 Review & publish/ }).click();
  await page.getByRole('button', { name: 'Run draft preview', exact: true }).click();
  await page.getByText('Script passed', { exact: true }).first().waitFor();
  if (await page.getByText('Script passed', { exact: true }).count() !== 3) throw new Error('Preview failed');
  await geometry('setup-preview');
  await writeFile(resolve(output, 'checks.json'), JSON.stringify({ passed: true, checks }, null, 2));
  console.log(JSON.stringify({ passed: true, checks }));
} catch (error) {
  // Do not print request, DOM or credential-bearing Playwright call logs.
  console.error(JSON.stringify({ passed: false, stage, error: error.name }));
  process.exitCode = 1;
} finally { await browser.close(); }
