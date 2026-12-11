// Accessibility helper. Keeps one browser open and answers one JSON request per stdin line
// with one JSON reply line on stdout, until stdin closes.
//   {"op":"check","html":"..."}                                   -> {"violations":[...]}
//   {"op":"patch","html":"...","selector":"...","replacement":"..."} -> {"html":"..."} or {"error":"..."}
//   {"op":"setattr","html":"...","selector":"...","name":"...","value":"..."} -> {"html":"..."} or {"error":"..."}
import { chromium } from 'playwright';
import axe from 'axe-core';
import readline from 'node:readline';

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22a', 'wcag22aa'];

async function check(page) {
  await page.addScriptTag({ content: axe.source });
  const res = await page.evaluate((tags) => window.axe.run(document, { runOnly: { type: 'tag', values: tags } }), TAGS);
  return res.violations.flatMap((v) =>
    v.nodes.map((n) => ({
      rule: v.id,
      impact: n.impact || v.impact,
      help: v.help,
      selector: n.target.join(' '),
      html: n.html,
    })),
  );
}

async function patch(page, selector, replacement) {
  return page.evaluate(([sel, rep]) => {
    let nodes;
    try {
      nodes = document.querySelectorAll(sel);
    } catch {
      return { error: `invalid selector: ${sel}` };
    }
    if (nodes.length === 0) return { error: `selector matched no element: ${sel}` };
    if (nodes.length > 1) return { error: `selector matched ${nodes.length} elements, expected 1: ${sel}` };
    if (['HTML', 'HEAD', 'BODY'].includes(nodes[0].tagName)) {
      return { error: `cannot replace <${nodes[0].tagName.toLowerCase()}>; use set_attribute to change its attributes` };
    }
    const t = document.createElement('template');
    t.innerHTML = rep.trim();
    if (t.content.children.length !== 1) return { error: 'replacement must be exactly one element' };
    nodes[0].replaceWith(t.content.firstElementChild);
    return { html: '<!doctype html>\n' + document.documentElement.outerHTML };
  }, [selector, replacement]);
}

async function setAttr(page, selector, name, value) {
  return page.evaluate(([sel, n, v]) => {
    let nodes;
    try {
      nodes = document.querySelectorAll(sel);
    } catch {
      return { error: `invalid selector: ${sel}` };
    }
    if (nodes.length !== 1) return { error: `selector matched ${nodes.length} elements, expected 1: ${sel}` };
    if (!/^[a-zA-Z][a-zA-Z0-9_:-]*$/.test(n) || /^on/i.test(n)) return { error: `attribute not allowed: ${n}` };
    nodes[0].setAttribute(n, v);
    return { html: '<!doctype html>\n' + document.documentElement.outerHTML };
  }, [selector, name, value]);
}

async function handle(browser, req) {
  const page = await browser.newPage();
  try {
    await page.setContent(req.html, { waitUntil: 'load' });
    return req.op === 'check' ? { violations: await check(page) }
      : req.op === 'patch' ? await patch(page, req.selector, req.replacement)
      : req.op === 'setattr' ? await setAttr(page, req.selector, req.name, req.value)
      : { error: `unknown op ${req.op}` };
  } finally {
    await page.close();
  }
}

const browser = await chromium.launch();
try {
  for await (const line of readline.createInterface({ input: process.stdin })) {
    if (!line.trim()) continue;
    let out;
    try {
      out = await handle(browser, JSON.parse(line));
    } catch (e) {
      out = { fatal: String(e && e.message || e) };
    }
    process.stdout.write(JSON.stringify(out) + '\n');
  }
} finally {
  await browser.close();
}
