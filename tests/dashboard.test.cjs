const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

function dashboard() {
  const html = readFileSync(join(__dirname, '../bodyslide_audit/static/index.html'), 'utf8');
  const script = html.split('<script>')[1].split('</script>')[0];
  const elements = {};
  const document = {
    getElementById: id => elements[id] ??= {value: "", addEventListener() {}, querySelectorAll: () => [], classList: {toggle() {}}},
    querySelectorAll: () => [],
  };
  const context = {document, fetch: async () => ({json: async () => ({})})};
  vm.runInNewContext(script.replace('})();', 'globalThis.ui = {state, renderAll, switchTab}; })();'), context);
  const {state} = context.ui;
  state.report = {items: [], orphans: [], warnings: [], warning_files: [], baseline: {}, collisions: [],
    followers: [], duplicate_names: [], unconverted_armors: []};
  return {...context.ui, elements, get: document.getElementById};
}

function item(name, status, other = {}) {
  return {name, status, target_key: name, in_separator_filter: true, body_family:'3ba',
    groups:[], missing_nifs:[], shadowed_by:[], candidates:[], needs_build:status === 'MISSING_OUTPUT', ...other};
}

test('shadowed and broken rows respect dismissals, scope and restores', () => {
  const {state, renderAll, switchTab, elements} = dashboard();
  const rows = ['Feet', 'Hands', 'Patch', 'Outside'].map((name, i) => ({
    name, groups: [], target_key: name, status: 'SHADOWED_BY_MOD', in_separator_filter: i !== 3,
    user_ignored: i === 2, file_winners: {},
  }));
  state.report = {
    ...state.report, items: [...rows, {...rows[2], name: 'Broken', status: 'BROKEN_SOURCE'}],
    summary: {shadowed: 2, broken_source: 0, warnings: 0, ungrouped: 0},
    orphans: [{rel_path: 'old.nif', kind: 'nif'}], warnings: [], warning_files: [], ungrouped: [], baseline: {},
  };
  state.activeTab = 'shadowed_orphans';
  for (const count of [2, 3, 0]) {
    rows.forEach((row, index) => row.user_ignored = index < 3 && index >= count);
    renderAll();
    assert.equal(elements['cnt-shadowed'].textContent, count);
    assert.equal(elements['cnt-orphans'].textContent, 1);
    assert.ok(elements.kpis.innerHTML.includes('class="num">' + count + '</div><div class="lbl">Shadowed Outputs'));
    const panel = elements['tab-shadowed_orphans'].innerHTML;
    assert.ok(panel.includes('Shadowed BodySlide Outputs (' + count + ')'));
    rows.forEach((row, i) => assert.equal(panel.includes('<b>' + row.name + '</b>'), i < count));
  }
  switchTab('warnings');
  assert.equal(elements['cnt-warnings'].textContent, 0);
  assert.doesNotMatch(elements['tab-warnings'].innerHTML, /<b>Broken<\/b>/);
});

test('project badges, body, search, ignored, baseline and hidden selection counts agree', () => {
  const {state, renderAll, elements, get} = dashboard();
  const rows = ['MISSING_OUTPUT','MISSING_MORPH','STALE','BROKEN_SOURCE','BUILT_OK',
    'VARIANT_MISMATCH','VARIANT_UNVERIFIED','SHADOWED_BY_MOD'].map(code => item(code, code));
  state.report.items = [...rows, item('New belt','MISSING_OUTPUT',{changes:['New'], body_family:'himbo'}),
    item('Dismissed','MISSING_OUTPUT',{user_ignored:true,changes:['New']}),
    item('Outside','MISSING_OUTPUT',{in_separator_filter:false,changes:['New']})];
  state.report.baseline = {date:'2026-01-01', new_mods:[], removed_mods:[], removed_targets:[]};
  state.selectedTargets = new Set(['New belt', 'MISSING_OUTPUT']);
  for (const [status, count] of [['needs_build',2],['IGNORED',1],['CHANGES',1],['ALL',9],
      ...rows.map(i => [i.status, i.status === 'MISSING_OUTPUT' ? 2 : 1])]) {
    get('filter-status').value = status;
    renderAll();
    assert.equal(elements['cnt-needs_build'].textContent, count, status);
    assert.equal(elements['needs-table-wrap'].innerHTML.split('class="dv-check row-cb"').length-1, count);
    assert.match(elements['baseline-summary'].textContent, /^1 changed/);
  }
  get('filter-status').value = 'needs_build';
  get('filter-body').value = 'himbo';
  renderAll();
  assert.equal(elements['cnt-needs_build'].textContent, 1);
  assert.match(elements['selection-count'].textContent, /2 SliderSets selected · 1 hidden/);
  assert.match(elements.kpis.innerHTML, /num">1<\/div><div class="lbl">Missing Output/);
  get('search-needs').value = 'unmatched';
  renderAll();
  assert.equal(elements['cnt-needs_build'].textContent, 0);
  assert.match(elements.kpis.innerHTML, /num">0<\/div><div class="lbl">Missing Output/);
  assert.equal(elements['cnt-ungrouped'].textContent, 9);
  assert.equal(elements['cnt-broken'].textContent, 1);
});

test('collision choices refresh actionable groups, active project status and grouping', () => {
  const {state, renderAll, elements} = dashboard();
  const alternate = {...item('Built choice','BUILT_OK'), candidate_status:'BUILT_OK', groups:['Native']};
  delete alternate.target_key;
  const first = item('A','MISSING_OUTPUT',{candidates:[alternate]});
  state.report.items = [first, item('B','BUILT_OK'), item('C','MISSING_OUTPUT',{user_ignored:true})];
  state.report.collisions = state.report.items.map(i => ({...i, is_same_mod:i.name === 'B', recommended_winner:i.name}));
  state.activeTab = 'collisions';
  function check(filter, count) {
    state.collisionFilter = filter;
    renderAll();
    assert.equal(elements['cnt-collisions'].textContent, count);
    assert.equal(elements['tab-collisions'].innerHTML.split('class="card"').length-1,count);
    assert.ok(elements['tab-collisions'].innerHTML.includes(count + ' matching of 2'));
  }
  check('all',2);
  check('cross_mod',1);
  check('actionable',1);
  assert.equal(elements['cnt-ungrouped'].textContent,2);
  state.collisionOverrides.A = 'Built choice';
  check('actionable',0);
  assert.equal(elements['cnt-needs_build'].textContent,0);
  assert.equal(elements['cnt-ungrouped'].textContent,1);
  check('all',2);
});

test('followers, duplicates and conversions count only the rendered cards', () => {
  const {state, renderAll, elements} = dashboard();
  state.report.followers = [
    {mod_name:'First',status:'NO_BODYTRI',changed:true}, {mod_name:'Second',status:'OK'},
    {mod_name:'Dismissed',user_ignored:true}, {mod_name:'Outside',changed:true,in_separator_filter:false}
  ].map(f => ({in_separator_filter:true,body_meshes:[],...f}));
  state.report.baseline = {date:'2026-01-01', new_mods:[],removed_mods:[],removed_targets:[]};
  state.report.duplicate_names = [true,false,true].map((different_targets,i) =>
    ({different_targets,entries:[],has_visible_entry:i !== 2}));
  state.report.unconverted_armors = state.report.followers.map(f => ({...f, meshes:[],mesh_count:0}));
  function check(tab, count) {
    state.activeTab = tab;
    renderAll();
    assert.equal(elements['cnt-'+tab].textContent, count);
    assert.equal(elements['tab-'+tab].innerHTML.split('class="card"').length-1,count);
  }
  check('followers',1);
  assert.doesNotMatch(elements['mod-list'].innerHTML,/Outside/);
  assert.match(elements['baseline-summary'].textContent,/1 changed follower/);
  state.followerFilter = 'all';
  check('followers',2);
  check('duplicate_names',1);
  state.dupFilter = 'all';
  check('duplicate_names',2);
  check('unconverted',2);
});

test('orphan and warning sections do not truncate rows or roll unrelated counts together', () => {
  const {state, renderAll, switchTab, elements} = dashboard();
  state.report.orphans = Array.from({length:301},(_,n) => ({kind:'nif', rel_path:'file'+n+'.nif'}));
  state.report.warnings = [{message:'Bad syntax'}, {message:'Bare ampersand'}];
  state.report.warning_files = [{mod_name:'Mod',rel_path:'a.osp',messages:['Bad syntax','Bare ampersand']}];
  state.report.items = [item('Broken','BROKEN_SOURCE'),item('Ready','BUILT_OK')];
  state.activeTab = 'shadowed_orphans';
  renderAll();
  assert.equal(elements['cnt-orphans'].textContent,301);
  assert.match(elements['tab-shadowed_orphans'].innerHTML,/Showing 1–100 of 301/);
  state.pages.orphans = 3;
  switchTab('shadowed_orphans');
  assert.match(elements['tab-shadowed_orphans'].innerHTML,/file300.nif/);
  switchTab('warnings');
  assert.equal(elements['cnt-warnings'].textContent,1);
  assert.equal(elements['cnt-broken'].textContent,1);
  assert.equal(elements['cnt-ungrouped'].textContent,2);
  assert.match(elements['tab-warnings'].innerHTML,/XML \/ Parse Warnings \(1 file · 2 messages\)/);
});

test('paged projects retain selections and clamp the final page after dismissals', () => {
  const {state, renderAll, elements} = dashboard();
  state.report.items = Array.from({length:201}, (_,i) => item('Project '+i, 'MISSING_OUTPUT'));
  state.selectedTargets = new Set(['Project 200', 'Project 0']);
  renderAll();
  assert.equal(elements['cnt-needs_build'].textContent,201);
  assert.equal(elements['needs-table-wrap'].innerHTML.split('class="dv-check row-cb"').length - 1,100);
  assert.match(elements['selection-count'].textContent,/1 on other pages/);
  state.pages.projects = 2;
  renderAll();
  assert.match(elements['needs-table-wrap'].innerHTML,/Showing 201–201 of 201/);
  assert.match(elements['needs-table-wrap'].innerHTML,/data-key="Project 200" checked/);
  state.report.items[200].user_ignored = true;
  state.selectedTargets.delete('Project 200');
  renderAll();
  assert.equal(state.pages.projects,1);
  assert.match(elements['needs-table-wrap'].innerHTML,/Showing 101–200 of 200/);
});

test('hidden scan progress waits for visibility and aborts an in-flight poll', async () => {
  const html = readFileSync(join(__dirname, '../bodyslide_audit/static/index.html'), 'utf8');
  const start = html.indexOf('async function pollScan');
  const source = html.slice(start, html.indexOf('async function runScan', start));
  const document = new EventTarget();
  const window = new EventTarget();
  const show = visible => {
    document.visibilityState = visible ? 'visible' : 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
  };
  const calls = [];
  function fetch(url, {signal}) {
    calls.push(signal);
    if (calls.length === 1) {
      return new Promise((_,reject) => signal.addEventListener('abort', () => reject(new Error('Hidden'))));
    }
    return Promise.resolve({ok:true,json:async()=>({state:'done'})});
  }
  const poll = vm.runInNewContext(source + 'pollScan', {document, window, fetch, AbortController,
    setTimeout, clearTimeout});
  const tick = () => new Promise(resolve => setImmediate(resolve));
  const response = poll('test',0);
  await tick();
  assert.equal(calls.length,0);
  show(true);
  await tick();
  assert.equal(calls.length,1);
  show(false);
  await tick();
  assert.equal(calls.length,1);
  assert.ok(calls[0].aborted);
  show(true);
  assert.equal((await response).state,'done');
  assert.equal(calls.length,2);
});

test('DovahDesign package assets match the recorded adoption hashes', () => {
  const {createHash} = require('node:crypto');
  const manifest = require('../docs/design/assets.json');
  assert.equal(manifest.entries.length,11);
  for (const entry of manifest.entries) {
    const data = readFileSync(join(__dirname, '..', manifest.root, entry.path));
    assert.equal(createHash('sha256').update(data).digest('hex'),entry.sha256,entry.path);
  }
});
