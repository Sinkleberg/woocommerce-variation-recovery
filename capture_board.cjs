const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

async function main() {
  const [reviewHtml, out] = process.argv.slice(2);
  const dir = path.dirname(path.resolve(reviewHtml));
  const base = pathToFileURL(dir + path.sep).href;
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_EXECUTABLE || undefined,
    args: ['--disable-gpu', '--disable-background-networking', '--renderer-process-limit=2'],
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1344, height: 778 },
      deviceScaleFactor: 2,
      serviceWorkers: 'block',
    });
    const blocked = [];
    await page.route('**/*', route => {
      if (route.request().url().startsWith(base)) return route.continue();
      blocked.push(route.request().url());
      return route.abort();
    });
    await page.goto(pathToFileURL(path.resolve(reviewHtml)).href, { waitUntil: 'networkidle' });
    await page.getByRole('heading', { name: 'WooCommerce variation recovery' }).waitFor();
    const count = await page.evaluate(async () => {
      await Promise.all(Array.from(document.images, image => image.decode()));
      return document.images.length;
    });
    if (count !== 3 || blocked.length) throw new Error('Missing screenshot or unexpected external request');
    await page.screenshot({ path: out, fullPage: true, animations: 'disabled' });
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
