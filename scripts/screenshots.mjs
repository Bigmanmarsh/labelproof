// Screenshots of the live site for the README, taken from the shareable links.
// Run from a folder with playwright installed: node scripts/screenshots.mjs <out-dir>
import { chromium } from 'playwright';
const SITE = 'https://labelproof-taupe.vercel.app';
const OUT = process.argv[2] || 'docs';
const shots = [
  ['ask-today', '/?q=Is%20orlistat%20contraindicated%20in%20pregnancy%3F', '#result'],
  ['ask-2025', '/?q=Is%20orlistat%20contraindicated%20in%20pregnancy%3F&asof=2025-01-01', '#result'],
  ['watch', '/?watch=orlistat,%20Invokana,%20celecoxib', '#watchResult'],
  ['library', '/?library=Which%20drugs%20changed%20their%20Warnings%20and%20Precautions%20section%20in%202026%3F', '#watchResult'],
];
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1200, height: 900 }, deviceScaleFactor: 1.5 });
for (const [name, path, sel] of shots) {
  await page.goto(SITE + path, { waitUntil: 'networkidle' });
  await page.waitForFunction((s) => { const t = document.querySelector(s).innerText; return t.length > 120 && !/Reading the label|Counting across|Checking/i.test(t); }, sel, { timeout: 120000 });
  await page.waitForTimeout(800);
  const box = await page.evaluate((s) => { const r = document.querySelector(s).getBoundingClientRect(); return { y: r.top + scrollY }; }, sel);
  await page.screenshot({ path: `${OUT}/${name}.png`, clip: { x: 0, y: Math.max(0, box.y - 260), width: 1200, height: 820 }, fullPage: true });
  console.log('shot', name);
}
await browser.close();
