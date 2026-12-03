const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('public/staff.js', 'utf8');
const selector = source.split('\n').find(line => line.includes('const $=(s,c=document)'));
const start = source.indexOf('  async function mindbodyUsage(');
const end = source.indexOf('  async function dashboard()', start);
assert.ok(selector && start >= 0 && end > start);
const buttons = [1, 7, 30, 90].map(n => ({dataset:{usageDays:String(n)}}));
const elements = Object.fromEntries(['view','usageFrom','usageTo','usageApply','usageRefresh','usageExport'].map(id => ['#'+id, {value:''}]));
const calls = [];
const document = {
  querySelector: s => s === '[data-usage-days]' ? buttons[0] : elements[s],
  querySelectorAll: s => s === '[data-usage-days]' ? buttons : []
};
let available = true;
const sandbox = {
  document, URLSearchParams, Intl, Number, Math,
  state:{view:'mindbodyusage'}, has:()=>true, esc:String, dt:String, locale:()=> 'en-GB',
  toast: msg => {throw Error(msg)},
  api: async path => {
    calls.push(path);
    return available ? {available:true, total:5, estimated_usd:.01, failed:0,retries:0,
      by_day:[{date:'2026-12-03',calls:5}], details:[{method:'GET',endpoint:'class/classes',source:'booking',outcome:'ok',retry:false,calls:5}],
      rate_usd:.002,pending:0,dropped_this_process:0,started_at:'2026-12-03',from_utc:'2026-12-02',to_utc:'2026-12-03'} : {available:false};
  }
};
vm.createContext(sandbox);
vm.runInContext(selector+'\n'+source.slice(start,end),sandbox);
(async()=>{
  await vm.runInContext('mindbodyUsage()',sandbox);
  assert.match(elements['#view'].innerHTML,/API ATTEMPTS/);
  assert.match(elements['#view'].innerHTML,/class\/classes/);
  for(const button of buttons) assert.equal(typeof button.onclick,'function');
  buttons[0].onclick();
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(calls.at(-1),/days=1$/);
  elements['#usageFrom'].value='2026-12-01';elements['#usageTo'].value='2026-12-03';
  elements['#usageApply'].onclick();
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(calls.at(-1),/start=2026-12-01&end=2026-12-03$/);
  available=false;
  await vm.runInContext('mindbodyUsage()',sandbox);
  assert.match(elements['#view'].innerHTML,/Monitoring is not available yet/);
  assert.equal(typeof elements['#usageRefresh'].onclick,'function');
  console.log('Mindbody report render and filter wiring passed');
})().catch(err=>{console.error(err);process.exitCode=1});
