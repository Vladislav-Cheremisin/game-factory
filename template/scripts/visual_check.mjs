/**
 * Проверка игры в настоящем браузере.
 *
 * Тесты проверяют логику, но не то, что видит человек. Этот скрипт поднимает
 * собранный dist, открывает его в headless Chrome и смотрит на реальный DOM:
 * есть ли контент, нет ли ошибок в консоли, движется ли волна вниз и не
 * превратилась ли она в полоску.
 *
 * Chrome берётся из системы (на ubuntu-раннерах он предустановлен), поэтому
 * качать браузеры через playwright не нужно.
 */
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { extname, join, normalize } from 'node:path';
import { chromium } from 'playwright-core';

const DIST = 'dist';
const PORT = 4173;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.json': 'application/json',
  '.woff2': 'font/woff2',
  '.ico': 'image/x-icon',
};

const failures = [];
function check(ok, message) {
  console.log(`${ok ? 'ok' : 'FAIL'}: ${message}`);
  if (!ok) failures.push(message);
}

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  ];
  return candidates.find((path) => path && existsSync(path));
}

/** Vite собирает с base '/<repo>/', поэтому сервер должен жить под этим префиксом. */
async function detectBase() {
  try {
    const html = await readFile(join(DIST, 'index.html'), 'utf8');
    const match = html.match(/src="\/([^/"]+)\/assets\//);
    return match ? `/${match[1]}/` : '/';
  } catch {
    return '/';
  }
}

async function serve(base) {
  const server = createServer(async (req, res) => {
    try {
      let path = decodeURIComponent(new URL(req.url, 'http://x').pathname ?? '/');
      if (base !== '/' && path.startsWith(base)) path = path.slice(base.length - 1);
      if (path.endsWith('/')) path += 'index.html';
      const file = normalize(join(DIST, path));
      if (!file.startsWith(normalize(DIST))) {
        res.writeHead(403);
        return res.end();
      }
      const data = await readFile(file);
      res.writeHead(200, { 'content-type': MIME[extname(file)] || 'application/octet-stream' });
      res.end(data);
    } catch {
      res.writeHead(404);
      res.end('not found');
    }
  });
  await new Promise((resolve) => server.listen(PORT, resolve));
  return server;
}

const chrome = findChrome();
if (!chrome) {
  console.log('visual check skipped: Chrome не найден');
  process.exit(0);
}

const base = await detectBase();
const server = await serve(base);
const browser = await chromium.launch({ executablePath: chrome, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 390, height: 844 } });

const errors = [];
page.on('console', (message) => {
  if (message.type() === 'error') errors.push(message.text());
});
page.on('pageerror', (error) => errors.push(String(error)));

await page.goto(`http://127.0.0.1:${PORT}${base}`, { waitUntil: 'load' });
await page.waitForTimeout(900);

const rootChildren = await page.evaluate(
  () => document.querySelector('#root')?.children.length ?? 0,
);
check(rootChildren > 0, `приложение отрисовалось (${rootChildren} элементов в #root)`);

const started = await page.evaluate(() => {
  const button = [...document.querySelectorAll('button')].find((element) =>
    /играть|старт|начать/i.test(element.textContent || ''),
  );
  if (!button) return false;
  button.click();
  return true;
});
if (started) await page.waitForTimeout(700);

const wave = page.locator('[data-testid="wave"]');
if (await wave.count()) {
  await page.waitForTimeout(900);
  const first = await page.evaluate(() => {
    const element = document.querySelector('[data-testid="wave"]');
    return {
      top: element.style.top,
      height: element.getBoundingClientRect().height,
      viewport: window.innerHeight,
    };
  });
  await page.waitForTimeout(900);
  const second = await page.evaluate(
    () => document.querySelector('[data-testid="wave"]').style.top,
  );

  const percent = (value) => parseFloat(String(value).replace('%', '')) || 0;
  check(
    percent(second) > percent(first.top),
    `волна движется вниз (${first.top} -> ${second})`,
  );
  check(
    first.height > first.viewport * 0.2,
    `волна занимает заметную часть экрана (${Math.round(first.height)}px при ${first.viewport}px)`,
  );
} else {
  console.log('wave не найден — специфичные проверки пропущены');
}

await page.screenshot({ path: 'visual-portrait.png' });
await page.setViewportSize({ width: 844, height: 390 });
await page.waitForTimeout(400);
await page.screenshot({ path: 'visual-landscape.png' });

const hardErrors = errors.filter((text) => !/favicon|404/i.test(text));
check(hardErrors.length === 0, `консоль без ошибок${hardErrors.length ? ': ' + hardErrors.slice(0, 3).join(' | ') : ''}`);

await browser.close();
server.close();

if (failures.length) {
  console.error(`visual check failed: ${failures.length} проблема(и)`);
  process.exit(1);
}
console.log('visual check passed');
