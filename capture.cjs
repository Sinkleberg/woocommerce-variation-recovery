const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

async function run() {
  const [origin, id, image, stage, receipt] = process.argv.slice(2);
  const url = new URL(origin);
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || !/^\d+$/.test(id)) {
    throw new Error('An isolated loopback storefront and a numeric product ID are required');
  }
  const blocked = new Set();
  const errors = [];
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_EXECUTABLE || undefined,
    args: ['--disable-gpu', '--disable-background-networking', '--renderer-process-limit=2'],
  });
  try {
    const context = await browser.newContext({
      viewport: { width: 1200, height: 780 },
      reducedMotion: 'reduce',
      timezoneId: 'UTC',
      serviceWorkers: 'block',
    });
    await context.route('**/*', route => {
      const requestOrigin = new URL(route.request().url()).origin;
      if (requestOrigin !== url.origin) {
        blocked.add(requestOrigin);
        return route.abort();
      }
      return route.continue();
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    const response = await page.goto(origin + '/?post_type=product&p=' + id, { waitUntil: 'networkidle' });
    if (response.status() !== 200) throw new Error('Expected a live WooCommerce product page');
    await page.getByRole('heading', { name: 'Arc Desk Lamp', exact: true }).waitFor();
    await page.evaluate(() => { if (window.jQuery) window.jQuery.fx.off = true; });
    await page.locator('select[name=attribute_finish]').selectOption({ label: 'Slate' });
    await page.locator('select[name=attribute_height]').selectOption({ label: 'Desk' });
    const price = page.locator('.single_variation .woocommerce-variation-price .woocommerce-Price-amount');
    const stock = page.locator('.single_variation .stock');
    await price.waitFor();
    await stock.waitFor();
    await page.waitForFunction(() => {
      const notice = document.querySelector('.single_variation');
      const stock = notice?.querySelector('.stock');
      return stock && stock.getBoundingClientRect().height > 0
        && notice.getBoundingClientRect().bottom + 1 >= stock.getBoundingClientRect().bottom
        && (!window.jQuery || !window.jQuery(notice).is(':animated'));
    }, undefined, { timeout: 6000 });
    const selectedId = Number(await page.locator('input.variation_id').inputValue());
    if (selectedId <= 0) throw new Error('A WooCommerce variation was not selected');
    const art = page.locator('.woocommerce-product-gallery img').first();
    const decoded = await art.evaluate(async item => {
      await item.decode();
      return item.naturalWidth > 0;
    });
    if (!decoded || errors.length || blocked.size) {
      throw new Error(JSON.stringify({ decoded, errors, blockedCount: blocked.size }));
    }
    const data = {
      stage, price: (await price.innerText()).trim(), stock: (await stock.innerText()).trim(),
      selectedId, outboundRequests: blocked.size, browserErrors: errors.length,
    };
    await page.screenshot({ path: image, animations: 'disabled' });
    fs.writeFileSync(receipt, JSON.stringify(data, null, 2) + '\n');
    console.log(JSON.stringify(data));
  } finally {
    await browser.close();
  }
}

run().catch(error => { console.error(error.message); process.exitCode = 1; });
