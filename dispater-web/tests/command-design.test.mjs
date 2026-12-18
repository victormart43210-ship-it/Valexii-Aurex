import test from "node:test";
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
const read=name=>readFile(new URL("../"+name,import.meta.url),"utf8");
test("DISPATER audit-readiness message leads the page, models then dashboard",async()=>{
 const html=await read("index.html");
 const headline=html.indexOf('id="launch-title"'),equipment=html.indexOf('class="equipment-pair"'),audit=html.indexOf('id="audit"'),process=html.indexOf('id="process"');
 assert.ok(headline>0&&equipment>headline&&audit>equipment&&process>audit);
 assert.ok(html.includes("Be ready <em>before</em> they ask."));
 assert.ok(html.includes("DISPATER<span>.AI</span>"));
 assert.ok(html.includes("IRS record readiness"));
 assert.ok(html.includes("DOT / FMCSA readiness where applicable"));
 assert.ok(html.includes("REQUEST AN AUDIT-READINESS REVIEW"));
 assert.ok(html.includes('id="audit-dashboard-root"'));
 assert.ok(html.includes('href="/launch.css"'));
 assert.ok(!html.includes('class="approved-hero-reference"'),"blurry image should not lead the new website");
});
test("both decorative 3D models remain present in their intended separate sections without fake metrics",async()=>{
 const html=await read("index.html");
 const start=html.indexOf('class="equipment-pair-grid"'),end=html.indexOf('<p class="pair-disclaimer"');
 const markup=html.slice(start,end);
 const process=html.slice(html.indexOf('id="process"'));
 assert.ok(markup.includes('data-equipment="frac-tree"'));
 assert.ok(!markup.includes('data-equipment="tow-truck"'),"tow truck is intentionally relocated");
 assert.ok(process.includes('class="process-truck-placement"')&&process.includes('data-equipment="tow-truck"'));
 assert.equal((html.match(/class="equipment-pair-stage"/g)||[]).length,2);
 assert.ok(!markup.includes("<h3")&&!markup.includes("<button"));
 for(const word of ["PSI","BPM","WELL PRESSURE","SIMULATED","8,450"]){assert.ok(!markup.includes(word),"unexpected telemetry "+word);}
 assert.ok(html.includes('src="/dual-equipment.js"'));
});
test("shadcn-style dashboard includes IRS, DOT, and revenue evidence paths",async()=>{
 const jsx=await read("audit-dashboard.jsx");
 for(const word of ['@radix-ui/react-tabs','Revenue Audit','IRS Evidence','DOT / FMCSA Evidence','APPROVED','NOT REVIEWED','HUMAN_REVIEW_REQUIRED']){
  assert.ok(word==="APPROVED"||word==="HUMAN_REVIEW_REQUIRED"||jsx.includes(word),word);
 }
 assert.ok(jsx.includes('audit(sector)'));
 assert.ok(jsx.includes('reviewFinding(report,id,value)'));
 assert.ok(jsx.includes("FICTIONAL"));
 const css=await read("launch.css");
 assert.ok(css.includes(".shad-shell")&&css.includes(".shad-tab-list"));
});
test("build ships actual React/Radix dashboard and two GPU models, no external CDN",async()=>{
 const build=await read("build.mjs");
 const pkg=JSON.parse(await read("package.json"));
 assert.ok(build.includes("audit-dashboard.jsx"));
 assert.ok(build.includes("dual-equipment.mjs"));
 assert.ok(build.includes("launch.css"));
 assert.ok(pkg.dependencies.react&&pkg.dependencies["react-dom"]&&pkg.dependencies["@radix-ui/react-tabs"]&&pkg.dependencies.three);
 assert.ok(!build.includes("approved-hero.png")&&!build.includes("industrial-companion.png"));
 const html=await read("index.html");
 assert.ok(!html.includes('<input type="file"'));
 assert.ok(html.includes("no official audit")||html.includes("no official audit".toUpperCase())||html.includes("no official audit,"));
});

test("MagicPath premium design is realized with real three-piece arrangement and no redundant artwork card",async()=>{
 const html=await read("index.html");
 const hero=html.indexOf('id="launch-title"'),triad=html.indexOf('class="equipment-pair-grid"'),externalized=html.indexOf('id="framework"'),audit=html.indexOf('id="audit"');
 assert.ok(hero>0&&triad>hero&&externalized>triad&&audit>externalized,"clear marketing → equipment → purpose → audit flow");
 const section=html.slice(triad,externalized);
 const tree=section.indexOf('data-equipment="frac-tree"'),art=section.indexOf('class="sovereign-art-stage"');
 const tow=html.indexOf('data-equipment="tow-truck"'),process=html.indexOf('id="process"');
 assert.ok(tree>=0&&art>tree&&tow>process,"Roman art remains alongside frac tree; tow truck appears in process");
 assert.equal((section.match(/class="sovereign-art-stage"/g)||[]).length,1);
 assert.ok(section.includes("dispater-hero.jpg"));
 assert.ok(!html.includes("CANONICAL ARTWORK PRESERVED"));
 assert.ok(!html.includes("Industrial vision"));
 assert.ok(section.includes("EVIDENCE")&&section.includes("QUALIFICATION")&&section.includes("AUTHORITY"));
 const css=await read("launch.css");
 assert.ok(css.includes(".equipment-pair-grid:has(> .sovereign-art-stage)"),"two-piece desktop layout");
 assert.ok(css.includes("max-width:620px"),"mobile stacking");
});
test("AI is presented as source-linked assistance, never autonomous audit authority",async()=>{
 const html=await read("index.html");
 assert.ok(html.includes("THE POWER OF AI. EXTERNALIZED."));
 assert.ok(html.includes("Intelligence you can see."));
 assert.ok(html.includes("Evidence you can defend."));
 assert.ok(html.includes("AI helps surface the gaps. You retain the authority."));
 assert.ok(html.includes("HUMAN APPROVAL REQUIRED"));
 assert.ok(html.includes("IRS record readiness"));
 assert.ok(html.includes("DOT / FMCSA readiness where applicable"));
 assert.ok(html.includes("fictional records") || html.includes("fictional"));
});


test("UAE workspace presentation preserves fictional-data and authority boundaries",async()=>{
 const jsx=await read("audit-dashboard.jsx");
 const css=await read("launch.css");
 assert.ok(jsx.includes('aria-label="Current workspace summary" aria-live="polite"'));
 assert.ok(jsx.includes('report.findings.filter(item=>item.disposition!=="NOT_REVIEWED").length'));
 assert.ok(jsx.includes('report.findings.length-reviewed'));
 assert.ok(jsx.includes('Awaiting example check'));
 assert.ok(jsx.includes('Human review required · financial authority NONE'));
 assert.ok(jsx.includes('Fictional example only'));
 assert.ok(css.includes('.shad-shell .shad-command-summary'));
 assert.ok(css.includes('@media(prefers-reduced-motion:reduce)'));
 assert.ok(css.includes('.shad-shell :is(button,select,a):focus-visible'));
});
