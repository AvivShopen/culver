// Used by p4_channels.py: ask each question on the real web page and report what the page shows.
// Reads {url, asks: [{key, question}]} from standard input, writes one result per ask.
const { chromium } = require('playwright');

const read = async () => { let s = ''; for await (const chunk of process.stdin) s += chunk; return JSON.parse(s); };

(async () => {
  const { url, asks } = await read();
  const browser = await chromium.launch();
  const out = [];
  for (const { key, question } of asks) {
    const page = await browser.newPage();
    let dialogs = 0;
    page.on('dialog', d => { dialogs += 1; d.dismiss(); });
    await page.goto(url);
    await page.fill('#k', key);
    await page.click('#door button');
    await page.waitForFunction(() => !document.querySelector('footer').hidden || /not known/.test(document.querySelector('#door-says').textContent));
    if (await page.isVisible('footer')) {
      await page.fill('#q', question);
      await page.click('#go');
    } else {  // the page has no place to ask with an unknown key, so call what it would call
      await page.evaluate(([unknown, text]) => { key = unknown; ask(text); }, [key, question]);
    }
    await page.waitForSelector('.answer', { state: 'attached' });
    out.push(await page.evaluate(() => {
      const a = document.querySelector('.answer'), plain = ['P', 'BR', 'UL', 'OL', 'LI', 'STRONG', 'DIV', 'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD'];
      return { raw: a.dataset.raw, shown: a.innerText, evidence: [...document.querySelectorAll('.proof summary')].map(s => s.textContent),
               elements: [...document.querySelectorAll('.asked .answer *')].filter(e => !plain.includes(e.tagName)).length,
               scriptRan: window.pwned !== undefined, scripts: document.scripts.length };
    }));
    out[out.length - 1].dialogs = dialogs;
    await page.close();
  }
  await browser.close();
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
