// Render the video's visuals: designed slides plus live screenshots of the running app.
//   node video/frames.js <outdir> [appUrl]
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const out = process.argv[2] || path.join(__dirname, 'build');
const APP = process.argv[3] || 'http://localhost:3000';
fs.mkdirSync(out, { recursive: true });

const CSS = `
*{box-sizing:border-box} body{margin:0;width:1280px;height:720px;font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
background:#0f1b2d;color:#fff;overflow:hidden}
.wrap{position:absolute;inset:0;padding:64px 80px;display:flex;flex-direction:column;justify-content:center;
background:radial-gradient(1200px 600px at 85% 0%,#1d4f8f 0%,rgba(15,27,45,0) 60%),#0f1b2d}
.kicker{color:#7fb6f5;font-weight:700;letter-spacing:.08em;text-transform:uppercase;font-size:18px;margin-bottom:18px}
h1{font-size:60px;line-height:1.1;margin:0 0 22px;font-weight:750;max-width:1000px}
h2{font-size:44px;margin:0 0 34px;font-weight:720}
p.sub{font-size:24px;color:#c3d3e8;line-height:1.5;max-width:960px;margin:0}
.row{display:flex;gap:18px;align-items:stretch}
.box{flex:1;background:#16263d;border:1px solid #2b4566;border-radius:16px;padding:22px 22px 24px}
.box b{display:block;font-size:24px;margin-bottom:10px}
.box span{font-size:18px;color:#b8c9df;line-height:1.45}
.arrow{align-self:center;color:#7fb6f5;font-size:34px}
.tag{display:inline-block;font-size:14px;font-weight:700;padding:4px 10px;border-radius:999px;margin-bottom:12px}
.t-model{background:#2c2160;color:#c5b8ff}.t-rule{background:#0b3b33;color:#7fe3cc}.t-out{background:#0d3d17;color:#8fe39b}.t-rev{background:#4a2410;color:#ffbf99}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:18px}
.why b{font-size:23px}.why span{font-size:17px}
.check{color:#5fd36f;margin-right:8px}
.end{align-items:center;text-align:center}
.logo{font-size:84px;font-weight:800;letter-spacing:-.02em;margin-bottom:18px}
.logo em{font-style:normal;color:#7fb6f5}
.split{display:flex;gap:22px;margin-top:8px}
.split .box{display:flex;flex-direction:column;gap:6px}
.big{font-size:40px;font-weight:800}
`;

const SLIDES = {
  title: `<div class="wrap"><div class="kicker">CodingICT</div>
    <h1>Autonomous medical coding you can see inside.</h1>
    <p class="sub">Clinical note in. ICD-10-CM codes and the E/M level out, with evidence for every code and a human whenever it is unsure.</p></div>`,
  how: `<div class="wrap"><div class="kicker">How it works</div><h2>Neural reading, guideline logic</h2>
    <div class="row">
      <div class="box"><div class="tag t-model">TRANSFORMER</div><b>Find concepts</b><span>Label-wise attention marks the words behind each concept. Trained on your labeled notes.</span></div>
      <div class="arrow">→</div>
      <div class="box"><div class="tag t-rule">ICD-10-CM RULES</div><b>Assign codes</b><span>Combination codes, Excludes1, sequencing and status codes, with an audit trail.</span></div>
      <div class="arrow">→</div>
      <div class="box"><div class="tag t-rule">MDM RULES</div><b>Set E/M level</b><span>Problems, data and risk: two of three elements decide 99202–99215.</span></div>
    </div></div>`,
  route: `<div class="wrap"><div class="kicker">Decide</div><h2>Auto-code only when it is safe</h2>
    <div class="row">
      <div class="box"><div class="tag t-model">AUTOML ROUTER</div><b>Confidence vs. your target</b><span>Picks the best model family and threshold to meet a precision target, e.g. 98%.</span></div>
      <div class="arrow">→</div>
      <div class="box"><div class="split" style="margin:0;flex-direction:column">
        <div><div class="tag t-out">AUTO</div><span style="display:block">Confident, rules agree, no flags: claim goes out.</span></div>
        <div style="margin-top:14px"><div class="tag t-rev">HUMAN REVIEW</div><span style="display:block">Models disagree, a rule flags it, or the LLM second opinion objects.</span></div>
      </div></div>
    </div></div>`,
  why: `<div class="wrap"><div class="kicker">Why CodingICT</div><h2>Built to be trusted</h2>
    <div class="grid why">
      <div class="box"><b><span class="check">✓</span>Evidence for every code</b><span>Each code points to the sentence that supports it.</span></div>
      <div class="box"><b><span class="check">✓</span>Fails safe</b><span>Unsure or conflicting claims go to a coder, not the payer.</span></div>
      <div class="box"><b><span class="check">✓</span>Learns from coders</b><span>GRPO reinforcement learning with a regression gate.</span></div>
      <div class="box"><b><span class="check">✓</span>Your data, no code</b><span>Upload labeled notes; AutoML trains and tunes.</span></div>
      <div class="box"><b><span class="check">✓</span>Your workflow</b><span>Drag-and-drop flows on LangGraph, with human pauses.</span></div>
      <div class="box"><b><span class="check">✓</span>Private</b><span>Local LLM with Ollama; approval-only sign-in.</span></div>
    </div></div>`,
  end: `<div class="wrap end"><div class="logo">Coding<em>ICT</em></div>
    <p class="sub" style="margin:0 auto">Upload your data. Build your flow. Let it code.</p></div>`,
};

function frame(title, img) {
  return `<div class="wrap" style="padding:36px 48px;justify-content:flex-start">
    <div class="kicker" style="margin-bottom:14px">${title}</div>
    <div style="flex:1;border-radius:14px;overflow:hidden;border:1px solid #2b4566;box-shadow:0 20px 60px rgba(0,0,0,.45);background:#fff">
      <img src="data:image/png;base64,${img}" style="width:100%;height:100%;object-fit:cover;object-position:top left;display:block"></div></div>`;
}

(async () => {
  const b = await chromium.launch();
  const slide = await b.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1.5 });
  const render = async (name, body) => {
    await slide.setContent(`<html><head><style>${CSS}</style></head><body>${body}</body></html>`);
    await slide.waitForTimeout(200);
    await slide.screenshot({ path: path.join(out, `${name}.png`) });
  };
  for (const [k, v] of Object.entries(SLIDES)) await render(`slide_${k}`, v);

  // live app screenshots
  const app = await b.newPage({ viewport: { width: 1440, height: 860 }, deviceScaleFactor: 1.5 });
  const shot = async (name) => (await app.screenshot()).toString('base64');
  await app.goto(`${APP}/`); await app.waitForTimeout(2500);
  // pick a sample the flow codes automatically and correctly, so the shot shows a finished claim
  const sel = app.locator('select').nth(1);
  const values = await sel.locator('option').evaluateAll((os) => os.map((o) => o.value));
  for (const v of values.slice(0, 25)) {
    await sel.selectOption(v);
    await app.locator('button', { hasText: 'Run flow' }).click(); await app.waitForTimeout(1500);
    const body = await app.locator('main').innerText();
    if (!body.includes('differs from gold') && !body.includes('Waiting for coder')) break;
  }
  await app.evaluate(() => {
    const h = [...document.querySelectorAll('main *')].find((e) => e.textContent?.startsWith('Note (highlighted'));
    if (h) window.scrollTo(0, h.getBoundingClientRect().top + window.scrollY - 24);
  });
  await app.waitForTimeout(500);
  await render('shot_workbench', frame('Evidence for every code', await shot()));
  const wide = await b.newPage({ viewport: { width: 2100, height: 1200 }, deviceScaleFactor: 1 });
  await wide.goto(`${APP}/flows/cognitive-coding`); await wide.waitForTimeout(3500);
  const fit = wide.locator('.react-flow__controls-fitview');
  if (await fit.count()) { await fit.click(); await wide.waitForTimeout(800); }
  await wide.locator('button', { hasText: 'Run on canvas' }).click().catch(() => null);
  await wide.waitForTimeout(2500);
  await render('shot_flow', frame('Drag-and-drop flows on LangGraph', (await wide.screenshot()).toString('base64')));
  // put a few encounters in the queue so the review screen has content
  const samples = await (await app.request.get(`${APP}/api/samples`)).json();
  for (const s of samples.slice(0, 8)) await app.request.post(`${APP}/api/encounters`, { data: { text: s.text, flow_id: 'autonomous-coding' } });
  await app.goto(`${APP}/queue`); await app.waitForTimeout(2000);
  const row = app.locator('tr.click').first();
  if (await row.count()) { await row.click(); await app.waitForTimeout(1500); }
  await render('shot_queue', frame('Every review teaches the system', await shot()));
  await b.close();
  console.log('frames ->', out);
})();
